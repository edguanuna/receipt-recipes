"""The user's saved pantry: what they bought, when, and what to use soon.

Each scanned receipt adds to the pantry instead of replacing it, so recipes can combine
this week's shopping with what's left from last week. Freshness is a guess from each
ingredient's typical shelf life and the day it was added; nobody types in expiry dates.

    fresh     plenty of time left
    use_soon  2 days or fewer left: recipes that use it rank higher
    check     past its usual shelf life: left out of recipes until the user says they still have it

Not to be confused with pantry.py, which lists the staples (salt, oil, spices...) every
kitchen is assumed to have and which are never tracked here.

Command line:
    python pantry_store.py                     show the pantry
    python pantry_store.py add eggs chicken breast    add items by hand
    python pantry_store.py remove eggs         remove items (used up, thrown out)
    python pantry_store.py keep salmon         "I still have it" for an item marked check
    python pantry_store.py clear               empty the pantry
"""
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Iterable, Literal, Optional

DEFAULT_PATH = Path(os.environ.get("RECEIPT_RECIPES_PANTRY", Path.home() / ".receipt-recipes" / "pantry.json"))

USE_SOON_DAYS = 2
DEFAULT_SHELF_LIFE_DAYS = 7

# Rough days an ingredient keeps once bought (fridge for perishables). Edit freely.
SHELF_LIFE_DAYS = {
    # fresh meat and fish
    "chicken breast": 2, "chicken thighs": 2, "ground turkey": 2, "ground beef": 2,
    "salmon": 2, "shrimp": 2, "white fish": 2, "tuna steak": 2,
    "pork chops": 3, "beef steak": 4, "deli turkey": 5, "bacon": 7,
    # soft produce
    "avocado": 4, "berries": 4, "corn": 4, "bananas": 5, "spinach": 5,
    "broccoli": 6, "mushrooms": 6, "zucchini": 6, "cucumber": 6, "tomatoes": 6,
    "green beans": 6, "cilantro": 6, "lettuce": 7, "kale": 7, "green onions": 7, "bell pepper": 7,
    # hardy produce
    "celery": 14, "carrots": 21, "cabbage": 21, "lemons": 21, "limes": 21, "oranges": 21,
    "apples": 30, "potatoes": 30, "sweet potatoes": 30, "onion": 30,
    # dairy, eggs and chilled
    "milk": 7, "hummus": 7, "pesto": 7, "tofu": 7, "almond milk": 10, "cottage cheese": 10,
    "mozzarella": 10, "greek yogurt": 14, "feta cheese": 14, "salsa": 14, "eggs": 28,
    "cheddar cheese": 30, "parmesan": 60,
    # bread
    "bread": 6, "tortillas": 14,
    # shelf-stable and frozen
    "rice": 180, "pasta": 180, "quinoa": 180, "oats": 180, "granola": 90, "lentils": 180,
    "black beans": 180, "chickpeas": 180, "canned tomatoes": 180, "canned tuna": 180,
    "coconut milk": 180, "chicken broth": 180, "peanut butter": 90, "nuts": 90, "frozen peas": 180,
}

Status = Literal["fresh", "use_soon", "check"]


def shelf_life(ingredient: str) -> int:
    return SHELF_LIFE_DAYS.get(ingredient, DEFAULT_SHELF_LIFE_DAYS)


@dataclass
class PantryItem:
    ingredient: str
    added: str                      # ISO date, e.g. "2026-12-17"
    quantity: Optional[str] = None  # as printed on the receipt, if any

    def days_left(self, today: date) -> int:
        return shelf_life(self.ingredient) - (today - date.fromisoformat(self.added)).days

    def status(self, today: date) -> Status:
        left = self.days_left(today)
        if left < 0:
            return "check"
        return "use_soon" if left <= USE_SOON_DAYS else "fresh"


def normalize_ingredient(text: str, vocabulary: Iterable[str]) -> Optional[str]:
    """Match hand-typed text to an ingredient name: 'Eggs ' -> 'eggs', 'lemon' -> 'lemons'.
    Returns None if nothing matches."""
    vocab = set(vocabulary)
    t = re.sub(r"\s+", " ", text.strip().lower())
    candidates = [t, t + "s", t + "es",                     # lemon -> lemons, tomato -> tomatoes
                  t[:-1] + "ies" if t.endswith("y") else None,  # berry -> berries
                  t[:-1] if t.endswith("s") else None]          # onions -> onion
    return next((c for c in candidates if c and c in vocab), None)


