# Receipt Recipes

Take a photo of a grocery receipt and get 2 healthy recipes you can make with what you bought, plus a "new recipe" option and "add one more ingredient" ideas.

Phase 1: receipt reading and recipe matching, run from the command line. A phone-friendly web page served from a Mac comes next.

## How it works

1. **Read the receipt** (`receipt_reader.py`): Claude Opus 5.5 reads the photo and maps each line to an ingredient from a fixed list (snacks, drinks and non-food items are left out, voided lines skipped).
2. **Match recipes** (`recipe_engine.py`): recipes in `recipes.json` are ranked by how many of your groceries they use. The pantry basics in `pantry.py` are assumed. The top 2 are shown, and "new recipe" leaves out the ones already shown.
3. **AI fallback:** if the database has no fit, Claude Sonnet 5.5 writes a recipe using only what you bought plus the basics, labeled as AI-generated.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
ant auth login   # or set ANTHROPIC_API_KEY
```

## Try it

```bash
.venv/bin/python try_receipt.py samples/*
```

## Sample receipts

From Wikimedia Commons:
- `Walmart_Food_Receipt_8_Sep_2021.jpeg`, `Walmart_Food_Receipt_11_Sep_2021.jpeg`: CC BY-SA 4.0, https://commons.wikimedia.org/wiki/File:Walmart_Food_Receipt_8_Sep_2021.jpeg and https://commons.wikimedia.org/wiki/File:Walmart_Food_Receipt_11_Sep_2021.jpeg
- `Tesco_grocery_receipt_Finchley_1994.jpg`: public domain, https://commons.wikimedia.org/wiki/File:Tesco_grocery_receipt_Finchley_1994.jpg
