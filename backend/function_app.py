"""
Azure Function App - Nutritional Insights, Phase 3.

Performance
  process_dataset (BLOB TRIGGER) runs only when datasets/All_Diets.csv is
  uploaded or changed. It cleans the data once, saves the cleaned CSV to
  Blob Storage, computes every chart and cluster result once, and stores
  them in Cosmos DB. If the uploaded file is byte-for-byte unchanged, it skips.
  The HTTP endpoints never clean or recalculate: they read the stored results.

Security
  Every data endpoint needs a valid login token (JWT). Users register with
  email/password (bcrypt hash stored in Cosmos DB) or sign in with GitHub OAuth.
"""
import hashlib
import json
import logging
import os
import time
import urllib.parse

import azure.functions as func
import requests

import analysis
import auth
import store

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

FRONTEND_URL = os.getenv("FRONTEND_URL", "").rstrip("/")
GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "")
GITHUB_CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET", "")


# ======================================================================
# 1. Blob trigger: clean + calculate ONCE per file change
# ======================================================================
@app.blob_trigger(arg_name="blob", path="datasets/All_Diets.csv", connection="DATA_STORAGE")
def process_dataset(blob: func.InputStream) -> None:
    started = time.perf_counter()
    raw = blob.read()
    fingerprint = hashlib.sha256(raw).hexdigest()[:12]
    meta = store.read_meta() or {"id": "meta", "processing_runs": 0, "history": [], "skipped_unchanged": 0}

    if meta.get("source_fingerprint") == fingerprint:
        meta["skipped_unchanged"] = meta.get("skipped_unchanged", 0) + 1
        store.results().upsert_item(meta)
        logging.info("BLOB TRIGGER: %s unchanged (fingerprint %s) - cleaning and calculation skipped", blob.name, fingerprint)
        return

    logging.info("BLOB TRIGGER: new version of %s (%s bytes, fingerprint %s) - processing", blob.name, len(raw), fingerprint)

    # Step 1 - data cleaning (once)
    t0 = time.perf_counter()
    raw_rows = raw.count(b"\n") - 1
    df = analysis.load_csv_bytes(raw)
    store.write_clean_csv(df)
    clean_ms = round((time.perf_counter() - t0) * 1000, 1)

    # Step 2 - result calculation (once)
    t1 = time.perf_counter()
    docs = analysis.build_all_results(df)
    calc_ms = round((time.perf_counter() - t1) * 1000, 1)

    run = meta.get("processing_runs", 0) + 1
    summary = analysis.dataset_summary(df)
    meta.update({
        "processing_runs": run,
        "last_processed_at": store.now_iso(),
        "source_blob": blob.name,
        "source_fingerprint": fingerprint,
        "raw_rows": raw_rows,
        "clean_rows": summary["records"],
        "diet_types": summary["diet_types"],
        "cuisines": summary["cuisines"],
        "cleaning_ms": clean_ms,
        "calculation_ms": calc_ms,
        "result_documents": len(docs),
    })
    meta["history"] = ([{"run": run, "at": meta["last_processed_at"], "fingerprint": fingerprint,
                         "raw_rows": raw_rows, "clean_rows": summary["records"],
                         "cleaning_ms": clean_ms, "calculation_ms": calc_ms}] + meta.get("history", []))[:10]
    store.save_results(docs, meta)
    logging.info("BLOB TRIGGER: run #%s done - %s rows cleaned in %s ms, %s results calculated in %s ms, total %s ms",
                 run, summary["records"], clean_ms, len(docs), calc_ms, round((time.perf_counter() - started) * 1000, 1))


# ======================================================================
# helpers
# ======================================================================
def _json(payload: dict, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(payload, default=str), status_code=status, mimetype="application/json")


def _user(req: func.HttpRequest) -> dict:
    return auth.read_token(req.headers.get("Authorization"))


def _guarded(handler):
    """Run a data endpoint only for a logged-in user; add timing metadata."""
    def wrapper(req: func.HttpRequest) -> func.HttpResponse:
        started = time.perf_counter()
        try:
            user = _user(req)
            payload = handler(req, user)
            payload.setdefault("metadata", {})["execution_time_ms"] = round((time.perf_counter() - started) * 1000, 2)
            return _json(payload)
        except auth.AuthError as e:
            return _json({"error": str(e)}, e.status)
        except Exception as e:  # noqa: BLE001
            logging.exception("Request failed")
            return _json({"error": str(e)}, 500)
    wrapper.__name__ = handler.__name__
    return wrapper


def _cached(doc_id: str) -> dict:
    t = time.perf_counter()
    doc, charge = store.read_result(doc_id)
    if doc is None:
        raise ValueError("Results are not ready yet - upload All_Diets.csv to the datasets container.")
    hidden = ("id", "computed_at", "processing_run", "source_fingerprint")
    body = {k: v for k, v in doc.items() if not k.startswith("_") and k not in hidden}
    body["metadata"] = {
        "served_from": "Cosmos DB (precomputed by blob trigger)",
        "cosmos_read_ms": round((time.perf_counter() - t) * 1000, 2),
        "cosmos_request_units": charge,
        "computed_at": doc.get("computed_at"),
        "processing_run": doc.get("processing_run"),
        "source_fingerprint": doc.get("source_fingerprint"),
    }
    return body


# ======================================================================
# 2. Data endpoints (login required) - read precomputed results only
# ======================================================================
@app.route(route="insights", methods=["GET"])
@_guarded
def insights(req, user):
    return _cached(f"insights:{(req.params.get('diet') or 'all').lower()}")


@app.route(route="clusters", methods=["GET"])
@_guarded
def clusters(req, user):
    return _cached(f"clusters:{(req.params.get('diet') or 'all').lower()}")


