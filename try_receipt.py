"""Command-line test: python try_receipt.py samples/*.jpg"""
import sys
import time
from pathlib import Path

import anthropic

from receipt_reader import read_receipt
from recipe_engine import pick_recipes

client = anthropic.Anthropic()

for path in sys.argv[1:]:
    print("=" * 70, f"\n{path}")
    t = time.time()
    receipt, usage = read_receipt(Path(path).read_bytes(), client)
    print(f"Store: {receipt.store}   ({time.time() - t:.1f}s, {usage})")
    for it in receipt.items:
        mark = f"-> {it.ingredient}" if it.ingredient else "   (not a cooking ingredient)"
        print(f"  {it.raw_text:<22} {it.product[:38]:<38} {mark}  [{it.confidence}]")
    if receipt.notes:
        print("  Notes:", receipt.notes)

    bought = {it.ingredient for it in receipt.items if it.ingredient}
    result = pick_recipes(bought, client=client)
    if result["message"]:
        print("\n  ", result["message"])
    if not result["recipes"]:
        continue
    for r in result["recipes"]:
        label = "AI-generated" if r["source"] == "ai" else "from database"
        print(f"\n  RECIPE: {r['name']}  ({label}, {r['minutes']} min, ~{r['approx_per_serving']['calories']} cal, "
              f"{r['approx_per_serving']['protein_g']}g protein)")
        print(f"    uses: {', '.join(r['uses'])}")
    # simulate the "give me a different recipe" button
    again = pick_recipes(bought, exclude_ids={r["id"] for r in result["recipes"]}, count=1, client=client)
    print(f"\n  'New recipe' button would show: {again['recipes'][0]['name']} ({again['recipes'][0]['source']})")
    for m in result["one_more"]:
        print(f"  One more ingredient: add {m['add']} -> {m['name']}")
