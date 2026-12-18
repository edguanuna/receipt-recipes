"""Pick 2 recipes for what the user bought, plus 'one more ingredient' ideas.

Recipes come from recipes.json first. Only if the database can't fill both slots
does Claude write a recipe, and that recipe is labeled as AI-generated.
"""
import json
from pathlib import Path
from typing import Optional

import anthropic
from pydantic import BaseModel

from pantry import EQUIPMENT, PANTRY
from receipt_reader import GENERATION_MODEL

HERE = Path(__file__).parent
RECIPES = json.loads((HERE / "recipes.json").read_text())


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


def pick_recipes(bought: set[str], exclude_ids: set[str] = frozenset(), count: int = 2,
                 client: Optional[anthropic.Anthropic] = None) -> dict:
    """Returns {"recipes": [...], "one_more": [...], "message": str|None}.
    exclude_ids powers the 'new recipe' button."""
    if not bought:
        return {"recipes": [], "one_more": [],
                "message": "We didn't find any cooking ingredients on this receipt (it looks like snacks, "
                           "drinks or household items). Try another receipt, or add items by hand."}
    ranked = match(bought)
    makeable = [s for s in ranked if not s["missing"] and s["recipe"]["id"] not in exclude_ids]

    picks = []
    for s in makeable:
        # Variety: don't show two recipes that use exactly the same groceries.
        if any(set(s["uses"]) == set(p["uses"]) for p in picks):
            continue
        picks.append(s)
        if len(picks) == count:
            break
    if len(picks) < count:  # second pass without the variety rule
        picks += [s for s in makeable if s not in picks][: count - len(picks)]

    results = [{**s["recipe"], "uses": s["uses"], "source": "database"} for s in picks]
    while len(results) < count and bought:
        avoid = [r["name"] for r in results] + sorted(exclude_ids)
        results.append(generate_recipe(bought, avoid, client))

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


def generate_recipe(bought: set[str], avoid: list[str], client: Optional[anthropic.Anthropic] = None) -> dict:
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
- Make it clearly different from the dishes listed under "Don't repeat".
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
