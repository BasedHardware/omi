from datetime import datetime, timezone
import logging

from google.api_core.exceptions import NotFound
from google.cloud import firestore
import pytest

from config.mcp_scopes import MCP_READ_ONLY_API_KEY_SCOPES
import database.mcp_api_key as mcp_api_key_db
import database.api_key_cache as api_key_cache
from database.api_key_metadata import ApiKeyCacheReadMode, ApiKeyCacheReadResult, ApiKeyValidationError
from tests.unit.fixtures.api_key_revocation_fakes import AtomicKeyBatch, RedisStore
import scripts.backfill_mcp_key_full_access as backfill_mcp_keys


@pytest.fixture(autouse=True)
def _local_revocation_store(monkeypatch):
    store = RedisStore()
    monkeypatch.setattr(api_key_cache, "_redis", lambda: store)
    return store


class _DocSnapshot:
    def __init__(self, reference, data=None):
        self.reference = reference
        self.id = reference.id
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data or {})


def _deep_merge(target, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value


class _DocReference:
    def __init__(self, collection, doc_id):
        self._collection = collection
        self.id = doc_id

    def collection(self, name):
        return self._collection._db.collection(f"{self._collection.name}/{self.id}/{name}")

    # ``**_read_options`` mirrors the real Firestore signature: reads on the MCP
    # auth path pass retry/timeout to bound their deadline (database/mcp_auth_read.py).
    def get(self, **_read_options):
        return _DocSnapshot(self, self._collection._docs.get(self.id))

    def set(self, data, merge=False):
        self._collection.set_count += 1
        if merge:
            existing = self._collection._docs.setdefault(self.id, {})
            _deep_merge(existing, dict(data))
            return
        self._collection._docs[self.id] = dict(data)

    def update(self, data):
        from google.cloud.firestore_v1 import _helpers
        from google.cloud.firestore_v1.field_path import FieldPath

        self._collection.update_count += 1
        self._collection.update_calls.append((self.id, dict(data)))
        if self.id not in self._collection._docs:
            raise NotFound("update requires an existing document")
        _helpers.DocumentExtractorForUpdate(data)
        doc = self._collection._docs[self.id]
        for key, value in data.items():
            parts = FieldPath.from_api_repr(key).parts
            target = doc
            if value is firestore.DELETE_FIELD:
                for part in parts[:-1]:
                    target = target.get(part) if isinstance(target, dict) else None
                if isinstance(target, dict):
                    target.pop(parts[-1], None)
            else:
                for part in parts[:-1]:
                    target = target.setdefault(part, {})
                target[parts[-1]] = value

    def delete(self):
        self._collection._docs.pop(self.id, None)


class _Query:
    def __init__(self, collection, field, expected):
        self._collection = collection
        self._field = field
        self._expected = expected
        self._limit = None

    def limit(self, limit):
        self._limit = limit
        return self

    def stream(self, **_read_options):
        matches = [
            _DocSnapshot(_DocReference(self._collection, doc_id), data)
            for doc_id, data in self._collection._docs.items()
            if data.get(self._field) == self._expected
        ]
        return matches[: self._limit] if self._limit is not None else matches


class _Collection:
    def __init__(self, db, name):
        self._db = db
        self.name = name
        self._docs = {}
        self.set_count = 0
        self.update_count = 0
        self.update_calls = []

    def document(self, doc_id):
        return _DocReference(self, doc_id)

    def where(self, field, op, expected):
        assert op == "=="
        return _Query(self, field, expected)


class _DB:
    def batch(self):
        return AtomicKeyBatch()

    def __init__(self):
        self._collections = {}

    def collection(self, name):
        self._collections.setdefault(name, _Collection(self, name))
        return self._collections[name]


class _Redis:
    def __init__(self):
        self.auth_context = None
        self.cached = []

    def read_cached_mcp_api_key_auth_context(self, _hashed_key):
        if self.auth_context is None:
            return ApiKeyCacheReadResult(mode=ApiKeyCacheReadMode.MISS)
        return ApiKeyCacheReadResult(mode=ApiKeyCacheReadMode.HIT, data=self.auth_context)

    def cache_mcp_api_key_auth_context(
        self,
        hashed_key,
        user_id,
        scopes,
        key_id=None,
        app_id=None,
        memory_grant_seeded=True,
        auth_context_version=mcp_api_key_db.MCP_API_KEY_AUTH_CONTEXT_VERSION,
        agent=None,
    ):
        self.auth_context = {
            "user_id": user_id,
            "scopes": scopes,
            "key_id": key_id,
            "app_id": app_id,
            "memory_grant_seeded": memory_grant_seeded,
            "auth_context_version": auth_context_version,
            "agent": agent,
        }
        self.cached.append({"hashed_key": hashed_key, **self.auth_context})
        return True

    def delete_cached_mcp_api_key_strict(self, _hashed_key):
        self.auth_context = None
        return True

    def claim_mcp_key_first_use(self, key_id, ttl=None):
        claimed = getattr(self, "_first_use_claims", set())
        self._first_use_claims = claimed
        if key_id in claimed:
            return False
        claimed.add(key_id)
        return True


def _grant_for(db, uid, key_id, app_id=mcp_api_key_db.MCP_DEFAULT_APP_ID):
    doc = (
        db.collection("users")
        .document(uid)
        .collection(mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION)
        .document(mcp_api_key_db.MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
        .get()
        .to_dict()
    )
    return doc["grants"]["mcp"]["apps"][app_id]["keys"][key_id]


def test_create_mcp_key_persists_full_access_identity_and_memory_grant(monkeypatch):
    db = _DB()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(
        mcp_api_key_db, "generate_api_key", lambda: ("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "hashed", "omi_mcp")
    )
    monkeypatch.setattr(mcp_api_key_db.uuid, "uuid4", lambda: "key-1")

    with pytest.raises(ApiKeyValidationError, match="Invalid MCP API key app_id"):
        mcp_api_key_db.create_mcp_key("user-1", "Agent", app_id="../invalid app")
    assert db.collection("mcp_api_keys")._docs == {}

    raw_key, key = mcp_api_key_db.create_mcp_key("user-1", "Agent")

    key_doc = db.collection("mcp_api_keys").document("key-1").get().to_dict()
    assert raw_key == "omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    assert key.app_id == mcp_api_key_db.MCP_DEFAULT_APP_ID
    assert "memories.write" in key.scopes
    assert key_doc["app_id"] == mcp_api_key_db.MCP_DEFAULT_APP_ID
    assert "memories.write" in key_doc["scopes"]

    grant = _grant_for(db, "user-1", "key-1")
    assert grant == {
        "enabled": True,
        "scopes": ["memories.read", "memories.write"],
        "default_read": True,
        "archive_read": False,
        "write": True,
    }


def test_legacy_mcp_key_auth_repairs_identity_scopes_and_memory_grant(monkeypatch):
    db = _DB()
    db.collection("mcp_api_keys").document("legacy-key").set(
        {
            "id": "legacy-key",
            "user_id": "user-1",
            "name": "Legacy",
            "hashed_key": "hashed",
            "key_prefix": "omi_mcp",
            "created_at": datetime.utcnow(),
            "last_used_at": None,
            "scopes": ["memories.read"],
        }
    )
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed")

    auth = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")

    assert auth["user_id"] == "user-1"
    assert auth["key_id"] == "legacy-key"
    assert auth["app_id"] == mcp_api_key_db.MCP_DEFAULT_APP_ID
    assert "memories.write" in auth["scopes"]

    repaired = db.collection("mcp_api_keys").document("legacy-key").get().to_dict()
    assert repaired["app_id"] == mcp_api_key_db.MCP_DEFAULT_APP_ID
    assert "memories.write" in repaired["scopes"]
    assert repaired["last_used_at"] is not None

    grant = _grant_for(db, "user-1", "legacy-key")
    assert grant["default_read"] is True
    assert grant["write"] is True
    assert "memories.write" in grant["scopes"]
    assert redis.cached[0]["app_id"] == mcp_api_key_db.MCP_DEFAULT_APP_ID


def test_first_key_auth_reports_agent_and_first_use_then_cache_keeps_agent(monkeypatch):
    db = _DB()
    created_at = datetime(2026, 12, 5, tzinfo=timezone.utc)
    db.collection("mcp_api_keys").document("muse-key").set(
        {
            "id": "muse-key",
            "user_id": "user-1",
            "name": "Muse (Omi app)",
            "hashed_key": "hashed",
            "key_prefix": "omi_mcp",
            "created_at": created_at,
            "last_used_at": None,
            "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
            "scopes": ["memories.read"],
        }
    )
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed")

    first = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert first["agent"] == "muse"
    assert first["first_use"] is True
    assert first["key_created_at"] == created_at
    assert redis.cached[0]["agent"] == "muse"

    redis.auth_context = None  # force the Firestore path again: last_used_at is now set
    second = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert second["first_use"] is False


def test_concurrent_first_auths_report_first_use_once(monkeypatch):
    db = _DB()
    db.collection("mcp_api_keys").document("new-key").set(
        {
            "id": "new-key",
            "user_id": "user-1",
            "name": "Codex (Omi app)",
            "hashed_key": "hashed",
            "key_prefix": "omi_mcp",
            "created_at": datetime(2026, 12, 5, tzinfo=timezone.utc),
            "last_used_at": None,
            "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
            "scopes": ["memories.read"],
        }
    )
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed")
    # A second request that read the key before the first one stamped last_used_at.
    redis.claim_mcp_key_first_use("new-key")

    result = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert result["agent"] == "codex"
    assert result["first_use"] is False


def test_stale_cached_mcp_key_auth_repairs_once_and_rewrites_cache(monkeypatch):
    db = _DB()
    db.collection("mcp_api_keys").document("cached-key").set(
        {
            "id": "cached-key",
            "user_id": "user-1",
            "hashed_key": "hashed",
            "scopes": ["memories.read"],
        }
    )
    redis = _Redis()
    redis.auth_context = {
        "user_id": "user-1",
        "scopes": ["memories.read"],
        "key_id": "cached-key",
        "app_id": None,
    }
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed")

    auth = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")

    assert auth["app_id"] == mcp_api_key_db.MCP_DEFAULT_APP_ID
    assert "memories.write" in auth["scopes"]
    grant = _grant_for(db, "user-1", "cached-key")
    assert grant["write"] is True
    assert redis.cached[0]["scopes"] == auth["scopes"]
    assert redis.cached[0]["auth_context_version"] == mcp_api_key_db.MCP_API_KEY_AUTH_CONTEXT_VERSION


def test_fresh_cached_mcp_key_auth_does_not_write_firestore(monkeypatch):
    db = _DB()
    redis = _Redis()
    redis.auth_context = {
        "user_id": "user-1",
        "scopes": mcp_api_key_db.MCP_FULL_ACCESS_SCOPES,
        "key_id": "cached-key",
        "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
        "memory_grant_seeded": True,
        "auth_context_version": mcp_api_key_db.MCP_API_KEY_AUTH_CONTEXT_VERSION,
    }
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed")

    auth = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")

    assert auth["user_id"] == "user-1"
    assert db.collection("mcp_api_keys").update_count == 0
    grant_collection = db.collection(f"users/user-1/{mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION}")
    assert grant_collection.set_count == 0


def test_delete_mcp_key_removes_memory_grant(monkeypatch):
    from google.cloud.firestore_v1 import _helpers

    revoked_key_id = "0f6a4d1c-9b2e-4a77-8c31-2f5c9a8d7e10"
    sibling_key_id = "9a4b7c2e-5d1f-4e88-9b02-1c3d5e7f8a90"
    db = _DB()
    for key_id, key_hash in ((revoked_key_id, "a" * 64), (sibling_key_id, "b" * 64)):
        db.collection("mcp_api_keys").document(key_id).set(
            {
                "id": key_id,
                "user_id": "user-1",
                "hashed_key": key_hash,
                "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
            }
        )
        mcp_api_key_db._seed_mcp_memory_grant("user-1", key_id, firestore_client=db)
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)

    mcp_api_key_db.delete_mcp_key("user-1", revoked_key_id)

    assert db.collection("mcp_api_keys").document(revoked_key_id).get().exists is False
    assert db.collection("mcp_api_keys").document(sibling_key_id).get().exists is True
    grant_collection = db.collection(f"users/user-1/{mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION}")
    _doc_id, fields = grant_collection.update_calls[-1]
    expected_path = f"grants.mcp.apps.`{mcp_api_key_db.MCP_DEFAULT_APP_ID}`.keys.`{revoked_key_id}`"
    assert expected_path in fields
    assert fields[expected_path] is firestore.DELETE_FIELD
    extractor = _helpers.DocumentExtractorForUpdate(fields)
    assert [p.to_api_repr() for p in extractor.top_level_paths] == list(fields)

    grants_doc = (
        db.collection("users")
        .document("user-1")
        .collection(mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION)
        .document(mcp_api_key_db.MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
        .get()
        .to_dict()
    )
    keys = grants_doc["grants"]["mcp"]["apps"][mcp_api_key_db.MCP_DEFAULT_APP_ID]["keys"]
    assert revoked_key_id not in keys
    assert sibling_key_id in keys
    assert keys[sibling_key_id]["enabled"] is True


def test_delete_mcp_key_handles_missing_grant_document(monkeypatch, caplog):
    key_id = "0f6a4d1c-9b2e-4a77-8c31-2f5c9a8d7e10"
    db = _DB()
    db.collection("mcp_api_keys").document(key_id).set(
        {
            "id": key_id,
            "user_id": "user-1",
            "hashed_key": "a" * 64,
            "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
        }
    )
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)

    with caplog.at_level(logging.WARNING, logger=mcp_api_key_db.logger.name):
        mcp_api_key_db.delete_mcp_key("user-1", key_id)

    assert db.collection("mcp_api_keys").document(key_id).get().exists is False
    assert "Failed to delete MCP memory grant" not in caplog.text


def test_delete_mcp_key_keeps_revocation_effective_when_grant_cleanup_needs_retry(monkeypatch, caplog):
    revoked_key_id = "0f6a4d1c-9b2e-4a77-8c31-2f5c9a8d7e10"
    sibling_key_id = "9a4b7c2e-5d1f-4e88-9b02-1c3d5e7f8a90"
    secret = "a" * 32
    raw_key = f"omi_mcp_{secret}"
    hashed = mcp_api_key_db.hash_api_key(secret)

    db = _DB()
    for key_id, key_hash in ((revoked_key_id, hashed), (sibling_key_id, "b" * 64)):
        db.collection("mcp_api_keys").document(key_id).set(
            {
                "id": key_id,
                "user_id": "user-1",
                "hashed_key": key_hash,
                "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
                "scopes": list(mcp_api_key_db.MCP_FULL_ACCESS_SCOPES),
            }
        )
        mcp_api_key_db._seed_mcp_memory_grant("user-1", key_id, firestore_client=db)

    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)

    # Populate cache before revoke so we verify cache invalidation + Firestore deletion both hold.
    assert mcp_api_key_db.get_api_key_auth_result(raw_key).context is not None
    assert redis.auth_context is not None

    original_update = _DocReference.update
    failed_once = {"done": False}

    def flaky_grant_update(self, data):
        if self.id == mcp_api_key_db.MCP_APP_KEY_MEMORY_GRANTS_DOC_ID and not failed_once["done"]:
            failed_once["done"] = True
            raise RuntimeError("transient firestore error")
        return original_update(self, data)

    monkeypatch.setattr(_DocReference, "update", flaky_grant_update)

    with caplog.at_level(logging.WARNING, logger=mcp_api_key_db.logger.name):
        mcp_api_key_db.delete_mcp_key("user-1", revoked_key_id)

    assert redis.auth_context is None
    assert db.collection("mcp_api_keys").document(revoked_key_id).get().exists is False
    assert mcp_api_key_db.get_api_key_auth_result(raw_key).context is None
    assert "Failed to delete MCP memory grant" in caplog.text

    mcp_api_key_db._delete_mcp_memory_grant(
        "user-1",
        revoked_key_id,
        mcp_api_key_db.MCP_DEFAULT_APP_ID,
        firestore_client=db,
    )
    grants_doc = (
        db.collection("users")
        .document("user-1")
        .collection(mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION)
        .document(mcp_api_key_db.MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
        .get()
        .to_dict()
    )
    keys = grants_doc["grants"]["mcp"]["apps"][mcp_api_key_db.MCP_DEFAULT_APP_ID]["keys"]
    assert revoked_key_id not in keys
    assert sibling_key_id in keys


def test_fake_update_rejects_unescaped_mcp_default_app_field_path():
    db = _DB()
    key_id = "0f6a4d1c-9b2e-4a77-8c31-2f5c9a8d7e10"
    mcp_api_key_db._seed_mcp_memory_grant("user-1", key_id, firestore_client=db)
    grant_ref = (
        db.collection("users")
        .document("user-1")
        .collection(mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION)
        .document(mcp_api_key_db.MCP_APP_KEY_MEMORY_GRANTS_DOC_ID)
    )
    with pytest.raises(ValueError):
        grant_ref.update({f"grants.mcp.apps.{mcp_api_key_db.MCP_DEFAULT_APP_ID}.keys.{key_id}": firestore.DELETE_FIELD})


def test_backfill_normalized_scopes_treats_invalid_scope_shape_as_empty():
    scopes = backfill_mcp_keys._normalized_scopes("memories.read")

    assert "m" not in scopes
    assert set(mcp_api_key_db.MCP_FULL_ACCESS_SCOPES).issubset(set(scopes))


def test_backfill_grant_check_requires_all_memory_grant_scopes():
    assert (
        backfill_mcp_keys._grant_ok(
            {
                "enabled": True,
                "write": True,
                "default_read": True,
                "scopes": ["memories.write"],
            }
        )
        is False
    )
    assert (
        backfill_mcp_keys._grant_ok(
            {
                "enabled": True,
                "write": True,
                "default_read": True,
                "scopes": mcp_api_key_db.MCP_MEMORY_GRANT_SCOPES,
            }
        )
        is True
    )


def test_create_mcp_key_with_explicit_readonly_scopes_stays_narrowed_through_create_and_auth(monkeypatch):
    db = _DB()
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(
        mcp_api_key_db, "generate_api_key", lambda: ("omi_mcp_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "hashed-ro", "omi_mcp")
    )
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed-ro")
    monkeypatch.setattr(mcp_api_key_db.uuid, "uuid4", lambda: "readonly-key")

    requested = ["memories.read", "conversations.read", "action_items.read", "goals.read"]
    raw_key, key = mcp_api_key_db.create_mcp_key("user-1", "Muse (Omi app)", scopes=requested)

    expected_scopes = ["action_items.read", "conversations.read", "goals.read", "memories.read"]
    assert raw_key == "omi_mcp_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    assert key.scopes == expected_scopes
    for forbidden in ("memories.write", "action_items.write", "screen_activity.read", "people.read", "people.rename"):
        assert forbidden not in key.scopes

    key_doc = db.collection("mcp_api_keys").document("readonly-key").get().to_dict()
    assert key_doc["scopes"] == expected_scopes
    assert key_doc.get("explicit_scopes") is True

    grant = _grant_for(db, "user-1", "readonly-key")
    assert grant == {
        "enabled": True,
        "scopes": ["memories.read"],
        "default_read": True,
        "archive_read": False,
        "write": False,
    }

    # First auth (cache miss -> Firestore lookup + repair check) must keep narrowed scopes and read-only grant.
    auth_miss = mcp_api_key_db.get_user_and_scopes_by_api_key(raw_key)
    assert auth_miss is not None
    assert auth_miss["scopes"] == expected_scopes
    assert db.collection("mcp_api_keys").document("readonly-key").get().to_dict()["scopes"] == expected_scopes
    assert _grant_for(db, "user-1", "readonly-key")["write"] is False
    assert _grant_for(db, "user-1", "readonly-key")["scopes"] == ["memories.read"]

    # Second auth (Redis cache hit) must also keep narrowed scopes without widening or falling back.
    updates_before_cache_hit = db.collection("mcp_api_keys").update_count
    auth_hit = mcp_api_key_db.get_user_and_scopes_by_api_key(raw_key)
    assert auth_hit is not None
    assert auth_hit["scopes"] == expected_scopes
    assert db.collection("mcp_api_keys").update_count == updates_before_cache_hit

    # Listing keys for user must also project the narrowed scope set without reporting a repair.
    listed, repairs = mcp_api_key_db.get_mcp_keys_for_user_with_repair_info("user-1")
    assert len(listed) == 1
    assert listed[0].scopes == expected_scopes
    assert mcp_api_key_db.ApiKeyMetadataRepair.SCOPES not in repairs


def test_create_mcp_key_rejects_empty_or_unknown_explicit_scopes(monkeypatch):
    db = _DB()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    for invalid_scopes in ([], ["unknown.scope"], ["memories.read", "people.delete"]):
        with pytest.raises(ApiKeyValidationError, match="Invalid MCP API key scopes"):
            mcp_api_key_db.create_mcp_key("user-1", "Agent", scopes=invalid_scopes)
    assert db.collection("mcp_api_keys")._docs == {}


def test_explicit_narrowed_key_repairs_memory_grant_without_widening_to_write(monkeypatch):
    db = _DB()
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed-narrow")

    db.collection("mcp_api_keys").document("narrow-key").set(
        {
            "id": "narrow-key",
            "user_id": "user-1",
            "name": "Narrow",
            "hashed_key": "hashed-narrow",
            "key_prefix": "omi_mcp_1234...5678",
            "created_at": datetime.utcnow(),
            "last_used_at": None,
            "app_id": mcp_api_key_db.MCP_DEFAULT_APP_ID,
            "scopes": ["memories.read", "conversations.read"],
            "explicit_scopes": True,
        }
    )

    auth_result = mcp_api_key_db.get_api_key_auth_result("omi_mcp_cccccccccccccccccccccccccccccccc")
    assert auth_result.context is not None
    assert auth_result.context["scopes"] == ["conversations.read", "memories.read"]
    assert mcp_api_key_db.ApiKeyAuthRepair.SCOPES not in auth_result.repairs
    assert mcp_api_key_db.ApiKeyAuthRepair.MEMORY_GRANT in auth_result.repairs

    grant = _grant_for(db, "user-1", "narrow-key")
    assert grant == {
        "enabled": True,
        "scopes": ["memories.read"],
        "default_read": True,
        "archive_read": False,
        "write": False,
    }


def test_explicit_key_without_memory_scopes_does_not_seed_memory_grant(monkeypatch):
    db = _DB()
    redis = _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(
        mcp_api_key_db,
        "generate_api_key",
        lambda: ("omi_mcp_dddddddddddddddddddddddddddddddd", "hashed-conv", "omi_mcp"),
    )
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _secret: "hashed-conv")
    monkeypatch.setattr(mcp_api_key_db.uuid, "uuid4", lambda: "conv-only-key")

    raw_key, key = mcp_api_key_db.create_mcp_key("user-1", "Conv only", scopes=["conversations.read"])
    assert key.scopes == ["conversations.read"]
    grant_collection = db.collection(f"users/user-1/{mcp_api_key_db.MCP_MEMORY_CONTROL_COLLECTION}")
    assert grant_collection.set_count == 0

    auth_result = mcp_api_key_db.get_api_key_auth_result(raw_key)
    assert auth_result.context is not None
    assert auth_result.context["scopes"] == ["conversations.read"]
    assert grant_collection.set_count == 0


def test_only_legacy_connector_keys_upgrade_from_stale_cache(monkeypatch):
    db, redis = _DB(), _Redis()
    monkeypatch.setattr(mcp_api_key_db, "get_firestore_client", lambda: db)
    monkeypatch.setattr(mcp_api_key_db, "redis_db", redis)
    monkeypatch.setattr(mcp_api_key_db, "hash_api_key", lambda _: "hashed")
    preset = sorted(mcp_api_key_db.LEGACY_READ_SCOPES)
    old = datetime(2026, 12, 13, 23, 59, tzinfo=timezone.utc)
    doc = db.collection("mcp_api_keys").document("old")
    for created, scopes, expected in [
        (old, preset, sorted(MCP_READ_ONLY_API_KEY_SCOPES)),
        (datetime(2026, 12, 14, tzinfo=timezone.utc), preset, preset),
        (None, preset, preset),
        (old, ["memories.read"], ["memories.read"]),
        (old, preset + ["memories.write"], sorted(preset + ["memories.write"])),
        (old, preset + ["invalid"], preset),
    ]:
        doc.set(
            {
                "id": "old",
                "user_id": "user-1",
                "hashed_key": "hashed",
                "created_at": created,
                "explicit_scopes": True,
                "scopes": scopes,
            }
        )
        redis.cache_mcp_api_key_auth_context(
            "hashed", "user-1", preset, key_id="old", app_id="mcp-api", auth_context_version=3
        )
        for _ in range(2):
            auth = mcp_api_key_db.get_user_and_scopes_by_api_key("omi_mcp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
            assert auth["scopes"] == expected
        assert "people.cleanup" not in auth["scopes"]
        if created == old and scopes == preset:
            keys, repairs = mcp_api_key_db.get_mcp_keys_for_user_with_repair_info("user-1")
            assert keys[0].scopes == expected and mcp_api_key_db.ApiKeyMetadataRepair.SCOPES not in repairs
        if scopes == preset:
            assert doc.get().to_dict()["scopes"] == preset
