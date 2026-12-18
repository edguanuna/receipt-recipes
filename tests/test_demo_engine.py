"""The browser demo (docs/engine.js) must pick the same recipes as recipe_engine.py.

Runs the JS with node on a few hundred random kitchens and compares. Skipped if node isn't installed.
"""
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

import recipe_engine
from demo.build_demo_data import build
from receipt_reader import ingredient_vocabulary

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

def kitchens(n=300, seed=7):
    """Realistic kitchens: everything for a few real recipes, plus random extras."""
    rng, vocab = random.Random(seed), ingredient_vocabulary()
    for _ in range(n):
        have = set(rng.sample(vocab, rng.randint(0, 12)))
        for recipe in rng.sample(recipe_engine.RECIPES, rng.randint(1, 5)):
            have |= {rng.choice(ing["item"].split("|")) for ing in recipe["ingredients"] if not ing.get("optional")}
        have &= set(vocab)
        if not have:
            have = {rng.choice(vocab)}
        soon = set(rng.sample(sorted(have), rng.randint(0, min(3, len(have)))))
        yield sorted(have), sorted(soon)


def run_js(cases):
    script = (
        "const fs = require('fs');"
        "const input = JSON.parse(fs.readFileSync(0, 'utf8'));"
        "globalThis.DEMO = input.data;"
        f"const E = require({json.dumps(str(ROOT / 'docs' / 'engine.js'))});"
        "const out = input.cases.map(([have, soon]) => {"
        "  const r = E.pickRecipes(new Set(have), {useSoon: new Set(soon)});"
        "  const more = E.pickRecipes(new Set(have), {useSoon: new Set(soon), shown: r.recipes});"
        "  return {ids: r.recipes.map(x => x.id), rescue: r.rescue && r.rescue.id,"
        "          one_more: r.one_more.map(x => x.id), next: more.recipes.map(x => x.id)};"
        "});"
        "process.stdout.write(JSON.stringify(out));"
    )
    payload = json.dumps({"data": build(), "cases": cases})
    done = subprocess.run([NODE, "-e", script], input=payload, capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def run_py(have, soon, monkeypatch):
    def no_ai(*args, **kwargs):
        raise recipe_engine.RecipeGenerationError("demo has no AI")
    monkeypatch.setattr(recipe_engine, "generate_recipe", no_ai)
    r = recipe_engine.pick_recipes(set(have), use_soon=set(soon))
    more = recipe_engine.pick_recipes(set(have), use_soon=set(soon), shown=r["recipes"])
    return {"ids": [x["id"] for x in r["recipes"]], "rescue": r["rescue"] and r["rescue"]["id"],
            "one_more": [x["id"] for x in r["one_more"]], "next": [x["id"] for x in more["recipes"]]}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_js_engine_matches_python(monkeypatch):
    cases = list(kitchens())
    js = run_js(cases)
    mismatches = [(c, run_py(*c, monkeypatch), j) for c, j in zip(cases, js) if run_py(*c, monkeypatch) != j]
    assert not mismatches, f"{len(mismatches)} of {len(cases)} differ; first: {mismatches[0]}"


def test_demo_data_is_current():
    """docs/demo-data.js must be rebuilt after changing recipes, settings or sample readings."""
    text = (ROOT / "docs" / "demo-data.js").read_text()
    data = json.loads(text[text.index(".DEMO = ") + 8: text.rstrip().rindex(";")])
    assert data == json.loads(json.dumps(build())), "Run: python demo/build_demo_data.py"
