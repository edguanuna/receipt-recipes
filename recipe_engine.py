"""Pick 2 recipes for what the user bought, plus 'one more ingredient' ideas.

Recipes come from recipes.json first. Only if the database can't fill both slots
does Claude write a recipe, and that recipe is labeled as AI-generated.
"""
import json
from pathlib import Path
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel

from pantry import EQUIPMENT, PANTRY
from receipt_reader import GENERATION_MODEL
from similarity import features, similarity

HERE = Path(__file__).parent
RECIPES = json.loads((HERE / "recipes.json").read_text())
RECIPE_BY_ID = {r["id"]: r for r in RECIPES}


def _options(item: str) -> list[str]:
    return item.split("|")


def score_recipe(recipe: dict, bought: set[str], pantry: set[str]) -> dict:
    have = bought | pantry
    missing, used = [], set()
    for ing in recipe["ingredients"]:
        hits = [o for o in _options(ing["item"]) if o in bought]
        used.update(hits[:1])
        if not ing.get("optional") and not any(o in have for o in _options(ing["item"])):
            missing.append(ing["item"].replace("|", " or "))
    p = recipe["approx_per_serving"]
    return {
        "recipe": recipe,
        "missing": missing,
        "uses": sorted(used),
        # More of your groceries used = better; small bonus for protein density.
        "score": len(used) * 10 + p["protein_g"] / max(p["calories"], 1) * 20,
    }


def match(bought: set[str], pantry: Optional[set[str]] = None) -> list[dict]:
    pantry = pantry or set(PANTRY)
    scored = [score_recipe(r, bought, pantry) for r in RECIPES]
    scored = [s for s in scored if s["uses"]]  # must use at least one thing you bought
    return sorted(scored, key=lambda s: (len(s["missing"]), -s["score"]))


# How to trade quality against difference when choosing recipes after the first.
# 1.0 = only "uses the most of your groceries"; 0.0 = only "most different from what's shown".
QUALITY_VS_DIFFERENCE = 0.5
# Small nudge toward full meals: subtracted from recipes that are only breakfast and/or snack.
# Big enough to break near-ties, small enough that a clearly better breakfast still wins.
LIGHT_MEAL_PENALTY = 0.1


def is_light_meal(recipe: dict) -> bool:
    return not ({"lunch", "dinner"} & features(recipe)["meal"])


def pick_diverse(candidates: list[dict], shown: list[dict], count: int) -> list[dict]:
    """Greedy pick: each next recipe maximizes  quality - similarity to anything already chosen or shown.
    (Known as maximal marginal relevance.) The first pick, with nothing to compare to, is simply the best."""
    if not candidates:
        return []
    top = max(s["score"] for s in candidates)
    pool, picks = list(candidates), []
    while pool and len(picks) < count:
        earlier = shown + [p["recipe"] for p in picks]

        def closest(s):
            return max((similarity(s["recipe"], e) for e in earlier), default=0.0)

        def value(s):
            quality = s["score"] / top
            penalty = LIGHT_MEAL_PENALTY if is_light_meal(s["recipe"]) else 0.0
            return QUALITY_VS_DIFFERENCE * quality - (1 - QUALITY_VS_DIFFERENCE) * closest(s) - penalty

        best = max(pool, key=value)
        pool.remove(best)
        picks.append({**best, "similarity_to_earlier": round(closest(best), 2) if earlier else None})
    return picks


