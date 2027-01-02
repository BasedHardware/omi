"""WS-M atom keyword index — Typesense exact-recall for canonical long-term atoms."""

from __future__ import annotations

import os
import types
import importlib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("TYPESENSE_HOST", "localhost")
os.environ.setdefault("TYPESENSE_HOST_PORT", "8108")
os.environ.setdefault("TYPESENSE_API_KEY", "test-key-not-real")

import hashlib
import uuid

_db_client_mod = types.ModuleType("database._client")
_db_client_mod.db = MagicMock()


def _document_id_from_seed(seed: str) -> str:
    seed_hash = hashlib.sha256(seed.encode("utf-8")).digest()
    return str(uuid.UUID(bytes=seed_hash[:16], version=4))


_db_client_mod.document_id_from_seed = _document_id_from_seed


from tests.unit.memory_import_isolation import (
    ensure_utils_memory_packages_importable,
    install_database_client_stub,
    install_ws_m_heavy_import_stubs,
    restore_sys_modules,
    snapshot_sys_modules,
)


@dataclass
class _EmptyVectorResult:
    hits: list | None = None
    rejected_count: int = 0

    def __post_init__(self):
        if self.hits is None:
            self.hits = []


def _empty_vector_query(*args, **kwargs):
    return _EmptyVectorResult()


@dataclass(frozen=True)
class _VectorHit:
    memory_id: str
    score: float


@dataclass
class _VectorResult:
    hits: list[_VectorHit]
    rejected_count: int = 0


@pytest.fixture(scope="module", autouse=True)
def _ws_m_import_isolation():
    saved = snapshot_sys_modules(["database._client"])
    install_database_client_stub()
    touched = install_ws_m_heavy_import_stubs()
    saved.update(snapshot_sys_modules(touched))
    from utils.memory.memory_service import MemoryService

    globals()["MemoryService"] = MemoryService
    yield
    restore_sys_modules(saved)


ensure_utils_memory_packages_importable(str(BACKEND_DIR))
from database.memory_vector_metadata import canonical_memory_provider_id
from models.memory_apply import MemoryControlState
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.product_memory import (
    LedgerWriteReason,
    MemoryItemStatus,
    MemoryKind,
    MemoryTier,
    ProcessingState,
    MemoryItem,
)
from utils.memory.atom_keyword_index import (
    AtomKeywordRebuildReport,
    build_atom_keyword_document,
    delete_atom_keyword_doc,
    is_indexable_long_term_atom,
    keyword_search_memory_ids,
    memories_collection_name,
    merge_memory_search_ids,
    purge_user_atom_keyword_index,
    rebuild_atom_keyword_index,
    sync_atom_keyword_index_for_item,
    upsert_atom_keyword_doc,
)
from utils.memory.canonical_memory_adapter import (
    purge_canonical_derived_user_data,
    retract_conversation_sourced_memories,
    search_canonical_memories,
)
import utils.memory.canonical_memory_adapter as canonical_adapter_mod
from utils.memory.canonical_vector_sync import sync_canonical_memory_vector
from utils.memory.memory_system import MemorySystem

CANONICAL_UID = "uid-canonical-ws-m"
LEGACY_UID = "uid-legacy-ws-m"
NEEDLE = "CONFIRM-XYZZY-99182"


def _provider_id(item: MemoryItem) -> str:
    return canonical_memory_provider_id(item.uid, item.memory_id)


def _evidence(*, source_id: str = "conv-1") -> MemoryEvidence:
    return MemoryEvidence(
        evidence_id="ev_ws_m",
        source_id=source_id,
        source_type="conversation",
        source_version="v1",
        conversation_id=source_id,
        artifact_preservation=ArtifactPreservationState.preserved,
    )


def _long_term_item(
    *,
    uid: str = CANONICAL_UID,
    memory_id: str = "mem_lt_needle",
    content: str = f"Hotel reservation {NEEDLE}",
    tier: MemoryTier = MemoryTier.long_term,
    status: MemoryItemStatus = MemoryItemStatus.active,
    processing_state: ProcessingState = ProcessingState.processed,
    canonical_memory_id: str | None = None,
    observed_at: datetime | None = None,
) -> MemoryItem:
    now = observed_at or datetime(2026, 6, 1, tzinfo=timezone.utc)
    expires_at = now + timedelta(days=30) if tier == MemoryTier.short_term else None
    ledger_commit_id = "commit_ws_m" if tier == MemoryTier.long_term and status == MemoryItemStatus.active else None
    return MemoryItem(
        memory_id=memory_id,
        uid=uid,
        canonical_memory_id=canonical_memory_id,
        version=1,
        tier=tier,
        status=status,
        processing_state=processing_state,
        content=content,
        evidence=[_evidence()],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
        captured_at=now,
        updated_at=now,
        expires_at=expires_at,
        ledger_commit_id=ledger_commit_id,
        ledger_sequence=1 if ledger_commit_id else None,
    )


def _data_protection_db(level: str = "enhanced") -> MagicMock:
    user_doc = MagicMock(exists=True, to_dict=lambda: {"data_protection_level": level})
    db_client = MagicMock()
    db_client.document.return_value = MagicMock(get=lambda: user_doc)
    return db_client


def _patch_product_search_items(monkeypatch, items: list[MemoryItem], *, allow_full_fetch: bool = False):
    by_id = {item.memory_id: item for item in items}

    def _read_by_ids(uid, memory_ids, *, db_client):
        del uid, db_client
        return [by_id[memory_id] for memory_id in memory_ids if memory_id in by_id]

    monkeypatch.setattr(
        canonical_adapter_mod,
        "fetch_authoritative_product_memory_items_by_ids",
        _read_by_ids,
    )
    if allow_full_fetch:
        monkeypatch.setattr(
            canonical_adapter_mod,
            "fetch_authoritative_product_memory_items",
            lambda uid, db_client=None, budget=None: list(items),
        )
    else:
        monkeypatch.setattr(
            canonical_adapter_mod,
            "fetch_authoritative_product_memory_items",
            lambda **kwargs: pytest.fail("product search must not scan the canonical collection"),
        )


def _run_bounded_ledger_search(
    monkeypatch,
    items: list[MemoryItem],
    candidate_id: str,
    *,
    payload_overrides: dict[str, dict] | None = None,
):
    payloads = {item.memory_id: item.model_dump(mode="python") for item in items}
    for payload in payloads.values():
        if payload.get("ledger_schema_version") == "knowledge_ledger.v1" and not payload.get("write_reason"):
            payload["write_reason"] = LedgerWriteReason.agent_reusable_conclusion.value
    payloads.update(payload_overrides or {})
    for payload in payloads.values():
        if payload.get("ledger_schema_version") == "knowledge_ledger.v1" and not payload.get("write_reason"):
            payload["write_reason"] = LedgerWriteReason.agent_reusable_conclusion.value
    read_ids: list[str] = []

    class _Snapshot:
        def __init__(self, document_id: str, payload):
            self.id = document_id
            self.exists = payload is not None
            self._payload = payload

        def to_dict(self):
            return self._payload

    class _Ref:
        def __init__(self, path: str):
            self.path = path

    class _Db:
        def document(self, path: str):
            read_ids.append(path.rsplit("/", 1)[-1])
            return _Ref(path)

        def get_all(self, refs):
            return [_Snapshot(ref.path.rsplit("/", 1)[-1], payloads.get(ref.path.rsplit("/", 1)[-1])) for ref in refs]

        def collection(self, _path):
            pytest.fail("ledger search must not scan the canonical collection")

    monkeypatch.setattr(
        "utils.memory.atom_keyword_index.keyword_search_ledger_memory_ids",
        lambda *args, **kwargs: [candidate_id],
    )
    monkeypatch.setattr(
        "utils.memory.canonical_memory_adapter.fetch_authoritative_product_memory_items",
        lambda **kwargs: pytest.fail("ledger search must not materialize all canonical items"),
    )
    results = search_canonical_memories(
        CANONICAL_UID,
        NEEDLE,
        limit=5,
        vector_query=_empty_vector_query,
        db_client=_Db(),
        ledger_kinds={MemoryKind.fact.value},
    )
    return results, read_ids


