"""Hermetic unit tests for transactional read-modify-write in database.users.

Verifies that update_assistant_settings and update_ai_user_profile execute inside
Firestore transactions (using the real google.cloud.firestore_v1.transactional
retry loop), enforce read-before-write ordering, preserve non-clobbering merge
semantics under concurrent partial updates, and invalidate caches only after
commit.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier, Lock
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from google.api_core import retry as api_retry
from google.api_core.exceptions import Aborted, NotFound
from google.cloud.firestore_v1 import FieldFilter, transactional

from testing.import_isolation import load_module_fresh, stub_import_gaps, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)


class _OptimisticSnapshot:
    def __init__(self, data: dict | None):
        self._data = deepcopy(data)
        self.exists = data is not None

    def to_dict(self) -> dict | None:
        return deepcopy(self._data)


class _OptimisticDocumentRef:
    def __init__(self, store: _OptimisticFirestore, path: tuple[str, ...]):
        self._store = store
        self.path = path

    @property
    def id(self) -> str:
        return self.path[-1]

    def get(self, field_paths=None, transaction=None):
        if isinstance(field_paths, _OptimisticTransaction) and transaction is None:
            transaction = field_paths
            field_paths = None
        if transaction is not None:
            return transaction._read(self.path, field_paths=field_paths)
        with self._store._lock:
            row = self._store._rows.get(self.path)
            return _OptimisticSnapshot(_mask_fields(row, field_paths) if row is not None else None)

    def update(self, patch: dict) -> None:
        raise AssertionError("Non-transactional DocumentReference.update() must not be called")


class _OptimisticCollectionRef:
    def __init__(self, store: _OptimisticFirestore, path: tuple[str, ...]):
        self._store = store
        self._path = path

    def document(self, doc_id: str) -> _OptimisticDocumentRef:
        return _OptimisticDocumentRef(self._store, (*self._path, doc_id))


def _mask_fields(data: dict, field_paths) -> dict:
    if not field_paths:
        return data
    masked = {}
    for field in field_paths:
        if field in data:
            masked[field] = data[field]
    return masked


class _OptimisticTransaction:
    def __init__(self, store: _OptimisticFirestore, *, max_attempts: int = 5):
        self._store = store
        self._max_attempts = max_attempts
        self._read_only = False
        self._id: str | None = None
        self._read_versions: dict[tuple[str, ...], int] = {}
        self._pending_updates: list[tuple[tuple[str, ...], dict]] = []
        self._has_written = False

    def _begin(self, retry_id=None):
        self._id = retry_id or "txn-1"
        self._read_versions.clear()
        self._pending_updates.clear()
        self._has_written = False
        self._store.begun_count += 1

    def _clean_up(self):
        self._id = None

    def _rollback(self):
        self._pending_updates.clear()
        self._store.rollback_count += 1

    def _read(self, path: tuple[str, ...], *, field_paths=None) -> _OptimisticSnapshot:
        assert self._id is not None, "Transaction must be begun before reading"
        assert not self._has_written, "Firestore requires all reads before the first write"
        with self._store._lock:
            version = self._store._versions.get(path, 0)
            self._read_versions.setdefault(path, version)
            row = self._store._rows.get(path)
            if row is None:
                return _OptimisticSnapshot(None)
            return _OptimisticSnapshot(_mask_fields(row, field_paths))

    def update(self, ref: _OptimisticDocumentRef, patch: dict) -> None:
        assert self._id is not None, "Transaction must be begun before writing"
        self._has_written = True
        self._pending_updates.append((ref.path, deepcopy(patch)))

    def _commit(self) -> None:
        hook = self._store.pop_before_commit_hook()
        if hook is not None:
            hook()
        with self._store._lock:
            for path, read_ver in self._read_versions.items():
                if self._store._versions.get(path, 0) != read_ver:
                    self._store.abort_count += 1
                    raise Aborted(f"Concurrent modification on {path}")
            for path, patch in self._pending_updates:
                if path not in self._store._rows:
                    raise NotFound(f"Missing document {path}")
                for key, value in patch.items():
                    self._store._rows[path][key] = deepcopy(value)
                self._store._versions[path] = self._store._versions.get(path, 0) + 1
            self._store.commit_count += 1


class _OptimisticFirestore:
    def __init__(self, initial_rows: dict[tuple[str, ...], dict], *, max_attempts: int = 5):
        self._lock = Lock()
        self._rows: dict[tuple[str, ...], dict] = {k: deepcopy(v) for k, v in initial_rows.items()}
        self._versions: dict[tuple[str, ...], int] = {k: 1 for k in initial_rows}
        self._max_attempts = max_attempts
        self._before_commit_hooks: list = []
        self.begun_count = 0
        self.commit_count = 0
        self.abort_count = 0
        self.rollback_count = 0

    def collection(self, name: str) -> _OptimisticCollectionRef:
        return _OptimisticCollectionRef(self, (name,))

    def transaction(self) -> _OptimisticTransaction:
        return _OptimisticTransaction(self, max_attempts=self._max_attempts)

    def push_before_commit_hook(self, fn) -> None:
        with self._lock:
            self._before_commit_hooks.append(fn)

    def pop_before_commit_hook(self):
        with self._lock:
            return self._before_commit_hooks.pop(0) if self._before_commit_hooks else None

    def row(self, path: tuple[str, ...]) -> dict:
        with self._lock:
            return deepcopy(self._rows[path])


@pytest.fixture(scope="module")
def users_db():
    """Load a fresh database.users with real @transactional and stubbed client seams."""
    from database import transcript_pointer

    client_stub = ModuleType("database._client")
    client_stub.db = MagicMock(name="db")
    client_stub.delete_collection_recursive = MagicMock(name="delete_collection_recursive")
    client_stub.document_id_from_seed = MagicMock(name="document_id_from_seed")
    client_stub.get_firestore_client = MagicMock(name="get_firestore_client", return_value=client_stub.db)
    client_stub.get_customer_firestore_client = MagicMock(
        name="get_customer_firestore_client", return_value=client_stub.db
    )
    client_stub.get_data_plane_firestore_client = MagicMock(
        name="get_data_plane_firestore_client", return_value=client_stub.db
    )
    client_stub.data_plane_db = client_stub.db
    client_stub.run_transactional = lambda client, fn, *args, transient=False, **kwargs: fn(
        client.transaction(), *args, **kwargs
    )

    firestore_stub = ModuleType("google.cloud.firestore")
    firestore_stub.transactional = transactional
    firestore_stub.DELETE_FIELD = object()
    firestore_stub.Increment = MagicMock()

    google_pkg = ModuleType("google")
    google_pkg.__path__ = []  # type: ignore[attr-defined]
    google_cloud_pkg = ModuleType("google.cloud")
    google_cloud_pkg.__path__ = []  # type: ignore[attr-defined]

    google_exceptions_stub = ModuleType("google.cloud.exceptions")
    google_exceptions_stub.NotFound = NotFound

    fv1_stub = ModuleType("google.cloud.firestore_v1")
    fv1_stub.FieldFilter = FieldFilter
    fv1_stub.transactional = transactional

    fakes = {
        "database.transcript_pointer": transcript_pointer,
        "database._client": client_stub,
        "google": google_pkg,
        "google.api_core.retry": api_retry,
        "google.cloud": google_cloud_pkg,
        "google.cloud.firestore": firestore_stub,
        "google.cloud.exceptions": google_exceptions_stub,
        "google.cloud.firestore_v1": fv1_stub,
        "stripe": MagicMock(),
        "firebase_admin": MagicMock(),
        "firebase_admin.auth": MagicMock(),
    }
    users_path = os.path.join(str(_BACKEND), "database", "users.py")
    assert stub_import_gaps("database.users", users_path, fakes) == []
    with stub_modules(fakes):
        yield load_module_fresh("database.users", users_path)


def test_update_assistant_settings_retries_on_conflict_and_preserves_concurrent_section(users_db, monkeypatch):
    uid = "uid-assistant-race"
    store = _OptimisticFirestore(
        {
            ("users", uid): {
                "assistant_settings": {
                    "focus": {"enabled": True, "cooldown_interval": 30},
                    "task": {"enabled": False, "extraction_interval": 60},
                },
                "update_channel": "stable",
            }
        }
    )
    monkeypatch.setattr(users_db, "get_data_plane_firestore_client", lambda: store)

    # Inject a concurrent partial update between Attempt 1's read and commit.
    store.push_before_commit_hook(lambda: users_db.update_assistant_settings(uid, {"task": {"enabled": True}}))

    result = users_db.update_assistant_settings(uid, {"focus": {"enabled": False}})

    assert store.abort_count == 1
    assert store.commit_count == 2
    assert result == {
        "focus": {"enabled": False, "cooldown_interval": 30},
        "task": {"enabled": True, "extraction_interval": 60},
    }
    stored = store.row(("users", uid))
    assert stored["assistant_settings"] == result
    # Top-level update_channel stays untouched and is not leaked into assistant_settings.
    assert stored["update_channel"] == "stable"
    assert "update_channel" not in stored["assistant_settings"]


def test_update_assistant_settings_preserves_update_channel_across_retries_and_does_not_mutate_input(
    users_db, monkeypatch
):
    uid = "uid-assistant-channel"
    store = _OptimisticFirestore(
        {
            ("users", uid): {
                "assistant_settings": {"focus": {"enabled": True}},
                "update_channel": "stable",
            }
        }
    )
    monkeypatch.setattr(users_db, "get_data_plane_firestore_client", lambda: store)

    store.push_before_commit_hook(lambda: users_db.update_assistant_settings(uid, {"advice": {"enabled": True}}))

    payload = {"focus": {"enabled": False}, "update_channel": "beta"}
    result = users_db.update_assistant_settings(uid, payload)

    assert store.abort_count == 1
    assert store.commit_count == 2
    # Input dict must not be mutated by update_channel extraction.
    assert payload == {"focus": {"enabled": False}, "update_channel": "beta"}
    assert result == {
        "focus": {"enabled": False},
        "advice": {"enabled": True},
        "update_channel": "beta",
    }
    stored = store.row(("users", uid))
    assert stored["update_channel"] == "beta"
    assert stored["assistant_settings"] == {"focus": {"enabled": False}, "advice": {"enabled": True}}


def test_update_assistant_settings_concurrent_threads_do_not_clobber(users_db, monkeypatch):
    uid = "uid-assistant-threads"
    store = _OptimisticFirestore(
        {
            ("users", uid): {
                "assistant_settings": {
                    "focus": {"enabled": False, "cooldown_interval": 15},
                    "task": {"enabled": False, "min_confidence": 0.7},
                }
            }
        },
        max_attempts=10,
    )
    monkeypatch.setattr(users_db, "get_data_plane_firestore_client", lambda: store)

    barrier = Barrier(2)

    def toggle_focus():
        barrier.wait()
        return users_db.update_assistant_settings(uid, {"focus": {"enabled": True}})

    def toggle_task():
        barrier.wait()
        return users_db.update_assistant_settings(uid, {"task": {"enabled": True}})

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(toggle_focus)
        f2 = pool.submit(toggle_task)
        f1.result()
        f2.result()

    stored = store.row(("users", uid))["assistant_settings"]
    assert stored == {
        "focus": {"enabled": True, "cooldown_interval": 15},
        "task": {"enabled": True, "min_confidence": 0.7},
    }


def test_update_ai_user_profile_retries_on_conflict_and_preserves_concurrent_fields(users_db, monkeypatch):
    uid = "uid-profile-race"
    store = _OptimisticFirestore(
        {
            ("users", uid): {
                "ai_user_profile": {
                    "profile_text": "- Initial profile",
                    "generated_at": "2026-12-01T00:00:00+00:00",
                    "data_sources_used": 2,
                    "source": "backend",
                    "refreshed_at": "2026-12-01T00:00:00+00:00",
                    "source_memory_ids": ["mem-1"],
                }
            }
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    invalidated = []
    monkeypatch.setattr(users_db, "invalidate", lambda policy, entity_id: invalidated.append((policy, entity_id)))

    # Concurrent metadata update commits between our read and commit.
    store.push_before_commit_hook(lambda: users_db.update_ai_user_profile(uid, data_sources_used=7))

    result = users_db.update_ai_user_profile(uid, profile_text="- User edited", source="user_edit")

    assert store.abort_count == 1
    assert store.commit_count == 2
    assert result["profile_text"] == "- User edited"
    assert result["source"] == "user_edit"
    assert result["data_sources_used"] == 7
    assert result["refreshed_at"] == "2026-12-01T00:00:00+00:00"
    assert "source_memory_ids" not in result
    assert store.row(("users", uid))["ai_user_profile"] == result
    # Cache invalidated once for the concurrent writer and once for the retried caller (never on aborted attempt).
    assert len(invalidated) == 2
    assert all(entity_id == uid for _, entity_id in invalidated)


def test_update_ai_user_profile_invalidates_cache_only_after_commit(users_db, monkeypatch):
    uid = "uid-profile-cache-order"
    store = _OptimisticFirestore(
        {
            ("users", uid): {
                "ai_user_profile": {
                    "profile_text": "- Original",
                    "source": "backend",
                    "source_memory_ids": ["mem-old"],
                }
            }
        }
    )
    monkeypatch.setattr(users_db, "db", store)
    events: list[str] = []

    orig_commit = _OptimisticTransaction._commit

    def traced_commit(self):
        events.append("before_commit")
        orig_commit(self)
        events.append("after_commit")

    monkeypatch.setattr(_OptimisticTransaction, "_commit", traced_commit)
    monkeypatch.setattr(users_db, "invalidate", lambda policy, entity_id: events.append(f"invalidate:{entity_id}"))

    result = users_db.update_ai_user_profile(uid, data_sources_used=4)

    assert result["data_sources_used"] == 4
    assert result["source_memory_ids"] == ["mem-old"]
    assert events == ["before_commit", "after_commit", f"invalidate:{uid}"]


def test_update_ai_user_profile_does_not_invalidate_cache_when_transaction_fails(users_db, monkeypatch):
    uid = "uid-profile-missing"
    store = _OptimisticFirestore({})
    monkeypatch.setattr(users_db, "db", store)
    invalidated = []
    monkeypatch.setattr(users_db, "invalidate", lambda policy, entity_id: invalidated.append(entity_id))

    with pytest.raises(NotFound):
        users_db.update_ai_user_profile(uid, profile_text="- Should fail", source="user_edit")

    assert invalidated == []


def test_update_ai_user_profile_legacy_patch_sets_client_source_and_concurrent_threads(users_db, monkeypatch):
    uid = "uid-profile-threads"
    store = _OptimisticFirestore(
        {
            ("users", uid): {
                "ai_user_profile": {
                    "profile_text": "- Initial",
                    "generated_at": "2026-12-01T00:00:00+00:00",
                    "data_sources_used": 1,
                }
            }
        },
        max_attempts=10,
    )
    monkeypatch.setattr(users_db, "db", store)
    invalidated = []
    monkeypatch.setattr(users_db, "invalidate", lambda policy, entity_id: invalidated.append(entity_id))

    barrier = Barrier(2)

    def patch_text():
        barrier.wait()
        return users_db.update_ai_user_profile(uid, profile_text="- Legacy update")

    def patch_count():
        barrier.wait()
        return users_db.update_ai_user_profile(uid, data_sources_used=9)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(patch_text)
        f2 = pool.submit(patch_count)
        f1.result()
        f2.result()

    stored = store.row(("users", uid))["ai_user_profile"]
    assert stored["profile_text"] == "- Legacy update"
    assert stored["source"] == "client"
    assert stored["generated_at"] == "2026-12-01T00:00:00+00:00"
    assert stored["data_sources_used"] == 9
    assert invalidated == [uid, uid]


def test_update_assistant_settings_initializes_absent_field_on_existing_user(users_db, monkeypatch):
    uid = "uid-assistant-empty"
    store = _OptimisticFirestore({("users", uid): {"name": "Alice"}})
    monkeypatch.setattr(users_db, "get_data_plane_firestore_client", lambda: store)

    result = users_db.update_assistant_settings(uid, {"focus": {"enabled": True}})

    assert result == {"focus": {"enabled": True}}
    assert store.row(("users", uid)) == {
        "name": "Alice",
        "assistant_settings": {"focus": {"enabled": True}},
    }


def test_update_ai_user_profile_initializes_absent_field_on_existing_user(users_db, monkeypatch):
    uid = "uid-profile-empty"
    store = _OptimisticFirestore({("users", uid): {"name": "Alice"}})
    monkeypatch.setattr(users_db, "db", store)
    invalidated = []
    monkeypatch.setattr(users_db, "invalidate", lambda policy, entity_id: invalidated.append(entity_id))

    result = users_db.update_ai_user_profile(uid, profile_text="- First profile", source="user_edit")

    assert result["profile_text"] == "- First profile"
    assert result["source"] == "user_edit"
    assert "generated_at" in result
    assert store.row(("users", uid))["ai_user_profile"] == result
    assert invalidated == [uid]


def test_update_assistant_settings_does_not_consult_user_ai_profile_cache(users_db, monkeypatch):
    uid = "uid-no-cache"
    store = _OptimisticFirestore({("users", uid): {"assistant_settings": {}, "ai_user_profile": {"profile_text": "x"}}})
    monkeypatch.setattr(users_db, "get_data_plane_firestore_client", lambda: store)
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(users_db, "get_or_fetch", MagicMock(side_effect=AssertionError("must not read cache")))
    monkeypatch.setattr(users_db, "invalidate", MagicMock())

    users_db.update_assistant_settings(uid, {"focus": {"enabled": True}})
    users_db.update_ai_user_profile(uid, data_sources_used=2)


def test_updates_use_run_transactional_with_transient_retry(users_db, monkeypatch):
    uid = "uid-transient-flag"
    store = _OptimisticFirestore({("users", uid): {"assistant_settings": {}, "ai_user_profile": {}}})
    calls = []

    def spy_run_transactional(client, fn, *args, transient=False, **kwargs):
        calls.append((client is store, transient))
        return fn(client.transaction(), *args, **kwargs)

    monkeypatch.setattr(users_db, "get_data_plane_firestore_client", lambda: store)
    monkeypatch.setattr(users_db, "db", store)
    monkeypatch.setattr(users_db, "run_transactional", spy_run_transactional)
    monkeypatch.setattr(users_db, "invalidate", MagicMock())

    users_db.update_assistant_settings(uid, {"focus": {"enabled": True}})
    users_db.update_ai_user_profile(uid, data_sources_used=5)

    assert calls == [(True, True), (True, True)]
