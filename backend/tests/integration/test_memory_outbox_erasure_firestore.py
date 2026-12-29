"""Verify late-memory projection cleanup with real local Firestore transactions."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import timedelta
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client, transactional

from database.memory_collections import MemoryCollections
from database.memory_outbox_worker import (
    CanonicalMemoryOutboxSideEffects,
    CanonicalMemoryOutboxWorkerConfig,
    run_canonical_memory_outbox_worker_tick,
)
from models.memory_apply import MemoryOutboxEventType
from models.product_memory import MemoryItem, MemoryItemStatus
from utils.memory import short_term_promotion
from tests.unit.test_memory_outbox_worker import NOW, _control, _event, _item, _promoted_item_and_assertion

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("status", ["running", "completed", "blocked_operational_hold"])
@pytest.mark.parametrize("event_type", [MemoryOutboxEventType.projection_sync, MemoryOutboxEventType.vector_sync])
@pytest.mark.parametrize("acknowledgement", ["success", "refused", "timeout"])
def test_reclaimed_projection_can_repair_during_irreversible_wipe(status, event_type, acknowledgement):
    host = os.getenv("FIRESTORE_EMULATOR_HOST", "")
    if not host.startswith(("127.0.0.1:", "localhost:")):
        pytest.skip("requires a local Firestore emulator")
    db = Client(project="demo-omi-memory-outbox-erasure", credentials=AnonymousCredentials())
    uid = f"memory-outbox-erasure-{uuid4().hex}"
    paths = MemoryCollections(uid=uid)
    event_id = "projection"
    memory_id = "mem-1"
    control = db.document(paths.memory_apply_control_state)
    item = db.document(f"{paths.memory_items}/{memory_id}")
    event = db.document(f"{paths.memory_outbox}/{event_id}")
    marker = db.document(f"account_deletions/{uid}")

    control.set({**_control(), "uid": uid})
    item.set({**_item(), "uid": uid})
    event.set({**_event(event_id, event_type=event_type), "uid": uid})
    # The lease is checked against Firestore read_time, not the fixture date.
    now = event.get().read_time
    replacement_deliveries = []
    other_projection = ("other-owner", memory_id)
    projections = {other_projection}

    def write_projection(current: MemoryItem, *_args) -> bool:
        projections.add((current.uid, current.memory_id))
        return True

    def delete_projection(owner: str, record: str, *_args) -> bool:
        projections.discard((owner, record))
        return True

    def adapters(upsert: Callable[..., bool]) -> CanonicalMemoryOutboxSideEffects:
        unexpected = lambda *_args: pytest.fail("wrong provider adapter")
        return CanonicalMemoryOutboxSideEffects(
            projection_upsert=upsert if event_type == MemoryOutboxEventType.projection_sync else unexpected,
            projection_delete=delete_projection if event_type == MemoryOutboxEventType.projection_sync else unexpected,
            vector_upsert=upsert if event_type == MemoryOutboxEventType.vector_sync else unexpected,
            vector_delete=delete_projection if event_type == MemoryOutboxEventType.vector_sync else unexpected,
        )

    def late_projection(current: MemoryItem, *_args) -> bool:
        # A second worker settles the expired lease while the first provider
        # call is still pending. Simulate the completed wipe and then let the
        # first call finish against the disposable index.
        replacement = run_canonical_memory_outbox_worker_tick(
            db_client=db,
            uid=uid,
            config=CanonicalMemoryOutboxWorkerConfig(worker_id="replacement"),
            side_effects=adapters(write_projection),
            now=now + timedelta(minutes=6),
        )
        replacement_deliveries.append(replacement["delivered_count"])
        projections.discard((uid, memory_id))
        wipe = db.batch()
        wipe.delete(item)
        wipe.delete(control)
        wipe.delete(event)
        wipe.set(marker, {"wipe_status": status, "wipe_auth_deleted_at": NOW})
        wipe.commit()
        write_projection(current)
        if acknowledgement == "timeout":
            raise TimeoutError("accepted write lost its acknowledgement")
        return acknowledgement == "success"

    result = run_canonical_memory_outbox_worker_tick(
        db_client=db,
        uid=uid,
        config=CanonicalMemoryOutboxWorkerConfig(worker_id="original"),
        side_effects=adapters(late_projection),
        now=now,
    )
    # The worker turns exceptions inside the adapter into delivery failures.
    assert replacement_deliveries == [1]
    assert result["delivered_count"] == 0
    assert result["ack_failed_count"] == 1
    assert projections == {other_projection}
    assert all(not ref.get().exists for ref in (control, item, event))
    assert marker.get().to_dict() == {"wipe_status": status, "wipe_auth_deleted_at": NOW}

    marker.delete()
    db.close()


def test_concurrent_graph_promotion_survives_grace_and_restoration(monkeypatch):
    host = os.getenv("FIRESTORE_EMULATOR_HOST", "")
    if not host.startswith(("127.0.0.1:", "localhost:")):
        pytest.skip("requires a local Firestore emulator")
    db = Client(project="demo-omi-memory-outbox-erasure", credentials=AnonymousCredentials())
    uid = f"memory-outbox-promotion-{uuid4().hex}"
    paths = MemoryCollections(uid=uid)
    control = db.document(paths.memory_apply_control_state)
    item = db.document(f"{paths.memory_items}/mem-1")
    assertion = db.document(f"{paths.memory_graph_assertions}/mem-1")
    event = db.document(f"{paths.memory_outbox}/old-delete")
    marker = db.document(f"account_deletions/{uid}")
    node = db.document(f"users/{uid}/knowledge_nodes/cited")
    original_cleanup = short_term_promotion._delete_atom_projection_and_citations
    promoted_item, promoted_assertion = _promoted_item_and_assertion(uid)
    keywords = set()

    @transactional
    def promote(transaction):
        # Interleave a real atomic canonical item/assertion write, rather than
        # only mutating a test dict after the worker selected an old revision.
        assert item.get(transaction=transaction).exists
        assert not marker.get(transaction=transaction).exists
        transaction.set(item, promoted_item)
        transaction.set(assertion, promoted_assertion)

    def begin_grace_before_cleanup(owner, memory_id, *, db_client):
        promote(db.transaction())
        marker.set({"wipe_status": "pending_deletion"})
        return original_cleanup(owner, memory_id, db_client=db_client)

    def delete_keyword(owner, memory_id, **_kwargs):
        keywords.discard((owner, memory_id))
        return True

    def write_keyword(current, **_kwargs):
        keywords.add((current.uid, current.memory_id))
        return True

    try:
        control.set({**_control(), "uid": uid})
        item.set({**_item(status=MemoryItemStatus.hidden), "uid": uid})
        event.set({**_event("old-delete"), "uid": uid})
        node.set({"memory_ids": ["mem-1"], "label": "Preserve during grace"})
        monkeypatch.setattr(short_term_promotion, "_delete_atom_projection_and_citations", begin_grace_before_cleanup)
        monkeypatch.setattr(short_term_promotion, "delete_atom_keyword_doc", delete_keyword)
        monkeypatch.setattr(short_term_promotion, "sync_atom_keyword_index_for_item", write_keyword)
        now = event.get().read_time
        config = CanonicalMemoryOutboxWorkerConfig(worker_id="projection-owner")
        side_effects = short_term_promotion._canonical_outbox_side_effects(db_client=db)
        result = run_canonical_memory_outbox_worker_tick(
            db_client=db, uid=uid, config=config, side_effects=side_effects, now=now
        )
        assert result["deferred_for_deletion_grace_count"] == 1
        assert assertion.get().to_dict() == promoted_assertion
        assert node.get().to_dict()["memory_ids"] == ["mem-1"]
        marker.set({"wipe_status": "cancelled"})
        restored = run_canonical_memory_outbox_worker_tick(
            db_client=db, uid=uid, config=config, side_effects=side_effects, now=now + timedelta(minutes=1)
        )
        assert restored["delivered_count"] == 1
        assert keywords == {(uid, "mem-1")}
        assert assertion.get().to_dict() == promoted_assertion
    finally:
        for ref in (control, item, assertion, event, marker, node):
            ref.delete()
        db.close()