def test_user_rejected_long_term_item_is_not_rebuild_or_vector_eligible():
    rejected = _long_term_item().model_copy(update={"promotion": {"user_review": False}})

    assert is_indexable_long_term_atom(rejected) is False
    assert sync_canonical_memory_vector(rejected) is False


@pytest.fixture(autouse=True)
def _universal_memory(monkeypatch, intact_conversation_sources):
    from tests.unit.universal_memory_test_helpers import configure_universal_memory

    atom_index = importlib.import_module("utils.memory.atom_keyword_index")
    canonical_adapter = importlib.import_module("utils.memory.canonical_memory_adapter")
    memory_system = importlib.import_module("utils.memory.memory_system")
    globals().update(
        {
            "AtomKeywordRebuildReport": atom_index.AtomKeywordRebuildReport,
            "build_atom_keyword_document": atom_index.build_atom_keyword_document,
            "delete_atom_keyword_doc": atom_index.delete_atom_keyword_doc,
            "is_indexable_long_term_atom": atom_index.is_indexable_long_term_atom,
            "keyword_search_memory_ids": atom_index.keyword_search_memory_ids,
            "memories_collection_name": atom_index.memories_collection_name,
            "merge_memory_search_ids": atom_index.merge_memory_search_ids,
            "rebuild_atom_keyword_index": atom_index.rebuild_atom_keyword_index,
            "sync_atom_keyword_index_for_item": atom_index.sync_atom_keyword_index_for_item,
            "upsert_atom_keyword_doc": atom_index.upsert_atom_keyword_doc,
            "purge_canonical_derived_user_data": canonical_adapter.purge_canonical_derived_user_data,
            "retract_conversation_sourced_memories": canonical_adapter.retract_conversation_sourced_memories,
            "search_canonical_memories": canonical_adapter.search_canonical_memories,
            "MemorySystem": memory_system.MemorySystem,
        }
    )
    configure_universal_memory(monkeypatch, CANONICAL_UID)
    # These index fixtures provide candidates without a conversation store.
    monkeypatch.setattr("database.conversation_sources.deleted_ids", lambda *a, **kw: set())
    monkeypatch.setattr(atom_index, "ensure_canonical_apply_control_state", lambda *args, **kwargs: None)

    @contextmanager
    def allow_external_provider_write(uid, *, kind="explicit_memory_deletion", firestore_client=None):
        assert uid
        assert kind in {"external_data_write", "explicit_memory_deletion"}
        assert firestore_client is not None
        yield "writer-token"

    monkeypatch.setattr(atom_index, "external_write_fence", allow_external_provider_write)
    monkeypatch.setattr(canonical_adapter, "destructive_operation_gate", allow_external_provider_write)
    monkeypatch.setattr(
        canonical_adapter,
        "current_destructive_operation_token",
        lambda uid, *, kind: "writer-token",
    )


@pytest.fixture
def mock_typesense():
    docs_store: dict = {}
    typesense_client = MagicMock()

    def _quoted_filter_values(filter_by):
        values = []
        index = 0
        while index < len(filter_by):
            if filter_by[index] != '`':
                index += 1
                continue
            index += 1
            value = []
            while index < len(filter_by):
                char = filter_by[index]
                if char == '`':
                    index += 1
                    break
                if char == '\\' and index + 1 < len(filter_by):
                    index += 1
                    char = filter_by[index]
                value.append(char)
                index += 1
            values.append(''.join(value))
        return values

    def _upsert(doc):
        docs_store[doc["id"]] = doc
        return doc

    def _delete_filter(params):
        filter_by = params.get("filter_by", "")
        quoted_values = _quoted_filter_values(filter_by)
        user_id = quoted_values[0] if quoted_values else None
        identity_ids = set(quoted_values[1:]) if "id:=[" in filter_by else None
        to_delete = [
            doc_id
            for doc_id, doc in docs_store.items()
            if doc.get("userId") == user_id and (identity_ids is None or doc_id in identity_ids)
        ]
        for doc_id in to_delete:
            docs_store.pop(doc_id, None)
        return {"num_deleted": len(to_delete)}

    def _search(params):
        query = (params.get("q") or "").lower()
        filter_by = params.get("filter_by", "")
        quoted_values = _quoted_filter_values(filter_by)
        user_id = quoted_values[0] if quoted_values else None
        hits = []
        for doc in docs_store.values():
            if user_id is not None and doc.get("userId") != user_id:
                continue
            haystack = " ".join(
                [
                    doc.get("content", ""),
                    doc.get("entity_terms", ""),
                    doc.get("predicate", ""),
                ]
            ).lower()
            if query and query in haystack:
                hits.append({"document": doc})
        return {"hits": hits}

    documents = MagicMock()
    documents.upsert.side_effect = _upsert
    documents.delete.side_effect = _delete_filter
    documents.__getitem__.side_effect = lambda doc_id: MagicMock(delete=lambda: docs_store.pop(doc_id, None))
    documents.search.side_effect = _search

    memories_collection = MagicMock()
    memories_collection.documents = documents
    memories_collection.retrieve.side_effect = Exception("missing")

    typesense_client.collections.__getitem__.return_value = memories_collection
    typesense_client.collections.create.return_value = None

    with (
        patch("utils.memory.atom_keyword_index._typesense_client", return_value=typesense_client),
        patch("utils.memory.atom_keyword_index._typesense_search_client", return_value=typesense_client),
        patch("utils.memory.atom_keyword_index.default_db_client", _data_protection_db()),
    ):
        yield typesense_client, docs_store


class TestIndexability:
    def test_long_term_active_processed_is_indexable(self):
        assert is_indexable_long_term_atom(_long_term_item()) is True

    def test_short_term_never_becomes_a_graph_citation(self):
        item = _long_term_item(tier=MemoryTier.short_term, memory_id="mem_st")
        assert is_indexable_long_term_atom(item) is False

    def test_archive_excluded(self):
        item = _long_term_item(tier=MemoryTier.archive, memory_id="mem_ar")
        assert is_indexable_long_term_atom(item) is False

    def test_tombstoned_excluded(self):
        item = _long_term_item(status=MemoryItemStatus.tombstoned, memory_id="mem_tomb")
        assert is_indexable_long_term_atom(item) is False

    def test_restricted_sensitivity_excluded(self):
        item = _long_term_item(memory_id="mem_financial").model_copy(update={"sensitivity_labels": ["financial"]})
        assert is_indexable_long_term_atom(item) is False

    def test_inactive_source_excluded(self):
        item = _long_term_item(memory_id="mem_missing_source").model_copy(update={"source_state": SourceState.missing})
        assert is_indexable_long_term_atom(item) is False