@app.route(route="recipes", methods=["GET"])
@_guarded
def recipes(req, user):
    df, downloaded = store.clean_dataframe()
    p = req.params
    out = analysis.search_recipes(df, p.get("diet"), p.get("q"), p.get("cuisine"), p.get("sort"),
                                  int(p.get("page", 1)), int(p.get("page_size", 10)))
    out["metadata"] = {"served_from": "cleaned CSV in Blob Storage" + (" (downloaded)" if downloaded else " (in-memory cache)")}
    return out


@app.route(route="status", methods=["GET"])
@_guarded
def status(req, user):
    meta = store.read_meta() or {}
    return {k: v for k, v in meta.items() if not k.startswith("_")}


@app.route(route="health", methods=["GET"])
def health(req: func.HttpRequest) -> func.HttpResponse:
    return _json({"status": "ok"})


# ======================================================================
# 3. Authentication
# ======================================================================
@app.route(route="auth/register", methods=["POST"])
def register(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
        name, email = auth.validate_registration(body.get("name"), body.get("email"), body.get("password"))
        user = {"id": f"email:{email}", "type": "user", "provider": "password", "name": name, "email": email,
                "password_hash": auth.hash_password(body["password"]),
                "created_at": store.now_iso(), "last_login": store.now_iso()}
        if not store.create_user(user):
            return _json({"error": "An account with this email already exists. Please log in."}, 409)
        logging.info("New user registered (%s)", user["id"])
        return _json({"token": auth.issue_token(user), "user": auth.public_user(user)}, 201)
    except auth.AuthError as e:
        return _json({"error": str(e)}, e.status)
    except ValueError:
        return _json({"error": "Invalid request."}, 400)


@app.route(route="auth/login", methods=["POST"])
def login(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
        email = auth.normalise_email(body.get("email"))
        user = store.get_user(f"email:{email}")
        # same message whether the email or the password is wrong
        if not user or not auth.verify_password(body.get("password") or "", user.get("password_hash", "")):
            return _json({"error": "Incorrect email or password."}, 401)
        user["last_login"] = store.now_iso()
        store.upsert_user(user)
        return _json({"token": auth.issue_token(user), "user": auth.public_user(user)})
    except auth.AuthError as e:
        return _json({"error": str(e)}, e.status)
    except ValueError:
        return _json({"error": "Invalid request."}, 400)


@app.route(route="auth/me", methods=["GET"])
def me(req: func.HttpRequest) -> func.HttpResponse:
    try:
        claims = _user(req)
        user = store.get_user(claims["sub"])
        if not user:
            return _json({"error": "Please log in."}, 401)
        return _json({"user": auth.public_user(user)})
    except auth.AuthError as e:
        return _json({"error": str(e)}, e.status)


def _callback_url(req: func.HttpRequest) -> str:
    parsed = urllib.parse.urlparse(req.url)
    return f"https://{parsed.netloc}/api/auth/github/callback"


@app.route(route="auth/github/login", methods=["GET"])
def github_login(req: func.HttpRequest) -> func.HttpResponse:
    if not GITHUB_CLIENT_ID:
        return _json({"error": "GitHub login is not configured."}, 503)
    query = urllib.parse.urlencode({"client_id": GITHUB_CLIENT_ID, "redirect_uri": _callback_url(req),
                                    "scope": "read:user user:email", "state": auth.make_state()})
    return func.HttpResponse(status_code=302, headers={"Location": f"https://github.com/login/oauth/authorize?{query}"})


@app.route(route="auth/github/callback", methods=["GET"])
def github_callback(req: func.HttpRequest) -> func.HttpResponse:
    def back(fragment: str) -> func.HttpResponse:
        return func.HttpResponse(status_code=302, headers={"Location": f"{FRONTEND_URL}/#{fragment}"})

    if not auth.check_state(req.params.get("state", "")):
        return back("error=" + urllib.parse.quote("GitHub sign-in expired. Please try again."))
    code = req.params.get("code")
    if not code:
        return back("error=" + urllib.parse.quote("GitHub sign-in was cancelled."))
    try:
        # exchange the one-time code for an access token (server-to-server, secret never reaches the browser)
        tok = requests.post("https://github.com/login/oauth/access_token", timeout=10,
                            headers={"Accept": "application/json"},
                            data={"client_id": GITHUB_CLIENT_ID, "client_secret": GITHUB_CLIENT_SECRET,
                                  "code": code, "redirect_uri": _callback_url(req)}).json()
        access = tok.get("access_token")
        if not access:
            raise ValueError(tok.get("error_description", "no access token"))
        gh = {"Authorization": f"Bearer {access}", "Accept": "application/vnd.github+json"}
        profile = requests.get("https://api.github.com/user", headers=gh, timeout=10).json()
        email = profile.get("email")
        if not email:
            emails = requests.get("https://api.github.com/user/emails", headers=gh, timeout=10).json()
            email = next((e["email"] for e in emails if isinstance(e, dict) and e.get("primary")), None)
        user_id = f"github:{profile['id']}"
        user = store.get_user(user_id) or {"id": user_id, "type": "user", "provider": "github", "created_at": store.now_iso()}
        user.update({"name": profile.get("name") or profile.get("login"), "login": profile.get("login"),
                     "email": email, "avatar_url": profile.get("avatar_url"), "last_login": store.now_iso()})
        store.upsert_user(user)  # the GitHub access token is used once and never stored
        logging.info("GitHub sign-in (%s)", user_id)
        return back("token=" + auth.issue_token(user))
    except Exception as e:  # noqa: BLE001
        logging.exception("GitHub callback failed")
        return back("error=" + urllib.parse.quote(f"GitHub sign-in failed: {e}"))
