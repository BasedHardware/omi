"""Deleting a conversation keeps the memories the person wrote or edited themselves.

Everything else the conversation produced is still erased, including the wording the person
replaced. A kept memory cites the person's own edit instead of the deleted conversation.
"""

from __future__ import annotations

import hashlib
import importlib
from contextlib import nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.unit.memory_import_isolation import (
    ensure_utils_memory_packages_importable,
    install_database_client_stub,
    install_ws_j_heavy_import_stubs,
    restore_sys_modules,
    snapshot_sys_modules,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module", autouse=True)
def _import_isolation():
    saved = snapshot_sys_modules(["database._client", "firebase_admin", "utils.subscription", "database.users"])
    install_database_client_stub()
    install_ws_j_heavy_import_stubs()
    yield
    restore_sys_modules(saved)


ensure_utils_memory_packages_importable(str(BACKEND_DIR))
from database.legal_holds import (  # noqa: E402
    DestructiveGateTakeover,
    LegalHoldActive,
    destructive_operation_gate,
)
from models.memory_apply import MemoryControlState, WriterMode, memory_content_hash  # noqa: E402
from models.memory_promotion import PromotionGraphPlan  # noqa: E402
from models.memory_review import build_memory_review_conflict  # noqa: E402
from models.product_memory import MemoryItem  # noqa: E402
from tests.unit.fixtures.canonical_memory_fakes import (  # noqa: E402
    _FakeDb,
    _sample_memory_payload,
    _trusted_account_generation,
)

UID = "uid-person-memories"
CONVERSATION = "conv-deleted"
OLD_TEXT = "User lives in Boston"
NEW_TEXT = "I live in Brooklyn"


@pytest.fixture(autouse=True)
def adapter(monkeypatch):
    from tests.unit.universal_memory_test_helpers import reset_universal_memory_fixture

    module = importlib.import_module("utils.memory.canonical_memory_adapter")
    monkeypatch.setattr(module, "read_memory_v3_trusted_account_generation", lambda **_: _trusted_account_generation())
    reset_universal_memory_fixture(monkeypatch)
    return module


@pytest.fixture
def db() -> _FakeDb:
    control = MemoryControlState(uid=UID, head_commit_id="head0", account_generation=1, source_generation=1)
    return _FakeDb({f"users/{UID}/memory_state/apply_control": control.model_dump(mode="json")})


def _path(memory_id: str) -> str:
    return f"users/{UID}/memory_items/{memory_id}"


def _extracted(adapter, db, content: str, *, evidence_id: str, conversation_id: str = CONVERSATION) -> str:
    payload = _sample_memory_payload(uid=UID, conversation_id=conversation_id, content=content)
    payload["evidence"][0]["evidence_id"] = evidence_id
    adapter.write_canonical_extraction_memory(UID, payload, db_client=db)
    return payload["id"]


def _edited(adapter, db, *, evidence_id: str = "ev_edited", **fields) -> str:
    memory_id = _extracted(adapter, db, OLD_TEXT, evidence_id=evidence_id)
    adapter.update_canonical_memory_content(UID, memory_id, NEW_TEXT, db_client=db)
    db.docs[_path(memory_id)] = {**db.docs[_path(memory_id)], **fields}
    return memory_id


def _resolve_in_review(adapter, db, memory_id: str, decision: str = "accept", correction: dict | None = None) -> None:
    row = db.docs[_path(memory_id)]
    waiting = {"tier": "archive", "processing_state": "processed", "expires_at": None}
    db.docs[_path(memory_id)] = {**row, **waiting, "promotion": {**(row["promotion"] or {}), "route": "review"}}
    item = MemoryItem.model_validate(db.docs[_path(memory_id)])
    review = build_memory_review_conflict(
        fact={"id": memory_id, "content": item.content, "veracity": 0.4, "importance": 0.5},
        conflict_with=[],
        authority="canonical_memory",
        source_commit_id=item.ledger_commit_id,
        source_item_revision=item.item_revision,
        source_content_hash=item.content_hash,
        source_short_term_id=memory_id,
        now=item.updated_at,
    )
    db.docs[f"users/{UID}/memory_review_queue/{review['review_id']}"] = review
    adapter.resolve_canonical_memory_review(
        UID, memory_id, review_id=review["review_id"], decision=decision, correction=correction, db_client=db
    )


def _evidence_docs(db) -> set[str]:
    prefix = f"users/{UID}/memory_evidence/"
    return {path[len(prefix) :] for path in db.docs if path.startswith(prefix)}


def _delete(adapter, db, conversation_id: str = CONVERSATION) -> dict:
    return adapter.retract_conversation_sourced_memories(UID, conversation_id, db_client=db)


def test_edited_memory_stays_and_stops_citing_the_conversation(adapter, db):
    edited = _edited(adapter, db)
    untouched = _extracted(adapter, db, "User likes tea", evidence_id="ev_untouched")

    result = _delete(adapter, db)

    assert result["retracted_memory_ids"] == [untouched]
    assert _path(untouched) not in db.docs
    row = db.docs[_path(edited)]
    assert (row["content"], row["status"]) == (NEW_TEXT, "active")
    (source,) = row["evidence"]
    assert (source["source_type"], source["source_id"]) == ("explicit_user_correction", edited)
    assert CONVERSATION not in str(row)
    assert _evidence_docs(db) == {source["evidence_id"]}
    assert row["content_hash"] == memory_content_hash(content=NEW_TEXT, evidence_ids=[source["evidence_id"]])


def test_the_wording_the_person_replaced_is_erased(adapter, db):
    edited = _edited(
        adapter,
        db,
        promotion={
            "rationale": f"They said: {OLD_TEXT}",
            "submission_history": [{"content": OLD_TEXT}],
            "candidate": {"conversation_id": CONVERSATION},
            "user_review": True,
        },
    )

    _delete(adapter, db)

    assert db.docs[_path(edited)]["promotion"] == {"user_review": True, "person_edited": True}
    assert not [path for path, data in db.docs.items() if OLD_TEXT in str(data)]


def test_kept_memory_is_sent_to_search_again(adapter, db):
    edited = _edited(adapter, db, processing_state="processed")

    _delete(adapter, db)

    events = [data for path, data in db.docs.items() if path.startswith(f"users/{UID}/memory_outbox/")]
    assert {event["payload"]["action"] for event in events if event["memory_id"] == edited} == {"upsert"}


def test_a_memory_the_person_only_accepted_is_erased(adapter, db):
    memory_id = _extracted(adapter, db, OLD_TEXT, evidence_id="ev_accepted")
    _resolve_in_review(adapter, db, memory_id)
    assert db.docs[_path(memory_id)]["user_asserted"] is True  # the same mark an edit leaves

    assert _delete(adapter, db)["retracted_memory_ids"] == [memory_id]
    assert _path(memory_id) not in db.docs


def test_an_edited_memory_accepted_later_stays(adapter, db):
    memory_id = _edited(adapter, db)
    _resolve_in_review(adapter, db, memory_id)

    _delete(adapter, db)

    assert db.docs[_path(memory_id)]["content"] == NEW_TEXT


@pytest.mark.parametrize("stored_before_this_change", [False, True])
@pytest.mark.parametrize(
    "fix",
    [
        lambda adapter, db, memory_id, change: adapter.refine_canonical_memory(UID, memory_id, change, db_client=db),
        lambda adapter, db, memory_id, change: _resolve_in_review(
            adapter,
            db,
            memory_id,
            "correct",
            {"content": change["content"]} if "content" in change else {"arg_changes": change},
        ),
    ],
    ids=["refine", "review"],
)
def test_a_correction_keeps_the_memory_only_when_it_changed_the_words(adapter, db, fix, stored_before_this_change):
    reworded = _extracted(adapter, db, OLD_TEXT, evidence_id="ev_reworded")
    details_only = _extracted(adapter, db, "User likes tea", evidence_id="ev_details")
    fix(adapter, db, reworded, {"content": NEW_TEXT})
    fix(adapter, db, details_only, {"drink": "green tea"})
    if stored_before_this_change:
        for memory_id in (reworded, details_only):
            db.docs[_path(memory_id)]["promotion"].pop("person_edited")

    assert _delete(adapter, db)["retracted_memory_ids"] == [details_only]
    assert db.docs[_path(reworded)]["content"] == NEW_TEXT


def test_nothing_that_can_be_matched_to_the_deleted_text_is_left(adapter, db):
    edited = _edited(adapter, db, capture_device_ids=["pendant-1"], primary_capture_device="pendant-1")
    row = db.docs[_path(edited)]
    row.update(arguments={"city": "Boston"}, predicate="lives_in")
    row["promotion"].update(review_resolution_id="review-of-old-text", admission_receipt={"output_content_hash": "old"})
    old_head = db.docs[f"users/{UID}/memory_state/apply_control"]["head_commit_id"]

    _delete(adapter, db)

    row = db.docs[_path(edited)]
    assert (row["capture_device_ids"], row["primary_capture_device"]) == ([], None)
    assert (row["arguments"], row["predicate"]) == ({}, None)
    assert not {"review_resolution_id", "admission_receipt"} & set(row["promotion"])
    written = [
        data
        for path, data in db.docs.items()
        if path.startswith((f"users/{UID}/memory_outbox/", f"users/{UID}/memory_operations/"))
        and row["ledger_commit_id"] in (data.get("commit_id"), data.get("committed_head_commit_id"))
    ]
    assert len(written) == 3  # the operation and its two search updates
    assert old_head not in str(written)


def test_a_reworded_memory_does_not_keep_the_hash_of_the_earlier_text(adapter, db):
    old_hash = hashlib.sha256(OLD_TEXT.encode()).hexdigest()
    memory_id = _extracted(adapter, db, OLD_TEXT, evidence_id="ev_reworded")
    db.docs[_path(memory_id)]["promotion"] = {
        "submission": {"submission_id": memory_id, "source_surface": "legacy_backfill", "content_hash": old_hash}
    }
    adapter.refine_canonical_memory(UID, memory_id, {"content": NEW_TEXT}, db_client=db)

    _delete(adapter, db)

    assert db.docs[_path(memory_id)]["content"] == NEW_TEXT
    assert old_hash not in str(db.docs[_path(memory_id)])


def test_a_processed_edit_can_still_become_long_term(adapter, db):
    from models.memory_admission import (
        REQUIRED_PROCESSING_RECEIPT_VERSION,
        REQUIRED_PROCESSOR_ID,
        REQUIRED_PROCESSOR_VERSION,
        valid_required_processing_receipt,
    )

    edited = _edited(adapter, db)
    row = db.docs[_path(edited)]
    submission = row["promotion"]["submission"]
    row["promotion"]["processing_receipt"] = {
        "receipt_version": REQUIRED_PROCESSING_RECEIPT_VERSION,
        "processor_id": REQUIRED_PROCESSOR_ID,
        "processor_version": REQUIRED_PROCESSOR_VERSION,
        "decision": "durable_required",
        "source_submission_id": submission["submission_id"],
        "input_hash": submission["content_hash"],
        "output_hash": submission["content_hash"],
        "input_item_revision": row["item_revision"] - 1,
        "output_item_revision": row["item_revision"],
        "rationale": f"Replaces: {OLD_TEXT}",
    }

    _delete(adapter, db)

    row = db.docs[_path(edited)]
    assert valid_required_processing_receipt(
        content=row["content"], item_revision=row["item_revision"], promotion=row["promotion"]
    )
    assert OLD_TEXT not in str(row)


def test_an_edited_memory_the_person_rejected_is_erased(adapter, db):
    memory_id = _edited(adapter, db)
    adapter.update_canonical_memory_review(UID, memory_id, False, db_client=db)

    assert _delete(adapter, db)["retracted_memory_ids"] == [memory_id]


def test_an_edit_made_in_the_old_storage_still_counts(adapter, db):
    memory_id = _edited(adapter, db, user_asserted=False, promotion={"person_edited": True})

    _delete(adapter, db)

    assert db.docs[_path(memory_id)]["content"] == NEW_TEXT


def test_evidence_shared_with_an_erased_memory_does_not_block_the_deletion(adapter, db):
    edited = _edited(adapter, db, evidence_id="ev_shared")
    untouched = _extracted(adapter, db, "User likes tea", evidence_id="ev_shared")

    assert _delete(adapter, db)["retracted_memory_ids"] == [untouched]
    assert _path(edited) in db.docs
    assert "ev_shared" not in _evidence_docs(db)


def test_second_conversation_stays_the_source(adapter, db):
    edited = _edited(adapter, db)
    other = _extracted(adapter, db, "From another day", evidence_id="ev_other", conversation_id="conv-other")
    row = db.docs[_path(edited)]
    row["evidence"] = row["evidence"] + db.docs[_path(other)]["evidence"]

    _delete(adapter, db)

    assert [entry["source_id"] for entry in db.docs[_path(edited)]["evidence"]] == ["conv-other"]
    assert _path(other) in db.docs


def test_graph_record_follows_the_kept_memory(adapter, db):
    plan = PromotionGraphPlan(subject_entity_id="user", predicate="lives_in", arguments={"city": "Brooklyn"})
    edited = _edited(
        adapter,
        db,
        tier="long_term",
        expires_at=None,
        processing_state="processed",
        graph_ready=True,
        graph_assertion_id="old",
        graph_plan_hash="old",
        promotion={"graph_plan": plan.model_dump(mode="json")},
    )

    _delete(adapter, db)

    row = db.docs[_path(edited)]
    assertion = db.docs[f"users/{UID}/memory_graph_assertions/{edited}"]
    assert row["graph_ready"] is True
    assert assertion["item_revision"] == row["item_revision"]
    assert assertion["content_hash"] == row["content_hash"]


def test_repeating_an_interrupted_deletion_finishes_it(adapter, db, monkeypatch):
    from utils.metrics import MEMORY_KEPT_ON_CONVERSATION_DELETION_TOTAL as kept

    before = kept._value.get()
    edited = _edited(adapter, db)
    untouched = _extracted(adapter, db, "User likes tea", evidence_id="ev_untouched")
    real = adapter.replace_conversation_source_firestore

    def crash(**_kwargs):
        raise RuntimeError("process died")

    monkeypatch.setattr(adapter, "replace_conversation_source_firestore", crash)
    with pytest.raises(RuntimeError):
        _delete(adapter, db)
    assert _path(untouched) in db.docs

    monkeypatch.setattr(adapter, "replace_conversation_source_firestore", real)
    assert _delete(adapter, db)["retracted_memory_ids"] == [untouched]
    assert db.docs[_path(edited)]["item_revision"] == 3  # extracted, edited, detached once
    assert kept._value.get() == before + 1


def test_deletion_waits_while_the_account_moves_between_writers(adapter, db):
    edited = _edited(adapter, db)
    control = db.docs[f"users/{UID}/memory_state/apply_control"]
    control.update(writer_mode=WriterMode.transitioning_to_ledger.value, writer_transition_owner="migration-1")
    db.docs[f"users/{UID}/memory_commits/old"] = {"mutations": [{"memory_id": edited}]}
    before = {path: str(data) for path, data in db.docs.items() if not path.startswith("legal_hold")}

    with pytest.raises(adapter.ConversationReplacementConflictError):
        _delete(adapter, db)
    assert {path: str(data) for path, data in db.docs.items() if not path.startswith("legal_hold")} == before


def _old_record(memory_id: str, **fields):
    from models.memories import MemoryDB
    from utils.memory.memory_service import HistoricalMemoryRecord

    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    memory = MemoryDB(
        id=memory_id, uid=UID, content=memory_id, category="interesting", created_at=now, updated_at=now, **fields
    )
    memory.conversation_id = CONVERSATION
    return HistoricalMemoryRecord(memory=memory, locator=None)


def _place_hold(db) -> None:
    db.docs[f"legal_holds/{UID}"] = {"schema_version": "legal_hold.v1", "issuer": "admin", "active": True}


def test_a_hold_placed_during_a_merge_stops_the_detach(monkeypatch, adapter, db):
    edited = _edited(adapter, db)
    before = dict(db.docs[_path(edited)])
    purge = adapter.purge_stale_review_conflicts_for_memories
    monkeypatch.setattr(
        adapter,
        "purge_stale_review_conflicts_for_memories",
        lambda *args, **kwargs: (purge(*args, **kwargs), _place_hold(db)),
    )

    with pytest.raises(LegalHoldActive):
        adapter.retract_conversation_sourced_memories(UID, CONVERSATION, db_client=db, claim_destructive_gate=False)
    assert db.docs[_path(edited)] == before


@pytest.mark.parametrize("stopped_by", [None, "lost gate", "hold during a deletion", "hold during a merge"])
def test_the_graph_of_an_old_row_changes_only_while_the_deletion_may_run(monkeypatch, db, stopped_by):
    from utils.memory import memory_service

    node, gate_path = f"users/{UID}/knowledge_nodes/boston", f"legal_hold_deletion_gates/{UID}"
    db.docs[node] = {"id": "boston", "label": "Boston", "memory_ids": ["edited"]}
    detached: list[str] = []
    monkeypatch.setattr(
        memory_service.memories_db, "detach_conversation", lambda uid, memory_id, *a, **k: detached.append(memory_id)
    )
    service = memory_service.MemoryService(db_client=db)
    monkeypatch.setattr(service, "_canonical_status", lambda *_args: None)
    monkeypatch.setattr(memory_service, "_EXPLICIT_DELETION_ACTIVE", ContextVar("active", default=True))
    if stopped_by == "hold during a merge":
        monkeypatch.setattr(memory_service, "_EXPLICIT_DELETION_ACTIVE", ContextVar("active", default=False))

    with destructive_operation_gate(UID, kind="explicit_memory_deletion", firestore_client=db):
        gate = db.docs[gate_path]
        if stopped_by == "lost gate":
            db.docs[gate_path] = {**gate, "token": "someone-else"}
        elif stopped_by:
            _place_hold(db)
        refusal = pytest.raises((DestructiveGateTakeover, LegalHoldActive)) if stopped_by else nullcontext()
        with refusal:
            service._keep_person_history(UID, CONVERSATION, [_old_record("edited", edited=True)])
        db.docs[gate_path] = gate

    assert (node in db.docs, detached) == ((True, []) if stopped_by else (False, ["edited"]))


def test_only_old_rows_in_the_persons_words_are_detached(monkeypatch):
    from utils.memory import memory_service

    detached: list[str] = []
    monkeypatch.setattr(memory_service, "purge_stale_review_conflicts_for_memories", lambda *a, **k: None)
    monkeypatch.setattr(memory_service, "invalidate_kg_for_memory_retraction", lambda *a, **k: None)
    monkeypatch.setattr(
        memory_service.memories_db, "detach_conversation", lambda uid, memory_id, *a, **k: detached.append(memory_id)
    )
    service = memory_service.MemoryService(db_client=_FakeDb())
    monkeypatch.setattr(service, "_canonical_status", lambda _uid, memory_id: "active" if memory_id == "copy" else None)

    current = service._keep_person_history(
        UID,
        CONVERSATION,
        [
            _old_record("untouched"),
            _old_record("edited", edited=True),
            _old_record("typed", manually_added=True),
            _old_record("rejected", edited=True, user_review=False),
            _old_record("copy", edited=True),  # the new storage already owns this memory
        ],
    )

    assert detached == ["edited", "typed"]
    still_cited = [record.memory.id for record in current if record.memory.conversation_id == CONVERSATION]
    assert still_cited == ["untouched", "rejected", "copy"]