def parse_ingredient_words(words: list[str], vocabulary: Iterable[str]) -> tuple[list[str], list[str]]:
    """Split typed words into ingredients, longest match first, so `chicken breast broccoli`
    works without quotes. Returns (ingredients, foods not understood); unknown words next to
    each other stay together, so `pork tenderloin eggs` gives (['eggs'], ['pork tenderloin'])."""
    vocab = set(vocabulary)
    found, unknown = [], []
    for chunk in " ".join(words).split(","):
        chunk_words, pending, i = chunk.split(), [], 0
        while i < len(chunk_words):
            for n in (3, 2, 1):
                name = (normalize_ingredient(" ".join(chunk_words[i:i + n]), vocab)
                        if i + n <= len(chunk_words) else None)
                if name:
                    if pending:
                        unknown.append(" ".join(pending))
                        pending = []
                    found.append(name)
                    i += n
                    break
            else:
                pending.append(chunk_words[i])
                i += 1
        if pending:
            unknown.append(" ".join(pending))
    return found, unknown


class Pantry:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        self._items: dict[str, PantryItem] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text())
            self._items = {d["ingredient"]: PantryItem(**d) for d in data.get("items", [])}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"items": [asdict(i) for i in self._items.values()]}, indent=1))
        tmp.replace(self.path)  # never leave a half-written file behind

    def add(self, ingredient: str, today: date, quantity: Optional[str] = None) -> None:
        """Buying something again counts as fresh stock."""
        self._items[ingredient] = PantryItem(ingredient, today.isoformat(), quantity)

    def remove(self, ingredient: str) -> bool:
        return self._items.pop(ingredient, None) is not None

    def keep(self, ingredient: str, today: date) -> bool:
        """The user still has an item marked check (froze it, it keeps longer than we guessed):
        treat it as if bought today."""
        item = self._items.get(ingredient)
        if item is None:
            return False
        item.added = today.isoformat()
        return True

    def clear(self) -> None:
        self._items.clear()

    def items(self, today: date) -> list[PantryItem]:
        """Soonest to go off first."""
        return sorted(self._items.values(), key=lambda i: (i.days_left(today), i.ingredient))

    def with_status(self, status: Status, today: date) -> set[str]:
        return {i.ingredient for i in self._items.values() if i.status(today) == status}

    def available(self, today: date) -> set[str]:
        """What recipes may use: everything not marked check."""
        return {i.ingredient for i in self._items.values() if i.status(today) != "check"}

    def __contains__(self, ingredient: str) -> bool:
        return ingredient in self._items

    def __len__(self) -> int:
        return len(self._items)


LABELS = {"fresh": "", "use_soon": "USE SOON", "check": "still have it?"}


def describe(item: PantryItem, today: date) -> str:
    left = item.days_left(today)
    days = f"{abs(left)} day{'s' if abs(left) != 1 else ''}"
    when = "last day today" if left == 0 else (f"{days} left" if left > 0 else f"{days} past")
    name = item.ingredient + (f" ({item.quantity})" if item.quantity else "")
    return f"{name:<30} {when:<22} {LABELS[item.status(today)]}"


def main(argv: list[str]) -> int:
    from missing_foods import MissingFood, MissingFoodQueue
    from receipt_reader import ingredient_vocabulary

    pantry, today = Pantry(), date.today()
    cmd, args = (argv[0], argv[1:]) if argv else ("show", [])
    if cmd in ("add", "remove", "keep"):
        names, unknown = parse_ingredient_words(args, ingredient_vocabulary())
        if unknown:
            print(f"  No recipes for {', '.join(unknown)} yet; we've passed it on to the team. "
                  "Known ingredients: python pantry_store.py known")
            if cmd == "add":
                MissingFoodQueue().add(MissingFood(u, today.isoformat(), "typed") for u in unknown)
        for name in names:
            if cmd == "add":
                pantry.add(name, today)
                print(f"  added {name}")
            else:
                ok = pantry.remove(name) if cmd == "remove" else pantry.keep(name, today)
                print(f"  {cmd} {name}" if ok else f"  {name} isn't in the pantry")
        pantry.save()
    elif cmd == "clear":
        pantry.clear()
        pantry.save()
        print("  Pantry emptied.")
    elif cmd == "known":
        print(", ".join(ingredient_vocabulary()))
        return 0
    elif cmd != "show":
        print(__doc__)
        return 1
    print(f"Pantry ({len(pantry)} items, {pantry.path}):")
    for item in pantry.items(today):
        print("  " + describe(item, today))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
