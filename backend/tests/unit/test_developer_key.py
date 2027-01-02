"""Hermetic credential introspection contract tests."""

import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from scripts import export_openapi


@pytest.fixture
def boundary(monkeypatch):
    """Hermetic dependency boundary with full teardown.

    install_hermetic_dependency_patches() reassigns attributes on real
    modules (dotenv, google.auth, firebase_admin, google.cloud clients,
    redis client constructors). Pre-registering every patched target with
    monkeypatch snapshots the originals first, so pytest's fixture teardown
    restores them even though the installer assigns the attributes directly.
    Without this, the patches leak into the rest of the session's files.
    """
    import dotenv
    import firebase_admin
    import google.auth
    from google.cloud import firestore as firestore_client
    from google.cloud import storage as storage_client
    import redis as redis_pkg

    # Snapshot the exact attributes the installer overwrites, including the
    # dunder inits it swaps on the redis client classes.
    monkeypatch.setattr(dotenv, "load_dotenv", dotenv.load_dotenv)
    monkeypatch.setattr(dotenv, "dotenv_values", dotenv.dotenv_values)
    monkeypatch.setattr(google.auth, "default", google.auth.default)
    monkeypatch.setattr(firestore_client.Client, "__init__", firestore_client.Client.__init__)
    monkeypatch.setattr(redis_pkg.Redis, "__init__", redis_pkg.Redis.__init__)
    monkeypatch.setattr(redis_pkg.StrictRedis, "__init__", redis_pkg.StrictRedis.__init__)
    monkeypatch.setattr(redis_pkg.Redis, "from_url", redis_pkg.Redis.from_url)
    monkeypatch.setattr(redis_pkg.StrictRedis, "from_url", redis_pkg.StrictRedis.from_url)
    monkeypatch.setattr(redis_pkg, "from_url", redis_pkg.from_url)
    monkeypatch.setattr(storage_client, "Client", storage_client.Client)
    monkeypatch.setattr(firebase_admin, "initialize_app", firebase_admin.initialize_app)
    monkeypatch.setattr(firebase_admin, "get_app", firebase_admin.get_app)

    original_env = dict(os.environ)
    monkeypatch.syspath_prepend(str(export_openapi.E2E_DIR))
    export_openapi.configure_hermetic_environment()
    attempts: list[str] = []
    try:
        with export_openapi.record_and_block_outbound_network() as attempts:
            export_openapi.install_hermetic_dependency_patches()
            from routers import developer_key
            from utils.other import endpoints

            monkeypatch.setattr(endpoints, "_enforce_rate_limit", lambda *args, **kwargs: None)
            app = FastAPI()
            app.include_router(developer_key.router)
            yield app, developer_key
            # The hermetic-network contract this file advertises: no test in
            # it may attempt an outbound connection.
            assert not attempts, f"hermetic boundary saw outbound attempts: {attempts}"
    finally:
        os.environ.clear()
        os.environ.update(original_env)


@pytest.mark.parametrize("scopes", [["goals:write"], [], None])
def test_only_calling_key_metadata_is_returned(boundary, monkeypatch, scopes):
    app, module = boundary
    app.dependency_overrides[module.get_api_key_auth] = lambda: module.ApiKeyAuth(
        uid="owner", scopes=scopes, app_id="developer_api", key_id="calling-key"
    )
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    calls = []
    raw = {
        "user_id": "owner",
        "name": "Narrow key",
        "key_prefix": "omi_dev_123456",
        "created_at": now,
        "hashed_key": "private-hash",
        "content": "private-content",
        "scopes": scopes,
    }
    snapshot = SimpleNamespace(id="calling-key", exists=True, to_dict=lambda: raw)

    class FakeStore:
        def collection(self, name):
            calls.append(name)
            return self

        def document(self, key_id):
            calls.append(key_id)
            return self

        def get(self):
            return snapshot

    monkeypatch.setattr(module, "get_firestore_client", lambda: FakeStore())
    response = TestClient(app).get("/v1/dev/key")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "id",
        "name",
        "key_prefix",
        "scopes",
        "created_at",
        "last_used_at",
    }
    assert payload["id"] == "calling-key"
    assert payload["scopes"] == (module.READ_ONLY_SCOPES if scopes is None else scopes)
    assert "private" not in response.text
    assert calls == ["dev_api_keys", "calling-key"]


def test_invalid_key_is_unauthorized(boundary, monkeypatch):
    app, module = boundary
    import dependencies

    monkeypatch.setattr(
        dependencies.dev_api_key_db,
        "get_api_key_auth_result",
        lambda token: SimpleNamespace(context=None, repairs=frozenset()),
    )
    monkeypatch.setattr(
        module,
        "get_firestore_client",
        lambda: pytest.fail("Unauthorized database read"),
    )
    response = TestClient(app).get("/v1/dev/key", headers={"Authorization": "Bearer omi_dev_" + "a" * 32})
    assert response.status_code == 401
    assert (
        response.json()["detail"] == "Unknown or revoked Developer API key. Check the full secret or create a new key."
    )


