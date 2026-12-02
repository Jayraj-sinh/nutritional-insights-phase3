"""
Storage layer.

Azure Cosmos DB (NoSQL, serverless) holds two containers:
  results - precomputed chart/cluster results plus a 'meta' document that
            records every processing run of All_Diets.csv
  users   - user profiles (bcrypt password hash, never the password)
Cosmos DB encrypts all data at rest. The Function App connects with its
managed identity (Azure RBAC), so no database key is stored anywhere.

Azure Blob Storage holds the raw upload (datasets/All_Diets.csv) and the
cleaned copy (cleaned/All_Diets_clean.csv) used by the recipe search API.
"""
import io
import os
import time
from datetime import datetime, timezone

import pandas as pd
from azure.cosmos import CosmosClient, exceptions
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

CLEAN_CONTAINER = os.getenv("CLEAN_CONTAINER", "cleaned")
CLEAN_BLOB = os.getenv("CLEAN_BLOB", "All_Diets_clean.csv")

_clients: dict = {}
_clean_cache = {"df": None, "etag": None, "checked": 0.0}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- Cosmos DB ----------
def _db():
    if "db" not in _clients:
        client = CosmosClient(os.environ["COSMOS_ENDPOINT"], credential=DefaultAzureCredential())
        _clients["db"] = client.get_database_client(os.getenv("COSMOS_DATABASE", "nutrition"))
    return _clients["db"]


def results():
    return _db().get_container_client("results")


def users():
    return _db().get_container_client("users")


def read_result(doc_id: str) -> tuple[dict | None, float]:
    """Point read by id (cheapest Cosmos query, ~1 RU). Returns (doc, request charge)."""
    container = results()
    try:
        doc = container.read_item(item=doc_id, partition_key=doc_id)
    except exceptions.CosmosResourceNotFoundError:
        return None, 0.0
    charge = float(container.client_connection.last_response_headers.get("x-ms-request-charge", 0))
    return doc, charge


def read_meta() -> dict | None:
    return read_result("meta")[0]


def save_results(docs: dict[str, dict], meta: dict) -> None:
    container = results()
    for doc_id, body in docs.items():
        container.upsert_item({"id": doc_id, **body, "computed_at": meta["last_processed_at"],
                               "processing_run": meta["processing_runs"], "source_fingerprint": meta["source_fingerprint"]})
    container.upsert_item(meta)


def get_user(user_id: str) -> dict | None:
    try:
        return users().read_item(item=user_id, partition_key=user_id)
    except exceptions.CosmosResourceNotFoundError:
        return None


def create_user(doc: dict) -> bool:
    """False if a user with this id already exists."""
    try:
        users().create_item(doc)
        return True
    except exceptions.CosmosResourceExistsError:
        return False


def upsert_user(doc: dict) -> None:
    users().upsert_item(doc)


# ---------- Blob Storage ----------
def _blob_service() -> BlobServiceClient:
    if "blob" not in _clients:
        _clients["blob"] = BlobServiceClient.from_connection_string(os.environ["DATA_STORAGE"])
    return _clients["blob"]


def write_clean_csv(df: pd.DataFrame) -> None:
    container = _blob_service().get_container_client(CLEAN_CONTAINER)
    try:
        container.create_container()
    except Exception:  # noqa: BLE001 - already exists
        pass
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    container.upload_blob(CLEAN_BLOB, buf.getvalue().encode("utf-8"), overwrite=True)


def clean_dataframe(max_age_s: int = 60) -> tuple[pd.DataFrame, bool]:
    """Cleaned dataset for the search API, cached in memory.

    The blob's ETag is re-checked at most once a minute; the CSV is only
    downloaded again when the blob trigger has written a new version.
    Returns (dataframe, downloaded_this_call).
    """
    blob = _blob_service().get_blob_client(CLEAN_CONTAINER, CLEAN_BLOB)
    if _clean_cache["df"] is not None and time.time() - _clean_cache["checked"] < max_age_s:
        return _clean_cache["df"], False
    etag = blob.get_blob_properties().etag
    _clean_cache["checked"] = time.time()
    if _clean_cache["df"] is not None and etag == _clean_cache["etag"]:
        return _clean_cache["df"], False
    df = pd.read_csv(io.BytesIO(blob.download_blob().readall()))
    _clean_cache.update(df=df, etag=etag)
    return df, True