def pick_recipes(bought: set[str], shown: list[dict] = (), count: int = 2,
                 client: Optional[anthropic.Anthropic] = None) -> dict:
    """Returns {"recipes": [...], "one_more": [...], "message": str|None}.
    shown = recipes the user already saw (database or AI). They're never repeated, and new
    picks are chosen to differ from them; this powers the 'new recipe' button."""
    if not bought:
        return {"recipes": [], "one_more": [],
                "message": "We didn't find any cooking ingredients on this receipt (it looks like snacks, "
                           "drinks or household items). Try another receipt, or add items by hand."}
    shown = list(shown)
    exclude_ids = {r["id"] for r in shown}
    ranked = match(bought)
    makeable = [s for s in ranked if not s["missing"] and s["recipe"]["id"] not in exclude_ids]

    picks = pick_diverse(makeable, shown, count)
    results = [{**s["recipe"], "uses": s["uses"], "source": "database",
                "similarity_to_earlier": s["similarity_to_earlier"]} for s in picks]
    while len(results) < count and bought:
        earlier = shown + results
        avoid = [r["name"] for r in earlier]
        avoid_styles = sorted({r["style"] for r in earlier if r.get("style")})
        results.append(generate_recipe(bought, avoid, avoid_styles, client))

    one_more = [
        {"id": s["recipe"]["id"], "name": s["recipe"]["name"], "add": s["missing"][0], "uses": s["uses"]}
        for s in ranked if len(s["missing"]) == 1 and s["recipe"]["id"] not in exclude_ids
    ][:3]
    message = None
    if not picks:
        message = ("Not much on this receipt to cook a full meal with, so these are simple ideas. "
                   "Check the 'one more ingredient' suggestions for a bigger meal.")
    return {"recipes": results, "one_more": one_more, "message": message}


# ---------- AI fallback when the database has nothing that fits ----------

class Ingredient(BaseModel):
    item: str
    amount: str


class Nutrition(BaseModel):
    calories: int
    protein_g: int


class GeneratedRecipe(BaseModel):
    name: str
    minutes: int
    servings: int
    equipment: list[str]
    ingredients: list[Ingredient]
    pantry: list[str]
    steps: list[str]
    approx_per_serving: Nutrition
    tags: list[str]
    style: Literal["mediterranean", "asian", "latin", "italian", "american", "indian", "sweet"]
    protein: Literal["poultry", "seafood", "red_meat", "eggs", "plant", "dairy"]


def generate_recipe(bought: set[str], avoid: list[str], avoid_styles: list[str] = (),
                    client: Optional[anthropic.Anthropic] = None) -> dict:
    style_rule = (f"\n- Use a different cooking style from: {', '.join(avoid_styles)}. "
                  "Pick a style that genuinely suits these groceries." if avoid_styles else "")
    client = client or anthropic.Anthropic()
    prompt = f"""Write one healthy recipe for a home cook.

Groceries they just bought: {", ".join(sorted(bought))}
Pantry staples they already have: {", ".join(PANTRY)}
Equipment: {", ".join(EQUIPMENT)}
Don't repeat these: {", ".join(avoid) or "none"}

Rules:
- Use only the groceries and pantry staples listed.
- It must be a dish a normal person would actually want to eat. Only combine groceries that genuinely go together; it's fine to use just one or two of them. Never force unrelated items into one dish (no fruit with savory dips, etc.).
- Prefer a familiar, simple dish with a plain name over something novel.
- Healthy: a reasonable portion, protein or fiber where possible, little added sugar, bake/air-fry/sauté/steam rather than deep-fry.
- If the groceries are thin (e.g. mostly snacks), a simple healthy breakfast or snack is fine.
- Make it clearly different from the dishes listed under "Don't repeat".{style_rule}
- "style" is the dish's cooking style; "protein" is its main protein source ("plant" for beans, tofu, nuts or no real protein).
- "ingredients" lists only items from the groceries, with "item" spelled exactly as in the groceries list (put details like "chopped" in "amount"); staples go in "pantry".
- Nutrition is a rough per-serving estimate."""
    response = client.beta.messages.parse(
        model=GENERATION_MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}],
        output_format=GeneratedRecipe,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError("Could not generate a recipe.")
    r = response.parsed_output.model_dump()
    slug = "ai-" + "-".join(r["name"].lower().split())[:50]
    return {**r, "id": slug, "uses": sorted(i["item"] for i in r["ingredients"]), "source": "ai"}
