"""Firestore compare-and-swap for enrichment outbox rows."""

from __future__ import annotations

import random
import time
from typing import Any, Callable, TypeAlias, TypeVar

from google.api_core.exceptions import AlreadyExists, FailedPrecondition, NotFound
from google.cloud import firestore

from database.conversation_effect_fence import require_active_account
from utils.enrichment.receipts import flow_event, flow_state
from utils.observability.queue_flow import record_queue_rows

COLLECTION = 'sync_reprocess_outbox'
Row: TypeAlias = dict[str, Any]
ResultT = TypeVar('ResultT')


def compare_and_swap(
    client: Any,
    document_id: str,
    operation: Callable[[Row | None], tuple[Row | None, ResultT]],
    *,
    guard_deletion: bool = False,
    scanned: firestore.DocumentSnapshot | None = None,
    prefer_create: bool = False,
) -> ResultT:
    ref = client.collection(COLLECTION).document(document_id)

    if prefer_create:
        new, result = operation(None)
        if new is not None:
            try:
                _write_live_binding(client, ref, new['uid'], new, None)
                event = flow_event('absent', new)
                if event is not None:
                    record_queue_rows('enrichment_outbox', event)
                return result
            except AlreadyExists:
                # Assignment can be fresh while the deterministic outbox key
                # already has debt. Read it and apply the normal coalescing rules.
                pass

    # All state for one obligation is in one document. Optimistic conditional
    # writes avoid read-lock upgrade deadlocks under simultaneous appends while
    # fencing claims, extension and completion against the exact read revision.
    for attempt in range(10):
        from_scan = scanned is not None
        snapshot = scanned if scanned is not None else ref.get()
        scanned = None
        old = snapshot.to_dict() if snapshot.exists else None
        before = flow_state(old)
        new, result = operation(old)
        if new == old:
            if from_scan:
                # A no-op has no update-time precondition to validate the scan.
                continue
            return result
        try:
            uid = new.get('uid') if new is not None else None
            if new is not None and uid and (guard_deletion or old is None or old.get('uid') != uid):
                changes = new if old is None else _replacement(old, new)
                _write_live_binding(client, ref, uid, changes, snapshot.update_time if old is not None else None)
            elif old is None:
                ref.create(new)
            else:
                fence = firestore.LastUpdateOption(snapshot.update_time)
                if new is None:
                    ref.delete(option=fence)
                else:
                    ref.update(_replacement(old, new), option=fence)
            event = flow_event(before, new)
            if event is not None:
                record_queue_rows('enrichment_outbox', event)
            return result
        except (AlreadyExists, FailedPrecondition, NotFound):
            if attempt == 9:
                raise
            time.sleep(random.uniform(0.005, min(0.2, 0.01 * 2**attempt)))
    raise AssertionError('outbox CAS loop must return or raise within its retry budget')


def _replacement(old: Row, new: Row) -> Row:
    """A Firestore update merges, so a field the operation removed must be deleted by name."""
    return {**new, **{field: firestore.DELETE_FIELD for field in old if field not in new}}


def _write_live_binding(client, ref, uid: str, row: Row, update_time) -> None:
    from database._client import run_transactional

    @firestore.transactional
    def commit(transaction):
        require_active_account(transaction, client, uid)
        # Keep the optimistic outbox CAS. The row version and live marker
        # constrain the same commit without taking a read lock on the row.
        if update_time is None:
            transaction.create(ref, row)
        else:
            transaction.update(ref, row, option=firestore.LastUpdateOption(update_time))

    run_transactional(client, commit)
