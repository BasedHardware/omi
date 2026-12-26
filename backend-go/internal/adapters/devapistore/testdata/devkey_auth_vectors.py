"""Record Python's Developer API key check as vectors for Go's replay (SCA-9189).

Python is the specification. This runs the serving dependency, dependencies.get_api_key_auth,
unchanged in a FastAPI app against a Firestore emulator and a real Redis, and records for each
case the status, the body and what it left in Redis and on the key document. Go replays the
same cases in auth_vectors_test.go.

Fetch origin first; the run refuses if the key-check Python differs from origin/main. Run from
backend-go, with the backend's virtualenv:

    ./scripts/with-firestore.sh ./scripts/with-redis.sh \\
        ../backend/.venv/bin/python internal/adapters/devapistore/testdata/devkey_auth_vectors.py

Every key, uid and payload here is synthetic. Faults are injected only at the client boundary:
a Redis client on a closed port, or a Firestore call that raises ServiceUnavailable.
"""

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
OUT = HERE / "devkey_auth_vectors.json"

assert os.environ.get("FIRESTORE_EMULATOR_HOST"), "run through scripts/with-firestore.sh"
redis_host, redis_port = os.environ["REDIS_TEST_ADDR"].rsplit(":", 1)
# No ambient Google credentials: a client that missed the emulator fails instead of reaching
# a real project. ENCRYPTION_SECRET is backend/test.sh's fixture value.
NO_ADC = Path(tempfile.mkdtemp(prefix="devkey-vectors-no-adc-"))
(NO_ADC / "adc.json").write_text('{"type": "devkey_vectors_have_no_google_credentials"}')
os.environ.update(
    {
        "REDIS_DB_HOST": redis_host,
        "REDIS_DB_PORT": redis_port,
        "REDIS_DB_PASSWORD": os.environ.get("REDIS_TEST_PASSWORD", ""),
        "GOOGLE_CLOUD_PROJECT": "demo-devkey-vectors",
        "GOOGLE_APPLICATION_CREDENTIALS": str(NO_ADC / "adc.json"),
        "CLOUDSDK_CONFIG": str(NO_ADC),
        "ENCRYPTION_SECRET": "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
    }
)
for name in ("FIRESTORE_DATABASE_ID", "DIRECTORY_ROUTING_MODE", "ACCOUNT_CUTOVER_ENFORCEMENT", "LADDER_V1_MCP_DAILY_CAPS_ENABLED"):
    os.environ.pop(name, None)
sys.path.insert(0, str(REPO / "backend"))

import redis  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.api_core.exceptions import ServiceUnavailable  # noqa: E402
from google.cloud.firestore_v1.document import DocumentReference  # noqa: E402

import database.api_key_cache as api_key_cache  # noqa: E402
import database.dev_api_key as dev_api_key  # noqa: E402
import database.redis_db as redis_db  # noqa: E402
import dependencies  # noqa: E402
from database._client import get_firestore_client  # noqa: E402

app = FastAPI()


@app.get("/v1/dev/user/goals")
def probe(auth: dependencies.ApiKeyAuth = Depends(dependencies.get_api_key_auth)):
    return {"uid": auth.uid, "scopes": auth.scopes, "key_id": auth.key_id}


CLIENT = TestClient(app, raise_server_exceptions=False)
# The Python the vectors depend on; the run refuses if any differs from origin/main.
AUTH_PATH = [
    "backend/dependencies.py",
    "backend/database/dev_api_key.py",
    "backend/database/api_key_cache.py",
    "backend/database/api_key_metadata.py",
    "backend/database/redis_db.py",
    "backend/database/account_deletion_marker.py",
    "backend/database/account_deletion_policy.py",
    "backend/utils/api_key_families.py",
    "backend/utils/dev_api_keys.py",
    "backend/utils/scopes.py",
    "backend/utils/other/endpoints.py",
]
REAL_REDIS = redis_db.r
PYTHON_ENTRY = '{"user_id": "<uid>", "scopes": ["goals:read"], "key_id": "<key>", "app_id": "developer_api", "auth_context_version": 1}'
GO_ENTRY = '{"user_id":"<uid>","scopes":["goals:read"],"key_id":"<key>","app_id":"developer_api","auth_context_version":1}'

