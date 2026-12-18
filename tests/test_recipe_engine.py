"""Recipe matching, the 'new recipe' button and the AI fallback. No API calls: Claude is faked."""
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

import recipe_engine
from recipe_engine import (RECIPE_BY_ID, RecipeGenerationError, generate_recipe, match, pick_diverse,
                           pick_recipes)
from receipt_reader import ingredient_vocabulary


def ai_recipe(name="Pork & Apple Skillet", style="american", items=("pork chops", "apples")):
    """What generate_recipe returns."""
    return {"id": recipe_engine._slug(name), "name": name, "style": style, "protein": "red_meat",
            "minutes": 20, "servings": 2, "equipment": ["stove"], "tags": ["dinner"], "steps": ["Cook."],
            "ingredients": [{"item": i, "amount": "1"} for i in items], "pantry": ["salt"],
            "approx_per_serving": {"calories": 400, "protein_g": 30}, "uses": sorted(items), "source": "ai"}


@pytest.fixture
def fake_ai(monkeypatch):
    """Replace generate_recipe; records what each call was told to avoid."""
    calls = []

    def fake(bought, avoid, avoid_styles=(), client=None, use_soon=frozenset(), must_use=False):
        calls.append({"avoid": list(avoid), "avoid_styles": list(avoid_styles), "use_soon": set(use_soon),
                      "must_use": must_use})
        items = sorted(use_soon) if must_use else ("pork chops", "apples")
        return ai_recipe(name=f"AI Dish {len(calls)}", items=items)

    monkeypatch.setattr(recipe_engine, "generate_recipe", fake)
    return calls


@pytest.fixture
def failing_ai(monkeypatch):
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise RecipeGenerationError("API down")

    monkeypatch.setattr(recipe_engine, "generate_recipe", fail)
    return calls


# ---------- matching ----------

def test_pantry_staples_are_never_missing():
    # Omelette needs eggs + spinach; butter, salt and pepper are staples.
    s = next(s for s in match({"eggs", "spinach"}) if s["recipe"]["id"] == "spinach-feta-omelette")
    assert s["missing"] == []
    assert s["uses"] == ["eggs", "spinach"]


def test_recipes_must_use_something_bought():
    assert all(s["uses"] for s in match({"salmon"}))


def test_alternatives_count_once():
    # "bell pepper|broccoli|carrots|zucchini" is one slot: buying all four doesn't make it score 4x.
    s = next(s for s in match({"chicken breast", "rice", "broccoli", "carrots"})
             if s["recipe"]["id"] == "chicken-veggie-stir-fry")
    assert s["missing"] == []
    assert s["uses"] == ["broccoli", "chicken breast", "rice"]


def test_use_soon_items_rank_higher():
    have = {"chicken breast", "broccoli", "lemons", "rice", "bell pepper"}
    plain = {s["recipe"]["id"]: s["score"] for s in match(have)}
    boosted = {s["recipe"]["id"]: s for s in match(have, use_soon={"lemons"})}
    sheet_pan = boosted["lemon-garlic-chicken-broccoli"]
    assert sheet_pan["uses_soon"] == ["lemons"]
    assert sheet_pan["score"] == pytest.approx(plain["lemon-garlic-chicken-broccoli"] + recipe_engine.USE_SOON_BONUS)
    assert boosted["chicken-veggie-stir-fry"]["score"] == pytest.approx(plain["chicken-veggie-stir-fry"])


def test_second_pick_is_a_different_style():
    have = {"chicken breast", "broccoli", "lemons", "rice", "bell pepper", "soy sauce"}
    makeable = [s for s in match(have) if not s["missing"]]
    picks = pick_diverse(makeable, [], 2)
    assert len(picks) == 2
    assert picks[0]["recipe"]["style"] != picks[1]["recipe"]["style"]
    assert picks[0]["similarity_to_earlier"] is None


# ---------- pick_recipes and the 'new recipe' button ----------

def test_nothing_to_cook_gives_a_message(fake_ai):
    out = pick_recipes(set())
    assert out["recipes"] == [] and "didn't find" in out["message"]
    assert fake_ai == []


def test_database_recipes_are_used_before_ai(fake_ai):
    out = pick_recipes({"chicken breast", "broccoli", "lemons", "rice", "bell pepper"})
    assert [r["source"] for r in out["recipes"]] == ["database", "database"]
    assert fake_ai == []


def test_new_recipe_never_repeats_database_recipes(fake_ai):
    have = {"chicken breast", "broccoli", "lemons", "rice", "bell pepper"}
    first = pick_recipes(have)["recipes"]
    again = pick_recipes(have, shown=first, count=1)["recipes"]
    assert again[0]["id"] not in {r["id"] for r in first}


def test_new_recipe_tells_ai_about_ai_recipes_already_shown(fake_ai):
    """The bug: AI recipes shown earlier weren't passed on, so 'new recipe' could repeat them."""
    have = {"pork chops", "apples"}  # no database recipe uses these
    first = pick_recipes(have)["recipes"]
    assert [r["name"] for r in first] == ["AI Dish 1", "AI Dish 2"]
    assert fake_ai[1]["avoid"] == ["AI Dish 1"]  # second slot avoids the first

    fake_ai.clear()
    pick_recipes(have, shown=first, count=1)
    assert fake_ai[0]["avoid"] == ["AI Dish 1", "AI Dish 2"]
    assert fake_ai[0]["avoid_styles"] == ["american"]