class TestMergeMemorySearchIds:
    def test_keyword_first_deduplicated(self):
        assert merge_memory_search_ids(["k1", "k2"], ["v1", "k2"]) == ["k1", "k2", "v1"]


class TestKeywordSearchAndHybrid:
    def test_canonical_atoms_use_isolated_collection_by_default(self, mock_typesense):
        typesense_client, _ = mock_typesense
        upsert_atom_keyword_doc(_long_term_item())
        assert memories_collection_name() == "canonical_memory_atoms"
        assert typesense_client.collections.__getitem__.call_args_list[-1].args[0] == "canonical_memory_atoms"

    def test_e2ee_user_skips_index_using_explicit_db_client(self, mock_typesense):
        _, docs_store = mock_typesense
        db_client = _data_protection_db("e2ee")

        assert upsert_atom_keyword_doc(_long_term_item(), db_client=db_client) is False
        assert docs_store == {}
        db_client.document.assert_called_with(f"users/{CANONICAL_UID}")

    def test_existing_wrong_typesense_schema_does_not_index(self, mock_typesense):
        typesense_client, docs_store = mock_typesense
        collection = typesense_client.collections.__getitem__.return_value
        collection.retrieve.side_effect = None
        collection.retrieve.return_value = {
            "fields": [
                {"name": "userId"},
                {"name": "transcript_segments"},
            ]
        }

        assert upsert_atom_keyword_doc(_long_term_item()) is False
        assert docs_store == {}
        typesense_client.collections.create.assert_not_called()

    def test_upsert_fails_closed_when_legacy_identity_cleanup_fails(self, mock_typesense):
        typesense_client, docs_store = mock_typesense
        documents = typesense_client.collections.__getitem__.return_value.documents
        documents.delete.side_effect = RuntimeError("typesense cleanup unavailable")
        documents.upsert.reset_mock()

        assert upsert_atom_keyword_doc(_long_term_item(memory_id="mem-cleanup-failed")) is False

        assert docs_store == {}
        documents.upsert.assert_not_called()

    def test_canonical_keyword_search_returns_exact_needle(self, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        item = _long_term_item()
        upsert_atom_keyword_doc(item)
        assert _provider_id(item) in docs_store

        ids = keyword_search_memory_ids(CANONICAL_UID, NEEDLE, limit=5)
        assert ids == [item.memory_id]

    def test_same_memory_id_isolated_by_uid_across_typesense_upsert_search_and_delete(
        self,
        mock_typesense,
        monkeypatch,
    ):
        _, docs_store = mock_typesense
        memory_id = "content-derived-shared-id"
        first = _long_term_item(uid="uid-first", memory_id=memory_id)
        second = _long_term_item(uid="uid-second", memory_id=memory_id)
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.user_allows_atom_keyword_index",
            lambda *args, **kwargs: True,
        )

        legacy_doc = build_atom_keyword_document(first)
        docs_store[memory_id] = {**legacy_doc, "id": memory_id}
        assert upsert_atom_keyword_doc(first) is True
        assert memory_id not in docs_store
        assert upsert_atom_keyword_doc(second) is True

        first_provider_id = _provider_id(first)
        second_provider_id = _provider_id(second)
        assert first_provider_id != second_provider_id
        assert set(docs_store) == {first_provider_id, second_provider_id}
        assert docs_store[first_provider_id]["memory_id"] == memory_id
        assert docs_store[second_provider_id]["memory_id"] == memory_id
        assert keyword_search_memory_ids(first.uid, NEEDLE) == [memory_id]
        assert keyword_search_memory_ids(second.uid, NEEDLE) == [memory_id]

        docs_store[memory_id] = {**legacy_doc, "id": memory_id}
        assert delete_atom_keyword_doc(first.uid, memory_id) is True
        assert set(docs_store) == {second_provider_id}
        assert keyword_search_memory_ids(first.uid, NEEDLE) == []
        assert keyword_search_memory_ids(second.uid, NEEDLE) == [memory_id]

    def test_arbitrary_user_uses_the_same_keyword_index(self, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        item = _long_term_item(uid=LEGACY_UID, memory_id="mem_legacy")
        assert upsert_atom_keyword_doc(item) is True
        assert set(docs_store) == {_provider_id(item)}

    def test_literal_needle_found_with_vector_disabled(self, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        item = _long_term_item()
        upsert_atom_keyword_doc(item)

        def _empty_vector(*args, **kwargs):
            return _EmptyVectorResult()

        _patch_product_search_items(monkeypatch, [item])
        results = search_canonical_memories(
            CANONICAL_UID,
            NEEDLE,
            limit=5,
            vector_query=_empty_vector,
            db_client=_data_protection_db(),
        )
        assert len(results) == 1
        assert results[0]["memory_id"] == item.memory_id
        assert NEEDLE in results[0]["content"]

    def test_ledger_search_hydrates_only_candidate_and_lineage_ids(self, monkeypatch):
        candidate = _long_term_item(memory_id="mem-ledger-candidate").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
                "canonical_memory_id": "mem-ledger-root",
            }
        )
        root = _long_term_item(memory_id="mem-ledger-root", content=f"Root {NEEDLE}").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
            }
        )
        by_id = {candidate.memory_id: candidate, root.memory_id: root}
        read_batches = []

        def _read_by_ids(uid, memory_ids, *, db_client):
            assert uid == CANONICAL_UID
            read_batches.append(tuple(memory_ids))
            return [by_id[memory_id] for memory_id in memory_ids if memory_id in by_id]

        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_ledger_memory_ids",
            lambda *args, **kwargs: [candidate.memory_id],
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.fetch_authoritative_product_memory_items_by_ids",
            _read_by_ids,
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.fetch_authoritative_product_memory_items",
            lambda **kwargs: pytest.fail("ledger search must not scan the canonical collection"),
        )

        results = search_canonical_memories(
            CANONICAL_UID,
            NEEDLE,
            limit=5,
            vector_query=_empty_vector_query,
            db_client=_data_protection_db(),
            ledger_kinds={MemoryKind.fact.value},
        )

        assert [row["memory_id"] for row in results] == [root.memory_id]
        assert read_batches == [(candidate.memory_id,), (root.memory_id,)]

    def test_ledger_search_omits_candidate_with_missing_lineage_target(self, monkeypatch):
        candidate = _long_term_item(memory_id="mem-ledger-missing").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
                "canonical_memory_id": "mem-ledger-not-found",
            }
        )

        results, read_ids = _run_bounded_ledger_search(monkeypatch, [candidate], candidate.memory_id)

        assert results == []
        assert read_ids == [candidate.memory_id, "mem-ledger-not-found"]

    def test_ledger_search_preserves_closed_cycle_lineage_behavior(self, monkeypatch):
        candidate = _long_term_item(memory_id="mem-ledger-cycle-candidate").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
                "canonical_memory_id": "mem-ledger-cycle-peer",
            }
        )
        peer = _long_term_item(memory_id="mem-ledger-cycle-peer").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
                "canonical_memory_id": candidate.memory_id,
            }
        )

        results, read_ids = _run_bounded_ledger_search(monkeypatch, [candidate, peer], candidate.memory_id)

        assert len(results) == 1
        assert results[0]["memory_id"] in {candidate.memory_id, peer.memory_id}
        assert read_ids == [candidate.memory_id, peer.memory_id]

    def test_ledger_search_omits_candidate_with_cross_owner_lineage_target(self, monkeypatch):
        candidate = _long_term_item(memory_id="mem-ledger-cross-owner").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
                "canonical_memory_id": "mem-ledger-other-owner",
            }
        )
        other_owner = _long_term_item(uid="uid-other", memory_id="mem-ledger-other-owner").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
            }
        )

        results, read_ids = _run_bounded_ledger_search(monkeypatch, [candidate, other_owner], candidate.memory_id)

        assert results == []
        assert read_ids == [candidate.memory_id, other_owner.memory_id]

    def test_ledger_search_omits_candidate_with_payload_id_mismatch_lineage_target(self, monkeypatch):
        candidate = _long_term_item(memory_id="mem-ledger-id-mismatch").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
                "canonical_memory_id": "mem-ledger-target",
            }
        )
        wrong_payload = _long_term_item(memory_id="mem-ledger-wrong-payload").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.fact,
                "intent_backed": True,
            }
        )

        results, read_ids = _run_bounded_ledger_search(
            monkeypatch,
            [candidate],
            candidate.memory_id,
            payload_overrides={"mem-ledger-target": wrong_payload.model_dump(mode="python")},
        )

        assert results == []
        assert read_ids == [candidate.memory_id, "mem-ledger-target"]

    def test_ledger_search_omits_candidate_when_lineage_exceeds_bounded_hops(self, monkeypatch):
        chain = []
        for index in range(14):
            memory_id = f"mem-ledger-hop-{index}"
            target_id = f"mem-ledger-hop-{index + 1}" if index < 13 else None
            chain.append(
                _long_term_item(memory_id=memory_id).model_copy(
                    update={
                        "ledger_schema_version": "knowledge_ledger.v1",
                        "kind": MemoryKind.fact,
                        "intent_backed": True,
                        "canonical_memory_id": target_id,
                    }
                )
            )

        results, read_ids = _run_bounded_ledger_search(monkeypatch, chain, chain[0].memory_id)

        assert results == []
        assert read_ids == [item.memory_id for item in chain[:13]]

    def test_search_excludes_superseded_long_term_items(self, mock_typesense, monkeypatch):
        active = _long_term_item(memory_id="mem_active", content=f"Active {NEEDLE}")
        superseded = _long_term_item(
            memory_id="mem_superseded",
            content=f"Superseded {NEEDLE}",
            status=MemoryItemStatus.superseded,
        )

        def _empty_vector(*args, **kwargs):
            return _EmptyVectorResult()

        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_memory_ids",
            lambda uid, query, limit=5, db_client=None: ["mem_active", "mem_superseded"],
        )
        _patch_product_search_items(monkeypatch, [active, superseded])
        results = search_canonical_memories(
            CANONICAL_UID,
            NEEDLE,
            limit=5,
            vector_query=_empty_vector,
            db_client=_data_protection_db(),
        )
        assert [row["memory_id"] for row in results] == ["mem_active"]

    def test_search_includes_processed_visible_short_term_and_long_term(self, mock_typesense, monkeypatch):
        now = datetime.now(timezone.utc)
        short_term = _long_term_item(
            memory_id="mem_fresh_st",
            content="Fresh coffee preference evidence",
            tier=MemoryTier.short_term,
            observed_at=now,
        )
        long_term = _long_term_item(
            memory_id="mem_stable_lt",
            content="Stable coffee preference",
            observed_at=now - timedelta(days=2),
        )
        pending = _long_term_item(
            memory_id="mem_pending_st",
            content="Pending coffee submission",
            tier=MemoryTier.short_term,
            processing_state=ProcessingState.pending,
            observed_at=now,
        )

        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_memory_ids",
            lambda *args, **kwargs: [],
        )
        _patch_product_search_items(monkeypatch, [pending, long_term, short_term])

        def _vector_query(*args, **kwargs):
            return _VectorResult(
                hits=[
                    _VectorHit(memory_id=short_term.memory_id, score=0.95),
                    _VectorHit(memory_id=pending.memory_id, score=0.92),
                    _VectorHit(memory_id=long_term.memory_id, score=0.85),
                ]
            )

        results = search_canonical_memories(
            CANONICAL_UID,
            "coffee",
            limit=5,
            vector_query=_vector_query,
            db_client=_data_protection_db(),
        )

        assert [row["memory_id"] for row in results] == [short_term.memory_id, long_term.memory_id]
        assert [row["tier"] for row in results] == [MemoryTier.short_term.value, MemoryTier.long_term.value]

    def test_similarity_ranked_search_orders_by_cosine_not_keyword_position(self, mock_typesense, monkeypatch):
        # Prod repro 2026-12-14: "where David lives" ranked a Korea memory first because
        # every memory shares the keyword "David" and keyword ids lead the hybrid order.
        korea = _long_term_item(
            memory_id="mem_korea",
            content="David likes Korea and considers it a good destination for digital nomads",
        )
        home = _long_term_item(memory_id="mem_home", content="David is currently based in New York City")
        keyword_only = _long_term_item(memory_id="mem_keyword_only", content="David drinks oat milk")

        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_memory_ids",
            lambda *args, **kwargs: [korea.memory_id, keyword_only.memory_id],
        )
        _patch_product_search_items(monkeypatch, [korea, home, keyword_only])

        def _vector_query(*args, **kwargs):
            return _VectorResult(
                hits=[
                    _VectorHit(memory_id=home.memory_id, score=0.6017),
                    _VectorHit(memory_id=korea.memory_id, score=0.41),
                ]
            )

        def search(**kwargs):
            return search_canonical_memories(
                CANONICAL_UID,
                "where David lives",
                limit=5,
                vector_query=_vector_query,
                db_client=_data_protection_db(),
                **kwargs,
            )

        hybrid = search()
        # Hybrid order lets a keyword-only hit outrank the closest memory.
        assert hybrid[0]["memory_id"] != home.memory_id
        assert all("vector_score" not in row for row in hybrid)

        ranked = search(similarity_ranked=True)
        assert [(row["memory_id"], row["vector_score"]) for row in ranked] == [
            (home.memory_id, 0.6017),
            (korea.memory_id, 0.41),
            (keyword_only.memory_id, 0.0),
        ]

    def test_search_applies_item_filter_before_result_limit(self, mock_typesense, monkeypatch):
        facts = [
            _long_term_item(memory_id=f"mem_fact_{index}").model_copy(
                update={
                    "ledger_schema_version": "knowledge_ledger.v1",
                    "kind": MemoryKind.fact,
                    "intent_backed": True,
                }
            )
            for index in range(2)
        ]
        document = _long_term_item(memory_id="mem_document").model_copy(
            update={
                "ledger_schema_version": "knowledge_ledger.v1",
                "kind": MemoryKind.document,
                "intent_backed": True,
                "body": "A bounded playbook body",
            }
        )
        ranked_ids = [fact.memory_id for fact in facts] + [document.memory_id]
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_memory_ids",
            lambda *args, **kwargs: ranked_ids,
        )
        _patch_product_search_items(monkeypatch, [*facts, document])

        results = search_canonical_memories(
            CANONICAL_UID,
            "playbook",
            limit=1,
            vector_query=_empty_vector_query,
            db_client=_data_protection_db(),
            item_filter=lambda item: item.kind == MemoryKind.document,
        )

        assert [row["memory_id"] for row in results] == [document.memory_id]

    def test_search_prefers_long_term_canonical_survivor_and_keeps_unique_short_term(self, mock_typesense, monkeypatch):
        now = datetime.now(timezone.utc)
        survivor = _long_term_item(
            memory_id="mem_canonical_survivor",
            content="Project Beacon uses weekly planning",
            canonical_memory_id="mem_canonical_survivor",
            observed_at=now - timedelta(days=5),
        )
        duplicate_short_term = _long_term_item(
            memory_id="mem_duplicate_st",
            content="Fresh duplicate: Project Beacon uses weekly planning",
            tier=MemoryTier.short_term,
            canonical_memory_id=survivor.memory_id,
            observed_at=now,
        )
        unique_short_term = _long_term_item(
            memory_id="mem_unique_st",
            content="Project Beacon launch review is tomorrow",
            tier=MemoryTier.short_term,
            observed_at=now,
        )

        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_memory_ids",
            lambda *args, **kwargs: [],
        )
        _patch_product_search_items(
            monkeypatch,
            [unique_short_term, duplicate_short_term, survivor],
            allow_full_fetch=True,
        )

        def _vector_query(*args, **kwargs):
            return _VectorResult(
                hits=[
                    _VectorHit(memory_id=duplicate_short_term.memory_id, score=0.99),
                    _VectorHit(memory_id=unique_short_term.memory_id, score=0.9),
                ]
            )

        first = search_canonical_memories(
            CANONICAL_UID,
            "Project Beacon",
            limit=5,
            vector_query=_vector_query,
            db_client=_data_protection_db(),
        )
        second = search_canonical_memories(
            CANONICAL_UID,
            "Project Beacon",
            limit=5,
            vector_query=_vector_query,
            db_client=_data_protection_db(),
        )
        default_list = search_canonical_memories(
            CANONICAL_UID,
            "",
            limit=5,
            vector_query=_vector_query,
            db_client=_data_protection_db(),
        )

        assert [row["memory_id"] for row in first] == [survivor.memory_id, unique_short_term.memory_id]
        assert [row["memory_id"] for row in second] == [survivor.memory_id, unique_short_term.memory_id]
        assert [row["memory_id"] for row in default_list] == [survivor.memory_id, unique_short_term.memory_id]
        assert duplicate_short_term.memory_id not in {row["memory_id"] for row in first}
        assert first[1]["tier"] == MemoryTier.short_term.value

    def test_product_search_follows_lineage_pointers_without_full_scan(self, monkeypatch):
        survivor = _long_term_item(
            memory_id="mem-root",
            content=f"Survivor {NEEDLE}",
            canonical_memory_id="mem-root",
        )
        alias = _long_term_item(
            memory_id="mem-alias",
            content=f"Alias {NEEDLE}",
            tier=MemoryTier.short_term,
            canonical_memory_id=survivor.memory_id,
        )
        by_id = {survivor.memory_id: survivor, alias.memory_id: alias}
        read_batches = []

        def _read_by_ids(uid, memory_ids, *, db_client):
            del uid, db_client
            read_batches.append(tuple(memory_ids))
            return [by_id[memory_id] for memory_id in memory_ids if memory_id in by_id]

        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.keyword_search_memory_ids",
            lambda *args, **kwargs: [alias.memory_id],
        )
        monkeypatch.setattr(
            canonical_adapter_mod,
            "fetch_authoritative_product_memory_items_by_ids",
            _read_by_ids,
        )
        monkeypatch.setattr(
            canonical_adapter_mod,
            "fetch_authoritative_product_memory_items",
            lambda **kwargs: pytest.fail("product search must not scan the canonical collection"),
        )

        results = search_canonical_memories(
            CANONICAL_UID,
            NEEDLE,
            limit=5,
            vector_query=_empty_vector_query,
            db_client=_data_protection_db(),
        )

        assert [row["memory_id"] for row in results] == [survivor.memory_id]
        assert read_batches == [(alias.memory_id,), (survivor.memory_id,)]

    def test_memory_service_search_hybrid_for_canonical(self, mock_typesense, monkeypatch):
        from utils.memory.memory_service import memories_db

        _, docs_store = mock_typesense
        item = _long_term_item()
        upsert_atom_keyword_doc(item)

        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.fetch_authoritative_product_memory_items",
            lambda uid, db_client=None: [item],
        )
        monkeypatch.setattr(
            "utils.memory.memory_service.search_canonical_memories",
            lambda uid, query, limit=5, db_client=None, device_scope_request=None, item_filter=None: [
                {
                    "memory_id": item.memory_id,
                    "content": item.content,
                    "tier": item.tier.value,
                    "date": item.updated_at.isoformat(),
                    "visibility": item.visibility,
                }
            ],
        )

        def _empty_vector(*args, **kwargs):
            return _EmptyVectorResult()

        recent = MagicMock(return_value=[])
        monkeypatch.setattr(memories_db, "HISTORICAL_SEARCH_WINDOW", 32)
        monkeypatch.setattr(memories_db, "recent_search_memories", recent)
        monkeypatch.delenv('MEMORY_HISTORICAL_SEARCH_ENABLED', raising=False)
        with patch("database.vector_db.query_memory_vector_candidates", side_effect=_empty_vector):
            matches = MemoryService().search(CANONICAL_UID, NEEDLE, limit=5)

        recent.assert_called_once_with(CANONICAL_UID, budget=ANY, firestore_client=None)
        assert len(matches) == 1
        assert matches[0].memory.id == item.memory_id