# name, key document fields beyond user_id and hashed_key (None: no document), Redis state,
# deletion marker status, fault, uid override, Authorization override.
CASES = [
    ("cold-miss", {"scopes": ["goals:read"]}, {}, None, "", None, None),
    ("scopes-missing", {}, {}, None, "", None, None),
    ("scopes-null", {"scopes": None}, {}, None, "", None, None),
    ("scopes-non-list", {"scopes": "profile:read"}, {}, None, "", None, None),
    ("scopes-unknown-duplicate", {"scopes": ["goals:read", "unknown", "memories:read", "goals:read"]}, {}, None, "", None, None),
    ("python-entry-hit", {"scopes": ["goals:read"]}, {"entry": PYTHON_ENTRY}, None, "", None, None),
    ("go-entry-hit", {"scopes": ["goals:read"]}, {"entry": GO_ENTRY}, None, "", None, None),
    ("unknown-key", None, {}, None, "", None, None),
    ("revoked-entry-present", {"scopes": ["goals:read"]}, {"marker": "1", "entry": PYTHON_ENTRY}, None, "", None, None),
    ("revoked-no-entry", {"scopes": ["goals:read"]}, {"marker": "1"}, None, "", None, None),
    ("marker-empty-unreadable", {"scopes": ["goals:read"]}, {"marker": ""}, None, "", None, None),
    ("deleting-owner-miss", {"scopes": ["goals:read"]}, {}, "pending", "", None, None),
    ("deleting-owner-hit", {"scopes": ["goals:read"]}, {"entry": PYTHON_ENTRY}, "pending_deletion", "", None, None),
    ("redis-down", {"scopes": ["goals:read"]}, {}, None, "redis_down", None, None),
    ("redis-down-unknown-key", None, {}, None, "redis_down", None, None),
    ("redis-fill-error", {"scopes": ["goals:read"]}, {}, None, "redis_fill", None, None),
    ("firestore-lookup-error", {"scopes": ["goals:read"]}, {}, None, "firestore_lookup", None, None),
    ("firestore-stamp-error", {"scopes": ["goals:read"]}, {}, None, "firestore_stamp", None, None),
    ("entry-not-json", {"scopes": ["goals:read"]}, {"entry": "not json"}, None, "", None, None),
    ("entry-json-list", {"scopes": ["goals:read"]}, {"entry": "[1, 2]"}, None, "", None, None),
    ("entry-json-null", {"scopes": ["goals:read"]}, {"entry": "null"}, None, "", None, None),
    ("entry-empty-object", {"scopes": ["goals:read"]}, {"entry": "{}"}, None, "", None, None),
    ("entry-wrong-version", {"scopes": ["goals:read"]},
     {"entry": PYTHON_ENTRY.replace('"auth_context_version": 1', '"auth_context_version": 2')}, None, "", None, None),
    ("uid-not-a-document-id", {"scopes": ["goals:read"]}, {}, None, "", "uid-vec/slash", None),
    ("uid-padded", {"scopes": ["goals:read"]}, {}, None, "", " uid-vec-padded", None),
    ("malformed-key", None, {}, None, "", None, "Bearer omi_dev_0123...cdef"),
    ("mcp-key", None, {}, None, "", None, "Bearer omi_mcp_" + "0" * 32),
    ("missing-bearer", None, {}, None, "", None, "Token abc"),
]


def closed_port_client():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return redis.Redis(host="127.0.0.1", port=port, socket_connect_timeout=0.2, socket_timeout=0.2)


