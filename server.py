"""Small web server so a phone on the same Wi-Fi can use the app.

Run:  .venv/bin/python -m uvicorn server:app --host 0.0.0.0 --port 8000
Then open http://<this Mac's IP>:8000 on your phone.
"""
from pathlib import Path

import anthropic
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import UnidentifiedImageError
from pydantic import BaseModel

from pantry import PANTRY
from receipt_reader import ingredient_vocabulary, read_receipt
from recipe_engine import RECIPE_BY_ID, pick_recipes

HERE = Path(__file__).parent
MAX_UPLOAD = 25 * 1024 * 1024
VOCAB = ingredient_vocabulary()

app = FastAPI(title="Receipt Recipes")
client = anthropic.Anthropic()


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")


@app.get("/api/vocab")
def vocab():
    return {"ingredients": VOCAB, "pantry": PANTRY}


@app.post("/api/read")
def read(photo: UploadFile = File(...)):
    data = photo.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That photo is too large (25 MB max).")
    try:
        receipt, _usage = read_receipt(data, client)
    except UnidentifiedImageError:
        raise HTTPException(400, "That file isn't a photo we can open. Try a JPEG or PNG.")
    except anthropic.APIError as e:
        raise HTTPException(502, f"Couldn't reach Claude to read the receipt ({type(e).__name__}). Try again.")
    except RuntimeError as e:
        raise HTTPException(422, str(e))
    return receipt.model_dump()


class ShownIngredient(BaseModel):
    item: str


class ShownRecipe(BaseModel):
    """What the page sends back about recipes it already showed. Only the fields the
    engine needs for 'don't repeat' and 'be different from' are accepted."""
    id: str
    name: str = ""
    style: str = ""
    protein: str = ""
    ingredients: list[ShownIngredient] = []
    tags: list[str] = []
    equipment: list[str] = []


class RecipeRequest(BaseModel):
    ingredients: list[str]
    shown: list[ShownRecipe] = []
    count: int = 2


@app.post("/api/recipes")
def recipes(req: RecipeRequest):
    bought = {i for i in req.ingredients if i in VOCAB}
    # Use our own copy of database recipes; keep the page's description only for AI ones.
    shown = [RECIPE_BY_ID.get(r.id) or r.model_dump() for r in req.shown]
    try:
        return pick_recipes(bought, shown=shown, count=min(max(req.count, 1), 2), client=client)
    except anthropic.APIError as e:
        raise HTTPException(502, f"Couldn't reach Claude to write a recipe ({type(e).__name__}). Try again.")
    except RuntimeError as e:
        raise HTTPException(422, str(e))
