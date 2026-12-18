"""Read a grocery receipt photo with Claude and map each line to a canonical ingredient."""
import base64
import io
import json
from pathlib import Path
from typing import Literal, Optional

import anthropic
from PIL import Image, ImageOps
from pydantic import BaseModel

try:  # iPhone photos can arrive as HEIC
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

READER_MODEL = "claude-opus-5-5"     # image reading only
GENERATION_MODEL = "claude-sonnet-5-5"  # all text generation (recipes)
HERE = Path(__file__).parent

# Ingredients that recipes may use but that aren't in recipes.json yet.
EXTRA_INGREDIENTS = [
    "apples", "cabbage", "celery", "cottage cheese", "pork chops", "beef steak",
    "bacon", "deli turkey", "granola", "pesto", "white fish", "cilantro",
]


def ingredient_vocabulary() -> list[str]:
    recipes = json.loads((HERE / "recipes.json").read_text())
    names = set(EXTRA_INGREDIENTS)
    for r in recipes:
        for ing in r["ingredients"]:
            names.update(ing["item"].split("|"))
    return sorted(names)


# The receipt reader may only answer with one of these names (or null). Structured outputs
# turn this into an enum in the response schema, so "brown eggs" or "Eggs" can't come back:
# the model has to pick "eggs". Built from recipes.json, so new recipes extend it automatically.
Ingredient = Literal[tuple(ingredient_vocabulary())]


class ReceiptItem(BaseModel):
    raw_text: str                 # exactly as printed, e.g. "BNLS SKNLS CHKN BRST"
    product: str                  # plain-English guess, e.g. "boneless skinless chicken breast"
    ingredient: Optional[Ingredient]  # canonical ingredient from the list, or null
    cooking: bool                 # something you'd cook with, whether or not it's on the list
    category: Literal["produce", "meat_seafood", "dairy_eggs", "grains_bread", "pantry_canned",
                      "frozen", "snack_prepared", "beverage", "non_food", "other"]
    quantity: Optional[str]       # e.g. "2.21 lb", "2", null if not printed
    confidence: Literal["high", "medium", "low"]


class Receipt(BaseModel):
    store: Optional[str]
    items: list[ReceiptItem]
    notes: Optional[str]          # anything the user should know (blurry, cut off, etc.)


SYSTEM = """You read photos of grocery store receipts and turn them into a clean list of what the shopper bought, so an app can suggest healthy recipes.

For every purchased line item:
- raw_text: the item text as printed (abbreviations kept). Skip barcodes/UPC numbers, prices, tax, totals, payment, coupons-only lines and store info.
- product: your best plain-English reading of the abbreviation, using the store's naming habits (e.g. Walmart "GV" = Great Value, Tesco "L/GRAIN RICE" = long grain rice). Numbers printed next to items may be UPCs or produce PLU codes (e.g. 4011 = bananas); use them as hints.
- cooking: true if it's a food you'd cook or make a meal with (meat, fish, produce, dairy, eggs, grains, beans, sauces, spices). False for snacks and prepared foods eaten as-is (chips, candy, cookies, protein bars, juice, soda, doughnuts) and for non-food.
- ingredient: if cooking is true, the single best match from ALLOWED INGREDIENTS. Ignore brand, size, color and labels like organic, cage-free, low-fat or family pack: brown/large/organic eggs -> "eggs", 2% or whole milk -> "milk". Map generously within a type: any rice -> "rice", rolls/buns/loaves -> "bread", cashews/almonds/walnuts/peanuts -> "nuts", cherry/roma tomatoes -> "tomatoes", diced/crushed tomatoes or tomato sauce -> "canned tomatoes", strawberries/blueberries -> "berries", any cheddar -> "cheddar cheese". Use null when cooking is false, or when it's a cooking food with no reasonable match (e.g. asparagus, pork tenderloin, tahini): don't force a different food into the list.
- quantity: weight or count if printed, else null.
- confidence: how sure you are about what the product is.

Leave out lines marked VOIDED / voided entry (and the item directly after a "** VOIDED ENTRY **" marker), and returns.
If the image is not a receipt or is unreadable, return an empty items list and explain in notes.

ALLOWED INGREDIENTS:
""" + ", ".join(ingredient_vocabulary())


def prepare_image(data: bytes, max_side: int = 2000) -> tuple[str, str]:
    """Fix rotation, shrink, and re-encode as JPEG. Returns (base64, media_type)."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return base64.standard_b64encode(buf.getvalue()).decode(), "image/jpeg"


def read_receipt(image_bytes: bytes, client: Optional[anthropic.Anthropic] = None) -> tuple[Receipt, dict]:
    client = client or anthropic.Anthropic()
    b64, media_type = prepare_image(image_bytes)
    response = client.beta.messages.parse(
        model=READER_MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium"},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}},
                {"type": "text", "text": "Extract the items from this receipt."},
            ],
        }],
        output_format=Receipt,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("The model declined to read this image.")
    usage = {"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens,
             "cache_read": response.usage.cache_read_input_tokens}
    return response.parsed_output, usage
