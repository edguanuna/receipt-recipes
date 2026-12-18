"""Build docs/demo-data.js, everything the browser demo needs, from the real app's data.

The demo (docs/index.html, served by GitHub Pages) runs with no server and no API key:
- the three sample receipts are replayed from demo/sample_readings.json, which has the
  same fields receipt_reader.read_receipt returns (re-record them with a real run any time);
- recipes are matched in the browser by docs/engine.js, a port of recipe_engine.py that
  tests/test_demo_engine.py checks against the Python version;
- receipt thumbnails are made from the photos in samples/;
- the recipe book, pantry staples, shelf lives and engine settings are copied from the app
  here, so the demo can't drift from it.

    python demo/build_demo_data.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pantry_store  # noqa: E402
import recipe_engine  # noqa: E402
import similarity  # noqa: E402
from pantry import PANTRY  # noqa: E402
from receipt_reader import ingredient_vocabulary  # noqa: E402

# Where each ingredient lives, its drawn shape and color. Every ingredient has a fixed spot.
SPOTS = {
    "pantry": [
        ("rice", "bag", "#F3EBDD"), ("pasta", "box", "#F2C14E"), ("quinoa", "bag", "#E9D8A6"), ("oats", "box", "#D9B382"),
        ("lentils", "bag", "#C1666B"), ("granola", "bag", "#E0A458"), ("nuts", "jar", "#D9A86C"), ("peanut butter", "jar", "#C68B59"),
        ("canned tomatoes", "can", "#E4572E"), ("black beans", "can", "#6A5A9E"), ("chickpeas", "can", "#E8C07D"), ("canned tuna", "can", "#7FB7BE"),
        ("coconut milk", "can", "#F4F1EA"), ("chicken broth", "carton", "#F2A541"), ("salsa", "jar", "#D1495B"), ("bread", "loaf", "#D4A373"),
        ("tortillas", "flat", "#EBD9B4"), ("potatoes", "round", "#C9A66B"), ("sweet potatoes", "long", "#C8553D"), ("onion", "round", "#E8B4A0"),
        ("bananas", "long", "#F7D44C"), ("avocado", "round", "#5B7B3A"), ("apples", "round", "#D7263D"), ("oranges", "round", "#F28F3B"),
    ],
    "fridge": [
        ("milk", "carton", "#FFFFFF"), ("almond milk", "carton", "#EADBC8"), ("greek yogurt", "tub", "#DDEBF7"), ("cottage cheese", "tub", "#F2F2F2"),
        ("eggs", "egg", "#FBE7C6"), ("cheddar cheese", "block", "#F4B942"), ("feta cheese", "block", "#FAF6EE"), ("mozzarella", "round", "#FFFDF5"),
        ("parmesan", "block", "#F1E3B5"), ("hummus", "tub", "#E9C46A"), ("pesto", "jar", "#6A994E"), ("tofu", "block", "#F7F3E3"),
        ("chicken breast", "pack", "#F6BDC0"), ("chicken thighs", "pack", "#EFA7A7"), ("ground turkey", "pack", "#E8A598"), ("ground beef", "pack", "#C75C5C"),
        ("pork chops", "pack", "#F2B5A0"), ("beef steak", "pack", "#B5504A"), ("bacon", "pack", "#E07A5F"), ("deli turkey", "pack", "#E9B7A3"),
        ("salmon", "pack", "#F79D65"), ("shrimp", "pack", "#F4978E"), ("white fish", "pack", "#F2EEE6"), ("tuna steak", "pack", "#C44E5A"),
    ],
    "crisper": [
        ("spinach", "bag", "#7BB662"), ("kale", "bag", "#3E7C47"), ("lettuce", "round", "#A7C957"), ("cabbage", "round", "#B5D99C"),
        ("broccoli", "round", "#5E9E4F"), ("carrots", "long", "#F08A24"), ("celery", "long", "#A8C686"), ("bell pepper", "round", "#E63946"),
        ("cucumber", "long", "#4F772D"), ("zucchini", "long", "#6A994E"), ("mushrooms", "round", "#C9B79C"), ("green beans", "long", "#7CB342"),
        ("green onions", "long", "#90BE6D"), ("cilantro", "bag", "#52B788"), ("berries", "round", "#6C4AB6"), ("tomatoes", "round", "#E05A47"),
        ("lemons", "round", "#F9E55C"), ("limes", "round", "#8AC926"), ("corn", "long", "#F6D55C"),
    ],
    "freezer": [("frozen peas", "bag", "#80B918")],
}

# What's already at home when the demo starts: ingredient -> bought this many days ago.
STARTING_KITCHEN = {
    "rice": 20, "pasta": 30, "oats": 10, "canned tomatoes": 40, "black beans": 40, "peanut butter": 15,
    "chicken broth": 30, "potatoes": 9, "onion": 12, "eggs": 6, "greek yogurt": 5, "spinach": 3,
    "broccoli": 2, "lemons": 7, "chicken breast": 1, "frozen peas": 30,
}


def build() -> dict:
    vocab = ingredient_vocabulary()
    placed = [name for zone in SPOTS.values() for name, _, _ in zone]
    if sorted(placed) != vocab:
        raise SystemExit(f"SPOTS must place every ingredient once. Missing: {sorted(set(vocab) - set(placed))}, "
                         f"extra or doubled: {sorted(n for n in placed if placed.count(n) > 1 or n not in vocab)}")
    readings = json.loads((ROOT / "demo" / "sample_readings.json").read_text())
    for receipt in readings:
        for item in receipt["items"]:
            if item["ingredient"] is not None and item["ingredient"] not in vocab:
                raise SystemExit(f"{receipt['id']}: {item['ingredient']!r} is not on the ingredient list")
    return {
        "recipes": recipe_engine.RECIPES,
        "staples": PANTRY,
        "vocabulary": vocab,
        "shelfLife": {name: pantry_store.shelf_life(name) for name in vocab},
        "useSoonDays": pantry_store.USE_SOON_DAYS,
        "engine": {
            "useSoonBonus": recipe_engine.USE_SOON_BONUS,
            "qualityVsDifference": recipe_engine.QUALITY_VS_DIFFERENCE,
            "lightMealPenalty": recipe_engine.LIGHT_MEAL_PENALTY,
            "weights": similarity.WEIGHTS,
        },
        "spots": {zone: [{"name": n, "shape": s, "color": c} for n, s, c in items] for zone, items in SPOTS.items()},
        "startingKitchen": STARTING_KITCHEN,
        "receipts": readings,
    }


def thumbnails(readings) -> None:
    from PIL import Image, ImageOps
    folder = ROOT / "docs" / "receipts"
    folder.mkdir(exist_ok=True)
    for r in readings:
        im = ImageOps.exif_transpose(Image.open(ROOT / r["image"])).convert("RGB")
        im.thumbnail((420, 1400))
        im.save(folder / f"{r['id']}.jpg", quality=78, optimize=True)


def main() -> None:
    data_ = build()
    thumbnails(data_["receipts"])
    out = ROOT / "docs" / "demo-data.js"
    data = json.dumps(data_, ensure_ascii=False, separators=(",", ":"))
    out.write_text("// Generated by demo/build_demo_data.py. Don't edit by hand.\n"
                   f"(typeof window !== 'undefined' ? window : globalThis).DEMO = {data};\n")
    print(f"Wrote {out.relative_to(ROOT)} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
