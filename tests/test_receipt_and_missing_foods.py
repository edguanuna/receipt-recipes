from datetime import date

import pytest
from anthropic.lib._parse._transform import transform_schema
from pydantic import ValidationError

from missing_foods import MissingFood, MissingFoodQueue, from_receipt
from pantry_store import parse_ingredient_words
from receipt_reader import Receipt, ReceiptItem, ingredient_vocabulary

DAY = date(2026, 12, 1)


def item(product, ingredient, cooking=True, raw=None, category="other"):
    return ReceiptItem(raw_text=raw or product.upper(), product=product, ingredient=ingredient, cooking=cooking,
                       category=category, quantity=None, confidence="high")


# ---------- the ingredient list is enforced ----------

def test_only_listed_ingredients_are_accepted():
    assert item("brown eggs", "eggs").ingredient == "eggs"
    for wrong in ["brown eggs", "Eggs", "egg"]:
        with pytest.raises(ValidationError):
            item("brown eggs", wrong)


def test_schema_sent_to_the_api_lists_every_ingredient():
    schema = transform_schema(Receipt)
    ing = schema["$defs"]["ReceiptItem"]["properties"]["ingredient"]
    enum = next(o["enum"] for o in ing["anyOf"] if "enum" in o)
    assert enum == ingredient_vocabulary()


# ---------- what goes to the developers' queue ----------

def receipt():
    return Receipt(store="Walmart", notes=None, items=[
        item("brown eggs", "eggs", raw="GV LG BRWN EGGS"),
        item("asparagus", None, raw="ASPARAGUS BNCH", category="produce"),
        item("potato chips", None, cooking=False, category="snack_prepared"),
        item("paper towels", None, cooking=False, category="non_food"),
    ])


def test_only_unlisted_cooking_foods_are_queued():
    foods = from_receipt(receipt(), DAY)
    assert [(f.product, f.raw_text, f.store, f.source) for f in foods] == [
        ("asparagus", "ASPARAGUS BNCH", "Walmart", "receipt")]


def test_queue_summary_ranks_most_requested(tmp_path):
    q = MissingFoodQueue(tmp_path / "q.jsonl")
    q.add(from_receipt(receipt(), DAY))
    q.add(from_receipt(receipt(), date(2026, 12, 5)))
    q.add([MissingFood("Pork Tenderloin ", "2026-12-03", "typed"), MissingFood("  ", "2026-12-03", "typed")])
    rows = q.summary()
    assert [(r["product"], r["count"]) for r in rows] == [("asparagus", 2), ("pork tenderloin", 1)]
    assert rows[0]["last_seen"] == "2026-12-05"
    assert rows[0]["receipt_text"] == ["ASPARAGUS BNCH"] and rows[0]["stores"] == ["Walmart"]
    assert rows[1]["typed_in"] == 1


def test_queue_survives_a_half_written_line(tmp_path):
    q = MissingFoodQueue(tmp_path / "q.jsonl")
    q.add([MissingFood("tahini", "2026-12-01", "typed")])
    with q.path.open("a") as f:
        f.write('{"product": "mis')
    assert [e.product for e in q.entries()] == ["tahini"]


def test_empty_queue(tmp_path):
    assert MissingFoodQueue(tmp_path / "none.jsonl").summary() == []


def test_unknown_typed_words_stay_together():
    vocab = ingredient_vocabulary()
    assert parse_ingredient_words(["pork tenderloin eggs"], vocab) == (["eggs"], ["pork tenderloin"])
    assert parse_ingredient_words(["eggs, star anise, tahini"], vocab) == (["eggs"], ["star anise", "tahini"])
