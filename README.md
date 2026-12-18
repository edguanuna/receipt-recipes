# Receipt Recipes

Take a photo of a grocery receipt and get 2 healthy recipes you can make with what you bought, plus a "new recipe" option and "add one more ingredient" ideas.

Phase 1: receipt reading and recipe matching, run from the command line. A phone-friendly web page served from a Mac comes next.

## How it works

1. **Read the receipt** (`receipt_reader.py`): Claude Opus 5.5 reads the photo and maps each line to an ingredient from a fixed list (snacks, drinks and non-food items are left out, voided lines skipped).
2. **Review and save to your pantry** (`pantry_store.py`): you can leave out rows it got wrong and add items it missed. Items are saved, so recipes can combine this receipt with what's left from earlier ones. Freshness is guessed from each ingredient's usual shelf life: items with 2 days or fewer left are marked "use soon", and items past their shelf life are left out until you say you still have them.
3. **Match recipes** (`recipe_engine.py`): recipes in `recipes.json` are ranked by how many of your pantry items they use, with extra weight for "use soon" items. The pantry basics in `pantry.py` are assumed. The top 2 are shown, and "new recipe" leaves out the ones already shown.
4. **AI fallback:** if the database has no fit, Claude Sonnet 5.5 writes a recipe using only what you bought plus the basics, labeled as AI-generated. If that call fails, you still get any database recipe that was found, plus a message.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
ant auth login   # or set ANTHROPIC_API_KEY
```

## Try it

```bash
.venv/bin/python try_receipt.py samples/*            # add receipts to your pantry, then get recipes
.venv/bin/python try_receipt.py --fresh samples/*    # each receipt on its own, nothing saved
.venv/bin/python pantry_store.py                     # show the pantry (also: add, remove, keep, clear)
```

The pantry is saved to `~/.receipt-recipes/pantry.json` (set `RECEIPT_RECIPES_PANTRY` to change it).

## Foods we don't have recipes for yet

The receipt reader can only name ingredients from the list built from `recipes.json` (brown eggs → "eggs"). A cooking ingredient that isn't on the list (asparagus, tahini...) is added to a queue for the developers, as is anything a user types in that we don't know. See the most-requested first:

```bash
.venv/bin/python missing_foods.py                    # or --csv
.venv/bin/python missing_foods.py --send --dry-run   # preview the GitHub issues
.venv/bin/python missing_foods.py --send             # open/update them
```

`--send` keeps one issue per food in this repo, labeled `missing-food` and titled "Add ingredient: …", with how often it's been seen, how it's printed on receipts, and which stores. Running it again updates the counts instead of opening duplicates; closing an issue (once the food is added, or if you decide against it) stops updates to it. `--min-count N` skips foods seen fewer than N times. It uses `GITHUB_TOKEN`, or your `gh auth login` session. This repo is public, so the issues are too: they carry only food names, receipt text and store names, cleaned so typed-in text can't mention people or add links.

The queue is `~/.receipt-recipes/missing_foods.jsonl` for now (set `RECEIPT_RECIPES_MISSING_FOODS` to change it).

## Tests

No API calls; Claude is faked.

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

## Sample receipts

From Wikimedia Commons:
- `Walmart_Food_Receipt_8_Sep_2021.jpeg`, `Walmart_Food_Receipt_11_Sep_2021.jpeg`: CC BY-SA 4.0, https://commons.wikimedia.org/wiki/File:Walmart_Food_Receipt_8_Sep_2021.jpeg and https://commons.wikimedia.org/wiki/File:Walmart_Food_Receipt_11_Sep_2021.jpeg
- `Tesco_grocery_receipt_Finchley_1994.jpg`: public domain, https://commons.wikimedia.org/wiki/File:Tesco_grocery_receipt_Finchley_1994.jpg
