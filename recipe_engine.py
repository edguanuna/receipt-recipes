"""Pick 2 recipes for what the user has, plus 'one more ingredient' ideas.

Recipes come from recipes.json first. Only if the database can't fill both slots
does Claude write a recipe, and that recipe is labeled as AI-generated.
"""
import json
import re
from pathlib import Path
from typing import Literal, Optional, Sequence

import anthropic
from pydantic import BaseModel, ValidationError

from pantry import EQUIPMENT, PANTRY
from receipt_reader import GENERATION_MODEL
from similarity import features, similarity

HERE = Path(__file__).parent
RECIPES = json.loads((HERE / "recipes.json").read_text())
RECIPE_BY_ID = {r["id"]: r for r in RECIPES}


def _options(item: str) -> list[str]:
    return item.split("|")


# Extra points for each "use soon" pantry item a recipe uses (a normal item is worth 10),
# so food that is about to go off gets cooked first.
USE_SOON_BONUS = 15


def score_recipe(recipe: dict, bought: set[str], pantry: set[str], use_soon: set[str] = frozenset()) -> dict:
    have = bought | pantry
    missing, used = [], set()
    for ing in recipe["ingredients"]:
        hits = [o for o in _options(ing["item"]) if o in bought]
        used.update(hits[:1])
        if not ing.get("optional") and not any(o in have for o in _options(ing["item"])):
            missing.append(ing["item"].replace("|", " or "))
    p = recipe["approx_per_serving"]
    soon = used & use_soon
    return {
        "recipe": recipe,
        "missing": missing,
        "uses": sorted(used),
        "uses_soon": sorted(soon),
        # More of your groceries used = better; food about to go off counts extra;
        # small bonus for protein density.
        "score": len(used) * 10 + len(soon) * USE_SOON_BONUS + p["protein_g"] / max(p["calories"], 1) * 20,
    }


def match(bought: set[str], pantry: Optional[set[str]] = None, use_soon: set[str] = frozenset()) -> list[dict]:
    pantry = pantry or set(PANTRY)
    scored = [score_recipe(r, bought, pantry, use_soon) for r in RECIPES]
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


