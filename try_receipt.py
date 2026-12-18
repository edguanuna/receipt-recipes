"""Command-line test.

    python try_receipt.py samples/*.jpg            add receipts to your saved pantry, then suggest recipes
    python try_receipt.py --fresh samples/*.jpg    each receipt on its own, nothing saved (old behavior)
    python try_receipt.py --yes ...                skip the review questions
    python try_receipt.py                          no receipt: suggest recipes from the saved pantry
"""
import argparse
import sys
import time
from datetime import date
from pathlib import Path

import anthropic

from missing_foods import MissingFood, MissingFoodQueue, from_receipt
from pantry_store import DEFAULT_PATH, Pantry, describe, parse_ingredient_words
from receipt_reader import ingredient_vocabulary, read_receipt
from recipe_engine import pick_recipes


def ask(question: str, interactive: bool) -> str:
    return input(question).strip() if interactive else ""


def review(receipt, interactive: bool, queue: MissingFoodQueue) -> list[tuple[str, str | None]]:
    """Show what was read and let the user drop wrong rows and add missed items.
    Foods we have no recipes for go to the developers' queue.
    Returns [(ingredient, quantity)] to add to the pantry."""
    today = date.today().isoformat()
    queue.add(from_receipt(receipt, date.today()))
    print(f"Store: {receipt.store}")
    rows = []
    for it in receipt.items:
        if it.ingredient:
            rows.append(it)
            print(f"  {len(rows):>2}. {it.raw_text:<22} {it.product[:38]:<38} -> {it.ingredient}  [{it.confidence}]")
        elif it.cooking:
            print(f"      {it.raw_text:<22} {it.product[:38]:<38}    (no recipes for this yet; sent to the team)")
        else:
            print(f"      {it.raw_text:<22} {it.product[:38]:<38}    (not a cooking ingredient)")
    if receipt.notes:
        print("  Notes:", receipt.notes)

    drop = ask("Numbers to leave out (e.g. 2 5), or Enter to keep all: ", interactive)
    dropped = {int(n) for n in drop.replace(",", " ").split() if n.isdigit()}
    keep = [(it.ingredient, it.quantity) for i, it in enumerate(rows, 1) if i not in dropped]

    extra = ask("Anything it missed? (e.g. eggs, spinach), or Enter: ", interactive)
    found, unknown = parse_ingredient_words([extra], ingredient_vocabulary())
    keep += [(name, None) for name in found]
    if unknown:
        queue.add(MissingFood(u, today, "typed", store=receipt.store) for u in unknown)
        print(f"  No recipes for {', '.join(unknown)} yet; we've passed it on to the team.")
    return keep


def show_recipes(have: set[str], use_soon: set[str], client) -> None:
    result = pick_recipes(have, use_soon=use_soon, client=client)
    if result["message"]:
        print("\n  ", result["message"])
    for r in result["recipes"]:
        label = "AI-generated" if r["source"] == "ai" else "from database"
        print(f"\n  RECIPE: {r['name']}  ({label}, {r['minutes']} min, ~{r['approx_per_serving']['calories']} cal, "
              f"{r['approx_per_serving']['protein_g']}g protein)")
        print(f"    uses: {', '.join(r['uses'])}")
        if r.get("uses_soon"):
            print(f"    uses up: {', '.join(r['uses_soon'])}")
    if result.get("rescue"):
        r = result["rescue"]
        label = "AI-generated" if r["source"] == "ai" else "from database"
        print(f"\n  BEFORE IT GOES OFF ({', '.join(r['rescues'])}): {r['name']}  ({label}, {r['minutes']} min)")
    if result["recipes"]:
        # simulate the "give me a different recipe" button
        again = pick_recipes(have, shown=result["recipes"], count=1, use_soon=use_soon, client=client)
        if again["recipes"]:
            print(f"\n  'New recipe' button would show: {again['recipes'][0]['name']} ({again['recipes'][0]['source']})")
        elif again["message"]:
            print(f"\n  'New recipe' button would say: {again['message']}")
    for m in result["one_more"]:
        print(f"  One more ingredient: add {m['add']} -> {m['name']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("receipts", nargs="*", type=Path)
    parser.add_argument("--fresh", action="store_true", help="treat each receipt on its own; don't touch the saved pantry")
    parser.add_argument("--yes", action="store_true", help="accept what was read without asking")
    parser.add_argument("--pantry", type=Path, default=DEFAULT_PATH, help=f"pantry file (default {DEFAULT_PATH})")
    args = parser.parse_args()
    interactive = not args.yes and sys.stdin.isatty()
    client = anthropic.Anthropic()
    today = date.today()

    pantry = Pantry(args.pantry)
    queue = MissingFoodQueue()
    if args.fresh:
        pantry.clear()  # in memory only; never saved in --fresh mode

    for path in args.receipts:
        print("=" * 70, f"\n{path}")
        t = time.time()
        receipt, usage = read_receipt(path.read_bytes(), client)
        print(f"({time.time() - t:.1f}s, {usage})")
        items = review(receipt, interactive, queue)
        if args.fresh:
            show_recipes({name for name, _ in items}, set(), client)
            continue
        for name, quantity in items:
            pantry.add(name, today, quantity)
        pantry.save()

    if args.fresh:
        return 0

    print("=" * 70, f"\nYour pantry ({len(pantry)} items):")
    for item in pantry.items(today):
        print("  " + describe(item, today))
    check = sorted(pantry.with_status("check", today))
    if check:
        still = ask(f"Past their usual shelf life: {', '.join(check)}.\n"
                    "Type any you still have (comma-separated); the rest stay out of recipes: ", interactive)
        for text in filter(None, (t.strip() for t in still.split(","))):
            name = next(iter(parse_ingredient_words([text], check)[0]), None)
            if name:
                pantry.keep(name, today)
        pantry.save()

    show_recipes(pantry.available(today), pantry.with_status("use_soon", today), client)
    return 0


if __name__ == "__main__":
    sys.exit(main())
