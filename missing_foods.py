"""Foods people bought (or typed in) that we have no recipes for, queued for the developers.

Whenever a receipt has a cooking ingredient that isn't on the ingredient list (asparagus,
pork tenderloin, tahini...), or someone types in a food we don't know, it's added here.
The summary ranks them by how often they come up, so the most-wanted foods get recipes first.

Each entry is one line of JSON, appended and never rewritten, so a crash can't corrupt
earlier entries. Only the product and the store are kept: nothing about the person.

Command line (for developers):
    python missing_foods.py                    most-requested foods first
    python missing_foods.py --csv              the same, as CSV for a spreadsheet
    python missing_foods.py --send --dry-run   what --send would do, without touching GitHub
    python missing_foods.py --send             open or update one GitHub issue per food

--send keeps one issue per food, labeled "missing-food", titled "Add ingredient: <food>".
Running it again updates the counts in those issues rather than opening duplicates, and
never touches an issue you've closed. Run it by hand or on a schedule. It needs a GitHub
token with issue access: GITHUB_TOKEN, or a `gh auth login` session.
"""
import csv
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Iterable, Literal, Optional

DEFAULT_PATH = Path(os.environ.get("RECEIPT_RECIPES_MISSING_FOODS",
                                   Path.home() / ".receipt-recipes" / "missing_foods.jsonl"))


@dataclass
class MissingFood:
    product: str                       # plain-English name, e.g. "asparagus"
    seen: str                          # ISO date
    source: Literal["receipt", "typed"]
    raw_text: Optional[str] = None     # as printed on the receipt, e.g. "ASPARAGUS BNCH"
    store: Optional[str] = None


def from_receipt(receipt, today: date) -> list[MissingFood]:
    """Cooking ingredients on a receipt that didn't match the ingredient list."""
    return [MissingFood(it.product, today.isoformat(), "receipt", it.raw_text, receipt.store)
            for it in receipt.items if it.cooking and it.ingredient is None]


def _key(product: str) -> str:
    """Group spellings of the same food: 'Asparagus ', 'asparagus' -> 'asparagus'."""
    return re.sub(r"\s+", " ", product.strip().lower())


class MissingFoodQueue:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)

    def add(self, foods: Iterable[MissingFood]) -> int:
        foods = [f for f in foods if f.product.strip()]
        if foods:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                for food in foods:
                    f.write(json.dumps(asdict(food)) + "\n")
        return len(foods)

    def entries(self) -> list[MissingFood]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines():
            try:
                out.append(MissingFood(**json.loads(line)))
            except (json.JSONDecodeError, TypeError):
                continue  # skip a half-written last line rather than lose the whole queue
        return out

    def summary(self) -> list[dict]:
        """One row per food, most requested first."""
        groups: dict[str, list[MissingFood]] = {}
        for e in self.entries():
            groups.setdefault(_key(e.product), []).append(e)
        rows = []
        for key, es in groups.items():
            rows.append({
                "product": key,
                "count": len(es),
                "last_seen": max(e.seen for e in es),
                "receipt_text": [t for t, _ in Counter(e.raw_text for e in es if e.raw_text).most_common(3)],
                "stores": sorted({e.store for e in es if e.store}),
                "typed_in": sum(e.source == "typed" for e in es),
            })
        return sorted(rows, key=lambda r: (-r["count"], r["product"]))


# ---------- sending to GitHub issues ----------

GITHUB_REPO = os.environ.get("RECEIPT_RECIPES_ISSUES_REPO", "edguanuna/receipt-recipes")
ISSUE_LABEL = "missing-food"
TITLE_PREFIX = "Add ingredient: "


