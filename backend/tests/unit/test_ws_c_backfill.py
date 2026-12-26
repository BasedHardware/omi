"""Historical read and archive visibility tests."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from tests.unit.memory_import_isolation import (
    WS_C_STUB_MODULE_NAMES,
    ensure_utils_memory_packages_importable,
    install_ws_c_import_stubs,
    restore_sys_modules,
    snapshot_sys_modules,
)


@pytest.fixture(scope="module", autouse=True)
def _ws_c_import_isolation():
    saved = snapshot_sys_modules(WS_C_STUB_MODULE_NAMES)
    touched = install_ws_c_import_stubs()
    saved.update(snapshot_sys_modules(touched))
    from utils.memory.memory_service import MemoryService

    globals()["MemoryService"] = MemoryService
    yield
    restore_sys_modules(saved)


ensure_utils_memory_packages_importable()
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.memories import MemoryCategory
from models.product_memory import MemoryItemStatus, MemoryTier, ProcessingState, MemoryItem
from utils.memory.canonical_memory_adapter import read_canonical_memories
from utils.memory.memory_system import MemorySystem, resolve_memory_system
from tests.unit.test_ws_b_short_term_lifecycle import (
    NOW,
    _PromotionFakeDb,
    _canonical_db_with_control,
    _seed_canonical_short_term,
    _configure_universal_memory,
)
from tests.unit.fixtures.canonical_memory_fakes import _stored_item, _trusted_account_generation

LEGACY_UID = "uid-legacy-backfill"
NOW_TS = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def _legacy_row(*, legacy_id: str, content: str, conversation_id: str | None = None) -> dict:
    row = {
        "id": legacy_id,
        "uid": LEGACY_UID,
        "content": content,
        "category": MemoryCategory.work.value,
        "conversation_id": conversation_id,
        "created_at": NOW_TS,
        "updated_at": NOW_TS,
        "manually_added": False,
        "visibility": "private",
    }
    if conversation_id is not None:
        row["evidence"] = [
            {
                "evidence_id": f"ev_{legacy_id}",
                "source_id": conversation_id,
                "source_type": "conversation",
                "source_signal": "transcription",
                "extractor_id": "legacy_extractor",
                "extractor_version": "v1",
                "artifact_ref": {},
                "capture_confidence": 0.5,
                "independence_group": conversation_id,
                "redaction_status": "active",
                "created_at": NOW_TS,
            }
        ]
    else:
        row["evidence"] = [
            {
                "evidence_id": f"ev_{legacy_id}",
                "source_id": legacy_id,
                "source_type": "legacy_memory",
                "source_signal": "manual",
                "extractor_id": "legacy_extractor",
                "extractor_version": "v1",
                "artifact_ref": {},
                "capture_confidence": 0.5,
                "independence_group": legacy_id,
                "redaction_status": "active",
                "created_at": NOW_TS,
            }
        ]
    return row


def _seed_legacy_memories_in_db(db: _PromotionFakeDb, uid: str, rows: list[dict]) -> None:
    for row in rows:
        legacy_id = row["id"]
        db.docs[f"users/{uid}/memories/{legacy_id}"] = copy.deepcopy(row)


def _legacy_memory_docs_snapshot(db: _PromotionFakeDb, uid: str) -> dict[str, dict]:
    prefix = f"users/{uid}/memories/"
    return {path: copy.deepcopy(data) for path, data in db.docs.items() if path.startswith(prefix)}


def _get_memories_from_fake_db(db: _PromotionFakeDb, uid: str, limit: int = 100, offset: int = 0) -> list[dict]:
    prefix = f"users/{uid}/memories/"
    rows = [data for path, data in sorted(db.docs.items()) if path.startswith(prefix)]
    return rows[offset : offset + limit]


@pytest.fixture
def _trusted_account(monkeypatch):
    monkeypatch.setattr(
        "utils.memory.canonical_memory_adapter.read_memory_v3_trusted_account_generation",
        lambda **_: _trusted_account_generation(),
    )


def test_archive_hidden_long_term_visible_in_canonical_read(monkeypatch, _trusted_account):
    uid = "uid-archive-read"
    _configure_universal_memory(monkeypatch, uid)
    db = _canonical_db_with_control(uid)
    long_term_id = _seed_canonical_short_term(
        db,
        uid=uid,
        conversation_id="conv-lt",
        content="Visible long-term fact",
        monkeypatch=monkeypatch,
    )
    promoted = db.docs[f"users/{uid}/memory_items/{long_term_id}"]
    promoted["tier"] = MemoryTier.long_term.value
    db.docs[f"users/{uid}/memory_items/{long_term_id}"] = promoted

    archive_item = MemoryItem(
        memory_id="mem_archive_hidden",
        uid=uid,
        version=1,
        tier=MemoryTier.archive,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content="Archived coffee preference",
        evidence=[
            MemoryEvidence(
                evidence_id="ev_archive",
                source_type="conversation",
                source_id="conv-archive",
                source_version="v1",
                artifact_preservation=ArtifactPreservationState.preserved,
            )
        ],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility="private",
        user_asserted=False,
        captured_at=NOW,
        updated_at=NOW,
        expires_at=None,
        ledger_commit_id="commit_1",
        ledger_sequence=1,
        source_commit_id="commit_1",
        source_commit_sequence=1,
        content_hash="hash-archive",
        account_generation=1,
    )
    db.docs[f"users/{uid}/memory_items/{archive_item.memory_id}"] = _stored_item(archive_item)

    memories = read_canonical_memories(uid, db_client=db)
    ids = {memory.id for memory in memories}
    assert long_term_id in ids
    assert archive_item.memory_id not in ids


def test_historical_read_path_is_non_mutating_for_arbitrary_uid(_trusted_account, monkeypatch):
    arbitrary_uid = "uid-arbitrary"
    db = _canonical_db_with_control(LEGACY_UID)

    assert resolve_memory_system(arbitrary_uid, db_client=db) == MemorySystem.CANONICAL

    arbitrary_rows = [
        {
            **_legacy_row(legacy_id="leg-nc-1", content="Non-canonical legacy", conversation_id="conv-nc"),
            "uid": arbitrary_uid,
        }
    ]
    _seed_legacy_memories_in_db(db, arbitrary_uid, arbitrary_rows)
    arbitrary_before = _legacy_memory_docs_snapshot(db, arbitrary_uid)

    def _index_from_fake_db(uid, limit, offset=0, **kwargs):
        return _get_memories_from_fake_db(db, uid, limit=limit, offset=offset)

    def _ids_from_fake_db(uid, memory_ids, **kwargs):
        wanted = set(memory_ids)
        return [row for row in _get_memories_from_fake_db(db, uid, limit=10_000) if row.get("id") in wanted]

    monkeypatch.setattr("utils.memory.memory_service.memories_db.get_memories", _index_from_fake_db)
    monkeypatch.setattr(
        "utils.memory.memory_service.memories_db.list_memory_updated_or_created_index",
        _index_from_fake_db,
    )
    monkeypatch.setattr("utils.memory.memory_service.memories_db.get_memories_by_ids", _ids_from_fake_db)
    service = MemoryService(db_client=db)
    legacy_memories = service.read(arbitrary_uid, limit=10)

    assert _legacy_memory_docs_snapshot(db, arbitrary_uid) == arbitrary_before
    assert len(legacy_memories) == 1
    assert legacy_memories[0].content == "Non-canonical legacy"