def test_use_soon_is_passed_to_ai_and_reported(fake_ai):
    out = pick_recipes({"pork chops", "apples"}, use_soon={"pork chops"}, count=1)
    assert fake_ai[0]["use_soon"] == {"pork chops"}
    assert out["recipes"][0]["uses_soon"] == ["pork chops"]


def test_ai_failure_keeps_database_recipe(failing_ai):
    # Eggs + spinach make exactly one database recipe (the omelette), so slot 2 needs the AI.
    out = pick_recipes({"eggs", "spinach"})
    assert [r["id"] for r in out["recipes"]] == ["spinach-feta-omelette"]
    assert "only find one" in out["message"]


def test_ai_failure_with_no_database_match_does_not_crash(failing_ai):
    out = pick_recipes({"pork chops", "apples"})
    assert out["recipes"] == []
    assert "couldn't come up with a recipe" in out["message"]
    assert len(failing_ai) == 1  # gave up instead of retrying a call that just failed


# ---------- generate_recipe error handling (fake Anthropic client) ----------

def fake_client(parse):
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def parsed(output, stop_reason="end_turn"):
    return lambda **kw: SimpleNamespace(stop_reason=stop_reason, parsed_output=output)


def test_api_errors_become_recipe_generation_error():
    def boom(**kw):
        raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    with pytest.raises(RecipeGenerationError):
        generate_recipe({"eggs"}, [], client=fake_client(boom))


def test_refusal_becomes_recipe_generation_error():
    with pytest.raises(RecipeGenerationError, match="declined"):
        generate_recipe({"eggs"}, [], client=fake_client(parsed(None, "refusal")))


def test_unparseable_output_becomes_recipe_generation_error():
    with pytest.raises(RecipeGenerationError, match="max_tokens"):
        generate_recipe({"eggs"}, [], client=fake_client(parsed(None, "max_tokens")))


def test_generated_recipe_is_tidied():
    out = recipe_engine.GeneratedRecipe(
        name="Egg & Spinach Scramble!", minutes=10, servings=1, equipment=["stove"],
        ingredients=[{"item": "eggs", "amount": "3"}, {"item": "truffle", "amount": "1"}], pantry=["salt"],
        steps=["Cook."], approx_per_serving={"calories": 300, "protein_g": 20}, tags=["breakfast"],
        style="american", protein="eggs")
    r = generate_recipe({"eggs", "spinach"}, [], client=fake_client(parsed(out)))
    assert r["id"] == "ai-egg-spinach-scramble"
    assert r["uses"] == ["eggs"]  # "truffle" wasn't bought, so it isn't listed as used
    assert r["source"] == "ai"


# ---------- data ----------

def test_every_recipe_ingredient_is_in_the_vocabulary():
    vocab = set(ingredient_vocabulary())
    for r in RECIPE_BY_ID.values():
        for ing in r["ingredients"]:
            assert set(ing["item"].split("|")) <= vocab, r["id"]


# ---------- "before it goes off" ----------

KITCHEN = {"rice", "pasta", "oats", "canned tomatoes", "black beans", "peanut butter", "chicken broth", "potatoes",
           "onion", "bananas", "bread", "greek yogurt", "eggs", "cheddar cheese", "chicken breast", "salmon",
           "spinach", "broccoli", "lemons"}


def test_no_rescue_when_picks_use_everything_going_off(fake_ai):
    out = pick_recipes(KITCHEN, use_soon={"chicken breast", "bananas"})
    assert out["rescue"] is None and fake_ai == []


def test_rescue_from_database_when_a_recipe_fits(fake_ai):
    # With green beans in, the air-fryer salmon can be made, so no AI call is needed.
    out = pick_recipes(KITCHEN | {"green beans"}, use_soon={"chicken breast", "bananas", "salmon"})
    assert [r["id"] for r in out["recipes"]] == ["baked-chicken-rice-broccoli-cheddar", "greek-yogurt-parfait"]
    assert out["rescue"]["id"] == "air-fryer-salmon-green-beans"
    assert out["rescue"]["source"] == "database" and out["rescue"]["rescues"] == ["salmon"]
    assert fake_ai == []


def test_rescue_asks_ai_when_no_recipe_can_use_it(fake_ai):
    # No recipe in the book can use salmon with this kitchen (each needs one more item).
    out = pick_recipes(KITCHEN, use_soon={"chicken breast", "bananas", "salmon"})
    assert [r["source"] for r in out["recipes"]] == ["database", "database"]
    assert fake_ai == [{"avoid": [r["name"] for r in out["recipes"]], "avoid_styles": [],
                        "use_soon": {"salmon"}, "must_use": True}]
    assert out["rescue"]["source"] == "ai" and out["rescue"]["rescues"] == ["salmon"]


def test_rescue_failure_keeps_the_main_recipes(failing_ai):
    out = pick_recipes(KITCHEN, use_soon={"salmon"})
    assert len(out["recipes"]) == 2 and out["rescue"] is None and out["message"] is None
