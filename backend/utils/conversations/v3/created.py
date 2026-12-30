"""Conversation-created delivery for v3-derived rows.

Source recordings suppress the legacy finalizer/close fanout, so a derived conversation owes it
exactly once, when it first becomes a visible completed conversation with notes. The obligation is a
durable row marker armed by the notes settle (or a hidden-to-visible flip); this module drains it
through the existing `trigger_external_integrations`, with a stable idempotency key so a replay after
a lost acknowledgement deduplicates at the receiver, as the legacy durable finalizer does. Agents that asked for
`conversation.ready` are woken after it, best effort.
"""

import functools
import logging
from datetime import datetime, timedelta, timezone

from database import conversations_v3_processing as writers
from models.finalization_owner import python_owns_finalization
from utils.app_integrations import ExternalIntegrationFanoutError, trigger_external_integrations
from utils.conversations.factory import deserialize_conversation
from utils.conversations.media_disclosure import visible_cards
from utils.conversations.outgoing import read_budget, stored_row
from utils.conversations.v3 import metrics, pass_budget, policy, sweep_delivery
from utils.conversations.v3.triggers import enqueue
from utils.executors import db_executor, postprocess_executor, run_blocking, submit_with_context
from utils.webhooks import announce_conversation_ready

logger = logging.getLogger(__name__)

RETRY = timedelta(minutes=5)


def idempotency_key(cid):
    return 'v3-created:' + cid


async def deliver(uid):
    """Deliver every owed conversation-created fanout for one owner; returns the count delivered."""
    pass_budget.checkpoint()
    ids = await run_blocking(db_executor, writers.pending_created, uid)
    delivered, retry = 0, False
    for cid in ids:
        pass_budget.checkpoint()
        attempt = await run_blocking(db_executor, writers.claim_created, uid, cid)
        if not attempt:
            continue
        try:
            data = await run_blocking(db_executor, stored_row, uid, cid)
            if data is None:
                # The claim saw the row, so an empty read is a failed decode, not an absence: retry it
                # (the attempt cap bounds a row that never reads back).
                raise LookupError('v3_created_payload_unreadable')
            # Older derived rows may carry the ID only in the document path.
            data.setdefault('id', cid)
            if not python_owns_finalization(data):
                continue
            # An app is sent what it can read with its key. A failed check is retried like a failed send.
            check = functools.partial(visible_cards, uid, [data], budget=read_budget())
            cards = await run_blocking(db_executor, check) if policy.created_eligible(data) else []
            if not cards:
                # Re-checked on the payload actually sent: a row that turned private, hidden, locked or
                # deleted after the claim must never reach an external integration.
                await run_blocking(
                    db_executor, writers.finish_created, uid, cid, attempt, delivered=False, dropped=True
                )
                metrics.CREATED_DELIVERIES.labels('dropped').inc()
                continue
            conversation = deserialize_conversation(cards[0])
            refused = []
            await trigger_external_integrations(
                uid,
                conversation,
                idempotency_key=idempotency_key(cid),
                require_delivery=True,
                last_delivery_attempt=attempt >= writers.CREATED_MAX_ATTEMPTS,
                still_owed=lambda row: python_owns_finalization(row) and policy.created_eligible(row),
                on_refused=lambda: refused.append(cid),
            )
            if refused:
                # It changed while a send waited. Dropped, not delivered: it may qualify again later.
                await run_blocking(
                    db_executor, writers.finish_created, uid, cid, attempt, delivered=False, dropped=True
                )
                metrics.CREATED_DELIVERIES.labels('dropped').inc()
                continue
        except Exception as error:
            # The marker stays owed; the claim is released for a later wake, never a tight loop.
            metrics.CREATED_DELIVERIES.labels('retry').inc()
            logger.warning(
                'event=v3_created_delivery outcome=retry attempt=%d exception_type=%s',
                attempt,
                type(error).__name__ if not isinstance(error, ExternalIntegrationFanoutError) else 'fanout',
            )
            await run_blocking(db_executor, writers.finish_created, uid, cid, attempt, delivered=False)
            retry = True
            continue
        await run_blocking(db_executor, writers.finish_created, uid, cid, attempt, delivered=True)
        submit_with_context(postprocess_executor, announce_conversation_ready, uid, conversation)
        # The final attempt drops per-app failures itself, so it is counted apart from a clean delivery.
        final = attempt >= writers.CREATED_MAX_ATTEMPTS
        metrics.CREATED_DELIVERIES.labels('final_attempt' if final else 'delivered').inc()
        delivered += 1
    if len(ids) >= writers.CREATED_PAGE and not retry:
        # A full page may hide more owed rows. A sweep's claim can also withhold or clear a row without
        # sending, so look again there and continue unless the page is unchanged: that would never end.
        retry = (
            not sweep_delivery.get()
            or bool(delivered)
            or await run_blocking(db_executor, writers.pending_created, uid) != ids
        )
    if retry:
        # No cross-owner sweep owns this marker, so a wake that cannot be scheduled fails the current
        # task: Cloud Tasks retries it instead of the obligation waiting for the owner's next capture.
        await run_blocking(db_executor, enqueue, uid, source='created_retry', at=datetime.now(timezone.utc) + RETRY)
    return delivered
