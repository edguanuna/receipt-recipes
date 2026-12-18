from datetime import date, timedelta

from pantry_store import SHELF_LIFE_DAYS, Pantry, normalize_ingredient, parse_ingredient_words
from receipt_reader import ingredient_vocabulary

DAY = date(2026, 12, 1)


def test_freshness_over_time(tmp_path):
    p = Pantry(tmp_path / "p.json")
    p.add("salmon", DAY)   # keeps 2 days
    p.add("rice", DAY)     # keeps 180 days
    p.add("bananas", DAY)  # keeps 5 days
    assert p.with_status("use_soon", DAY) == {"salmon"}
    assert p.with_status("use_soon", DAY + timedelta(days=3)) == {"bananas"}
    assert p.with_status("check", DAY + timedelta(days=3)) == {"salmon"}
    assert p.available(DAY + timedelta(days=3)) == {"rice", "bananas"}


def test_items_sorted_soonest_first(tmp_path):
    p = Pantry(tmp_path / "p.json")
    for name in ["rice", "salmon", "bananas"]:
        p.add(name, DAY)
    assert [i.ingredient for i in p.items(DAY)] == ["salmon", "bananas", "rice"]


def test_buying_again_counts_as_fresh(tmp_path):
    p = Pantry(tmp_path / "p.json")
    p.add("salmon", DAY)
    p.add("salmon", DAY + timedelta(days=5), "1.2 lb")
    assert len(p) == 1
    assert p.with_status("check", DAY + timedelta(days=5)) == set()


def test_keep_brings_back_a_check_item(tmp_path):
    p = Pantry(tmp_path / "p.json")
    p.add("salmon", DAY)
    later = DAY + timedelta(days=10)
    assert "salmon" not in p.available(later)
    assert p.keep("salmon", later)
    assert "salmon" in p.available(later)
    assert not p.keep("tofu", later)


def test_save_and_load(tmp_path):
    path = tmp_path / "sub" / "p.json"
    p = Pantry(path)
    p.add("eggs", DAY, "12")
    p.add("spinach", DAY)
    p.save()
    q = Pantry(path)
    assert {i.ingredient: i.quantity for i in q.items(DAY)} == {"eggs": "12", "spinach": None}
    assert q.remove("eggs") and not q.remove("eggs")
    assert not list(tmp_path.glob("sub/*.tmp"))


def test_missing_file_is_an_empty_pantry(tmp_path):
    assert len(Pantry(tmp_path / "nope.json")) == 0


def test_normalize_hand_typed_names():
    vocab = ingredient_vocabulary()
    assert normalize_ingredient("  Eggs ", vocab) == "eggs"
    assert normalize_ingredient("lemon", vocab) == "lemons"
    assert normalize_ingredient("tomato", vocab) == "tomatoes"
    assert normalize_ingredient("berry", vocab) == "berries"
    assert normalize_ingredient("onions", vocab) == "onion"
    assert normalize_ingredient("green  onion", vocab) == "green onions"
    assert normalize_ingredient("chocolate", vocab) is None


def test_shelf_life_table_matches_vocabulary():
    vocab = set(ingredient_vocabulary())
    assert set(SHELF_LIFE_DAYS) == vocab


def test_typed_words_split_into_multi_word_ingredients():
    found, unknown = parse_ingredient_words(["chicken", "breast", "broccoli,", "Lemon", "chocolate"],
                                            ingredient_vocabulary())
    assert found == ["chicken breast", "broccoli", "lemons"]
    assert unknown == ["chocolate"]
