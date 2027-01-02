"""Regression tests for deleted conversation memories leaking into Ask Omi (#29688).

Covers three backend paths that left deleted conversations' memories visible:
1. Older rows in ``users/{uid}/memories/{id}`` stored the origin conversation
   id in ``memory_id`` without ``conversation_id`` or ``evidence``. Loading them
   straight into ``MemoryDB`` overwrote ``memory_id`` with ``id``, hiding them
   from retraction scans and leaving them cached in ``historical_source_index``
   and ``_prompt_data_cache``.
2. In-flight canonical extraction calls without ``effect_source`` (live
   finalization, inline processing, demand enrichment) committed new memories
   after ``DELETE /v1/conversations/{id}?cascade=true`` recorded a tombstone in
   ``users/{uid}/deleted_conversations/{id}``.
3. Canonical retraction ran writer-mode admission checks even for empty
   privacy retractions (failing in ``WriterMode.ledger`` for empty,
   pre-migration compatibility, or mixed items) and rejected multi-conversation
   merged ``preserved_evidence`` items, leaving source memories alive.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import BackgroundTasks
from google.api_core.exceptions import AlreadyExists, FailedPrecondition
from google.cloud import firestore
from google.cloud.firestore_v1.transforms import Increment
from langchain_core.runnables import RunnableConfig

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from database import memories as memories_db
from database import memory_source_index as msi
from database.conversation_effect_fence import ConversationEffectSource, ConversationEffectSourceChanged
from models.conversation import Conversation
from models.memories import MemoryDB
from models.memory_apply import MemoryControlState, WriterMode, memory_content_hash
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.memory_promotion import PromotionGraphPlan
from models.product_memory import LedgerWriteReason, MemoryItem, MemoryItemStatus, MemoryTier, ProcessingState
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from utils.llms import memory as llms_memory
from utils.memory import canonical_memory_adapter as canonical_adapter
from utils.memory import memory_service as service_mod
from utils.memory import read_resilience
from utils.memory import retraction_scope
from utils.retrieval.tool_services import memories as memory_tool_service
from utils.retrieval.tools import memory_tools

UID = "legacy-retract-owner"
CONV_ID = "conv-deleted-1"
OTHER_CONV_ID = "conv-live-2"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


class _Snapshot:
    def __init__(self, doc_id, data, update_time, ref):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None
        self.update_time = update_time
        self.reference = ref

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _DocRef:
    def __init__(self, db, path):
        self._db = db
        self.path = path
        self.id = path[-1]

    def collection(self, name):
        return _CollectionRef(self._db, self.path + (name,))

    def get(self, transaction=None, field_paths=None):
        data = self._db.docs.get(self.path)
        if data is not None and field_paths is not None:
            data = {key: value for key, value in data.items() if key in field_paths}
        return _Snapshot(self.id, data, self._db.update_times.get(self.path), self)

    def _write(self, data):
        self._db.clock += 1
        self._db.docs[self.path] = dict(data)
        self._db.update_times[self.path] = self._db.clock

    def set(self, data, merge=False):
        current = dict(self._db.docs.get(self.path) or {}) if merge else {}
        for key, value in data.items():
            current[key] = current.get(key, 0) + value.value if isinstance(value, Increment) else value
        self._write(current)

    def update(self, data, option=None):
        if self.path not in self._db.docs:
            raise memories_db.FirestoreNotFound("missing")
        if option is not None and option.last_update_time != self._db.update_times.get(self.path):
            raise FailedPrecondition("stale")
        merged = dict(self._db.docs[self.path])
        for key, value in data.items():
            if value is firestore.DELETE_FIELD:
                merged.pop(key, None)
            else:
                merged[key] = value
        self._write(merged)

    def create(self, data):
        if self.path in self._db.docs:
            raise AlreadyExists("exists")
        self._write(data)

    def delete(self):
        self._db.clock += 1
        self._db.docs.pop(self.path, None)


class _CollectionRef:
    def __init__(self, db, path):
        self._db = db
        self.path = path

    def document(self, doc_id):
        return _DocRef(self._db, self.path + (doc_id,))

    def stream(self):
        prefix_len = len(self.path) + 1
        out = []
        for path, data in sorted(self._db.docs.items()):
            if len(path) == prefix_len and path[: len(self.path)] == self.path:
                out.append(_Snapshot(path[-1], data, self._db.update_times.get(path), _DocRef(self._db, path)))
        return out


class _FakeDb:
    def __init__(self):
        self.docs: dict[tuple[str, ...], dict] = {}
        self.update_times: dict[tuple[str, ...], int] = {}
        self.clock = 0

    def collection(self, name):
        return _CollectionRef(self, (name,))

    def document(self, path):
        parts = tuple(path.split("/"))
        return _DocRef(self, parts)

    def get_all(self, references, field_paths=None, transaction=None, retry=None, timeout=None):
        del retry, timeout
        return [ref.get(transaction=transaction, field_paths=field_paths) for ref in references]

    @staticmethod
    def write_option(*, last_update_time):
        return SimpleNamespace(last_update_time=last_update_time)


@pytest.fixture(autouse=True)
def _reset_read_retry_allowance():
    allowance = read_resilience._retry_allowance
    with allowance._lock:
        allowance._updated = None
        allowance._in_flight = 0
    yield


def _legacy_doc(doc_id: str, content: str, *, memory_id: str | None = None, conversation_id: str | None = None):
    doc = {
        "id": doc_id,
        "content": content,
        "category": "interesting",
        "visibility": "private",
        "created_at": NOW,
        "updated_at": NOW,
        "evidence": [],
    }
    if memory_id is not None:
        doc["memory_id"] = memory_id
    if conversation_id is not None:
        doc["conversation_id"] = conversation_id
    return doc


def _bind_attrs(monkeypatch, bindings):
    for entry in bindings:
        monkeypatch.setattr(*entry)


def _wire_legacy_history(monkeypatch, db: _FakeDb):
    """Run real HistoricalMemoryAdapter adapt/scan/cleanup against in-memory rows."""

    def _rows_for_user(uid):
        prefix = ("users", uid, "memories")
        return [
            dict(data)
            for path, data in sorted(db.docs.items())
            if len(path) == 4 and path[:3] == prefix and not data.get("deleted")
        ]

    def _scan_updated(uid, *, limit=100, start_after=None, budget=None, firestore_client=None):
        del limit, budget, firestore_client
        rows = [row for row in _rows_for_user(uid) if row.get("updated_at") is not None]
        rows.sort(key=lambda row: (-row["updated_at"].timestamp(), row["id"]))
        if start_after is not None:
            cursor_time, cursor_id = start_after
            rows = [
                row
                for row in rows
                if (-row["updated_at"].timestamp(), row["id"]) > (-cursor_time.timestamp(), cursor_id)
            ]
        cursors = [(row["updated_at"], row["id"]) for row in rows]
        return rows, cursors, True

    def _scan_created(uid, *, limit=100, start_after=None, budget=None, firestore_client=None):
        del limit, start_after, budget, firestore_client
        return [], [], True

    def _index_rows(uid, limit, offset, budget=None, index_state=None, firestore_client=None):
        del budget, index_state, firestore_client
        rows = _rows_for_user(uid)
        rows.sort(key=lambda row: (-row["updated_at"].timestamp(), row["id"]))
        return rows[offset : offset + limit]

    def _get_by_ids(uid, ids, budget=None, firestore_client=None):
        del budget, firestore_client
        out = []
        for memory_id in ids:
            row = db.docs.get(("users", uid, "memories", memory_id))
            if row is not None:
                out.append(dict(row))
        return out

    def _delete_memory(uid, memory_id, firestore_client=None):
        del firestore_client
        db.docs.pop(("users", uid, "memories", memory_id), None)

    _bind_attrs(
        monkeypatch,
        [
            (memories_db, "scan_memories_updated_at_page", _scan_updated),
            (memories_db, "scan_memories_created_at_page", _scan_created),
            (memories_db, "list_memory_updated_or_created_index", _index_rows),
            (memories_db, "get_memories_by_ids", _get_by_ids),
            (memories_db, "delete_memory", _delete_memory),
            (memories_db, "prepare_memory_for_read", lambda raw, uid: dict(raw)),
            (service_mod, "delete_memory_vector", lambda uid, memory_id: None),
            (service_mod, "_revalidate_explicit_deletion", lambda *a, **k: None),
        ],
    )


def _stub_canonical_empty(monkeypatch, service: service_mod.MemoryService):
    _bind_attrs(
        monkeypatch,
        [
            (
                service_mod,
                "retract_conversation_sourced_memories",
                lambda *a, **k: {"retracted_memory_ids": [], "committed_memory_ids": []},
            ),
            (service_mod, "_purge_required_canonical_projections", lambda *a, **k: None),
            (service_mod, "purge_stale_review_conflicts_for_memories", lambda *a, **k: None),
            (service_mod, "_delete_historical_privacy_overrides", lambda *a, **k: None),
            (service, "_write_historical_overrides", lambda *a, **k: None),
            (service, "_canonical_read", lambda *a, **k: []),
            (service, "canonical_statuses", lambda *a, **k: {}),
        ],
    )


def test_historical_adapter_preserves_legacy_memory_id_as_conversation_id_without_breaking_alias():
    migrated = service_mod.HistoricalMemoryAdapter._historical_memory(
        _legacy_doc("mem-1", "User prefers jasmine tea", memory_id=CONV_ID),
        uid=UID,
    )
    assert migrated.conversation_id == CONV_ID
    assert migrated.memory_id == "mem-1"

    manual = service_mod.HistoricalMemoryAdapter._historical_memory(
        _legacy_doc("mem-2", "Manual fact", memory_id="mem-2"),
        uid=UID,
    )
    assert manual.conversation_id is None
    assert manual.memory_id == "mem-2"

    explicit = service_mod.HistoricalMemoryAdapter._historical_memory(
        _legacy_doc("mem-3", "Explicit fact", memory_id="stale-conv", conversation_id="conv-explicit"),
        uid=UID,
    )
    assert explicit.conversation_id == "conv-explicit"
    assert explicit.memory_id == "mem-3"


def test_cascade_delete_retracts_legacy_memory_id_row_and_hides_it_from_ask_omi(monkeypatch):
    from contextlib import nullcontext
    from routers import conversations as conversations_router

    monkeypatch.delenv(msi.ENV, raising=False)
    monkeypatch.setenv("MEMORY_MODE", "write")
    monkeypatch.setenv("MEMORY_HISTORICAL_SEARCH_ENABLED", "on")
    db = _FakeDb()
    db.docs[("users", UID, "memories", "mem-target")] = _legacy_doc(
        "mem-target", "User dislikes cilantro", memory_id=CONV_ID
    )
    db.docs[("users", UID, "memories", "mem-other")] = _legacy_doc(
        "mem-other", "User lives in Austin", memory_id=OTHER_CONV_ID
    )
    db.docs[("users", UID, "memories", "mem-manual")] = _legacy_doc(
        "mem-manual", "User prefers dark mode", memory_id="mem-manual"
    )
    _wire_legacy_history(monkeypatch, db)

    # Track historical vector rows so search_memories_tool proves vector purge too.
    live_vectors = {"mem-target", "mem-other", "mem-manual"}
    _bind_attrs(
        monkeypatch,
        [
            (service_mod, "delete_memory_vector", lambda uid, memory_id: live_vectors.discard(memory_id)),
            (
                service_mod.HistoricalMemoryAdapter,
                "search",
                lambda self, uid, query, *, limit=5, device_scope_request=None, **kw: [
                    service_mod.MemorySearchMatch(
                        memory=service_mod.HistoricalMemoryAdapter._historical_memory(
                            dict(db.docs[("users", uid, "memories", mid)]),
                            uid=uid,
                        ),
                        score=0.9,
                    )
                    for mid in sorted(live_vectors)
                    if ("users", uid, "memories", mid) in db.docs
                    and query.lower() in db.docs[("users", uid, "memories", mid)]["content"].lower()
                ][:limit],
            ),
        ],
    )

    service = service_mod.MemoryService(db_client=db)
    _stub_canonical_empty(monkeypatch, service)
    _bind_attrs(monkeypatch, [(service._canonical, "search", lambda *a, **k: [])])

    from utils.model_text import DisplayClock

    _bind_attrs(
        monkeypatch,
        [
            (memory_tools, "MemoryService", lambda db_client=None: service),
            (memory_tools, "clock_for_config", lambda *a, **k: DisplayClock.utc()),
            (memory_tool_service, "MemoryService", lambda db_client=None: service),
            (memory_tool_service, "clock_for_uid", lambda *a, **k: DisplayClock.utc()),
        ],
    )
    config = RunnableConfig(configurable={"user_id": UID})

    before_contents = {m.id: m.content for m in service.read(UID, limit=20)}
    assert "mem-target" in before_contents
    assert "User dislikes cilantro" in memory_tools.get_memories_tool.invoke({"limit": 20}, config=config)
    assert "User dislikes cilantro" in memory_tools.search_memories_tool.invoke(
        {"query": "cilantro", "limit": 5}, config=config
    )
    assert "User dislikes cilantro" in memory_tool_service.get_memories_text(UID, limit=20)

    _bind_attrs(
        monkeypatch,
        [
            (conversations_router, "MemoryService", lambda db_client=None: service),
            (conversations_router, "db_client_module", SimpleNamespace(db=db)),
            (conversations_router, "accepts_conversation_deletes", lambda: False),
            (conversations_router, "_legal_hold_defers_delete", lambda _uid: False),
            (conversations_router, "destructive_operation_gate", lambda *a, **k: nullcontext()),
            (service_mod, "destructive_operation_gate", lambda *a, **k: nullcontext()),
            (conversations_router, "deferred_batch_purges", lambda _uid: nullcontext()),
            (conversations_router.conversation_tombstones, "is_deleted", lambda *a, **k: False),
            (conversations_router.conversation_tombstones, "record_deletion", lambda *a, **k: None),
            (conversations_router.conversations_db, "get_conversation_raw_snapshot", lambda *a, **k: {"id": CONV_ID}),
            (conversations_router, "delete_owner_prompt_embedding_cache", lambda *a, **k: None),
            (conversations_router.action_items_db, "get_action_items_by_conversation", lambda *a, **k: []),
            (conversations_router.action_items_db, "delete_action_items_for_conversation", lambda *a, **k: None),
            (conversations_router, "delete_privacy_conversation_audio", lambda *a, **k: None),
            (conversations_router, "delete_conversation_screen_frames", lambda *a, **k: None),
            (conversations_router, "delete_conversation_and_frame_evidence", lambda *a, **k: None),
            (conversations_router, "delete_vector", lambda *a, **k: None),
            (conversations_router, "delete_transcript_chunk_vectors", lambda *a, **k: None),
            (conversations_router, "record_product_event", lambda *a, **k: None),
        ],
    )

    response = conversations_router.delete_conversation(
        CONV_ID,
        BackgroundTasks(),
        cascade=True,
        http_request=MagicMock(),
        uid=UID,
    )
    assert response.status_code == 204
    assert ("users", UID, "memories", "mem-target") not in db.docs
    assert "mem-target" not in live_vectors
    assert ("users", UID, "memories", "mem-other") in db.docs
    assert ("users", UID, "memories", "mem-manual") in db.docs

    after_contents = {m.id: m.content for m in service.read(UID, limit=20)}
    assert "mem-target" not in after_contents
    assert set(after_contents) == {"mem-other", "mem-manual"}
    after_tool = memory_tools.get_memories_tool.invoke({"limit": 20}, config=config)
    assert "User dislikes cilantro" not in after_tool
    assert "User lives in Austin" in after_tool
    assert "User prefers dark mode" in after_tool
    assert "User dislikes cilantro" not in memory_tools.search_memories_tool.invoke(
        {"query": "cilantro", "limit": 5}, config=config
    )
    after_desktop_tool = memory_tool_service.get_memories_text(UID, limit=20)
    assert "User dislikes cilantro" not in after_desktop_tool
    assert "User lives in Austin" in after_desktop_tool
    assert "User prefers dark mode" in after_desktop_tool


def test_stale_unversioned_source_index_rebuilds_and_retracts_legacy_memory_id_row(monkeypatch):
    monkeypatch.delenv(msi.ENV, raising=False)
    db = _FakeDb()
    db.docs[("users", UID, "memories", "mem-target")] = _legacy_doc(
        "mem-target", "Old legacy memory", memory_id=CONV_ID
    )
    # Pre-fix index only has v1 fields and missed legacy memory_id keys.
    db.docs[("users", UID, "memory_state", msi.DOC)] = {
        "epoch": 0,
        "indexed_epoch": 0,
        "writers": 0,
        "keys": "",
        "key_count": 0,
    }
    db.update_times[("users", UID, "memory_state", msi.DOC)] = 1
    db.clock = 1
    _wire_legacy_history(monkeypatch, db)

    service = service_mod.MemoryService(db_client=db)
    scans = 0
    original_all_live = service.history.all_live

    def counting_all_live(uid):
        nonlocal scans
        scans += 1
        return original_all_live(uid)

    matched = msi.retraction_historical_ids(
        UID,
        CONV_ID,
        scan=lambda: counting_all_live(UID),
        fresh_pages=memories_db.historical_scan_memo_suspended,
        firestore_client=db,
    )
    assert matched == ["mem-target"]
    assert scans == 1

    rebuilt = db.docs[("users", UID, "memory_state", msi.DOC)]
    assert rebuilt[msi.EPOCH_FIELD] == 0
    assert msi.source_key(CONV_ID) in rebuilt[msi.KEYS_FIELD].split(",")
    assert "keys" not in rebuilt

    # Once rebuilt under v2 fields, unrelated deletes skip the scan.
    assert (
        msi.retraction_historical_ids(
            UID,
            "unrelated-conv",
            scan=lambda: counting_all_live(UID),
            fresh_pages=memories_db.historical_scan_memo_suspended,
            firestore_client=db,
        )
        == []
    )
    assert scans == 1


def test_retraction_scope_does_not_skip_when_legacy_memory_id_row_exists(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "off")
    db = _FakeDb()
    db.docs[("users", UID, "memories", "mem-target")] = _legacy_doc(
        "mem-target", "Fenced legacy memory", memory_id=CONV_ID
    )
    _wire_legacy_history(monkeypatch, db)
    service = service_mod.MemoryService(db_client=db)

    _bind_attrs(
        monkeypatch,
        [
            (retraction_scope, "fetch_authoritative_product_memory_items_for_source", lambda *a, **k: []),
            (retraction_scope, "canonical_commit_epoch", lambda *a, **k: ("missing_state_head",)),
        ],
    )

    assert CONV_ID in retraction_scope.historical_source_conversation_ids(UID, memory_service=service)
    assert retraction_scope.source_retraction_is_a_noop(UID, CONV_ID, memory_service=service, db_client=db) is False
    assert retraction_scope.retraction_can_be_skipped(UID, CONV_ID, memory_service=service, db_client=db) is False


def test_retract_conversation_memories_invalidates_prompt_data_cache(monkeypatch):
    monkeypatch.delenv(msi.ENV, raising=False)
    db = _FakeDb()
    db.docs[("users", UID, "memories", "mem-target")] = _legacy_doc(
        "mem-target", "Cached memory text", memory_id=CONV_ID
    )
    _wire_legacy_history(monkeypatch, db)
    service = service_mod.MemoryService(db_client=db)
    _stub_canonical_empty(monkeypatch, service)

    cached_memory = MemoryDB(
        id="mem-target",
        uid=UID,
        content="Cached memory text",
        conversation_id=CONV_ID,
        created_at=NOW,
        updated_at=NOW,
    )
    with llms_memory._prompt_data_cache_lock:
        llms_memory._prompt_data_cache[UID] = ("Owner", [], [], [cached_memory])

    try:
        service.retract_conversation_memories(UID, CONV_ID, claim_destructive_gate=False)
        with llms_memory._prompt_data_cache_lock:
            assert UID not in llms_memory._prompt_data_cache
    finally:
        llms_memory.clear_prompt_data_cache(UID)


def _wire_canonical_store(monkeypatch):
    """Run real canonical replacement transaction logic against an in-memory DB."""
    from contextlib import nullcontext
    from database import memory_apply_store as apply_store
    from tests.unit.fixtures.canonical_memory_fakes import _CollectionRef as _CanonicalCollectionRef
    from tests.unit.fixtures.canonical_memory_fakes import _FakeDb as _CanonicalFakeDb
    from tests.unit.fixtures.canonical_memory_fakes import _trusted_account_generation
    from tests.unit.universal_memory_test_helpers import reset_universal_memory_fixture

    # product_memory_read_service passes direction=DESCENDING when scanning newest first.
    _bind_attrs(
        monkeypatch,
        [
            (
                _CanonicalCollectionRef,
                "order_by",
                lambda self, field_path, direction=None: _CanonicalCollectionRef(
                    self._db,
                    self.path,
                    filters=self._filters,
                    order_fields=(*self._order_fields, field_path),
                    limit_count=self._limit_count,
                    cursor=self._cursor,
                ),
            )
        ],
    )

    reset_universal_memory_fixture(monkeypatch)
    _bind_attrs(
        monkeypatch,
        [
            (canonical_adapter, "read_memory_v3_trusted_account_generation", lambda **_: _trusted_account_generation()),
            (canonical_adapter, "assert_account_deletion_permitted", lambda *a, **k: None),
            (canonical_adapter, "destructive_operation_gate", lambda *a, **k: nullcontext()),
            (canonical_adapter, "purge_canonical_memory_projections", lambda *a, **k: None),
            (canonical_adapter, "current_destructive_operation_token", lambda *a, **k: "gate-token"),
            (apply_store, "assert_no_destructive_operation_transaction", lambda *a, **k: None),
            (apply_store, "assert_destructive_operation_transaction", lambda *a, **k: None),
            (apply_store, "assert_destructive_gate_still_ours", lambda *a, **k: None),
        ],
    )

    raw_txn = apply_store._replace_conversation_source_firestore_transaction
    txn_fn = getattr(raw_txn, "__wrapped__", raw_txn)

    def _run_local_txn(transaction, *args, **kwargs):
        transaction._begin()
        try:
            result = txn_fn(transaction, *args, **kwargs)
            transaction._commit()
            return result
        except Exception:
            transaction._rollback()
            raise
        finally:
            transaction._clean_up()

    _bind_attrs(monkeypatch, [(apply_store, "_replace_conversation_source_firestore_transaction", _run_local_txn)])

    db = _CanonicalFakeDb(
        {
            f"users/{UID}/memory_state/apply_control": MemoryControlState(
                uid=UID,
                head_commit_id="head0",
                account_generation=1,
                source_generation=1,
            ).model_dump(mode="json"),
        }
    )
    return db


def test_cascade_delete_retracts_both_canonical_and_legacy_copies_for_same_conversation(monkeypatch):
    from tests.unit.fixtures.canonical_memory_fakes import _sample_memory_payload

    monkeypatch.setenv("MEMORY_MODE", "write")
    monkeypatch.setenv(msi.ENV, "off")
    db = _wire_canonical_store(monkeypatch)
    # Seed a canonical memory sourced from CONV_ID.
    payload = _sample_memory_payload(uid=UID, conversation_id=CONV_ID, content="User hates cilantro")
    seeded = canonical_adapter.replace_conversation_sourced_memories(
        UID,
        CONV_ID,
        [payload],
        db_client=db,
        empty_set_intent="extraction",
    )
    assert len(seeded["committed_memory_ids"]) == 1
    canonical_id = seeded["committed_memory_ids"][0]

    # Seed a separate legacy historical row linked only via memory_id=CONV_ID.
    legacy_path = f"users/{UID}/memories/mem-legacy-dup"
    legacy_row = _legacy_doc("mem-legacy-dup", "User hates cilantro (legacy)", memory_id=CONV_ID)
    db.docs[legacy_path] = legacy_row

    def _legacy_live(uid, *, limit=100, start_after=None, **k):
        del limit, k
        prefix = f"users/{uid}/memories/"
        rows = [dict(v) for path, v in sorted(db.docs.items()) if path.startswith(prefix) and not v.get("deleted")]
        if start_after is not None:
            return [], [], True
        return rows, [(row["updated_at"], row["id"]) for row in rows], True

    _bind_attrs(
        monkeypatch,
        [
            (memories_db, "scan_memories_updated_at_page", _legacy_live),
            (memories_db, "scan_memories_created_at_page", lambda *a, **k: ([], [], True)),
            (
                memories_db,
                "list_memory_updated_or_created_index",
                lambda uid, limit, offset, **k: _legacy_live(uid)[0][offset : offset + limit],
            ),
            (
                memories_db,
                "get_memories_by_ids",
                lambda uid, ids, **k: [
                    dict(db.docs[f"users/{uid}/memories/{mid}"])
                    for mid in ids
                    if f"users/{uid}/memories/{mid}" in db.docs
                ],
            ),
            (
                memories_db,
                "delete_memory",
                lambda uid, memory_id, **k: db.docs.pop(f"users/{uid}/memories/{memory_id}", None),
            ),
            (memories_db, "prepare_memory_for_read", lambda raw, uid: dict(raw)),
            (service_mod, "delete_memory_vector", lambda uid, memory_id: None),
            (service_mod, "_revalidate_explicit_deletion", lambda *a, **k: None),
            (service_mod, "_purge_required_canonical_projections", lambda *a, **k: None),
            (service_mod, "purge_stale_review_conflicts_for_memories", lambda *a, **k: None),
            (service_mod, "purge_source_replacement_receipts_for_memories", lambda *a, **k: None),
            (service_mod, "_delete_historical_privacy_overrides", lambda *a, **k: None),
        ],
    )

    service = service_mod.MemoryService(db_client=db)
    _bind_attrs(monkeypatch, [(service, "_write_historical_overrides", lambda *a, **k: None)])

    before_canonical = {m.id for m in canonical_adapter.read_canonical_memories(UID, db_client=db)}
    before_ids = before_canonical | {m.memory.id for m in service.history.all_live(UID)}
    assert canonical_id in before_ids
    assert "mem-legacy-dup" in before_ids

    service.retract_conversation_memories(UID, CONV_ID, claim_destructive_gate=False)

    assert legacy_path not in db.docs
    canonical_doc = db.docs[f"users/{UID}/memory_items/{canonical_id}"]
    assert canonical_doc["status"] == MemoryItemStatus.tombstoned.value
    assert canonical_adapter.read_canonical_memories(UID, db_client=db) == []
    assert service.history.all_live(UID) == []


def test_replace_conversation_sourced_memories_refuses_writes_for_tombstoned_conversation_without_effect_source(
    monkeypatch,
):
    from tests.unit.fixtures.canonical_memory_fakes import _sample_memory_payload

    db = _wire_canonical_store(monkeypatch)
    db.docs[f"users/{UID}/deleted_conversations/{CONV_ID}"] = {
        "conversation_id": CONV_ID,
        "deleted_at": NOW,
    }
    payload = _sample_memory_payload(uid=UID, conversation_id=CONV_ID, content="Late post-delete fact")

    with pytest.raises(ConversationEffectSourceChanged):
        canonical_adapter.replace_conversation_sourced_memories(
            UID,
            CONV_ID,
            [payload],
            db_client=db,
            empty_set_intent="extraction",
            effect_source=None,
        )

    assert not any(path.startswith(f"users/{UID}/memory_items/") for path in db.docs)

    # Empty retraction on an already-tombstoned conversation must keep working.
    retracted = canonical_adapter.replace_conversation_sourced_memories(
        UID,
        CONV_ID,
        [],
        db_client=db,
        claim_destructive_gate=False,
    )
    assert retracted["retracted_memory_ids"] == []
    assert retracted["committed_memory_ids"] == []


def test_extract_memories_canonical_skips_deleted_tombstoned_conversation_when_effect_source_is_none(monkeypatch):
    from utils.conversations import llm_input_dedupe
    from utils.conversations import process_conversation as pc
    from utils.memory import canonical_consolidation

    db = _wire_canonical_store(monkeypatch)
    db.docs[f"users/{UID}/deleted_conversations/{CONV_ID}"] = {
        "conversation_id": CONV_ID,
        "deleted_at": NOW,
    }
    conversation = Conversation(
        id=CONV_ID,
        sync_content_revision=1,
        finalization_owner_epoch=1,
        created_at=NOW,
        started_at=NOW,
        finished_at=NOW,
        source="omi",
        language="en",
        structured=Structured(title="Deleted chat"),
        transcript_segments=[TranscriptSegment(text="I moved to Seattle yesterday.", start=0, end=5, is_user=True)],
    )
    candidate = SimpleNamespace(
        content="User moved to Seattle",
        category="system",
        about="user",
        speaker_label="user",
        evidence_quotes=["I moved to Seattle yesterday."],
        risk_flags=[],
        archive_class=pc.L1MemoryArchiveClass.general,
        confidence=0.9,
        model_dump=lambda **kw: {"content": "User moved to Seattle", "category": "system"},
    )
    intake_mock = MagicMock()
    _bind_attrs(
        monkeypatch,
        [
            (canonical_consolidation, "complete_observation_intake", intake_mock),
            (pc.users_db, "get_user_language_preference", lambda *_: "en"),
            (pc.notification_db, "get_user_time_zone", lambda *_: "UTC"),
            (pc, "get_user_name", lambda *_: "Owner"),
            (pc, "conversation_known_spellings", lambda *_: "Omi"),
            (pc, "_stored_meeting_context", lambda *_: None),
            (pc, "rich_roster_inputs", lambda *_: (None, False)),
            (pc, "conversation_transcript_and_speaker_map", lambda *_: ("I moved to Seattle yesterday.", {})),
            (pc, "may_attribute_to_owner", lambda *a, **k: True),
            (pc, "_rejected_memory_examples_for_l1", lambda *_, **__: ()),
            (pc, "extract_canonical_l1_memory_candidates", lambda *a, **k: [candidate]),
            (llm_input_dedupe, "l1_succeeded", lambda *a, **k: False),
            (pc, "record_usage", lambda *a, **k: None),
        ],
    )

    service = service_mod.MemoryService(db_client=db)
    _bind_attrs(
        monkeypatch,
        [
            (pc, "MemoryService", lambda db_client=None: service),
            (service, "_write_historical_overrides", lambda *a, **k: None),
            (memories_db, "get_non_filtered_memories", lambda *a, **k: []),
            (memories_db, "scan_memories_updated_at_page", lambda *a, **k: ([], [], True)),
            (memories_db, "scan_memories_created_at_page", lambda *a, **k: ([], [], True)),
            (memories_db, "list_memory_updated_or_created_index", lambda *a, **k: []),
        ],
    )

    result = pc._extract_memories_canonical(UID, conversation, db_client=db)
    assert result.count == 0
    intake_mock.assert_not_called()
    assert not any(path.startswith(f"users/{UID}/memory_items/") for path in db.docs)
    assert canonical_adapter.read_canonical_memories(UID, db_client=db) == []

    # Callers that supply effect_source must still see ConversationEffectFenced.
    effect_source = ConversationEffectSource(CONV_ID, 1, 1)
    with pytest.raises(ConversationEffectSourceChanged):
        pc._extract_memories_canonical(UID, conversation, db_client=db, effect_source=effect_source)


def _seed_ledger_control(db, *, source_generation: int = 1):
    db.docs[f"users/{UID}/memory_state/apply_control"] = MemoryControlState(
        uid=UID,
        head_commit_id="head0",
        account_generation=1,
        source_generation=source_generation,
        writer_mode=WriterMode.ledger,
        writer_epoch=1,
    ).model_dump(mode="json")


def test_retract_conversation_sourced_memories_finishes_in_ledger_mode_for_empty_compatibility_and_mixed_items(
    monkeypatch,
):
    from datetime import timedelta

    monkeypatch.setenv("MEMORY_MODE", "write")
    _bind_attrs(
        monkeypatch,
        [
            (canonical_adapter, "_RETRACT_CONFLICT_BACKOFF_SECONDS", (0.0,)),
            (canonical_adapter.time, "sleep", lambda *_: None),
        ],
    )
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)

    # Case A: empty canonical retraction in ledger mode (e.g. legacy-only conversation).
    empty_result = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert empty_result["retracted_memory_ids"] == []
    assert empty_result["source_generation"] == 2

    # Case B: mixed pre-migration compatibility row + knowledge_ledger.v1 row.
    mixed_conv_id = "conv-ledger-mixed-2"
    ev_compat = MemoryEvidence(
        evidence_id="ev-compat",
        source_type="conversation",
        source_id=mixed_conv_id,
        source_version="source_generation:2",
        conversation_id=mixed_conv_id,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_ledger = MemoryEvidence(
        evidence_id="ev-ledger",
        source_type="conversation",
        source_id=mixed_conv_id,
        source_version="source_generation:2",
        conversation_id=mixed_conv_id,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    compat_item = MemoryItem(
        memory_id="mem-compat",
        uid=UID,
        version=1,
        tier=MemoryTier.short_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content="Pre-migration short-term memory",
        evidence=[ev_compat],
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        expires_at=NOW + timedelta(days=30),
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash=memory_content_hash(content="Pre-migration short-term memory", evidence_ids=["ev-compat"]),
        account_generation=1,
        ledger_schema_version=None,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
    )
    ledger_item = MemoryItem(
        memory_id="mem-ledger",
        uid=UID,
        version=1,
        tier=MemoryTier.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content="Ledger long-term memory",
        evidence=[ev_ledger],
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash=memory_content_hash(content="Ledger long-term memory", evidence_ids=["ev-ledger"]),
        account_generation=1,
        ledger_schema_version="knowledge_ledger.v1",
        write_reason=LedgerWriteReason.agent_reusable_conclusion,
        intent_backed=True,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
    )
    db.docs[f"users/{UID}/memory_evidence/ev-compat"] = ev_compat.model_dump(mode="json")
    db.docs[f"users/{UID}/memory_evidence/ev-ledger"] = ev_ledger.model_dump(mode="json")
    db.docs[f"users/{UID}/memory_items/mem-compat"] = compat_item.model_dump(mode="json")
    db.docs[f"users/{UID}/memory_items/mem-ledger"] = ledger_item.model_dump(mode="json")

    result = canonical_adapter.retract_conversation_sourced_memories(UID, mixed_conv_id, db_client=db)
    assert set(result["retracted_memory_ids"]) == {"mem-compat", "mem-ledger"}
    assert db.docs[f"users/{UID}/memory_items/mem-compat"]["status"] == MemoryItemStatus.tombstoned.value
    assert db.docs[f"users/{UID}/memory_items/mem-ledger"]["status"] == MemoryItemStatus.tombstoned.value
    assert canonical_adapter.read_canonical_memories(UID, db_client=db) == []


def test_retract_conversation_sourced_memories_retracts_multi_conversation_merged_item_and_reactivates_survivor(
    monkeypatch,
):
    monkeypatch.setenv("MEMORY_MODE", "write")
    _bind_attrs(
        monkeypatch,
        [
            (canonical_adapter, "_RETRACT_CONFLICT_BACKOFF_SECONDS", (0.0,)),
            (canonical_adapter.time, "sleep", lambda *_: None),
        ],
    )
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)

    ev_a = MemoryEvidence(
        evidence_id="ev-a",
        source_type="conversation",
        source_id=CONV_ID,
        source_version="source_generation:1",
        conversation_id=CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_b = MemoryEvidence(
        evidence_id="ev-b",
        source_type="conversation",
        source_id=OTHER_CONV_ID,
        source_version="source_generation:1",
        conversation_id=OTHER_CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_agent = MemoryEvidence(
        evidence_id="ev-agent",
        source_type="agent_conclusion",
        source_id="mem-a",
        source_version="v1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    plan_a = PromotionGraphPlan(subject_entity_id="user", predicate="dislikes", arguments={"item": "cilantro"})
    plan_b = PromotionGraphPlan(subject_entity_id="user", predicate="lives_in", arguments={"city": "Austin"})
    mem_a = MemoryItem(
        memory_id="mem-a",
        uid=UID,
        version=1,
        tier=MemoryTier.long_term,
        status=MemoryItemStatus.superseded,
        processing_state=ProcessingState.processed,
        content="User dislikes cilantro",
        evidence=[ev_a],
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash=memory_content_hash(content="User dislikes cilantro", evidence_ids=["ev-a"]),
        account_generation=1,
        ledger_schema_version="knowledge_ledger.v1",
        write_reason=LedgerWriteReason.agent_reusable_conclusion,
        intent_backed=True,
        canonical_memory_id="mem-merged",
        superseded_by="mem-merged",
        promotion={"graph_plan": plan_a.model_dump(mode="json")},
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
    )
    mem_b = MemoryItem(
        memory_id="mem-b",
        uid=UID,
        version=1,
        tier=MemoryTier.long_term,
        status=MemoryItemStatus.superseded,
        processing_state=ProcessingState.processed,
        content="User lives in Austin",
        evidence=[ev_b],
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash=memory_content_hash(content="User lives in Austin", evidence_ids=["ev-b"]),
        account_generation=1,
        ledger_schema_version="knowledge_ledger.v1",
        write_reason=LedgerWriteReason.agent_reusable_conclusion,
        intent_backed=True,
        canonical_memory_id="mem-merged",
        superseded_by="mem-merged",
        promotion={"graph_plan": plan_b.model_dump(mode="json")},
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
    )
    mem_merged = MemoryItem(
        memory_id="mem-merged",
        uid=UID,
        version=1,
        tier=MemoryTier.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content="User dislikes cilantro and lives in Austin",
        evidence=[ev_agent, ev_a, ev_b],
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        ledger_commit_id="commit_2",
        ledger_sequence=2,
        source_commit_id="commit_2",
        source_commit_sequence=2,
        content_hash=memory_content_hash(
            content="User dislikes cilantro and lives in Austin",
            evidence_ids=["ev-agent", "ev-a", "ev-b"],
        ),
        account_generation=1,
        ledger_schema_version="knowledge_ledger.v1",
        write_reason=LedgerWriteReason.agent_reusable_conclusion,
        intent_backed=True,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
    )
    for ev in (ev_a, ev_b, ev_agent):
        db.docs[f"users/{UID}/memory_evidence/{ev.evidence_id}"] = ev.model_dump(mode="json")
    for item in (mem_a, mem_b, mem_merged):
        db.docs[f"users/{UID}/memory_items/{item.memory_id}"] = item.model_dump(mode="json")

    result = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)

    assert set(result["retracted_memory_ids"]) == {"mem-a", "mem-merged"}
    assert result["reactivated_memory_ids"] == ["mem-b"]
    assert db.docs[f"users/{UID}/memory_items/mem-merged"]["status"] == "tombstoned"
    assert db.docs[f"users/{UID}/memory_items/mem-a"]["status"] == "tombstoned"
    assert db.docs[f"users/{UID}/memory_items/mem-b"]["status"] == "active"
    assert db.docs[f"users/{UID}/memory_evidence/ev-a"]["source_state"] == "tombstoned"
    assert db.docs[f"users/{UID}/memory_evidence/ev-agent"]["source_state"] == "tombstoned"
    assert db.docs[f"users/{UID}/memory_evidence/ev-b"]["source_state"] == "active"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == ["User lives in Austin"]


def test_get_prompt_data_does_not_repopulate_cache_when_retraction_runs_mid_read(monkeypatch):
    monkeypatch.delenv(msi.ENV, raising=False)
    db = _FakeDb()
    db.docs[("users", UID, "memories", "mem-target")] = _legacy_doc(
        "mem-target", "User dislikes cilantro", memory_id=CONV_ID
    )
    db.docs[("users", UID, "memories", "mem-other")] = _legacy_doc(
        "mem-other", "User lives in Austin", memory_id=OTHER_CONV_ID
    )
    _wire_legacy_history(monkeypatch, db)
    service = service_mod.MemoryService(db_client=db)
    _stub_canonical_empty(monkeypatch, service)

    read_calls = 0
    original_read = service.read

    def counting_read(*args, **kwargs):
        nonlocal read_calls
        read_calls += 1
        return original_read(*args, **kwargs)

    name_calls = 0

    def retracting_get_user_name(uid):
        nonlocal name_calls
        name_calls += 1
        if name_calls == 1:
            service.retract_conversation_memories(uid, CONV_ID, claim_destructive_gate=False)
        return "Owner"

    _bind_attrs(
        monkeypatch,
        [
            (service, "read", counting_read),
            (llms_memory, "MemoryService", lambda db_client=None: service),
            (llms_memory, "get_user_name", retracting_get_user_name),
        ],
    )

    llms_memory.clear_prompt_data_cache(UID)
    try:
        llms_memory.get_prompt_data(UID)
        with llms_memory._prompt_data_cache_lock:
            assert UID not in llms_memory._prompt_data_cache

        _, baseline2, user_made2, generated2 = llms_memory.get_prompt_data(UID)
        all2 = baseline2 + user_made2 + generated2
        assert [m.id for m in all2] == ["mem-other"]
        assert all("User dislikes cilantro" not in m.content for m in all2)
        assert read_calls == 2
        with llms_memory._prompt_data_cache_lock:
            assert UID in llms_memory._prompt_data_cache

        _, baseline3, user_made3, generated3 = llms_memory.get_prompt_data(UID)
        assert [m.id for m in (baseline3 + user_made3 + generated3)] == ["mem-other"]
        assert read_calls == 2
        assert UID not in llms_memory._prompt_data_cache_inflight
        assert UID not in llms_memory._prompt_data_cache_uid_epoch
    finally:
        llms_memory.clear_prompt_data_cache(UID)


def test_get_prompt_data_mid_read_clear_all_other_uid_and_error_cleanup(monkeypatch):
    mem_v1 = MemoryDB(id="mem-v1", uid=UID, content="Old fact", created_at=NOW, updated_at=NOW)
    mem_v2 = MemoryDB(id="mem-v2", uid=UID, content="New fact", created_at=NOW, updated_at=NOW)

    read_seq = [[mem_v1], [mem_v2], [mem_v2]]
    read_idx = 0
    service = MagicMock()

    def fake_read(*args, **kwargs):
        nonlocal read_idx
        rows = read_seq[read_idx]
        read_idx += 1
        return list(rows)

    service.read.side_effect = fake_read
    _bind_attrs(monkeypatch, [(llms_memory, "MemoryService", lambda db_client=None: service)])

    llms_memory.clear_prompt_data_cache(UID)
    try:
        # Subcase A: clear_prompt_data_cache(None) mid-read prevents caching stale data.
        clear_all_calls = 0

        def clearing_all_get_user_name(_uid):
            nonlocal clear_all_calls
            clear_all_calls += 1
            if clear_all_calls == 1:
                llms_memory.clear_prompt_data_cache(None)
            return "Owner"

        _bind_attrs(monkeypatch, [(llms_memory, "get_user_name", clearing_all_get_user_name)])
        llms_memory.get_prompt_data(UID)
        with llms_memory._prompt_data_cache_lock:
            assert UID not in llms_memory._prompt_data_cache

        _, baseline, user_made, generated = llms_memory.get_prompt_data(UID)
        assert [m.id for m in (baseline + user_made + generated)] == ["mem-v2"]
        with llms_memory._prompt_data_cache_lock:
            assert UID in llms_memory._prompt_data_cache

        # Subcase B: clearing a different user does not stop UID from caching.
        llms_memory.clear_prompt_data_cache(UID)

        def clearing_other_get_user_name(_uid):
            llms_memory.clear_prompt_data_cache("other-uid")
            return "Owner"

        _bind_attrs(monkeypatch, [(llms_memory, "get_user_name", clearing_other_get_user_name)])
        llms_memory.get_prompt_data(UID)
        with llms_memory._prompt_data_cache_lock:
            assert UID in llms_memory._prompt_data_cache

        # Subcase C: exception mid-read leaves cache and tracking maps clean.
        llms_memory.clear_prompt_data_cache(UID)

        def failing_get_user_name(_uid):
            raise RuntimeError("boom")

        service.read.side_effect = None
        service.read.return_value = [mem_v2]
        _bind_attrs(monkeypatch, [(llms_memory, "get_user_name", failing_get_user_name)])
        with pytest.raises(RuntimeError, match="boom"):
            llms_memory.get_prompt_data(UID)
        with llms_memory._prompt_data_cache_lock:
            assert UID not in llms_memory._prompt_data_cache
        assert UID not in llms_memory._prompt_data_cache_inflight
        assert UID not in llms_memory._prompt_data_cache_uid_epoch
    finally:
        llms_memory.clear_prompt_data_cache(UID)


def _seed_two_step_merge_graph(db, *, user_correction_id: str | None = None):
    third_conv = "conv-live-3"
    ev_a = MemoryEvidence(
        evidence_id="ev-2s-a",
        source_type="conversation",
        source_id=CONV_ID,
        source_version="source_generation:1",
        conversation_id=CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_b = MemoryEvidence(
        evidence_id="ev-2s-b",
        source_type="conversation",
        source_id=OTHER_CONV_ID,
        source_version="source_generation:1",
        conversation_id=OTHER_CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_c = MemoryEvidence(
        evidence_id="ev-2s-c",
        source_type="conversation",
        source_id=third_conv,
        source_version="source_generation:1",
        conversation_id=third_conv,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_t1 = MemoryEvidence(
        evidence_id="ev-2s-t1",
        source_type="agent_conclusion",
        source_id="mem-t1",
        source_version="v1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_t2 = MemoryEvidence(
        evidence_id="ev-2s-t2",
        source_type="agent_conclusion",
        source_id="mem-t2",
        source_version="v1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )

    def _item(
        memory_id: str,
        content: str,
        evidence: list[MemoryEvidence],
        *,
        status: MemoryItemStatus,
        superseded_by: str | None = None,
        user_asserted: bool = False,
        predicate: str = "fact",
    ) -> MemoryItem:
        plan = PromotionGraphPlan(subject_entity_id="user", predicate=predicate, arguments={"id": memory_id})
        return MemoryItem(
            memory_id=memory_id,
            uid=UID,
            version=1,
            tier=MemoryTier.long_term,
            status=status,
            processing_state=ProcessingState.processed,
            content=content,
            evidence=evidence,
            source_state=SourceState.active,
            captured_at=NOW,
            updated_at=NOW,
            ledger_commit_id="commit_1",
            ledger_sequence=1,
            source_commit_id="commit_1",
            source_commit_sequence=1,
            content_hash=memory_content_hash(content=content, evidence_ids=[e.evidence_id for e in evidence]),
            account_generation=1,
            ledger_schema_version="knowledge_ledger.v1",
            write_reason=LedgerWriteReason.agent_reusable_conclusion,
            intent_backed=True,
            canonical_memory_id=superseded_by,
            superseded_by=superseded_by,
            promotion={"graph_plan": plan.model_dump(mode="json")},
            sensitivity_labels=[],
            visibility="private",
            user_asserted=user_asserted,
        )

    items = [
        _item("mem-a", "fact a", [ev_a], status=MemoryItemStatus.superseded, superseded_by="mem-t1", predicate="a"),
        _item("mem-b", "fact b", [ev_b], status=MemoryItemStatus.superseded, superseded_by="mem-t1", predicate="b"),
        _item("mem-c", "fact c", [ev_c], status=MemoryItemStatus.superseded, superseded_by="mem-t2", predicate="c"),
        _item(
            "mem-t1",
            "fact a and b",
            [ev_t1, ev_a, ev_b],
            status=MemoryItemStatus.superseded,
            superseded_by="mem-t2",
            predicate="t1",
        ),
        _item(
            "mem-t2",
            "fact a, b, and c",
            [ev_t2, ev_a, ev_b, ev_c],
            status=MemoryItemStatus.superseded if user_correction_id else MemoryItemStatus.active,
            superseded_by=user_correction_id,
            predicate="t2",
        ),
    ]
    all_evidence = [ev_a, ev_b, ev_c, ev_t1, ev_t2]
    if user_correction_id:
        ev_u = MemoryEvidence(
            evidence_id="ev-2s-u",
            source_type="user_correction",
            source_id=user_correction_id,
            source_version="v1",
            conversation_id=None,
            artifact_preservation=ArtifactPreservationState.preserved,
        )
        all_evidence.append(ev_u)
        items.append(
            _item(
                user_correction_id,
                "user corrected fact",
                [ev_u],
                status=MemoryItemStatus.active,
                user_asserted=True,
                predicate="u",
            )
        )
    for ev in all_evidence:
        db.docs[f"users/{UID}/memory_evidence/{ev.evidence_id}"] = ev.model_dump(mode="json")
    for item in items:
        db.docs[f"users/{UID}/memory_items/{item.memory_id}"] = item.model_dump(mode="json")


def test_two_step_merge_retraction_reactivates_intermediate_survivor_and_respects_user_correction(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    _bind_attrs(
        monkeypatch,
        [
            (canonical_adapter, "_RETRACT_CONFLICT_BACKOFF_SECONDS", (0.0,)),
            (canonical_adapter.time, "sleep", lambda *_: None),
        ],
    )

    # Deleting A tombstones T1/T2 and brings back both B and C.
    db_a = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db_a)
    _seed_two_step_merge_graph(db_a)

    res_a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db_a)
    assert set(res_a["retracted_memory_ids"]) == {"mem-a", "mem-t1", "mem-t2"}
    assert set(res_a["reactivated_memory_ids"]) == {"mem-b", "mem-c"}
    assert db_a.docs[f"users/{UID}/memory_items/mem-b"]["status"] == "active"
    assert db_a.docs[f"users/{UID}/memory_items/mem-c"]["status"] == "active"
    assert db_a.docs[f"users/{UID}/memory_evidence/ev-2s-b"]["source_state"] == "active"
    assert db_a.docs[f"users/{UID}/memory_evidence/ev-2s-c"]["source_state"] == "active"
    assert {m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db_a)} == {
        "fact b",
        "fact c",
    }

    # Deleting B tombstones T1/T2 and brings back both A and C.
    db_b = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db_b)
    _seed_two_step_merge_graph(db_b)

    res_b = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db_b)
    assert set(res_b["retracted_memory_ids"]) == {"mem-b", "mem-t1", "mem-t2"}
    assert set(res_b["reactivated_memory_ids"]) == {"mem-a", "mem-c"}
    assert {m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db_b)} == {
        "fact a",
        "fact c",
    }

    # If a surviving user correction superseded T2, merged texts mem-t1/mem-t2
    # are still tombstoned (so A's words are erased), mem-a is tombstoned,
    # mem-u stays active, and B/C stay superseded with living evidence intact.
    db_u = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db_u)
    _seed_two_step_merge_graph(db_u, user_correction_id="mem-u")

    res_u = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db_u)
    assert set(res_u["retracted_memory_ids"]) == {"mem-a", "mem-t1", "mem-t2"}
    assert res_u["reactivated_memory_ids"] == []
    assert db_u.docs[f"users/{UID}/memory_items/mem-a"]["status"] == "tombstoned"
    assert db_u.docs[f"users/{UID}/memory_items/mem-t1"]["status"] == "tombstoned"
    assert db_u.docs[f"users/{UID}/memory_items/mem-t2"]["status"] == "tombstoned"
    assert db_u.docs[f"users/{UID}/memory_evidence/ev-2s-a"]["source_state"] == "tombstoned"
    assert db_u.docs[f"users/{UID}/memory_evidence/ev-2s-b"]["source_state"] == "active"
    assert db_u.docs[f"users/{UID}/memory_evidence/ev-2s-c"]["source_state"] == "active"
    assert db_u.docs[f"users/{UID}/memory_items/mem-u"]["status"] == "active"
    assert db_u.docs[f"users/{UID}/memory_items/mem-b"]["status"] == "superseded"
    assert db_u.docs[f"users/{UID}/memory_items/mem-b"]["superseded_by"] == "mem-u"
    assert db_u.docs[f"users/{UID}/memory_items/mem-b"]["canonical_memory_id"] == "mem-u"
    assert db_u.docs[f"users/{UID}/memory_items/mem-c"]["status"] == "superseded"
    assert db_u.docs[f"users/{UID}/memory_items/mem-c"]["superseded_by"] == "mem-u"
    assert db_u.docs[f"users/{UID}/memory_items/mem-c"]["canonical_memory_id"] == "mem-u"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db_u)] == [
        "user corrected fact"
    ]


def test_rolling_deploy_old_index_rebuild_does_not_skip_legacy_memory_id_scan(monkeypatch):
    monkeypatch.delenv(msi.ENV, raising=False)
    db = _FakeDb()
    _wire_legacy_history(monkeypatch, db)
    service = service_mod.MemoryService(db_client=db)
    _stub_canonical_empty(monkeypatch, service)

    # New code populates the v2 index at epoch 0.
    service.retract_conversation_memories(UID, "fresh-donor", claim_destructive_gate=False)
    index_path = ("users", UID, "memory_state", msi.DOC)
    assert db.docs[index_path]["epoch"] == 0
    assert db.docs[index_path]["row_epoch"] == 0

    # Write a legacy memory_id-only row under fence so shared epoch advances to 2.
    with msi.fence(UID, db):
        db.docs[("users", UID, "memories", "mem-legacy-conv")] = _legacy_doc(
            "mem-legacy-conv", "Legacy row after deploy", memory_id=CONV_ID
        )
    assert db.docs[index_path]["epoch"] == 2
    assert db.docs[index_path]["writers"] == 0

    # Simulate an old revision rebuilding v1 fields via update() without memory_id links.
    db.collection("users").document(UID).collection("memory_state").document(msi.DOC).update(
        {"keys": "", "key_count": 0, "built_at": NOW, "indexed_epoch": 2}
    )

    # New code must ignore the v1 fields, scan again, and retract the legacy row.
    service.retract_conversation_memories(UID, CONV_ID, claim_destructive_gate=False)
    assert ("users", UID, "memories", "mem-legacy-conv") not in db.docs
    assert db.docs[index_path]["row_epoch"] == 2
    assert "keys" not in db.docs[index_path]


def test_malformed_legacy_memory_id_with_slash_does_not_break_memory_list(monkeypatch):
    db = _FakeDb()
    db.docs[("users", UID, "deleted_conversations", CONV_ID)] = {"id": CONV_ID}
    db.docs[("users", UID, "memories", "mem-bad")] = _legacy_doc("mem-bad", "Bad legacy ref", memory_id="a/b")
    db.docs[("users", UID, "memories", "mem-good")] = _legacy_doc("mem-good", "Live memory", memory_id=OTHER_CONV_ID)
    db.docs[("users", UID, "memories", "mem-deleted")] = _legacy_doc("mem-deleted", "Deleted memory", memory_id=CONV_ID)
    _wire_legacy_history(monkeypatch, db)
    service = service_mod.MemoryService(db_client=db)
    _stub_canonical_empty(monkeypatch, service)

    rows = service.read(UID, limit=20)
    ids = {row.id for row in rows}
    assert ids == {"mem-bad", "mem-good"}


def test_non_empty_reextraction_still_conflicts_on_merged_multi_conversation_row(monkeypatch):
    from database.memory_apply_store import ConversationSourceReplacementConflict
    from tests.unit.fixtures.canonical_memory_fakes import _sample_memory_payload

    monkeypatch.setenv("MEMORY_MODE", "write")
    _bind_attrs(
        monkeypatch,
        [
            (canonical_adapter, "_REPLACEMENT_CONFLICT_BACKOFF_SECONDS", (0.0,)),
            (canonical_adapter.time, "sleep", lambda *_: None),
        ],
    )
    db = _wire_canonical_store(monkeypatch)
    ev_a = MemoryEvidence(
        evidence_id="ev-compat-a",
        source_type="conversation",
        source_id=CONV_ID,
        source_version="source_generation:1",
        conversation_id=CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_b = MemoryEvidence(
        evidence_id="ev-compat-b",
        source_type="conversation",
        source_id=OTHER_CONV_ID,
        source_version="source_generation:1",
        conversation_id=OTHER_CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    merged = MemoryItem(
        memory_id="mem-merged-user",
        uid=UID,
        version=1,
        tier=MemoryTier.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content="User likes coffee and tea",
        evidence=[ev_a, ev_b],
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash=memory_content_hash(
            content="User likes coffee and tea", evidence_ids=["ev-compat-a", "ev-compat-b"]
        ),
        account_generation=1,
        ledger_schema_version=None,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
    )
    db.docs[f"users/{UID}/memory_evidence/ev-compat-a"] = ev_a.model_dump(mode="json")
    db.docs[f"users/{UID}/memory_evidence/ev-compat-b"] = ev_b.model_dump(mode="json")
    db.docs[f"users/{UID}/memory_items/mem-merged-user"] = merged.model_dump(mode="json")

    payload = _sample_memory_payload(uid=UID, conversation_id=CONV_ID, content="Updated A fact")
    with pytest.raises(canonical_adapter.ConversationReplacementConflictError) as exc_info:
        canonical_adapter.replace_conversation_sourced_memories(
            UID,
            CONV_ID,
            [payload],
            db_client=db,
            empty_set_intent="extraction",
        )
    assert isinstance(exc_info.value.__cause__, ConversationSourceReplacementConflict)
    assert "ev-compat-b" in str(exc_info.value.__cause__)

    assert db.docs[f"users/{UID}/memory_items/mem-merged-user"]["status"] == "active"


def test_reextraction_returning_intermediate_fact_keeps_replaced_fact_superseded(monkeypatch):
    from tests.unit.fixtures.canonical_memory_fakes import _sample_memory_payload

    monkeypatch.setenv("MEMORY_MODE", "write")
    db = _wire_canonical_store(monkeypatch)
    first_payload = _sample_memory_payload(uid=UID, conversation_id=CONV_ID, content="User likes espresso")
    first_id = first_payload["id"]

    ev_b = MemoryEvidence(
        evidence_id="ev-reextract-b",
        source_type="conversation",
        source_id=OTHER_CONV_ID,
        source_version="source_generation:1",
        conversation_id=OTHER_CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_a1 = MemoryEvidence(
        evidence_id="ev-reextract-a1",
        source_type="conversation",
        source_id=CONV_ID,
        source_version="source_generation:1",
        conversation_id=CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_a2 = MemoryEvidence(
        evidence_id="ev-reextract-a2",
        source_type="conversation",
        source_id=CONV_ID,
        source_version="source_generation:1",
        conversation_id=CONV_ID,
        artifact_preservation=ArtifactPreservationState.preserved,
    )

    def _item(
        memory_id: str,
        content: str,
        evidence: list[MemoryEvidence],
        *,
        status: MemoryItemStatus,
        superseded_by: str | None = None,
        predicate: str = "fact",
    ) -> MemoryItem:
        plan = PromotionGraphPlan(subject_entity_id="user", predicate=predicate, arguments={"id": memory_id})
        return MemoryItem(
            memory_id=memory_id,
            uid=UID,
            version=1,
            tier=MemoryTier.long_term,
            status=status,
            processing_state=ProcessingState.processed,
            content=content,
            evidence=evidence,
            source_state=SourceState.active,
            captured_at=NOW,
            updated_at=NOW,
            ledger_commit_id="commit_1",
            ledger_sequence=1,
            source_commit_id="commit_1",
            source_commit_sequence=1,
            content_hash=memory_content_hash(content=content, evidence_ids=[ev.evidence_id for ev in evidence]),
            account_generation=1,
            ledger_schema_version=None,
            canonical_memory_id=superseded_by,
            superseded_by=superseded_by,
            promotion={"graph_plan": plan.model_dump(mode="json")},
            sensitivity_labels=[],
            visibility="private",
            user_asserted=False,
        )

    for ev in (ev_b, ev_a1, ev_a2):
        db.docs[f"users/{UID}/memory_evidence/{ev.evidence_id}"] = ev.model_dump(mode="json")
    for item in (
        _item("mem-old-b", "Old fact from B", [ev_b], status=MemoryItemStatus.superseded, superseded_by=first_id),
        _item(
            first_id,
            "User likes espresso",
            [ev_a1],
            status=MemoryItemStatus.superseded,
            superseded_by="mem-second-a",
        ),
        _item("mem-second-a", "Second fact from A", [ev_a2], status=MemoryItemStatus.active),
    ):
        db.docs[f"users/{UID}/memory_items/{item.memory_id}"] = item.model_dump(mode="json")

    result = canonical_adapter.replace_conversation_sourced_memories(
        UID,
        CONV_ID,
        [first_payload],
        db_client=db,
        empty_set_intent="extraction",
    )
    assert result["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/{first_id}"]["status"] == "active"
    assert db.docs[f"users/{UID}/memory_items/mem-second-a"]["status"] == "tombstoned"
    assert db.docs[f"users/{UID}/memory_items/mem-old-b"]["status"] == "superseded"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == ["User likes espresso"]


def _conv_evidence(evidence_id: str, conversation_id: str) -> MemoryEvidence:
    return MemoryEvidence(
        evidence_id=evidence_id,
        source_type="conversation",
        source_id=conversation_id,
        source_version="source_generation:1",
        conversation_id=conversation_id,
        artifact_preservation=ArtifactPreservationState.preserved,
    )


def _agent_evidence(
    evidence_id: str,
    change_id: str,
    *,
    conversation_id: str | None = None,
) -> MemoryEvidence:
    return MemoryEvidence(
        evidence_id=evidence_id,
        source_type="agent_conclusion",
        source_id=change_id,
        source_version="v1",
        conversation_id=conversation_id,
        artifact_preservation=ArtifactPreservationState.not_applicable,
    )


def _ledger_fact(
    memory_id: str,
    content: str,
    evidence: list[MemoryEvidence],
    *,
    status: MemoryItemStatus = MemoryItemStatus.active,
    superseded_by: str | None = None,
    valid_to: datetime | None = None,
    user_asserted: bool = False,
    with_graph_plan: bool = False,
    graph_ready: bool = False,
    predicate: str = "fact",
    write_reason: LedgerWriteReason = LedgerWriteReason.agent_reusable_conclusion,
) -> MemoryItem:
    promotion = None
    graph_assertion_id = None
    graph_plan_hash = None
    if with_graph_plan:
        plan = PromotionGraphPlan(subject_entity_id="user", predicate=predicate, arguments={"id": memory_id})
        promotion = {"graph_plan": plan.model_dump(mode="json")}
        if graph_ready:
            graph_assertion_id = f"mga_initial_{memory_id}"
            graph_plan_hash = plan.plan_hash
    return MemoryItem(
        memory_id=memory_id,
        uid=UID,
        version=1,
        tier=MemoryTier.long_term,
        status=status,
        processing_state=ProcessingState.processed,
        content=content,
        evidence=evidence,
        source_state=SourceState.active,
        captured_at=NOW,
        updated_at=NOW,
        valid_from=NOW,
        valid_to=valid_to,
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash=memory_content_hash(content=content, evidence_ids=[ev.evidence_id for ev in evidence]),
        account_generation=1,
        ledger_schema_version="knowledge_ledger.v1",
        write_reason=write_reason,
        intent_backed=True,
        canonical_memory_id=superseded_by,
        superseded_by=superseded_by,
        promotion=promotion,
        graph_ready=graph_ready,
        graph_assertion_id=graph_assertion_id,
        graph_plan_hash=graph_plan_hash,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=user_asserted,
    )


def _seed_canonical(db, items: list[MemoryItem], evidence: list[MemoryEvidence]) -> None:
    for ev in evidence:
        db.docs[f"users/{UID}/memory_evidence/{ev.evidence_id}"] = ev.model_dump(mode="json")
    for item in items:
        db.docs[f"users/{UID}/memory_items/{item.memory_id}"] = item.model_dump(mode="json")


def test_record_change_replacement_and_multi_step_chain_keep_supported_facts_on_delete(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_c = "conv-live-c"

    # Case 1: "Works at Acme" (A) replaced by "Works at Globex" citing B. Delete A -> Globex stays.
    db1 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db1)
    ev_a = _conv_evidence("ev-r1-a", CONV_ID)
    ev_b = _agent_evidence("ev-r1-b", "chg-r1", conversation_id=OTHER_CONV_ID)
    _seed_canonical(
        db1,
        [
            _ledger_fact(
                "mem-acme",
                "Works at Acme",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-globex",
                valid_to=NOW,
            ),
            _ledger_fact("mem-globex", "Works at Globex", [ev_b, ev_a]),
        ],
        [ev_a, ev_b],
    )
    res1 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db1)
    assert res1["retracted_memory_ids"] == ["mem-acme"]
    assert res1["reactivated_memory_ids"] == []
    assert db1.docs[f"users/{UID}/memory_items/mem-acme"]["status"] == "tombstoned"
    globex = db1.docs[f"users/{UID}/memory_items/mem-globex"]
    assert globex["status"] == "active"
    assert CONV_ID not in globex["source_ids"]
    assert OTHER_CONV_ID in globex["source_ids"]
    assert db1.docs[f"users/{UID}/memory_evidence/ev-r1-a"]["source_state"] == "tombstoned"
    assert db1.docs[f"users/{UID}/memory_evidence/ev-r1-b"]["source_state"] == "active"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db1)] == ["Works at Globex"]

    # Case 2: Acme (A, with graph plan) replaced by Globex citing B and C. Delete B -> Globex stays.
    db2 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db2)
    ev_a2 = _conv_evidence("ev-r2-a", CONV_ID)
    ev_b2 = _agent_evidence("ev-r2-b", "chg-r2", conversation_id=OTHER_CONV_ID)
    ev_c2 = _agent_evidence("ev-r2-c", "chg-r2", conversation_id=conv_c)
    _seed_canonical(
        db2,
        [
            _ledger_fact(
                "mem-acme-2",
                "Works at Acme",
                [ev_a2],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-globex-2",
                valid_to=NOW,
                with_graph_plan=True,
                predicate="employer",
            ),
            _ledger_fact("mem-globex-2", "Works at Globex", [ev_b2, ev_c2, ev_a2]),
        ],
        [ev_a2, ev_b2, ev_c2],
    )
    res2 = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db2)
    assert res2["retracted_memory_ids"] == []
    assert res2["reactivated_memory_ids"] == []
    assert db2.docs[f"users/{UID}/memory_items/mem-acme-2"]["status"] == "superseded"
    globex2 = db2.docs[f"users/{UID}/memory_items/mem-globex-2"]
    assert globex2["status"] == "active"
    assert OTHER_CONV_ID not in globex2["source_ids"]
    assert conv_c in globex2["source_ids"]
    assert db2.docs[f"users/{UID}/memory_evidence/ev-r2-b"]["source_state"] == "tombstoned"
    assert db2.docs[f"users/{UID}/memory_evidence/ev-r2-c"]["source_state"] == "active"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2)] == ["Works at Globex"]

    # Case 3: Boston (A) -> Austin (citing B) -> Denver (citing C). Delete A -> Denver stays.
    db3 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db3)
    ev_a3 = _conv_evidence("ev-r3-a", CONV_ID)
    ev_b3 = _agent_evidence("ev-r3-b", "chg-r3-1", conversation_id=OTHER_CONV_ID)
    ev_c3 = _agent_evidence("ev-r3-c", "chg-r3-2", conversation_id=conv_c)
    _seed_canonical(
        db3,
        [
            _ledger_fact(
                "mem-boston",
                "Lives in Boston",
                [ev_a3],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-austin",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-austin",
                "Lives in Austin",
                [ev_b3, ev_a3],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-denver",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-denver",
                "Lives in Denver",
                [ev_c3, ev_b3, ev_a3],
                with_graph_plan=True,
                graph_ready=True,
                predicate="city",
            ),
        ],
        [ev_a3, ev_b3, ev_c3],
    )
    res3 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db3)
    assert res3["retracted_memory_ids"] == ["mem-boston"]
    assert res3["reactivated_memory_ids"] == []
    denver = db3.docs[f"users/{UID}/memory_items/mem-denver"]
    assert denver["status"] == "active"
    assert CONV_ID not in denver["source_ids"]
    assert OTHER_CONV_ID in denver["source_ids"]
    assert conv_c in denver["source_ids"]
    denver_assertion = db3.docs[f"users/{UID}/memory_graph_assertions/mem-denver"]
    assert denver["graph_assertion_id"] == denver_assertion["assertion_id"]
    assert denver_assertion["evidence_ids"] == ["ev-r3-b", "ev-r3-c"]
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db3)] == ["Lives in Denver"]


def test_merged_fact_reactivation_clears_valid_to_allows_edit_and_lists_all_tombstoned_evidence(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)
    ev_a = _conv_evidence("ev-dog-a", CONV_ID)
    ev_b = _conv_evidence("ev-dog-b", OTHER_CONV_ID)
    ev_merge = _agent_evidence("ev-dog-merge", "chg-dog-merge")
    _seed_canonical(
        db,
        [
            _ledger_fact(
                "mem-dog-a",
                "Has a dog",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-dog-merged",
                valid_to=NOW,
                with_graph_plan=True,
                predicate="pet",
            ),
            _ledger_fact(
                "mem-dog-b",
                "Dog is called Rex",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-dog-merged",
                valid_to=NOW,
                with_graph_plan=True,
                predicate="pet_name",
            ),
            _ledger_fact("mem-dog-merged", "Has a dog named Rex", [ev_merge, ev_a, ev_b]),
        ],
        [ev_a, ev_b, ev_merge],
    )

    result = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert set(result["retracted_memory_ids"]) == {"mem-dog-a", "mem-dog-merged"}
    assert result["reactivated_memory_ids"] == ["mem-dog-b"]
    # Receipt and result must list both conversation evidence and removed agent_conclusion evidence.
    assert set(result["tombstoned_evidence_ids"]) == {"ev-dog-a", "ev-dog-merge"}
    receipt_docs = [doc for path, doc in db.docs.items() if path.startswith(f"users/{UID}/memory_source_replacements/")]
    assert len(receipt_docs) == 1
    assert set(receipt_docs[0]["tombstoned_evidence_ids"]) == {"ev-dog-a", "ev-dog-merge"}

    rex_doc = db.docs[f"users/{UID}/memory_items/mem-dog-b"]
    assert rex_doc["status"] == "active"
    assert rex_doc["valid_to"] is None
    assert rex_doc["superseded_by"] is None

    # Confirm MemoryService._correct_ledger_fact accepts editing the reactivated row.
    rex_item = MemoryItem.model_validate(rex_doc)
    amended: list[str] = []

    def _fake_amend(uid, prior_id, content, **_kwargs):
        amended.append(f"{prior_id}:{content}")
        return "mem-dog-b-v2"

    _bind_attrs(
        monkeypatch,
        [
            (service_mod, "amend_fact", _fake_amend),
            (service_mod.MemoryService, "_canonical_item_for_lineage", lambda self, u, mid: rex_item),
            (service_mod.MemoryService, "_is_exact_ledger_fact_correction", lambda *a, **k: True),
        ],
    )
    service = service_mod.MemoryService(db_client=db)
    edited = service._correct_ledger_fact(UID, rex_item, "Dog is called Max")
    assert amended == ["mem-dog-b:Dog is called Max"]
    assert edited.id == "mem-dog-b"


def test_reopened_fact_and_typed_fact_merge_correction_preserve_user_work_on_delete(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")

    # Reopened closed fact from A keeps A's evidence next to explicit_user_reopen.
    db_reopen = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db_reopen)
    ev_a = _conv_evidence("ev-ro-a", CONV_ID)
    ev_reopen = MemoryEvidence(
        evidence_id="ev-ro-user",
        source_type="explicit_user_reopen",
        source_id="mem-closed-a",
        source_version="item_revision:1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    _seed_canonical(
        db_reopen,
        [
            _ledger_fact(
                "mem-closed-a",
                "Prefers aisle seats",
                [ev_a],
                status=MemoryItemStatus.superseded,
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-reopened",
                "Prefers aisle seats",
                [ev_reopen, ev_a],
                user_asserted=True,
                write_reason=LedgerWriteReason.direct_user_statement,
            ),
        ],
        [ev_a, ev_reopen],
    )
    res_ro = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db_reopen)
    assert res_ro["retracted_memory_ids"] == ["mem-closed-a"]
    reopened_doc = db_reopen.docs[f"users/{UID}/memory_items/mem-reopened"]
    assert reopened_doc["status"] == "active"
    assert CONV_ID not in reopened_doc["source_ids"]
    assert db_reopen.docs[f"users/{UID}/memory_evidence/ev-ro-a"]["source_state"] == "tombstoned"
    assert db_reopen.docs[f"users/{UID}/memory_evidence/ev-ro-user"]["source_state"] == "active"

    # Typed fact merged with A, then corrected by the person: delete A keeps correction and typed evidence.
    db_typed = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db_typed)
    ev_ta = _conv_evidence("ev-tm-a", CONV_ID)
    ev_typed = MemoryEvidence(
        evidence_id="ev-tm-typed",
        source_type="explicit_user_statement",
        source_id="manual-note-1",
        source_version="v1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_merge = _agent_evidence("ev-tm-merge", "chg-tm-merge")
    ev_corr = MemoryEvidence(
        evidence_id="ev-tm-corr",
        source_type="explicit_user_correction",
        source_id="mem-tm-merged",
        source_version="item_revision:1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    _seed_canonical(
        db_typed,
        [
            _ledger_fact(
                "mem-tm-a",
                "Lives in Pune",
                [ev_ta],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-tm-merged",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-tm-typed",
                "Works remotely",
                [ev_typed],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-tm-merged",
                valid_to=NOW,
                user_asserted=True,
                write_reason=LedgerWriteReason.direct_user_statement,
            ),
            _ledger_fact(
                "mem-tm-merged",
                "Lives in Pune and works remotely",
                [ev_merge, ev_typed, ev_ta],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-tm-corr",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-tm-corr",
                "Lives in Mumbai and works remotely",
                [ev_corr],
                user_asserted=True,
                write_reason=LedgerWriteReason.direct_user_statement,
            ),
        ],
        [ev_ta, ev_typed, ev_merge, ev_corr],
    )
    res_tm = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db_typed)
    assert set(res_tm["retracted_memory_ids"]) == {"mem-tm-a", "mem-tm-merged"}
    assert db_typed.docs[f"users/{UID}/memory_items/mem-tm-corr"]["status"] == "active"
    assert db_typed.docs[f"users/{UID}/memory_items/mem-tm-typed"]["status"] == "superseded"
    assert db_typed.docs[f"users/{UID}/memory_items/mem-tm-typed"]["superseded_by"] == "mem-tm-corr"
    assert db_typed.docs[f"users/{UID}/memory_items/mem-tm-typed"]["canonical_memory_id"] == "mem-tm-corr"
    assert db_typed.docs[f"users/{UID}/memory_evidence/ev-tm-typed"]["source_state"] == "active"
    assert db_typed.docs[f"users/{UID}/memory_evidence/ev-tm-a"]["source_state"] == "tombstoned"
    assert db_typed.docs[f"users/{UID}/memory_items/mem-tm-merged"]["status"] == "tombstoned"
    assert not any(
        "Lives in Pune" in (doc.get("content") or "")
        for path, doc in db_typed.docs.items()
        if path.startswith(f"users/{UID}/memory_items/") and doc.get("status") != "tombstoned"
    )


def test_deleted_conversation_predecessor_not_reactivated_and_account_deletion_fences_writes(monkeypatch):
    from database.conversation_effect_fence import ConversationEffectFenced

    monkeypatch.setenv("MEMORY_MODE", "write")

    # Predecessor B is already in deleted_conversations: deleting A must not bring B back.
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)
    db.docs[f"users/{UID}/deleted_conversations/{OTHER_CONV_ID}"] = {"id": OTHER_CONV_ID}
    ev_a = _conv_evidence("ev-del-a", CONV_ID)
    ev_b = _conv_evidence("ev-del-b", OTHER_CONV_ID)
    ev_merge = _agent_evidence("ev-del-merge", "chg-del-merge")
    _seed_canonical(
        db,
        [
            _ledger_fact(
                "mem-del-a",
                "Has a dog",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-del-merged",
                valid_to=NOW,
                with_graph_plan=True,
                predicate="pet",
            ),
            _ledger_fact(
                "mem-del-b",
                "Dog is called Rex",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-del-merged",
                valid_to=NOW,
                with_graph_plan=True,
                predicate="pet_name",
            ),
            _ledger_fact("mem-del-merged", "Has a dog named Rex", [ev_merge, ev_a, ev_b]),
        ],
        [ev_a, ev_b, ev_merge],
    )
    res = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert set(res["retracted_memory_ids"]) == {"mem-del-a", "mem-del-merged"}
    assert res["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-del-b"]["status"] == "superseded"

    # Active account deletion must fence non-empty writes inside the transaction even when effect_source is None.
    from database import memory_apply_store as apply_store

    db_fence = _wire_canonical_store(monkeypatch)
    control = MemoryControlState.model_validate(db_fence.docs[f"users/{UID}/memory_state/apply_control"])
    db_fence.docs[f"account_deletions/{UID}"] = {"wipe_status": "running"}
    with pytest.raises(ConversationEffectFenced):
        apply_store.replace_conversation_source_firestore(
            uid=UID,
            conversation_id=CONV_ID,
            replacement_id="repl-fence-check",
            replacement_digest="digest-fence-check",
            replacement_operation=SimpleNamespace(operation_id="op-fence-check"),
            observed_control=control,
            expected_source_items=[],
            expected_reactivation_items=[],
            writes=[SimpleNamespace(operation=None, patch_payload={}, evidence=[])],
            deletion_gate_token=None,
            require_deletion_gate=False,
            effect_source=None,
            db_client=db_fence,
        )
    assert not any(path.startswith(f"users/{UID}/memory_items/") for path in db_fence.docs)


def test_legacy_memory_id_edited_typed_multi_source_and_read_does_not_mutate(monkeypatch):
    import copy

    db = _FakeDb()
    db.docs[("users", UID, "deleted_conversations", CONV_ID)] = {"id": CONV_ID}
    db.docs[("users", UID, "memories", "mem-edited")] = {
        **_legacy_doc("mem-edited", "User edited this note", memory_id=CONV_ID),
        "edited": True,
    }
    db.docs[("users", UID, "memories", "mem-manual")] = {
        **_legacy_doc("mem-manual", "User typed this note", memory_id=CONV_ID),
        "manually_added": True,
    }
    db.docs[("users", UID, "memories", "mem-multi")] = {
        **_legacy_doc("mem-multi", "Supported by live B too", memory_id=CONV_ID),
        "evidence": [
            {
                "evidence_id": "ev-legacy-b",
                "source_type": "conversation",
                "source_id": OTHER_CONV_ID,
                "independence_group": OTHER_CONV_ID,
            }
        ],
    }
    db.docs[("users", UID, "memories", "mem-only-a")] = _legacy_doc(
        "mem-only-a", "Only linked to deleted A", memory_id=CONV_ID
    )
    _wire_legacy_history(monkeypatch, db)
    service = service_mod.MemoryService(db_client=db)
    _stub_canonical_empty(monkeypatch, service)

    before_read = copy.deepcopy(db.docs)
    rows = service.read(UID, limit=20)
    assert {row.id for row in rows} == {"mem-edited", "mem-manual", "mem-multi"}
    # Reading must never mutate or delete anything in storage.
    assert db.docs == before_read

    # Removing the tombstone restores visibility of the hidden row.
    db.docs.pop(("users", UID, "deleted_conversations", CONV_ID))
    restored_rows = service.read(UID, limit=20)
    assert {row.id for row in restored_rows} == {"mem-edited", "mem-manual", "mem-multi", "mem-only-a"}

    # Deleting A via retract_conversation_memories leaves the edited row intact and removes mem-only-a.
    service.retract_conversation_memories(UID, CONV_ID, claim_destructive_gate=False)
    assert ("users", UID, "memories", "mem-edited") in db.docs
    assert ("users", UID, "memories", "mem-manual") in db.docs
    assert ("users", UID, "memories", "mem-multi") in db.docs
    assert ("users", UID, "memories", "mem-only-a") not in db.docs


def test_merged_and_replaced_facts_without_graph_plans_follow_full_deletion_rule(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_c = "conv-live-c"

    # Row 1: "Has a dog" (A) + "Dog is called Rex" (B), merged (no graph plan). Delete A -> Rex active.
    db1 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db1)
    ev_a1 = _conv_evidence("ev-m1-a", CONV_ID)
    ev_b1 = _conv_evidence("ev-m1-b", OTHER_CONV_ID)
    ev_m1 = _agent_evidence("ev-m1-merge", "chg-m1")
    _seed_canonical(
        db1,
        [
            _ledger_fact(
                "mem-m1-dog",
                "Has a dog",
                [ev_a1],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m1-merged",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-m1-rex",
                "Dog is called Rex",
                [ev_b1],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m1-merged",
                valid_to=NOW,
            ),
            _ledger_fact("mem-m1-merged", "Has a dog called Rex", [ev_m1, ev_a1, ev_b1]),
        ],
        [ev_a1, ev_b1, ev_m1],
    )
    res1 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db1)
    assert set(res1["retracted_memory_ids"]) == {"mem-m1-dog", "mem-m1-merged"}
    assert res1["reactivated_memory_ids"] == ["mem-m1-rex"]
    rex1 = db1.docs[f"users/{UID}/memory_items/mem-m1-rex"]
    assert rex1["status"] == "active"
    assert rex1["valid_to"] is None
    assert rex1["graph_ready"] is False
    assert f"users/{UID}/memory_graph_assertions/mem-m1-rex" not in db1.docs
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db1)] == ["Dog is called Rex"]

    # Row 2: Same setup. Delete B -> "Has a dog" active; then delete A -> nothing left.
    db2 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db2)
    ev_a2 = _conv_evidence("ev-m2-a", CONV_ID)
    ev_b2 = _conv_evidence("ev-m2-b", OTHER_CONV_ID)
    ev_m2 = _agent_evidence("ev-m2-merge", "chg-m2")
    _seed_canonical(
        db2,
        [
            _ledger_fact(
                "mem-m2-dog",
                "Has a dog",
                [ev_a2],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m2-merged",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-m2-rex",
                "Dog is called Rex",
                [ev_b2],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m2-merged",
                valid_to=NOW,
            ),
            _ledger_fact("mem-m2-merged", "Has a dog called Rex", [ev_m2, ev_a2, ev_b2]),
        ],
        [ev_a2, ev_b2, ev_m2],
    )
    res2b = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db2)
    assert set(res2b["retracted_memory_ids"]) == {"mem-m2-rex", "mem-m2-merged"}
    assert res2b["reactivated_memory_ids"] == ["mem-m2-dog"]
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2)] == ["Has a dog"]
    res2a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db2)
    assert res2a["retracted_memory_ids"] == ["mem-m2-dog"]
    assert canonical_adapter.read_canonical_memories(UID, db_client=db2) == []

    # Row 3: "Has a dog" typed by the person, merged with "Dog is called Rex" (A). Delete A -> "Has a dog".
    db3 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db3)
    ev_typed = MemoryEvidence(
        evidence_id="ev-m3-typed",
        source_type="explicit_user_statement",
        source_id="typed-note-1",
        source_version="v1",
        conversation_id=None,
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    ev_a3 = _conv_evidence("ev-m3-a", CONV_ID)
    ev_m3 = _agent_evidence("ev-m3-merge", "chg-m3")
    _seed_canonical(
        db3,
        [
            _ledger_fact(
                "mem-m3-dog",
                "Has a dog",
                [ev_typed],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m3-merged",
                valid_to=NOW,
                user_asserted=True,
                write_reason=LedgerWriteReason.direct_user_statement,
            ),
            _ledger_fact(
                "mem-m3-rex",
                "Dog is called Rex",
                [ev_a3],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m3-merged",
                valid_to=NOW,
            ),
            _ledger_fact("mem-m3-merged", "Has a dog called Rex", [ev_m3, ev_typed, ev_a3]),
        ],
        [ev_typed, ev_a3, ev_m3],
    )
    res3 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db3)
    assert set(res3["retracted_memory_ids"]) == {"mem-m3-rex", "mem-m3-merged"}
    assert res3["reactivated_memory_ids"] == ["mem-m3-dog"]
    assert db3.docs[f"users/{UID}/memory_evidence/ev-m3-typed"]["source_state"] == "active"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db3)] == ["Has a dog"]

    # Row 4: "Works at Acme" (A and C), replaced by "Works at Globex" citing only A (+ inherited A and C).
    # Delete A -> Acme active citing only C; Globex tombstoned.
    db4 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db4)
    ev_a4 = _conv_evidence("ev-m4-a", CONV_ID)
    ev_c4 = _conv_evidence("ev-m4-c", conv_c)
    ev_g4 = _agent_evidence("ev-m4-globex", "chg-m4", conversation_id=CONV_ID)
    _seed_canonical(
        db4,
        [
            _ledger_fact(
                "mem-m4-acme",
                "Works at Acme",
                [ev_a4, ev_c4],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m4-globex",
                valid_to=NOW,
            ),
            _ledger_fact("mem-m4-globex", "Works at Globex", [ev_g4, ev_a4, ev_c4]),
        ],
        [ev_a4, ev_c4, ev_g4],
    )
    res4 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db4)
    assert res4["retracted_memory_ids"] == ["mem-m4-globex"]
    assert res4["reactivated_memory_ids"] == ["mem-m4-acme"]
    acme4 = db4.docs[f"users/{UID}/memory_items/mem-m4-acme"]
    assert acme4["status"] == "active"
    assert acme4["valid_to"] is None
    assert acme4["graph_ready"] is False
    assert acme4["source_ids"] == [conv_c]
    assert db4.docs[f"users/{UID}/memory_evidence/ev-m4-a"]["source_state"] == "tombstoned"
    assert db4.docs[f"users/{UID}/memory_evidence/ev-m4-globex"]["source_state"] == "tombstoned"
    assert db4.docs[f"users/{UID}/memory_evidence/ev-m4-c"]["source_state"] == "active"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db4)] == ["Works at Acme"]

    # Row 5: "Has a dog" (A) + "Dog is called Rex" (C) merged, replaced by "Rex moved out" citing only A.
    # Delete A -> "Dog is called Rex" active.
    db5 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db5)
    ev_a5 = _conv_evidence("ev-m5-a", CONV_ID)
    ev_c5 = _conv_evidence("ev-m5-c", conv_c)
    ev_m5 = _agent_evidence("ev-m5-merge", "chg-m5-1")
    ev_r5 = _agent_evidence("ev-m5-moved", "chg-m5-2", conversation_id=CONV_ID)
    _seed_canonical(
        db5,
        [
            _ledger_fact(
                "mem-m5-dog",
                "Has a dog",
                [ev_a5],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m5-merged",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-m5-rex",
                "Dog is called Rex",
                [ev_c5],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m5-merged",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-m5-merged",
                "Has a dog called Rex",
                [ev_m5, ev_a5, ev_c5],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-m5-moved",
                valid_to=NOW,
            ),
            _ledger_fact("mem-m5-moved", "Rex moved out", [ev_r5, ev_m5, ev_a5, ev_c5]),
        ],
        [ev_a5, ev_c5, ev_m5, ev_r5],
    )
    res5 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db5)
    assert set(res5["retracted_memory_ids"]) == {"mem-m5-dog", "mem-m5-merged", "mem-m5-moved"}
    assert res5["reactivated_memory_ids"] == ["mem-m5-rex"]
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db5)] == ["Dog is called Rex"]

    # Row 6: Fact from A and B that the person only accepted, B was deleted earlier. Delete A -> nothing left.
    db6 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db6)
    db6.docs[f"users/{UID}/deleted_conversations/{OTHER_CONV_ID}"] = {"id": OTHER_CONV_ID}
    ev_a6 = _conv_evidence("ev-m6-a", CONV_ID)
    ev_b6 = _conv_evidence("ev-m6-b", OTHER_CONV_ID)
    accepted = _ledger_fact(
        "mem-m6-accepted",
        "Prefers espresso",
        [ev_a6, ev_b6],
        user_asserted=True,
    ).model_copy(update={"promotion": {"review_decision": "accept"}})
    _seed_canonical(db6, [accepted], [ev_a6, ev_b6])
    res6 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db6)
    assert res6["retracted_memory_ids"] == ["mem-m6-accepted"]
    assert res6["reactivated_memory_ids"] == []
    assert canonical_adapter.read_canonical_memories(UID, db_client=db6) == []


def test_nested_merge_surviving_replacement_and_reactivated_source_graph_plan(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_c = "conv-live-c"
    conv_d = "conv-live-d"

    # Nested merge: (A + B -> M1) + C -> M2. Delete A -> M2, M1, A tombstoned; B and C both reactivate.
    db1 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db1)
    ev_a = _conv_evidence("ev-n1-a", CONV_ID)
    ev_b = _conv_evidence("ev-n1-b", OTHER_CONV_ID)
    ev_c = _conv_evidence("ev-n1-c", conv_c)
    ev_m1 = _agent_evidence("ev-n1-m1", "chg-n1-1")
    ev_m2 = _agent_evidence("ev-n1-m2", "chg-n1-2")
    _seed_canonical(
        db1,
        [
            _ledger_fact(
                "mem-n1-a",
                "Fact A",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-n1-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-n1-b",
                "Fact B",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-n1-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-n1-m1",
                "Fact A and B",
                [ev_m1, ev_a, ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-n1-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-n1-c",
                "Fact C",
                [ev_c],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-n1-m2",
                valid_to=NOW,
            ),
            _ledger_fact("mem-n1-m2", "Fact A, B, and C", [ev_m2, ev_m1, ev_a, ev_b, ev_c]),
        ],
        [ev_a, ev_b, ev_c, ev_m1, ev_m2],
    )
    res1 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db1)
    assert set(res1["retracted_memory_ids"]) == {"mem-n1-a", "mem-n1-m1", "mem-n1-m2"}
    assert set(res1["reactivated_memory_ids"]) == {"mem-n1-b", "mem-n1-c"}
    assert sorted(m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db1)) == [
        "Fact B",
        "Fact C",
    ]

    # Merged (A + B -> M) replaced by active "Now has a cat" citing living C,
    # using review_memory_hygiene.py-style per-conversation agent_conclusion
    # evidence on M (inherited by Cat). Verify ALL sequential delete orders
    # with and without graph plans.
    def _seed_merge_with_replacement(db, *, with_plan: bool) -> None:
        ev_a2 = _conv_evidence("ev-n2-a", CONV_ID)
        ev_b2 = _conv_evidence("ev-n2-b", OTHER_CONV_ID)
        ev_m2_a = _agent_evidence("ev-n2-m-a", "chg-n2-1", conversation_id=CONV_ID)
        ev_m2_b = _agent_evidence("ev-n2-m-b", "chg-n2-1", conversation_id=OTHER_CONV_ID)
        ev_c2 = _agent_evidence("ev-n2-c", "chg-n2-2", conversation_id=conv_c)
        _seed_canonical(
            db,
            [
                _ledger_fact(
                    "mem-n2-a",
                    "Has a dog",
                    [ev_a2],
                    status=MemoryItemStatus.superseded,
                    superseded_by="mem-n2-m",
                    valid_to=NOW,
                    with_graph_plan=with_plan,
                    predicate="pet_a",
                ),
                _ledger_fact(
                    "mem-n2-b",
                    "Likes pets",
                    [ev_b2],
                    status=MemoryItemStatus.superseded,
                    superseded_by="mem-n2-m",
                    valid_to=NOW,
                    with_graph_plan=with_plan,
                    predicate="pet_pref",
                ),
                _ledger_fact(
                    "mem-n2-m",
                    "Has a dog and likes pets",
                    [ev_m2_a, ev_m2_b, ev_a2, ev_b2],
                    status=MemoryItemStatus.superseded,
                    superseded_by="mem-n2-cat",
                    valid_to=NOW,
                    with_graph_plan=with_plan,
                    predicate="pet_merged",
                ),
                _ledger_fact(
                    "mem-n2-cat",
                    "Now has a cat",
                    [ev_c2, ev_m2_a, ev_m2_b, ev_a2, ev_b2],
                    with_graph_plan=with_plan,
                    graph_ready=with_plan,
                    predicate="pet_cat",
                ),
            ],
            [ev_a2, ev_b2, ev_m2_a, ev_m2_b, ev_c2],
        )

    for with_plan in (False, True):
        # Order 1: A -> C -> B
        db2 = _wire_canonical_store(monkeypatch)
        _seed_ledger_control(db2)
        _seed_merge_with_replacement(db2, with_plan=with_plan)
        res2 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db2)
        assert set(res2["retracted_memory_ids"]) == {"mem-n2-a", "mem-n2-m"}
        assert res2["reactivated_memory_ids"] == []
        assert db2.docs[f"users/{UID}/memory_items/mem-n2-b"]["status"] == "superseded"
        assert db2.docs[f"users/{UID}/memory_items/mem-n2-b"]["superseded_by"] == "mem-n2-cat"
        assert db2.docs[f"users/{UID}/memory_items/mem-n2-b"]["canonical_memory_id"] == "mem-n2-cat"
        assert db2.docs[f"users/{UID}/memory_evidence/ev-n2-b"]["source_state"] == "active"
        assert db2.docs[f"users/{UID}/memory_evidence/ev-n2-m-a"]["source_state"] == "tombstoned"
        assert db2.docs[f"users/{UID}/memory_evidence/ev-n2-m-b"]["source_state"] == "tombstoned"
        cat_doc = db2.docs[f"users/{UID}/memory_items/mem-n2-cat"]
        assert CONV_ID not in cat_doc["source_ids"]
        assert [ev["evidence_id"] for ev in cat_doc["evidence"]] == ["ev-n2-c", "ev-n2-b"]
        if with_plan:
            cat_assertion = db2.docs[f"users/{UID}/memory_graph_assertions/mem-n2-cat"]
            assert cat_doc["graph_assertion_id"] == cat_assertion["assertion_id"]
            assert cat_assertion["evidence_ids"] == ["ev-n2-b", "ev-n2-c"]
        assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2)] == ["Now has a cat"]

        res2_c = canonical_adapter.retract_conversation_sourced_memories(UID, conv_c, db_client=db2)
        assert res2_c["retracted_memory_ids"] == ["mem-n2-cat"]
        assert res2_c["reactivated_memory_ids"] == ["mem-n2-b"]
        b_doc = db2.docs[f"users/{UID}/memory_items/mem-n2-b"]
        assert b_doc["status"] == "active"
        assert b_doc["valid_to"] is None
        assert b_doc["graph_ready"] is with_plan
        if with_plan:
            b_assertion = db2.docs[f"users/{UID}/memory_graph_assertions/mem-n2-b"]
            assert b_doc["graph_assertion_id"] == b_assertion["assertion_id"]
            assert b_assertion["evidence_ids"] == ["ev-n2-b"]
        else:
            assert f"users/{UID}/memory_graph_assertions/mem-n2-b" not in db2.docs
        assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2)] == ["Likes pets"]

        res2_b = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db2)
        assert res2_b["retracted_memory_ids"] == ["mem-n2-b"]
        assert canonical_adapter.read_canonical_memories(UID, db_client=db2) == []

        # Order 2: C -> A -> B
        db2_cab = _wire_canonical_store(monkeypatch)
        _seed_ledger_control(db2_cab)
        _seed_merge_with_replacement(db2_cab, with_plan=with_plan)
        res_c = canonical_adapter.retract_conversation_sourced_memories(UID, conv_c, db_client=db2_cab)
        assert res_c["retracted_memory_ids"] == ["mem-n2-cat"]
        assert res_c["reactivated_memory_ids"] == ["mem-n2-m"]
        assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2_cab)] == [
            "Has a dog and likes pets"
        ]
        res_a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db2_cab)
        assert set(res_a["retracted_memory_ids"]) == {"mem-n2-a", "mem-n2-m"}
        assert res_a["reactivated_memory_ids"] == ["mem-n2-b"]
        assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2_cab)] == ["Likes pets"]
        canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db2_cab)
        assert canonical_adapter.read_canonical_memories(UID, db_client=db2_cab) == []

        # Order 3: B -> C -> A
        db2_bca = _wire_canonical_store(monkeypatch)
        _seed_ledger_control(db2_bca)
        _seed_merge_with_replacement(db2_bca, with_plan=with_plan)
        res_b = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db2_bca)
        assert set(res_b["retracted_memory_ids"]) == {"mem-n2-b", "mem-n2-m"}
        assert res_b["reactivated_memory_ids"] == []
        assert db2_bca.docs[f"users/{UID}/memory_items/mem-n2-a"]["superseded_by"] == "mem-n2-cat"
        assert db2_bca.docs[f"users/{UID}/memory_items/mem-n2-a"]["canonical_memory_id"] == "mem-n2-cat"
        assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2_bca)] == [
            "Now has a cat"
        ]
        res_c2 = canonical_adapter.retract_conversation_sourced_memories(UID, conv_c, db_client=db2_bca)
        assert res_c2["retracted_memory_ids"] == ["mem-n2-cat"]
        assert res_c2["reactivated_memory_ids"] == ["mem-n2-a"]
        assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db2_bca)] == ["Has a dog"]
        canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db2_bca)
        assert canonical_adapter.read_canonical_memories(UID, db_client=db2_bca) == []

    # Reactivated source with graph_plan (Acme A+C replaced by Globex citing only A) plus merged original D.
    db3 = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db3)
    ev_a3 = _conv_evidence("ev-n3-a", CONV_ID)
    ev_c3 = _conv_evidence("ev-n3-c", conv_c)
    ev_d3 = _conv_evidence("ev-n3-d", conv_d)
    ev_m3 = _agent_evidence("ev-n3-m", "chg-n3")
    _seed_canonical(
        db3,
        [
            _ledger_fact(
                "mem-n3-acme",
                "Works at Acme",
                [ev_a3, ev_c3],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-n3-merged",
                valid_to=NOW,
                with_graph_plan=True,
                graph_ready=True,
                predicate="employer",
            ),
            _ledger_fact(
                "mem-n3-loc",
                "Based in Austin",
                [ev_d3],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-n3-merged",
                valid_to=NOW,
            ),
            _ledger_fact("mem-n3-merged", "Works at Acme in Austin", [ev_m3, ev_a3, ev_c3, ev_d3]),
        ],
        [ev_a3, ev_c3, ev_d3, ev_m3],
    )
    res3 = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db3)
    assert res3["retracted_memory_ids"] == ["mem-n3-merged"]
    assert set(res3["reactivated_memory_ids"]) == {"mem-n3-acme", "mem-n3-loc"}
    acme3 = db3.docs[f"users/{UID}/memory_items/mem-n3-acme"]
    acme3_assertion = db3.docs[f"users/{UID}/memory_graph_assertions/mem-n3-acme"]
    assert acme3["source_ids"] == [conv_c]
    assert acme3["graph_assertion_id"] == acme3_assertion["assertion_id"]
    assert acme3_assertion["evidence_ids"] == ["ev-n3-c"]
    assert db3.docs[f"users/{UID}/memory_items/mem-n3-loc"]["graph_ready"] is False


def test_multi_child_reparenting_under_multi_source_replacement_preserves_survivor(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_c = "conv-live-c"
    conv_d = "conv-live-d"
    conv_e = "conv-live-e"

    # (A + B -> M1) + D -> M2 -> Cat (citing living C and living E)
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)
    ev_a = _conv_evidence("ev-mc-a", CONV_ID)
    ev_b = _conv_evidence("ev-mc-b", OTHER_CONV_ID)
    ev_d = _conv_evidence("ev-mc-d", conv_d)
    ev_m1_a = _agent_evidence("ev-mc-m1-a", "chg-mc-1", conversation_id=CONV_ID)
    ev_m1_b = _agent_evidence("ev-mc-m1-b", "chg-mc-1", conversation_id=OTHER_CONV_ID)
    ev_m2_a = _agent_evidence("ev-mc-m2-a", "chg-mc-2", conversation_id=CONV_ID)
    ev_m2_b = _agent_evidence("ev-mc-m2-b", "chg-mc-2", conversation_id=OTHER_CONV_ID)
    ev_m2_d = _agent_evidence("ev-mc-m2-d", "chg-mc-2", conversation_id=conv_d)
    ev_c = _agent_evidence("ev-mc-c", "chg-mc-3", conversation_id=conv_c)
    ev_e = _agent_evidence("ev-mc-e", "chg-mc-3", conversation_id=conv_e)
    _seed_canonical(
        db,
        [
            _ledger_fact(
                "mem-mc-a",
                "Fact A",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mc-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mc-b",
                "Fact B",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mc-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mc-m1",
                "Fact A and B",
                [ev_m1_a, ev_m1_b, ev_a, ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mc-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mc-d",
                "Fact D",
                [ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mc-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mc-m2",
                "Fact A, B, and D",
                [ev_m2_a, ev_m2_b, ev_m2_d, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mc-cat",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mc-cat",
                "Now has a cat",
                [ev_c, ev_e, ev_m2_a, ev_m2_b, ev_m2_d, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
            ),
        ],
        [ev_a, ev_b, ev_d, ev_m1_a, ev_m1_b, ev_m2_a, ev_m2_b, ev_m2_d, ev_c, ev_e],
    )

    # Delete A: M1, M2, A tombstoned; B and D both re-parented to Cat; Cat stays active.
    res_a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert set(res_a["retracted_memory_ids"]) == {"mem-mc-a", "mem-mc-m1", "mem-mc-m2"}
    assert res_a["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-mc-b"]["superseded_by"] == "mem-mc-cat"
    assert db.docs[f"users/{UID}/memory_items/mem-mc-d"]["superseded_by"] == "mem-mc-cat"
    cat = db.docs[f"users/{UID}/memory_items/mem-mc-cat"]
    assert {ev["evidence_id"] for ev in cat["evidence"]} == {"ev-mc-c", "ev-mc-e", "ev-mc-b", "ev-mc-d"}
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == ["Now has a cat"]

    # Delete C: Cat still has its own living evidence E, so having 2 re-parented non-C children must not kill it.
    res_c = canonical_adapter.retract_conversation_sourced_memories(UID, conv_c, db_client=db)
    assert res_c["retracted_memory_ids"] == []
    assert res_c["reactivated_memory_ids"] == []
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == ["Now has a cat"]

    # Delete E: Cat goes, and both B and D reactivate.
    res_e = canonical_adapter.retract_conversation_sourced_memories(UID, conv_e, db_client=db)
    assert res_e["retracted_memory_ids"] == ["mem-mc-cat"]
    assert set(res_e["reactivated_memory_ids"]) == {"mem-mc-b", "mem-mc-d"}
    assert sorted(m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)) == [
        "Fact B",
        "Fact D",
    ]


def test_deleting_reparented_child_preserves_independent_replacement_and_later_restores_sibling(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_c = "conv-live-c"
    conv_d = "conv-live-d"

    # (A + B -> M1) + D -> M2 -> Cat (conv C)
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)
    ev_a = _conv_evidence("ev-rc-a", CONV_ID)
    ev_b = _conv_evidence("ev-rc-b", OTHER_CONV_ID)
    ev_d = _conv_evidence("ev-rc-d", conv_d)
    ev_m1_a = _agent_evidence("ev-rc-m1-a", "chg-rc-1", conversation_id=CONV_ID)
    ev_m1_b = _agent_evidence("ev-rc-m1-b", "chg-rc-1", conversation_id=OTHER_CONV_ID)
    ev_m2_a = _agent_evidence("ev-rc-m2-a", "chg-rc-2", conversation_id=CONV_ID)
    ev_m2_b = _agent_evidence("ev-rc-m2-b", "chg-rc-2", conversation_id=OTHER_CONV_ID)
    ev_m2_d = _agent_evidence("ev-rc-m2-d", "chg-rc-2", conversation_id=conv_d)
    ev_c = _agent_evidence("ev-rc-c", "chg-rc-3", conversation_id=conv_c)
    _seed_canonical(
        db,
        [
            _ledger_fact(
                "mem-rc-a",
                "Fact A",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-rc-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-rc-b",
                "Fact B",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-rc-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-rc-m1",
                "Fact A and B",
                [ev_m1_a, ev_m1_b, ev_a, ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-rc-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-rc-d",
                "Fact D",
                [ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-rc-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-rc-m2",
                "Fact A, B, and D",
                [ev_m2_a, ev_m2_b, ev_m2_d, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-rc-cat",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-rc-cat",
                "Now has a cat",
                [ev_c, ev_m2_a, ev_m2_b, ev_m2_d, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
            ),
        ],
        [ev_a, ev_b, ev_d, ev_m1_a, ev_m1_b, ev_m2_a, ev_m2_b, ev_m2_d, ev_c],
    )

    # Delete A: A, M1, M2 tombstoned; B and D re-parented to Cat; Cat stays active.
    res_a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert set(res_a["retracted_memory_ids"]) == {"mem-rc-a", "mem-rc-m1", "mem-rc-m2"}
    assert res_a["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-rc-b"]["superseded_by"] == "mem-rc-cat"
    assert db.docs[f"users/{UID}/memory_items/mem-rc-d"]["superseded_by"] == "mem-rc-cat"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-rc-cat"]["evidence"]} == {
        "ev-rc-c",
        "ev-rc-b",
        "ev-rc-d",
    }

    # Delete B (a re-parented child while C and D remain alive): Cat stays active and strips ev-rc-b.
    res_b = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db)
    assert res_b["retracted_memory_ids"] == ["mem-rc-b"]
    assert res_b["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-rc-cat"]["status"] == "active"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-rc-cat"]["evidence"]} == {
        "ev-rc-c",
        "ev-rc-d",
    }
    assert db.docs[f"users/{UID}/memory_items/mem-rc-d"]["status"] == "superseded"
    assert db.docs[f"users/{UID}/memory_items/mem-rc-d"]["superseded_by"] == "mem-rc-cat"
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == ["Now has a cat"]

    # Delete C: Cat is tombstoned and D reactivates.
    res_c = canonical_adapter.retract_conversation_sourced_memories(UID, conv_c, db_client=db)
    assert res_c["retracted_memory_ids"] == ["mem-rc-cat"]
    assert res_c["reactivated_memory_ids"] == ["mem-rc-d"]
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == ["Fact D"]

    # Delete D: D is tombstoned and nothing remains.
    res_d = canonical_adapter.retract_conversation_sourced_memories(UID, conv_d, db_client=db)
    assert res_d["retracted_memory_ids"] == ["mem-rc-d"]
    assert res_d["reactivated_memory_ids"] == []
    assert canonical_adapter.read_canonical_memories(UID, db_client=db) == []


def test_deleting_reparented_child_preserves_user_evidenced_replacement(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_d = "conv-live-d"

    # (A + B -> M1) + D -> M2 -> U (direct user evidence, user_asserted=False)
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)
    ev_a = _conv_evidence("ev-mu-a", CONV_ID)
    ev_b = _conv_evidence("ev-mu-b", OTHER_CONV_ID)
    ev_d = _conv_evidence("ev-mu-d", conv_d)
    ev_m1_a = _agent_evidence("ev-mu-m1-a", "chg-mu-1", conversation_id=CONV_ID)
    ev_m1_b = _agent_evidence("ev-mu-m1-b", "chg-mu-1", conversation_id=OTHER_CONV_ID)
    ev_m2_a = _agent_evidence("ev-mu-m2-a", "chg-mu-2", conversation_id=CONV_ID)
    ev_m2_b = _agent_evidence("ev-mu-m2-b", "chg-mu-2", conversation_id=OTHER_CONV_ID)
    ev_m2_d = _agent_evidence("ev-mu-m2-d", "chg-mu-2", conversation_id=conv_d)
    ev_user = MemoryEvidence(
        evidence_id="ev-mu-user",
        source_type="explicit_user_statement",
        source_id="mem-mu-u",
        source_version="v1",
        artifact_preservation=ArtifactPreservationState.not_applicable,
    )
    _seed_canonical(
        db,
        [
            _ledger_fact(
                "mem-mu-a",
                "Fact A",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mu-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mu-b",
                "Fact B",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mu-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mu-m1",
                "Fact A and B",
                [ev_m1_a, ev_m1_b, ev_a, ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mu-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mu-d",
                "Fact D",
                [ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mu-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mu-m2",
                "Fact A, B, and D",
                [ev_m2_a, ev_m2_b, ev_m2_d, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-mu-u",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-mu-u",
                "User replacement fact",
                [ev_user, ev_m2_a, ev_m2_b, ev_m2_d, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
                user_asserted=False,
            ),
        ],
        [ev_a, ev_b, ev_d, ev_m1_a, ev_m1_b, ev_m2_a, ev_m2_b, ev_m2_d, ev_user],
    )

    # Delete A: A, M1, M2 tombstoned; B and D re-parented to U; U stays active.
    res_a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert set(res_a["retracted_memory_ids"]) == {"mem-mu-a", "mem-mu-m1", "mem-mu-m2"}
    assert res_a["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-mu-b"]["superseded_by"] == "mem-mu-u"
    assert db.docs[f"users/{UID}/memory_items/mem-mu-d"]["superseded_by"] == "mem-mu-u"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-mu-u"]["evidence"]} == {
        "ev-mu-user",
        "ev-mu-b",
        "ev-mu-d",
    }

    # Delete B: B tombstoned; U stays active and D stays superseded under U.
    res_b = canonical_adapter.retract_conversation_sourced_memories(UID, OTHER_CONV_ID, db_client=db)
    assert res_b["retracted_memory_ids"] == ["mem-mu-b"]
    assert res_b["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-mu-u"]["status"] == "active"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-mu-u"]["evidence"]} == {
        "ev-mu-user",
        "ev-mu-d",
    }
    assert db.docs[f"users/{UID}/memory_items/mem-mu-d"]["status"] == "superseded"
    assert db.docs[f"users/{UID}/memory_items/mem-mu-d"]["superseded_by"] == "mem-mu-u"

    # Delete D: D tombstoned; U stays active with only its direct user evidence.
    res_d = canonical_adapter.retract_conversation_sourced_memories(UID, conv_d, db_client=db)
    assert res_d["retracted_memory_ids"] == ["mem-mu-d"]
    assert res_d["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-mu-u"]["status"] == "active"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-mu-u"]["evidence"]} == {"ev-mu-user"}
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == [
        "User replacement fact"
    ]


def test_merge_over_surviving_replacement_survives_older_source_delete(monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "write")
    conv_d = "conv-live-d"
    conv_e = "conv-live-e"

    # (A + B -> M1 -> S (conv E)) + D (conv D) -> M2
    db = _wire_canonical_store(monkeypatch)
    _seed_ledger_control(db)
    ev_a = _conv_evidence("ev-ms-a", CONV_ID)
    ev_b = _conv_evidence("ev-ms-b", OTHER_CONV_ID)
    ev_m1_a = _agent_evidence("ev-ms-m1-a", "chg-ms-1", conversation_id=CONV_ID)
    ev_m1_b = _agent_evidence("ev-ms-m1-b", "chg-ms-1", conversation_id=OTHER_CONV_ID)
    ev_s_e = _agent_evidence("ev-ms-s-e", "chg-ms-2", conversation_id=conv_e)
    ev_d = _conv_evidence("ev-ms-d", conv_d)
    ev_m2_e = _agent_evidence("ev-ms-m2-e", "chg-ms-3", conversation_id=conv_e)
    ev_m2_d = _agent_evidence("ev-ms-m2-d", "chg-ms-3", conversation_id=conv_d)
    _seed_canonical(
        db,
        [
            _ledger_fact(
                "mem-ms-a",
                "Fact A",
                [ev_a],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-ms-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-ms-b",
                "Fact B",
                [ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-ms-m1",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-ms-m1",
                "Fact A and B",
                [ev_m1_a, ev_m1_b, ev_a, ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-ms-s",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-ms-s",
                "Now has a cat",
                [ev_s_e, ev_m1_a, ev_m1_b, ev_a, ev_b],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-ms-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-ms-d",
                "Fact D",
                [ev_d],
                status=MemoryItemStatus.superseded,
                superseded_by="mem-ms-m2",
                valid_to=NOW,
            ),
            _ledger_fact(
                "mem-ms-m2",
                "Has a cat and lives in Austin",
                [ev_m2_e, ev_m2_d, ev_s_e, ev_m1_a, ev_m1_b, ev_a, ev_b, ev_d],
            ),
        ],
        [ev_a, ev_b, ev_m1_a, ev_m1_b, ev_s_e, ev_d, ev_m2_e, ev_m2_d],
    )

    # Delete A: A and M1 tombstoned; B re-parented to S; both S and M2 survive stripped.
    res_a = canonical_adapter.retract_conversation_sourced_memories(UID, CONV_ID, db_client=db)
    assert set(res_a["retracted_memory_ids"]) == {"mem-ms-a", "mem-ms-m1"}
    assert res_a["reactivated_memory_ids"] == []
    assert db.docs[f"users/{UID}/memory_items/mem-ms-b"]["superseded_by"] == "mem-ms-s"
    assert db.docs[f"users/{UID}/memory_items/mem-ms-s"]["status"] == "superseded"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-ms-s"]["evidence"]} == {
        "ev-ms-s-e",
        "ev-ms-b",
    }
    assert db.docs[f"users/{UID}/memory_items/mem-ms-m2"]["status"] == "active"
    assert {ev["evidence_id"] for ev in db.docs[f"users/{UID}/memory_items/mem-ms-m2"]["evidence"]} == {
        "ev-ms-m2-e",
        "ev-ms-m2-d",
        "ev-ms-s-e",
        "ev-ms-b",
        "ev-ms-d",
    }
    assert [m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)] == [
        "Has a cat and lives in Austin"
    ]

    # Delete E: M2 and S tombstoned; both B and D reactivate.
    res_e = canonical_adapter.retract_conversation_sourced_memories(UID, conv_e, db_client=db)
    assert set(res_e["retracted_memory_ids"]) == {"mem-ms-m2", "mem-ms-s"}
    assert set(res_e["reactivated_memory_ids"]) == {"mem-ms-b", "mem-ms-d"}
    assert sorted(m.content for m in canonical_adapter.read_canonical_memories(UID, db_client=db)) == [
        "Fact B",
        "Fact D",
    ]
