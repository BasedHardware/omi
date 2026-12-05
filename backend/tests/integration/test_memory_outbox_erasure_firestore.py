"""Verify late-memory projection cleanup with real local Firestore transactions."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import timedelta
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client

from database.memory_collections import MemoryCollections
from database.memory_outbox_worker import (
    CanonicalMemoryOutboxSideEffects,
    CanonicalMemoryOutboxWorkerConfig,
    run_canonical_memory_outbox_worker_tick,
)
from models.product_memory import MemoryItem
from tests.unit.test_memory_outbox_worker import NOW, _control, _event, _item

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("status", ["running", "completed"])
def test_reclaimed_projection_can_repair_during_irreversible_wipe(status):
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
    event.set({**_event(event_id), "uid": uid})
    other_projection = ("other-owner", memory_id)
    projections = {other_projection}

    def write_projection(current: MemoryItem, account_generation: int) -> bool:
        projections.add((current.uid, current.memory_id))
        return True

    def delete_projection(owner: str, record: str, account_generation: int) -> bool:
        projections.discard((owner, record))
        return True

    def adapters(upsert: Callable[[MemoryItem, int], bool]) -> CanonicalMemoryOutboxSideEffects:
        return CanonicalMemoryOutboxSideEffects(
            projection_upsert=upsert,
            projection_delete=delete_projection,
            vector_upsert=lambda item, commit_id: pytest.fail("unexpected vector upsert"),
            vector_delete=lambda owner, record: pytest.fail("unexpected vector delete"),
        )

    def late_projection(current: MemoryItem, account_generation: int) -> bool:
        # A second worker settles the expired lease while the first provider
        # call is still pending. Simulate the completed wipe and then let the
        # first call finish against the disposable index.
        replacement = run_canonical_memory_outbox_worker_tick(
            db_client=db,
            uid=uid,
            config=CanonicalMemoryOutboxWorkerConfig(worker_id="replacement"),
            side_effects=adapters(write_projection),
            now=NOW + timedelta(minutes=6),
        )
        assert replacement["delivered_count"] == 1
        projections.discard((uid, memory_id))
        wipe = db.batch()
        wipe.delete(item)
        wipe.delete(control)
        wipe.delete(event)
        wipe.set(marker, {"wipe_status": status, "wipe_auth_deleted_at": NOW})
        wipe.commit()
        return write_projection(current, account_generation)

    result = run_canonical_memory_outbox_worker_tick(
        db_client=db,
        uid=uid,
        config=CanonicalMemoryOutboxWorkerConfig(worker_id="original"),
        side_effects=adapters(late_projection),
        now=NOW,
    )
    assert result["delivered_count"] == 0
    assert result["ack_failed_count"] == 1
    assert projections == {other_projection}
    assert all(not ref.get().exists for ref in (control, item, event))
    assert marker.get().to_dict() == {"wipe_status": status, "wipe_auth_deleted_at": NOW}
