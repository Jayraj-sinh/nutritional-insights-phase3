import io
import json
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)

import analysis  # noqa: E402
import auth  # noqa: E402


def df():
    raw = pd.DataFrame({
        "Diet_type": ["keto", "keto", "vegan", "vegan", "paleo"],
        "Recipe_name": ["Keto Chicken Wings", "Keto Salmon Bowl", "Vegan Chickpea Curry", "Vegan Pancakes", "Paleo Chicken Soup"],
        "Cuisine_type": ["american", "japanese", "indian", "american", "american"],
        "Protein(g)": [50, 40, 20, 10, 30],
        "Carbs(g)": [5, 10, 60, 80, 15],
        "Fat(g)": [40, 30, 10, 12, 20],
    })
    return analysis.clean_dataset(raw)


# ---------- passwords ----------
def test_password_is_hashed_not_stored():
    h = auth.hash_password("Secret123")
    assert h != "Secret123" and h.startswith("$2")
    assert auth.verify_password("Secret123", h)
    assert not auth.verify_password("secret123", h)


def test_same_password_gets_different_salt():
    assert auth.hash_password("Secret123") != auth.hash_password("Secret123")


def test_registration_rules():
    assert auth.validate_registration(" Jay ", "JAY@Example.com ", "abcd1234") == ("Jay", "jay@example.com")
    for name, email, pw in [("", "a@b.co", "abcd1234"), ("Jay", "not-an-email", "abcd1234"),
                            ("Jay", "a@b.co", "short1"), ("Jay", "a@b.co", "lettersonly")]:
        with pytest.raises(auth.AuthError):
            auth.validate_registration(name, email, pw)


# ---------- tokens ----------
def test_token_round_trip_and_rejects_tampering():
    token = auth.issue_token({"id": "email:a@b.co", "name": "Jay", "email": "a@b.co", "provider": "password"})
    claims = auth.read_token(f"Bearer {token}")
    assert claims["sub"] == "email:a@b.co" and claims["name"] == "Jay"
    with pytest.raises(auth.AuthError):
        auth.read_token(f"Bearer {token[:-2]}xx")
    with pytest.raises(auth.AuthError):
        auth.read_token(None)


def test_expired_token_rejected(monkeypatch):
    monkeypatch.setattr(auth, "TOKEN_HOURS", -1)
    token = auth.issue_token({"id": "x", "name": "Jay"})
    with pytest.raises(auth.AuthError) as e:
        auth.read_token(f"Bearer {token}")
    assert e.value.status == 401


def test_oauth_state_signed_and_expires():
    s = auth.make_state()
    assert auth.check_state(s)
    assert not auth.check_state(s[:-3] + "abc")
    assert not auth.check_state("garbage")
    assert not auth.check_state(s, max_age=-1)


def test_public_user_never_includes_hash():
    u = {"id": "email:a@b.co", "name": "Jay", "password_hash": "$2b$..."}
    assert "password_hash" not in auth.public_user(u)


# ---------- search & pagination ----------
def test_keyword_search_all_words_case_insensitive():
    out = analysis.search_recipes(df(), q="CHICKEN")
    assert out["total_records"] == 2  # Chickpea does not match "chicken"
    out = analysis.search_recipes(df(), q="chicken keto")
    assert [r["Recipe_name"] for r in out["recipes"]] == ["Keto Chicken Wings"]


def test_search_matches_cuisine_and_filters_combine():
    assert analysis.search_recipes(df(), q="indian")["total_records"] == 1
    out = analysis.search_recipes(df(), diet="vegan", cuisine="american")
    assert [r["Recipe_name"] for r in out["recipes"]] == ["Vegan Pancakes"]


def test_sort_and_pagination():
    out = analysis.search_recipes(df(), sort="protein_desc", page=2, page_size=2)
    assert out["total_pages"] == 3 and out["page"] == 2
    assert [r["Protein"] for r in out["recipes"]] == [30, 20]
    assert analysis.search_recipes(df(), page=99, page_size=2)["page"] == 3  # clamped


def test_precompute_covers_every_diet():
    docs = analysis.build_all_results(df())
    assert set(docs) == {f"{kind}:{d}" for kind in ("insights", "clusters") for d in ("all", "keto", "paleo", "vegan")}
    json.dumps(docs, default=str)  # must be storable as JSON


# ---------- blob trigger runs once per change ----------
class FakeContainer:
    def __init__(self):
        self.items = {}

    def upsert_item(self, item):
        self.items[item["id"]] = json.loads(json.dumps(item, default=str))


class FakeBlob:
    def __init__(self, data, name="datasets/All_Diets.csv"):
        self._d, self.name = data, name

    def read(self):
        return self._d


def test_blob_trigger_processes_once_and_skips_unchanged(monkeypatch):
    import function_app
    import store
    container = FakeContainer()
    written = []
    monkeypatch.setattr(store, "results", lambda: container)
    monkeypatch.setattr(store, "read_meta", lambda: container.items.get("meta"))
    monkeypatch.setattr(store, "write_clean_csv", lambda d: written.append(len(d)))
    spy = {"n": 0}
    real = analysis.build_all_results

    def counting(d):
        spy["n"] += 1
        return real(d)
    monkeypatch.setattr(analysis, "build_all_results", counting)

    buf = io.StringIO()
    df().drop(columns=["Protein_to_Carbs_ratio", "Carbs_to_Fat_ratio"]).to_csv(buf, index=False)
    v1 = buf.getvalue().encode()
    v2 = v1 + b"keto,Keto Egg Muffins,american,20,2,15\n"

    fn = function_app.process_dataset
    fn = fn._function._func if hasattr(fn, "_function") else fn
    fn(FakeBlob(v1))
    assert container.items["meta"]["processing_runs"] == 1 and spy["n"] == 1
    fn(FakeBlob(v1))            # same bytes again -> skipped
    assert container.items["meta"]["processing_runs"] == 1 and spy["n"] == 1
    assert container.items["meta"]["skipped_unchanged"] == 1
    fn(FakeBlob(v2))            # new version -> processed once more
    meta = container.items["meta"]
    assert meta["processing_runs"] == 2 and spy["n"] == 2 and meta["clean_rows"] == 6
    assert container.items["insights:all"]["processing_run"] == 2
    assert written == [5, 6]