class FillRefused:
    """The real client, except that EVAL (the fill) fails as a dropped connection would."""

    def __init__(self, client):
        self._client = client

    def eval(self, *args, **kwargs):
        raise redis.exceptions.ConnectionError("Connection refused")

    def __getattr__(self, name):
        return getattr(self._client, name)


class LookupUnavailable:
    def collection(self, *_args, **_kwargs):
        return self

    def where(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def stream(self, *_args, **_kwargs):
        raise ServiceUnavailable("emulated outage")


def set_redis(client):
    redis_db.r = client
    api_key_cache._redis = lambda: client


def record(index, name, doc_fields, redis_state, deletion, fault, uid_override, header):
    secret = hashlib.sha256(name.encode()).hexdigest()[:32]
    hashed = hashlib.sha256(secret.encode()).hexdigest()
    uid = uid_override or f"uid-vec-{index:02d}"
    key_id = f"key-vec-{index:02d}"
    db = get_firestore_client()
    marker_key, entry_key = f"api_key:revoked:dev:{hashed}", f"dev_api_key:{hashed}"
    REAL_REDIS.delete(marker_key, entry_key)
    given = {"redis": {}, "deletion": deletion, "fault": fault, "key_doc": None, "key_id": key_id}
    if doc_fields is not None:
        fields = {"user_id": uid, "hashed_key": hashed, "name": "vector fixture", **doc_fields}
        db.collection("dev_api_keys").document(key_id).set(fields)
        given["key_doc"] = {k: v for k, v in fields.items() if k != "hashed_key"}
    if deletion:
        db.collection("account_deletions").document(uid).set({"wipe_status": deletion})
    for slot, redis_key in (("marker", marker_key), ("entry", entry_key)):
        if slot in redis_state:
            value = redis_state[slot].replace("<uid>", uid).replace("<key>", key_id)
            REAL_REDIS.set(redis_key, value)
            given["redis"][slot] = value

    original_db, original_update = dev_api_key._db, DocumentReference.update
    if fault == "redis_down":
        set_redis(closed_port_client())
    elif fault == "redis_fill":
        set_redis(FillRefused(REAL_REDIS))
    elif fault == "firestore_lookup":
        dev_api_key._db = lambda: LookupUnavailable()
    elif fault == "firestore_stamp":

        def unavailable(*_args, **_kwargs):
            raise ServiceUnavailable("emulated outage")

        DocumentReference.update = unavailable
    try:
        response = CLIENT.get("/v1/dev/user/goals", headers={"Authorization": header or f"Bearer omi_dev_{secret}"})
    finally:
        set_redis(REAL_REDIS)
        dev_api_key._db, DocumentReference.update = original_db, original_update

    media = response.headers.get("content-type", "")
    body = response.json() if media.startswith("application/json") else response.text
    after = db.collection("dev_api_keys").document(key_id).get()
    written = sorted(set(after.to_dict() or {}) - set((given["key_doc"] or {})) - {"hashed_key"})
    entry_after = REAL_REDIS.get(entry_key)
    return {
        "name": name,
        "secret": secret,
        "authorization": header or "",
        "uid": uid,
        "given": given,
        "then": {
            "status": response.status_code,
            "content_type": media,
            "body": body,
            "entry_after": entry_after.decode() if entry_after is not None else None,
            "fields_written": written,
        },
    }


def main():
    if subprocess.run(["git", "-C", str(REPO), "diff", "--quiet", "origin/main", "--", *AUTH_PATH]).returncode:
        sys.exit("the key-check Python differs from origin/main: rebase, then record")
    commit = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "origin/main"], check=True, capture_output=True, text=True
    ).stdout.strip()
    cases = [record(i, *case) for i, case in enumerate(CASES)]
    OUT.write_text(
        json.dumps({"python_commit": commit, "generator": Path(__file__).name, "cases": cases}, indent=2) + "\n"
    )
    for case in cases:
        print(case["then"]["status"], case["name"])


if __name__ == "__main__":
    main()