class TestRecentWordCandidates:
    """A memory saved before any index has it stays findable by its own words."""

    def _search(self, monkeypatch, query, *, listed, stored=None, vector_ids=(), **kwargs):
        scans = []

        def _scan(uid, **scan_kwargs):
            scans.append(scan_kwargs)
            slots = []
            for item in listed:
                kept = scan_kwargs["item_filter"](item)
                memory = canonical_adapter_mod.memory_item_to_memorydb(item) if kept else None
                slots.append((memory, (item.updated_at, item.memory_id)))
            return slots, True

        def _vector(*_args, **_kwargs):
            hits = [types.SimpleNamespace(memory_id=memory_id, score=0.4) for memory_id in vector_ids]
            return _EmptyVectorResult(hits=hits)

        monkeypatch.setattr(canonical_adapter_mod, "read_canonical_scan_page", _scan)
        _patch_product_search_items(monkeypatch, stored or [])
        results = search_canonical_memories(
            CANONICAL_UID, query, limit=5, vector_query=_vector, db_client=_data_protection_db(), **kwargs
        )
        return [row["memory_id"] for row in results], scans

    def test_saved_memory_is_found_by_its_word_before_any_index_has_it(self, mock_typesense, monkeypatch):
        # Prod 2026-12-14: a memory saved hours earlier was listed, had no keyword
        # or vector entry, and a search for one of its words returned other memories.
        saved = _long_term_item(
            memory_id="mem-saved-today",
            content="Paid order lines with zero stock move to Floship.",
            tier=MemoryTier.short_term,
        )
        indexed = _long_term_item(memory_id="mem-indexed", content="Shipping partner handles hardware logistics")

        ids, scans = self._search(
            monkeypatch, "floship", listed=[saved], stored=[saved, indexed], vector_ids=[indexed.memory_id]
        )

        assert ids == [saved.memory_id, indexed.memory_id]
        assert len(scans) == 1 and scans[0]["limit"] == 100

    def test_whole_words_only_and_most_words_first(self, mock_typesense, monkeypatch):
        both = _long_term_item(memory_id="mem-both", content="Call link only for deals above 1000 units")
        two = _long_term_item(memory_id="mem-two", content="Send a link about new deals")
        substring = _long_term_item(memory_id="mem-substring", content="Recalled the blinking light")
        stored = [substring, two, both]

        ids, _ = self._search(monkeypatch, "LINK deals units", listed=stored, stored=stored)

        assert ids == [both.memory_id, two.memory_id]

    def test_listed_row_that_is_deleted_restricted_or_rejected_is_not_returned(self, mock_typesense, monkeypatch):
        listed = [
            _long_term_item(memory_id="mem-deleted", content="tea deleted"),
            _long_term_item(memory_id="mem-restricted", content="tea restricted"),
            _long_term_item(memory_id="mem-rejected", content="tea rejected"),
            _long_term_item(memory_id="mem-kept", content="tea kept"),
        ]
        stored = [
            listed[0].model_copy(update={"status": MemoryItemStatus.tombstoned}),
            listed[1].model_copy(update={"sensitivity_labels": ["health"]}),
            listed[2].model_copy(update={"promotion": {"user_review": False}}),
            listed[3],
        ]

        ids, _ = self._search(monkeypatch, "tea", listed=listed, stored=stored)

        assert ids == ["mem-kept"]

    def test_no_scan_without_a_usable_word_or_outside_default_search(self, mock_typesense, monkeypatch):
        item = _long_term_item(memory_id="mem-any", content="to be or no")

        ids, scans = self._search(monkeypatch, "to be", listed=[item], stored=[item])
        assert (ids, scans) == ([], [])

        _, scans = self._search(monkeypatch, "anything", listed=[item], stored=[item], vector_only=True)
        assert scans == []