def _clean(text: str, limit: int) -> str:
    """Issues are public, and product names can be typed by users: keep only plain food-name
    characters, so nothing can @-mention people, link out or inject markdown."""
    text = re.sub(r"[^A-Za-z0-9 '\-&/%]", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def issue_title(product: str) -> str:
    return TITLE_PREFIX + _clean(product, 60)


def issue_body(row: dict) -> str:
    typed = f" ({row['typed_in']} typed in by hand)" if row["typed_in"] else ""
    printed = ", ".join(f"`{_clean(t, 40)}`" for t in row["receipt_text"]) or "(only typed in)"
    stores = ", ".join(_clean(st, 40) for st in row["stores"]) or "(unknown)"
    return (
        "People have this food but no recipe uses it yet, so it can't be matched.\n\n"
        "| | |\n|---|---|\n"
        f"| Times seen | {row['count']}{typed} |\n"
        f"| Last seen | {row['last_seen']} |\n"
        f"| On receipts as | {printed} |\n"
        f"| Stores | {stores} |\n\n"
        "To add it: use it in a recipe in `recipes.json` (or add it to `EXTRA_INGREDIENTS` in "
        "`receipt_reader.py`), give it a shelf life in `pantry_store.py`, then close this issue.\n\n"
        "_Kept up to date by `python missing_foods.py --send`. Closed issues are left alone._"
    )


def github_token() -> str:
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("No GitHub token: set GITHUB_TOKEN or run `gh auth login`.")


def github_http(token: str):
    """Returns http(method, path, body) -> parsed JSON, for the GitHub REST API."""
    def http(method: str, path: str, body: Optional[dict] = None):
        req = urllib.request.Request(
            "https://api.github.com" + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "receipt-recipes-missing-foods"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"GitHub {method} {path} failed: {e.code} {e.read()[:300]!r}") from e
    return http


def existing_issues(http, repo: str) -> dict[str, dict]:
    """Issues this tool made before, open or closed, by title."""
    found, page = {}, 1
    while True:
        batch = http("GET", f"/repos/{repo}/issues?labels={ISSUE_LABEL}&state=all&per_page=100&page={page}")
        for issue in batch:
            if "pull_request" not in issue:
                found[issue["title"]] = issue
        if len(batch) < 100:
            return found
        page += 1


def send_to_github(rows: list[dict], http, repo: str = GITHUB_REPO, min_count: int = 1,
                   dry_run: bool = False) -> list[str]:
    """Open an issue for each new food, update the counts on open ones. Returns what it did."""
    issues = existing_issues(http, repo)
    done = []
    for row in rows:
        title = issue_title(row["product"])
        if row["count"] < min_count or title == TITLE_PREFIX:
            continue
        body, issue = issue_body(row), issues.get(title)
        if issue is None:
            done.append(f"open   {title} ({row['count']}x)")
            if not dry_run:
                http("POST", f"/repos/{repo}/issues", {"title": title, "body": body, "labels": [ISSUE_LABEL]})
        elif issue["state"] == "open" and issue.get("body") != body:
            done.append(f"update #{issue['number']} {title} ({row['count']}x)")
            if not dry_run:
                http("PATCH", f"/repos/{repo}/issues/{issue['number']}", {"body": body})
    return done


def main(argv: list[str]) -> int:
    rows = MissingFoodQueue().summary()
    if "--send" in argv:
        repo = argv[argv.index("--repo") + 1] if "--repo" in argv else GITHUB_REPO
        min_count = int(argv[argv.index("--min-count") + 1]) if "--min-count" in argv else 1
        dry_run = "--dry-run" in argv
        done = send_to_github(rows, github_http(github_token()), repo, min_count, dry_run)
        prefix = "Would " if dry_run else ""
        for line in done:
            print(f"  {prefix}{line}")
        print(f"{len(done)} issue(s) {'to change' if dry_run else 'changed'} in {repo}.")
        return 0
    if "--csv" in argv:
        w = csv.writer(sys.stdout)
        w.writerow(["product", "count", "last_seen", "typed_in", "receipt_text", "stores"])
        for r in rows:
            w.writerow([r["product"], r["count"], r["last_seen"], r["typed_in"],
                        "; ".join(r["receipt_text"]), "; ".join(r["stores"])])
        return 0
    if not rows:
        print(f"No missing foods yet ({DEFAULT_PATH}).")
        return 0
    print(f"Foods we have no recipes for, most requested first ({DEFAULT_PATH}):")
    for r in rows:
        seen_as = f"  e.g. {', '.join(r['receipt_text'])}" if r["receipt_text"] else ""
        print(f"  {r['count']:>4}x  {r['product']:<28} last {r['last_seen']}{seen_as}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