def pick_recipes(bought: set[str], shown: Sequence[dict] = (), count: int = 2,
                 use_soon: set[str] = frozenset(),
                 client: Optional[anthropic.Anthropic] = None) -> dict:
    """Returns {"recipes": [...], "rescue": dict|None, "one_more": [...], "message": str|None}.

    bought: the ingredients the user has (a receipt, or their whole saved pantry).
    shown: recipes already shown to the user, database or AI-generated. Powers the
        'new recipe' button: these are never picked again, and new picks are steered away from them.
    use_soon: ingredients about to go off; recipes that use them rank higher.
    rescue: when something about to go off isn't used by either recipe, one more recipe that
        uses it ("before it goes off"): from the database if one fits, else written by Claude.
        Its "rescues" lists the items it saves."""
    if not bought:
        return {"recipes": [], "rescue": None, "one_more": [],
                "message": "We didn't find any cooking ingredients on this receipt (it looks like snacks, "
                           "drinks or household items). Try another receipt, or add items by hand."}
    shown = list(shown)
    exclude_ids = {r["id"] for r in shown}
    ranked = match(bought, use_soon=use_soon)
    makeable = [s for s in ranked if not s["missing"] and s["recipe"]["id"] not in exclude_ids]

    picks = pick_diverse(makeable, shown, count)
    results = [{**s["recipe"], "uses": s["uses"], "uses_soon": s["uses_soon"], "source": "database",
                "similarity_to_earlier": s["similarity_to_earlier"]} for s in picks]
    ai_failed = False
    while len(results) < count:
        # Everything already on screen or shown before (AI recipes included) is "don't repeat".
        earlier = shown + results
        avoid = [r["name"] for r in earlier]
        avoid_styles = sorted({r["style"] for r in earlier if r.get("style")})
        try:
            ai = generate_recipe(bought, avoid, avoid_styles, client, use_soon=use_soon)
        except RecipeGenerationError:
            ai_failed = True  # a second try would most likely fail the same way
            break
        ai["uses_soon"] = sorted(set(ai["uses"]) & use_soon)
        results.append(ai)

    rescue = None
    stranded = set(use_soon) - {u for r in results for u in r["uses"]}
    if stranded and not ai_failed:
        picked = {r["id"] for r in results}
        options = [s for s in makeable if s["recipe"]["id"] not in picked and set(s["uses"]) & stranded]
        if options:
            best = max(options, key=lambda s: (len(set(s["uses"]) & stranded), s["score"]))
            rescue = {**best["recipe"], "uses": best["uses"], "uses_soon": best["uses_soon"], "source": "database"}
        else:
            earlier = shown + results
            try:
                rescue = generate_recipe(bought, [r["name"] for r in earlier], (), client,
                                         use_soon=stranded, must_use=True)
                rescue["uses_soon"] = sorted(set(rescue["uses"]) & set(use_soon))
            except RecipeGenerationError:
                rescue = None  # the two main recipes still stand
        if rescue is not None:
            rescue["rescues"] = sorted(set(rescue["uses"]) & stranded)
            if not rescue["rescues"]:
                rescue = None  # it was asked to use them but didn't: don't claim it does

    one_more = [
        {"id": s["recipe"]["id"], "name": s["recipe"]["name"], "add": s["missing"][0], "uses": s["uses"]}
        for s in ranked if len(s["missing"]) == 1 and s["recipe"]["id"] not in exclude_ids
    ][:3]
    message = None
    if ai_failed and not results:
        message = ("We couldn't come up with a recipe right now. Please try again in a minute, "
                   "or check the 'one more ingredient' ideas.")
    elif ai_failed:
        message = "We could only find one recipe right now. Tap 'new recipe' in a minute for another."
    elif not picks:
        message = ("Not much on this receipt to cook a full meal with, so these are simple ideas. "
                   "Check the 'one more ingredient' suggestions for a bigger meal.")
    return {"recipes": results, "rescue": rescue, "one_more": one_more, "message": message}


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


class RecipeGenerationError(RuntimeError):
    """The AI fallback could not produce a recipe (API error, refusal, or unusable output)."""


def _slug(name: str) -> str:
    return "ai-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50]


def generate_recipe(bought: set[str], avoid: list[str], avoid_styles: list[str] = (),
                    client: Optional[anthropic.Anthropic] = None, use_soon: set[str] = frozenset(),
                    must_use: bool = False) -> dict:
    """Raises RecipeGenerationError if no recipe could be written.
    must_use: build the dish around the use_soon items instead of just preferring them."""
    style_rule = (f"\n- Use a different cooking style from: {', '.join(avoid_styles)}. "
                  "Pick a style that genuinely suits these groceries." if avoid_styles else "")
    soon_items = ", ".join(sorted(use_soon))
    soon_rule = ("" if not use_soon else
                 f"\n- Build the dish around these, which are about to go off: {soon_items}." if must_use else
                 f"\n- These are about to go off, so use one or more of them if they fit the dish: {soon_items}.")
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
- Nutrition is a rough per-serving estimate.{soon_rule}"""
    try:
        # The SDK already retries rate limits, overloads and dropped connections (2 retries by default).
        response = client.beta.messages.parse(
            model=GENERATION_MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}],
            output_format=GeneratedRecipe,
        )
    except (anthropic.APIError, ValidationError) as e:
        raise RecipeGenerationError(f"Recipe request failed: {e}") from e
    if response.stop_reason == "refusal":
        raise RecipeGenerationError("The model declined to write this recipe.")
    if response.parsed_output is None:
        raise RecipeGenerationError(f"No usable recipe in the response (stop reason: {response.stop_reason}).")
    r = response.parsed_output.model_dump()
    uses = sorted({i["item"] for i in r["ingredients"]} & set(bought))
    return {**r, "id": _slug(r["name"]), "uses": uses, "uses_soon": [], "source": "ai"}
