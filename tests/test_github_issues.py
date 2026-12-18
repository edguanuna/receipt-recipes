"""Sending the missing-food queue to GitHub issues, against a fake GitHub."""
import missing_foods as mf
from missing_foods import ISSUE_LABEL, issue_body, issue_title, send_to_github


class FakeGitHub:
    def __init__(self, issues=()):
        self.issues = list(issues)
        self.writes = []

    def __call__(self, method, path, body=None):
        if method == "GET":
            page = int(path.split("page=")[-1])
            return self.issues[(page - 1) * 100: page * 100]
        self.writes.append((method, path, body))
        return {}


def row(product, count=1, **kw):
    return {"product": product, "count": count, "last_seen": "2026-12-17", "receipt_text": ["ASPARAGUS BNCH"],
            "stores": ["Walmart"], "typed_in": 0, **kw}


def issue(number, product, state="open", body="old"):
    return {"number": number, "title": issue_title(product), "state": state, "body": body}


def test_new_food_opens_a_labeled_issue():
    gh = FakeGitHub()
    send_to_github([row("asparagus", 3)], gh, repo="me/app")
    [(method, path, body)] = gh.writes
    assert (method, path) == ("POST", "/repos/me/app/issues")
    assert body["title"] == "Add ingredient: asparagus" and body["labels"] == [ISSUE_LABEL]
    assert "| Times seen | 3 |" in body["body"] and "`ASPARAGUS BNCH`" in body["body"]


def test_open_issue_gets_new_counts_instead_of_a_duplicate():
    gh = FakeGitHub([issue(7, "asparagus")])
    send_to_github([row("asparagus", 5)], gh, repo="me/app")
    assert gh.writes == [("PATCH", "/repos/me/app/issues/7", {"body": issue_body(row("asparagus", 5))})]


def test_unchanged_issue_is_not_touched():
    r = row("asparagus", 5)
    gh = FakeGitHub([issue(7, "asparagus", body=issue_body(r))])
    assert send_to_github([r], gh) == [] and gh.writes == []


def test_closed_issue_is_left_alone():
    gh = FakeGitHub([issue(7, "asparagus", state="closed")])
    send_to_github([row("asparagus", 9)], gh)
    assert gh.writes == []


def test_finds_old_issues_on_later_pages_and_skips_pull_requests():
    old = [issue(n, f"food {n}", body="x") for n in range(100)] + [issue(500, "tahini")]
    pr = {**issue(501, "asparagus"), "pull_request": {}}
    gh = FakeGitHub(old + [pr])
    send_to_github([row("tahini", 2), row("asparagus")], gh, repo="me/app")
    assert [(m, p) for m, p, _ in gh.writes] == [("PATCH", "/repos/me/app/issues/500"),
                                                 ("POST", "/repos/me/app/issues")]


def test_min_count_and_dry_run():
    gh = FakeGitHub()
    done = send_to_github([row("asparagus", 3), row("tahini", 1)], gh, min_count=2, dry_run=True)
    assert done == ["open   Add ingredient: asparagus (3x)"]
    assert gh.writes == []


def test_public_issue_text_is_cleaned():
    r = row("pork @someone [link](http://x) `code`", receipt_text=["ASP`ARAGUS\n# heading"], stores=["www.shop.com"])
    title, body = issue_title(r["product"]), issue_body(r)
    for bad in ["@", "[", "](", "http:", "#", "www."]:
        assert bad not in title
    assert "`ASP ARAGUS heading`" in body and "www shop com" in body and "@" not in body


def test_empty_names_are_skipped():
    gh = FakeGitHub()
    assert send_to_github([row("@@@")], gh) == [] and gh.writes == []


def test_token_comes_from_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token-value")
    assert mf.github_token() == "test-token-value"
