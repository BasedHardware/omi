"""Coalesce a managed desktop recovery into the ordinary sync refresh transaction."""

import time

from utils.enrichment import outbox
from utils.enrichment.receipts import flow_event, flow_state
from utils.observability.queue_flow_transaction import stage_queue_rows


def prepare_refresh(transaction, client, uid: str, conversation_id: str, current: dict):
    """Read before any staged writes, then wake the durable obligation only after commit."""
    ref = client.collection(outbox.COLLECTION).document(outbox.key(uid, conversation_id))
    snapshot = ref.get(transaction=transaction)
    old = snapshot.to_dict() if snapshot.exists else None
    before = flow_state(old)
    now = time.time()
    update = outbox.mark_update(
        uid,
        conversation_id,
        current.get('language') or 'en',
        current=now,
        settle_at=now + 10,
        coalesce='end_tail',
        effects_only=False,
        batch=False,
        initial_recent=outbox._recent_conversation(uid, conversation_id, now, metadata=current),
    )
    row, (dispatch, coalesced) = update(old)

    def stage():
        if old is None:
            transaction.create(ref, row)
        else:
            transaction.update(ref, row)
        event = flow_event(before, row)
        if event:
            stage_queue_rows(transaction, 'enrichment_outbox', event)

    def wake():
        if dispatch.get('_wake', not coalesced) and outbox.valid_dispatch_binding(dispatch.get('dispatch')):
            outbox.wake_row(dispatch)

    return stage, wake