def test_rate_limiter_unavailable_does_not_fetch_metadata(boundary, monkeypatch):
    app, module = boundary
    from utils.other import endpoints

    app.dependency_overrides[module.get_api_key_auth] = lambda: module.ApiKeyAuth(
        uid="owner", scopes=[], app_id="developer_api", key_id="calling-key"
    )

    def deny(key, policy, *, fail_closed=False):
        assert key == "app:developer_api:key:calling-key"
        assert policy == "dev:key_read"
        assert fail_closed is True
        raise HTTPException(status_code=503, detail="Rate limiter unavailable")

    monkeypatch.setattr(endpoints, "_enforce_rate_limit", deny)
    monkeypatch.setattr(
        module,
        "get_firestore_client",
        lambda: pytest.fail("Rate-limited database read"),
    )
    assert TestClient(app).get("/v1/dev/key").status_code == 503


@pytest.mark.parametrize("raw", [None, {"user_id": "another-owner"}])
def test_missing_or_wrong_owner_key_is_unauthorized(boundary, monkeypatch, raw):
    app, module = boundary
    app.dependency_overrides[module.get_api_key_auth] = lambda: module.ApiKeyAuth(
        uid="owner", scopes=[], app_id="developer_api", key_id="calling-key"
    )
    snapshot = SimpleNamespace(exists=raw is not None, to_dict=lambda: raw)
    store = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=lambda key: SimpleNamespace(get=lambda: snapshot))
    )
    monkeypatch.setattr(module, "get_firestore_client", lambda: store)
    assert TestClient(app).get("/v1/dev/key").status_code == 401


def test_cache_outage_only_writes_durable_repairs_and_keeps_revocation_fences(monkeypatch):
    from unittest.mock import MagicMock
    from database import dev_api_key as keys

    store = MagicMock()
    doc = MagicMock(id="key")
    data = {"id": "key", "app_id": keys.DEV_API_KEY_APP_ID, "user_id": "owner", "scopes": ["goals:read"]}
    doc.to_dict.return_value = data
    store.collection().where().limit().stream.return_value = [doc]
    monkeypatch.setattr(keys, "_db", lambda: store)
    marker = MagicMock(return_value=None)
    monkeypatch.setattr(keys.api_key_cache, "is_revoked", marker)
    for _ in range(2):
        assert keys._get_api_key_auth_result("hash").context["user_id"] == "owner"
    doc.reference.update.assert_not_called()

    del data["app_id"]
    assert keys._get_api_key_auth_result("hash").context
    doc.reference.update.assert_called_once_with({"app_id": keys.DEV_API_KEY_APP_ID})
    doc.reference.update.side_effect = keys.NotFound("revoked")
    assert keys._get_api_key_auth_result("hash").context is None

    data["app_id"] = keys.DEV_API_KEY_APP_ID
    marker.side_effect = [False, False, True]
    assert keys._get_api_key_auth_result("hash", cache_available=False).context is None
    assert doc.reference.update.call_count == 2


def test_healthy_miss_stamps_once_and_hit_skips_firestore(monkeypatch):
    from unittest.mock import MagicMock
    from database import dev_api_key as keys

    store = MagicMock()
    doc = MagicMock(id="key")
    data = {"id": "key", "app_id": keys.DEV_API_KEY_APP_ID, "user_id": "owner", "scopes": ["goals:read"]}
    doc.to_dict.return_value = data
    store.collection().where().limit().stream.return_value = [doc]
    monkeypatch.setattr(keys, "_db", lambda: store)
    monkeypatch.setattr(keys.api_key_cache, "is_revoked", lambda *args: False)
    monkeypatch.setattr(keys.redis_db, "cache_dev_api_key", lambda *args, **kwargs: True)
    cached = dict(data, key_id="key", auth_context_version=keys.DEV_API_KEY_AUTH_CONTEXT_VERSION)
    reads = iter([None, SimpleNamespace(mode=keys.ApiKeyCacheReadMode.HIT, data=cached), None])
    monkeypatch.setattr(keys.redis_db, "read_cached_dev_api_key_data", lambda key: next(reads))
    for _ in range(2):
        assert keys._get_api_key_auth_result("hash").context["key_id"] == "key"
    doc.reference.update.assert_called_once()
    assert isinstance(doc.reference.update.call_args.args[0]["last_used_at"], datetime)
    doc.reference.update.side_effect = keys.NotFound("revoked")
    assert keys._get_api_key_auth_result("hash").context is None


def test_failed_cache_fill_only_writes_metadata_repairs(monkeypatch):
    from unittest.mock import MagicMock
    from database import dev_api_key as keys

    store = MagicMock()
    doc = MagicMock(id="key")
    data = {"id": "key", "app_id": keys.DEV_API_KEY_APP_ID, "user_id": "owner", "scopes": ["goals:read"]}
    doc.to_dict.return_value = data
    store.collection().where().limit().stream.return_value = [doc]
    monkeypatch.setattr(keys, "_db", lambda: store)
    monkeypatch.setattr(keys.api_key_cache, "is_revoked", lambda *args: False)
    miss = SimpleNamespace(mode=keys.ApiKeyCacheReadMode.MISS)
    monkeypatch.setattr(keys.redis_db, "read_cached_dev_api_key_data", lambda key: miss)
    monkeypatch.setattr(keys.redis_db, "cache_dev_api_key", lambda *args, **kwargs: False)
    for _ in range(2):
        result = keys._get_api_key_auth_result("hash")
        assert result.context["key_id"] == "key"
        assert result.repairs == {keys.ApiKeyAuthRepair.CACHE_WRITE}
    doc.reference.update.assert_not_called()

    del data["app_id"]
    assert keys._get_api_key_auth_result("hash").context
    doc.reference.update.assert_called_once_with({"app_id": keys.DEV_API_KEY_APP_ID})
