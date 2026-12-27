"""Tests for update_conversation soft-deleted tombstone guard.

Contract:
``database.conversations.update_conversation`` documents that it:
    'Returns False when the conversation no longer exists, so callers that keep
    producing work for it (e.g. the pusher's private-cloud audio sync) can stop
    instead of writing into a deleted owner.'

Soft-deleted conversation tombstones (``deleted: True``) must be treated as
gone/non-existent by ``update_conversation``:
1. Returns False to caller so work ceases.
2. The tombstone document is not mutated.
3. Downstream side effects (cache invalidation, search index sync) do not execute.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import database.conversations as conversations_db
from database import conversations_v3 as store
from database import legal_holds
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils import cloud_tasks
from utils.conversations.v3 import service
from utils.other import storage

UID = "test-uid"
CONVERSATION_ID = "test-conversation-id"
CONVERSATION_PATH = ("users", UID, "conversations", CONVERSATION_ID)


class _MockDocumentRef:
    def __init__(self, store: "_MockFirestore", path: tuple):
        self._store = store
        self._path = path

    @property
    def path(self) -> str:
        return "/".join(self._path)

    def collection(self, name: str) -> "_MockCollectionRef":
        return _MockCollectionRef(self._store, self._path + (name,))

    def get(self):
        documents = self._store.documents
        if self._path not in documents:
            return SimpleNamespace(exists=False, to_dict=lambda: None, update_time=None)
        data = deepcopy(documents[self._path])
        return SimpleNamespace(exists=True, to_dict=lambda: data, update_time=1)

    def update(self, updates: dict, option=None):
        documents = self._store.documents
        if self._path not in documents:
            raise RuntimeError(f"Document not found: {self._path}")
        documents[self._path].update(deepcopy(updates))


class _MockCollectionRef:
    def __init__(self, store: "_MockFirestore", path: tuple):
        self._store = store
        self._path = path

    def document(self, document_id: str) -> _MockDocumentRef:
        return _MockDocumentRef(self._store, self._path + (document_id,))


class _MockCollectionGroupQuery:
    def __init__(self, store: "_MockFirestore", collection_name: str):
        self._store = store
        self._collection_name = collection_name
        self._filters = []
        self._limit = None
        self._after = None

    def where(self, *, filter):
        self._filters.append(filter)
        return self

    def order_by(self, *_args):
        return self

    def limit(self, cap: int):
        self._limit = cap
        return self

    def start_after(self, cursor):
        self._after = cursor.reference.path
        return self

    def stream(self):
        docs = []
        for path, data in sorted(self._store.documents.items()):
            if len(path) < 2 or path[-2] != self._collection_name:
                continue
            if not all(data.get(f.field_path) == f.value for f in self._filters):
                continue
            ref = _MockDocumentRef(self._store, path)
            if self._after is not None and ref.path <= self._after:
                continue
            snapshot_data = deepcopy(data)
            docs.append(SimpleNamespace(reference=ref, to_dict=lambda d=snapshot_data: d))
        if self._limit is not None:
            docs = docs[: self._limit]
        return docs


class _MockFirestore:
    def __init__(self, documents: dict = None):
        self.documents = documents if documents is not None else {}

    def collection(self, name: str) -> _MockCollectionRef:
        return _MockCollectionRef(self, (name,))

    def collection_group(self, name: str) -> _MockCollectionGroupQuery:
        return _MockCollectionGroupQuery(self, name)

    def write_option(self, last_update_time=None):
        return ("fence", last_update_time)


def _install_store(monkeypatch, **conversation_data) -> _MockFirestore:
    store_db = _MockFirestore({CONVERSATION_PATH: dict(conversation_data)})
    monkeypatch.setattr(conversations_db, "db", store_db)
    monkeypatch.setattr(conversations_db, "get_firestore_client", lambda: store_db)
    return store_db


def _install_purge_env(monkeypatch, *, erase_side_effect=None):
    strict = StrictFirestore()

    def transactional(body):
        def run(tx, *args, **kwargs):
            with strict.lock:
                return body(tx, *args, **kwargs)

        return run

    monkeypatch.setattr(store.firestore, "transactional", transactional)
    monkeypatch.setattr(
        StrictFirestoreSnapshot,
        "update_time",
        property(lambda s: (s.to_dict() or {}).get("_test_revision", 1)),
        raising=False,
    )
    monkeypatch.setattr(store, "get_firestore_client", lambda: strict)
    monkeypatch.setattr(legal_holds, "account_deletion_firestore_client", lambda firestore_client=None: strict)
    monkeypatch.setattr(cloud_tasks, "is_conversation_batch_purge_dispatch_configured", lambda: False)

    mock_db = _MockFirestore(documents=strict.rows)
    monkeypatch.setattr(conversations_db, "db", mock_db)
    monkeypatch.setattr(conversations_db, "get_firestore_client", lambda: mock_db)
    monkeypatch.setattr(conversations_db, "_sync_conversation_search_index", MagicMock())

    erased = []

    def fake_erase(uid, cid, **_kw):
        if erase_side_effect is not None:
            raise erase_side_effect
        erased.append((uid, cid))

    monkeypatch.setattr(storage, "delete_privacy_conversation_audio", fake_erase)

    async def inline(_pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(service, "run_blocking", inline)

    strict.rows[CONVERSATION_PATH] = {
        "id": CONVERSATION_ID,
        "recording": True,
        "status": "completed",
        "claims": [],
        "v3_audio_purge_pending": True,
        "audio_files": [{"path": "audio.wav"}],
        "data_protection_level": "standard",
    }
    return strict, mock_db, erased


def test_update_conversation_rejects_soft_deleted_tombstone(monkeypatch):
    """update_conversation must return False and not mutate a soft-deleted tombstone."""
    store = _install_store(
        monkeypatch,
        id=CONVERSATION_ID,
        deleted=True,
        language="en",
        data_protection_level="standard",
    )
    sync_mock = MagicMock()
    monkeypatch.setattr(conversations_db, "_sync_conversation_search_index", sync_mock)

    result = conversations_db.update_conversation(
        UID,
        CONVERSATION_ID,
        {"language": "es", "structured.title": "New Title"},
    )

    assert result is False, "Expected False for soft-deleted tombstone conversation"
    assert store.documents[CONVERSATION_PATH]["language"] == "en"
    assert "structured.title" not in store.documents[CONVERSATION_PATH]
    sync_mock.assert_not_called()


def test_update_conversation_succeeds_for_live_conversation(monkeypatch):
    """update_conversation must return True and mutate a live conversation."""
    store = _install_store(
        monkeypatch,
        id=CONVERSATION_ID,
        language="en",
        data_protection_level="standard",
    )
    sync_mock = MagicMock()
    monkeypatch.setattr(conversations_db, "_sync_conversation_search_index", sync_mock)

    result = conversations_db.update_conversation(
        UID,
        CONVERSATION_ID,
        {"language": "es"},
    )

    assert result is True, "Expected True for live active conversation"
    assert store.documents[CONVERSATION_PATH]["language"] == "es"


def test_update_conversation_allows_soft_deleted_when_opted_in(monkeypatch):
    """allow_soft_deleted=True permits cleanup writes on a soft-deleted conversation."""
    mock_db = _install_store(
        monkeypatch,
        id=CONVERSATION_ID,
        deleted=True,
        v3_audio_purge_pending=True,
        audio_files=[{"path": "audio.wav"}],
        data_protection_level="standard",
    )
    monkeypatch.setattr(conversations_db, "_sync_conversation_search_index", MagicMock())

    with pytest.raises(TypeError):
        conversations_db.update_conversation(UID, CONVERSATION_ID, {"v3_audio_purge_pending": False}, True)

    result = conversations_db.update_conversation(
        UID,
        CONVERSATION_ID,
        {"v3_audio_purge_pending": False, "audio_files": []},
        allow_soft_deleted=True,
    )

    assert result is True
    assert mock_db.documents[CONVERSATION_PATH]["deleted"] is True
    assert mock_db.documents[CONVERSATION_PATH]["v3_audio_purge_pending"] is False
    assert mock_db.documents[CONVERSATION_PATH]["audio_files"] == []


def test_purge_audio_clears_v3_audio_purge_pending_on_deleted_conversation(monkeypatch):
    """purge_audio marks the recording deleted and still clears v3_audio_purge_pending."""
    strict, _mock_db, erased = _install_purge_env(monkeypatch)

    service.purge_audio(UID, CONVERSATION_ID)

    row = strict.rows[CONVERSATION_PATH]
    assert erased == [(UID, CONVERSATION_ID)]
    assert row["deleted"] is True
    assert row["v3_audio_erased"] is True
    assert row["v3_audio_purge_pending"] is False
    assert row["audio_files"] == []


@pytest.mark.asyncio
async def test_sweep_audio_purges_clears_pending_and_does_not_repeat_forever(monkeypatch):
    """_sweep_audio_purges clears v3_audio_purge_pending so subsequent sweeps do not re-purge."""
    strict, mock_db, erased = _install_purge_env(monkeypatch)
    now = datetime(2026, 12, 27, 0, 0, tzinfo=timezone.utc)

    await service._sweep_audio_purges(mock_db, now)
    assert erased == [(UID, CONVERSATION_ID)]
    assert strict.rows[CONVERSATION_PATH]["deleted"] is True
    assert strict.rows[CONVERSATION_PATH]["v3_audio_purge_pending"] is False

    await service._sweep_audio_purges(mock_db, now + timedelta(minutes=10))
    assert erased == [(UID, CONVERSATION_ID)]


@pytest.mark.asyncio
async def test_sweep_audio_purges_writes_retry_state_on_deleted_conversation(monkeypatch):
    """When purge_audio fails after marking deleted=True, _sweep_audio_purges still persists retry state."""
    strict, mock_db, _erased = _install_purge_env(monkeypatch, erase_side_effect=OSError("transient storage failure"))
    now = datetime(2026, 12, 27, 0, 0, tzinfo=timezone.utc)

    await service._sweep_audio_purges(mock_db, now)

    row = strict.rows[CONVERSATION_PATH]
    assert row["deleted"] is True
    assert row["v3_audio_purge_pending"] is True
    assert row["v3_audio_purge_attempts"] == 1
    assert row["v3_audio_purge_retry_after"] == now + timedelta(minutes=5)