class TestPurgeAndRebuild:
    def test_sync_deletes_existing_keyword_doc_when_user_policy_is_revoked(
        self,
        mock_typesense,
        monkeypatch,
    ):
        _, docs_store = mock_typesense
        item = _long_term_item(memory_id="mem-policy-revoked")
        assert upsert_atom_keyword_doc(item) is True
        assert _provider_id(item) in docs_store
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.user_allows_atom_keyword_index",
            lambda *args, **kwargs: False,
        )

        assert sync_atom_keyword_index_for_item(item) is True
        assert _provider_id(item) not in docs_store

    def test_sync_does_not_acknowledge_revocation_when_exact_delete_fails(self, monkeypatch):
        item = _long_term_item(memory_id="mem-policy-delete-failed")
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.user_allows_atom_keyword_index",
            lambda *args, **kwargs: False,
        )
        delete = MagicMock(return_value=False)
        monkeypatch.setattr("utils.memory.atom_keyword_index.delete_atom_keyword_doc", delete)

        assert sync_atom_keyword_index_for_item(item) is False
        delete.assert_called_once_with(item.uid, item.memory_id, db_client=None)

    def test_delete_attempts_exact_remote_removal_even_after_index_eligibility_is_revoked(
        self,
        mock_typesense,
        monkeypatch,
    ):
        typesense_client, _ = mock_typesense
        documents = typesense_client.collections.__getitem__.return_value.documents
        documents.delete.reset_mock()
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.user_allows_atom_keyword_index",
            lambda *args, **kwargs: False,
        )

        assert delete_atom_keyword_doc(CANONICAL_UID, "mem-previously-indexed") is True
        documents.delete.assert_called_once()
        delete_filter = documents.delete.call_args.args[0]["filter_by"]
        assert f"`{CANONICAL_UID}`" in delete_filter
        assert "`mem-previously-indexed`" in delete_filter
        assert f"`{canonical_memory_provider_id(CANONICAL_UID, 'mem-previously-indexed')}`" in delete_filter

    def test_delete_missing_keyword_doc_is_idempotent_success(self, mock_typesense):
        typesense_client, _ = mock_typesense
        documents = typesense_client.collections.__getitem__.return_value.documents
        documents.delete.reset_mock()

        assert delete_atom_keyword_doc(CANONICAL_UID, "mem-already-absent") is True
        documents.delete.assert_called_once()

    def test_delete_confirms_absence_when_typesense_unconfigured(self, monkeypatch):
        # FC-privacy-delete-fails-on-unprovisioned-derived-store: a deployment
        # without either Typesense binding never writes the keyword projection,
        # so the privacy delete must confirm the desired absence without
        # constructing a client (an unconfigured client raising used to fail
        # every explicit memory delete closed). The fail-open must be visible
        # to the shared fallback metric, not only the warning log.
        fallback = MagicMock()
        monkeypatch.delenv("TYPESENSE_HOST", raising=False)
        monkeypatch.delenv("TYPESENSE_API_KEY", raising=False)
        monkeypatch.setattr("utils.memory.atom_keyword_index.record_fallback", fallback)
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index._typesense_client",
            MagicMock(side_effect=AssertionError("client must not be constructed")),
        )

        assert delete_atom_keyword_doc(CANONICAL_UID, "mem-unconfigured-typesense") is True
        fallback.assert_called_once_with(
            component="other",
            from_mode="atom_keyword_delete",
            to_mode="confirmed_absence",
            reason="unconfigured",
            outcome="recovered",
            log=ANY,
        )

    @pytest.mark.parametrize("bound", ["TYPESENSE_HOST", "TYPESENSE_API_KEY"])
    def test_delete_fails_closed_when_typesense_partially_bound(self, monkeypatch, bound):
        # A partial binding does not prove the projection absent: sibling
        # services (backend-sync, memory-maintenance-job) hold both bindings
        # against the same cluster, so the delete must still contact Typesense,
        # and a client that cannot authenticate fails closed instead of
        # confirming an absence it cannot observe.
        unbound = "TYPESENSE_API_KEY" if bound == "TYPESENSE_HOST" else "TYPESENSE_HOST"
        monkeypatch.setenv(bound, "partially-bound-value")
        monkeypatch.delenv(unbound, raising=False)
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index._typesense_client",
            MagicMock(side_effect=RuntimeError("typesense unreachable")),
        )

        assert delete_atom_keyword_doc(CANONICAL_UID, "mem-partial-typesense") is False

    def test_strict_keyword_purge_raises_on_typesense_failure(self, monkeypatch):
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index._typesense_client",
            MagicMock(side_effect=RuntimeError("typesense down")),
        )

        with pytest.raises(RuntimeError, match="typesense down"):
            purge_user_atom_keyword_index(CANONICAL_UID, force=True, raise_on_failure=True)

    def test_account_delete_purges_keyword_index(self, mock_typesense, monkeypatch):
        collections, docs_store = mock_typesense
        item = _long_term_item()
        upsert_atom_keyword_doc(item)
        assert _provider_id(item) in docs_store
        legacy_doc = build_atom_keyword_document(item)
        docs_store[item.memory_id] = {**legacy_doc, "id": item.memory_id}
        other_user = _long_term_item(uid="uid-other", memory_id=item.memory_id)
        other_doc = build_atom_keyword_document(other_user)
        docs_store[other_doc["id"]] = other_doc

        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.fetch_authoritative_product_memory_items",
            lambda uid, db_client=None: [item],
        )
        monkeypatch.setattr(
            "database.vector_db.delete_canonical_memory_vectors",
            lambda uid, memory_id=None: True,
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.read_memory_v3_trusted_account_generation",
            lambda **_: types.SimpleNamespace(account_generation=1, head_commit_id="head0", read_error_reason=None),
        )
        delete_kg = MagicMock()
        monkeypatch.setattr("utils.memory.canonical_memory_adapter.kg_db.delete_knowledge_graph", delete_kg)
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.read_account_deletion_projection_fence",
            lambda *args, **kwargs: types.SimpleNamespace(blocks_projection_writes=True),
        )

        db_client = MagicMock()
        db_client.collection.return_value.where.return_value.limit.return_value.stream.return_value = []
        result = purge_canonical_derived_user_data(CANONICAL_UID, db_client=db_client)
        assert result["purged"] is True
        assert result["keyword_docs_deleted"] >= 0
        assert set(docs_store) == {other_doc["id"]}
        delete_kg.assert_called_once_with(CANONICAL_UID, db_client=db_client)

    def test_conversation_cascade_deletes_keyword_doc(self, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        item = _long_term_item(memory_id="mem_cascade")
        item = item.model_copy(update={"evidence": [_evidence(source_id="conv-1")]})
        upsert_atom_keyword_doc(item)
        assert _provider_id(item) in docs_store
        control = MemoryControlState(
            uid=CANONICAL_UID,
            head_commit_id="head0",
            account_generation=1,
            source_generation=1,
        )
        committed_control = control.model_copy(
            update={
                "head_commit_id": "head1",
                "source_generation": 2,
                "commit_sequence": 1,
            }
        )

        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.fetch_authoritative_product_memory_items_for_source",
            lambda uid, source_id, db_client=None: [item],
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.fetch_authoritative_superseded_memory_items_for_targets",
            lambda uid, target_memory_ids, db_client=None: [],
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter._read_replacement_control",
            lambda uid, db_client=None: control,
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.replace_conversation_source_firestore",
            lambda **_: types.SimpleNamespace(
                control_state=committed_control,
                retracted_memory_ids=[item.memory_id],
                committed_memory_ids=[],
                reactivated_memory_ids=[],
                tombstoned_evidence_ids=[item.evidence[0].evidence_id],
            ),
        )
        monkeypatch.setattr(
            "utils.memory.canonical_memory_adapter.kg_db.prune_memory_citations_from_kg",
            lambda uid, memory_ids, db_client=None: 0,
        )

        retract_conversation_sourced_memories(CANONICAL_UID, "conv-1", db_client=MagicMock())
        assert _provider_id(item) not in docs_store

    def test_rebuild_reconstructs_index_count_verified(self, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        items = [
            _long_term_item(memory_id="mem_a", content="alpha token"),
            _long_term_item(memory_id="mem_b", content="beta token"),
            _long_term_item(memory_id="mem_st", tier=MemoryTier.short_term, content="short"),
        ]
        legacy_doc = build_atom_keyword_document(items[0])
        docs_store[items[0].memory_id] = {**legacy_doc, "id": items[0].memory_id}
        other_user = _long_term_item(uid="uid-other", memory_id="mem_other", content="other")
        other_doc = build_atom_keyword_document(other_user)
        docs_store[other_doc["id"]] = other_doc
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.fetch_authoritative_product_memory_items",
            lambda uid, db_client=None: items,
        )

        report = rebuild_atom_keyword_index(CANONICAL_UID)
        assert isinstance(report, AtomKeywordRebuildReport)
        assert report.expected_count == 3
        assert report.indexed_count == 3
        assert report.verified is True
        assert set(docs_store) == {
            *(_provider_id(item) for item in items),
            other_doc["id"],
        }

    def test_rebuild_never_sends_restricted_or_inactive_source_content(self, mock_typesense, monkeypatch):
        _, docs_store = mock_typesense
        safe = _long_term_item(memory_id="mem_safe", content="safe token")
        restricted = _long_term_item(memory_id="mem_restricted", content="Bank routing number 012345678").model_copy(
            update={"sensitivity_labels": ["financial"]}
        )
        missing_source = _long_term_item(
            memory_id="mem_missing_source",
            content="Provider must not retain missing-source text",
        ).model_copy(update={"source_state": SourceState.missing})
        assert upsert_atom_keyword_doc(restricted.model_copy(update={"sensitivity_labels": []}))
        assert _provider_id(restricted) in docs_store
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.fetch_authoritative_product_memory_items",
            lambda uid, db_client=None: [restricted, missing_source, safe],
        )

        report = rebuild_atom_keyword_index(CANONICAL_UID)

        assert report.expected_count == 1
        assert report.indexed_count == 1
        assert report.verified is True
        assert set(docs_store) == {_provider_id(safe)}

    def test_rebuild_fails_closed_when_provider_purge_fails(self, monkeypatch):
        purge = MagicMock(side_effect=RuntimeError("typesense unavailable"))
        fetch = MagicMock()
        upsert = MagicMock()
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.user_allows_atom_keyword_index",
            lambda *args, **kwargs: True,
        )
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.purge_user_atom_keyword_index",
            purge,
        )
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.fetch_authoritative_product_memory_items",
            fetch,
        )
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.upsert_atom_keyword_doc",
            upsert,
        )

        report = rebuild_atom_keyword_index(CANONICAL_UID)

        assert report.verified is False
        assert report.failure_reason == "purge_failed"
        purge.assert_called_once()
        purge_args, purge_kwargs = purge.call_args
        assert purge_args == (CANONICAL_UID,)
        assert purge_kwargs["force"] is True
        assert purge_kwargs["raise_on_failure"] is True
        fetch.assert_not_called()
        upsert.assert_not_called()

    def test_rebuild_purges_prior_docs_after_user_becomes_ineligible(
        self,
        mock_typesense,
        monkeypatch,
    ):
        _, docs_store = mock_typesense
        prior = _long_term_item(memory_id="mem_prior")
        assert upsert_atom_keyword_doc(prior)
        assert _provider_id(prior) in docs_store
        monkeypatch.setattr(
            "utils.memory.atom_keyword_index.user_allows_atom_keyword_index",
            lambda *args, **kwargs: False,
        )

        report = rebuild_atom_keyword_index(CANONICAL_UID)

        assert report.skipped_reason == "not_indexable_user"
        assert report.verified is True
        assert docs_store == {}

    @pytest.mark.parametrize(
        "left_state",
        [
            {"status": MemoryItemStatus.superseded, "superseded_by": "mem_newer"},
            {"status": MemoryItemStatus.tombstoned},
            {"tier": MemoryTier.archive, "expires_at": None},
            {"source_state": SourceState.missing},
            {"sensitivity_labels": ["financial"]},
            {"promotion": {"user_review": False}},
        ],
        ids=["replaced", "deleted", "expired_to_archive", "source_gone", "became_restricted", "rejected"],
    )
    def test_short_term_is_indexed_until_it_leaves_the_searchable_state(self, mock_typesense, left_state):
        _, docs_store = mock_typesense
        item = _long_term_item(memory_id="mem_st", tier=MemoryTier.short_term, content="Locker code is 4471")

        assert sync_atom_keyword_index_for_item(item)
        assert docs_store[_provider_id(item)]["layer"] == MemoryTier.short_term.value
        assert keyword_search_memory_ids(CANONICAL_UID, "locker") == ["mem_st"]

        assert sync_atom_keyword_index_for_item(item.model_copy(update=left_state))
        assert docs_store == {}

    def test_promotion_rewrites_the_same_document(self, mock_typesense):
        _, docs_store = mock_typesense
        for tier in (MemoryTier.short_term, MemoryTier.long_term):
            sync_atom_keyword_index_for_item(_long_term_item(memory_id="mem_same", tier=tier))

        assert [doc["layer"] for doc in docs_store.values()] == [MemoryTier.long_term.value]

    def test_the_index_accepts_exactly_what_the_outbox_worker_sends_it_to_write(self):
        from itertools import product

        from database.memory_outbox_worker import _is_search_projection_indexable
        from utils.memory.atom_keyword_index import is_indexable_atom

        for tier, status, labels in product(MemoryTier, MemoryItemStatus, ([], ["financial"])):
            item = _long_term_item().model_copy(update={"tier": tier, "status": status, "sensitivity_labels": labels})
            assert is_indexable_atom(item) == _is_search_projection_indexable(item), (tier, status, labels)


