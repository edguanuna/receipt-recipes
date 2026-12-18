"""Turn each recipe into a vector and measure how alike two recipes are.

A recipe's vector has one block per feature group. Each block is scaled so its
length is sqrt(weight), which makes the dot product of two vectors equal to

    sum over groups of  weight * (cosine similarity within that group)

So similarity runs from 0 (nothing in common) to 1 (identical), and WEIGHTS say
how much each group counts. Style counts most, so two recipes in the same style
look very similar even if their ingredients differ.
"""
import math

WEIGHTS = {
    "style": 0.40,        # mediterranean / asian / latin / italian / american / indian / sweet
    "protein": 0.25,      # poultry / seafood / red_meat / eggs / plant / dairy
    "ingredients": 0.20,  # grocery-list ingredients (pantry basics left out)
    "meal": 0.10,         # breakfast / lunch / dinner / snack
    "method": 0.05,       # no-cook / stove / oven / air fryer / microwave
}
MEALS = {"breakfast", "lunch", "dinner", "snack"}


def features(recipe: dict) -> dict[str, set[str]]:
    ingredients = {opt for ing in recipe["ingredients"] for opt in ing["item"].split("|")}
    meals = MEALS & set(recipe.get("tags", [])) or {"dinner"}
    methods = {m for e in recipe.get("equipment", []) for m in e.split("|")} or {"no-cook"}
    return {
        "style": {recipe.get("style", "unknown")},
        "protein": {recipe.get("protein", "unknown")},
        "ingredients": ingredients,
        "meal": meals,
        "method": methods,
    }


def vectorize(recipe: dict) -> dict[str, float]:
    """Sparse vector: {"style=asian": 0.63, "ingredients=rice": 0.18, ...}"""
    vec = {}
    for group, values in features(recipe).items():
        if not values:
            continue
        v = math.sqrt(WEIGHTS[group]) / math.sqrt(len(values))
        for value in values:
            vec[f"{group}={value}"] = v
    return vec


def similarity(a: dict, b: dict) -> float:
    va, vb = vectorize(a), vectorize(b)
    return sum(v * vb.get(k, 0.0) for k, v in va.items())


def explain(a: dict, b: dict) -> dict[str, float]:
    """Per-group contribution to the similarity, for debugging and tuning."""
    fa, fb = features(a), features(b)
    out = {}
    for g, w in WEIGHTS.items():
        shared = len(fa[g] & fb[g])
        out[g] = round(w * shared / math.sqrt(len(fa[g]) * len(fb[g])), 3) if shared else 0.0
    return out