class TestDocumentShape:
    def test_build_document_uses_long_term_layer(self):
        doc = build_atom_keyword_document(_long_term_item())
        assert doc["layer"] == MemoryTier.long_term.value
        assert doc["status"] == MemoryItemStatus.active.value
        assert doc["schema_version"] == 1
        assert doc["userId"] == CANONICAL_UID
        assert doc["id"] == canonical_memory_provider_id(CANONICAL_UID, doc["memory_id"])
        assert NEEDLE in doc["content"]

    def test_build_document_indexes_flat_subject_predicate_arguments(self):
        item = _long_term_item().model_copy(
            update={
                "subject_entity_id": "ent_user",
                "predicate": "works_at",
                "arguments": {"company": "Omi"},
            }
        )
        doc = build_atom_keyword_document(item)
        assert doc["predicate"] == "works_at"
        assert "ent_user" in doc["entity_terms"]
        assert "Omi" in doc["entity_terms"]


class TestLedgerKeywordSchemaAdoption:
    """A pre-ledger collection must adopt the ledger fields, not fail closed forever.

    ``ensure_memories_collection`` includes the ledger fields only at creation,
    so a collection created before they existed could never satisfy
    ``ensure_ledger_keyword_schema``: every ledger keyword search failed closed,
    permanently. Observed hourly in the dev daily-memory-sweep since 2026-08-30
    (``ledger keyword search failed closed uid=... error_type=RuntimeError``).
    """

    @staticmethod
    def _collection_with_fields(field_names):
        from utils.memory.atom_keyword_index import _LEDGER_FIELD_DEFINITIONS

        collection = MagicMock()
        state = {"fields": [{"name": name} for name in field_names]}

        def _retrieve():
            return {"name": "canonical_memory_atoms", "fields": list(state["fields"])}

        def _update(payload):
            for field in payload["fields"]:
                assert field == dict(_LEDGER_FIELD_DEFINITIONS[field["name"]])
                state["fields"].append({"name": field["name"]})

        collection.retrieve.side_effect = _retrieve
        collection.update.side_effect = _update
        return collection, state

    @staticmethod
    def _client_for(collection):
        client = MagicMock()
        client.collections.__getitem__.return_value = collection
        return client

    _PRE_LEDGER_FIELDS = [
        "memory_id",
        "userId",
        "content",
        "category",
        "layer",
        "status",
        "schema_version",
        "entity_terms",
        "predicate",
        "created_at",
    ]

    def test_pre_ledger_collection_adopts_the_missing_fields(self):
        from utils.memory.atom_keyword_index import _LEDGER_SCHEMA_FIELDS, ensure_ledger_keyword_schema

        collection, state = self._collection_with_fields(self._PRE_LEDGER_FIELDS)
        with patch("utils.memory.atom_keyword_index._typesense_client", return_value=self._client_for(collection)):
            ensure_ledger_keyword_schema()

        adopted = {field["name"] for field in state["fields"]}
        assert _LEDGER_SCHEMA_FIELDS <= adopted
        collection.update.assert_called_once()

    def test_complete_schema_is_never_altered(self):
        from utils.memory.atom_keyword_index import _LEDGER_SCHEMA_FIELDS, ensure_ledger_keyword_schema

        collection, _ = self._collection_with_fields(self._PRE_LEDGER_FIELDS + sorted(_LEDGER_SCHEMA_FIELDS))
        with patch("utils.memory.atom_keyword_index._typesense_client", return_value=self._client_for(collection)):
            ensure_ledger_keyword_schema()

        collection.update.assert_not_called()

    def test_failed_adoption_still_fails_closed(self):
        from utils.memory.atom_keyword_index import ensure_ledger_keyword_schema

        collection, _ = self._collection_with_fields(self._PRE_LEDGER_FIELDS)
        collection.update.side_effect = Exception("alter refused")
        with patch("utils.memory.atom_keyword_index._typesense_client", return_value=self._client_for(collection)):
            with pytest.raises(RuntimeError, match="missing fields"):
                ensure_ledger_keyword_schema()

    def test_losing_the_adoption_race_is_success(self):
        from utils.memory.atom_keyword_index import _LEDGER_SCHEMA_FIELDS, ensure_ledger_keyword_schema

        collection, state = self._collection_with_fields(self._PRE_LEDGER_FIELDS)

        def _racing_update(payload):
            # A concurrent adopter already altered the collection; our alter
            # is refused, but the fields are there on re-read.
            state["fields"].extend({"name": name} for name in sorted(_LEDGER_SCHEMA_FIELDS))
            raise Exception("alter conflict")

        collection.update.side_effect = _racing_update
        with patch("utils.memory.atom_keyword_index._typesense_client", return_value=self._client_for(collection)):
            ensure_ledger_keyword_schema()
