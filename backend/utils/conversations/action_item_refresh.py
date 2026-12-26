"""Automatic refresh orchestration. Persistence precedes vectors, claim, and delivery.

Existing rows never enter task-app delivery or reminder rescheduling. This includes
Apple-linked tasks: preserving their original IDs and fields avoids replacement's
last-writer-wins problem. Delivery of newly added rows is claimed once, not retried
on an ambiguous provider outcome. The legacy writer handles all other triggers.
"""

from __future__ import annotations

import asyncio
from functools import partial
import logging
from typing import Any, Callable

from config.action_item_identity import action_item_refresh_preserve_enabled
from utils.conversations import task_dates
from database import action_item_refresh as refresh_db
from utils.conversations.action_item_extraction import filter_extracted_items
from utils.conversations.action_item_identity import follow_notes
from utils.conversations.export_marker import may_send_tasks
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.summary_delivery import late_reminder_passed
from utils.executors import postprocess_executor, submit_with_context
from utils.metrics import OMI_ACTION_ITEM_REFRESH_TOTAL
from utils.notification_dispatch import dispatch_action_item_reminder
from utils.conversations.task_export_age import conversation_ended_at, skip_old_export
from utils.task_sync import auto_sync_action_items_batch

logger = logging.getLogger(__name__)
OUTCOMES = ('kept_existing', 'added_new', 'transferred_from_donor', 'skipped_duplicate', 'disabled', 'late_unmatched')


def _emit(counts: dict[str, int]) -> None:
    for outcome in OUTCOMES:
        OMI_ACTION_ITEM_REFRESH_TOTAL.labels(outcome=outcome).inc(counts.get(outcome, 0))
    logger.info(
        'event=action_item_identity mode=preserve kept_existing=%d added_new=%d '
        'transferred_from_donor=%d skipped_duplicate=%d disabled=%d late_unmatched=%d',
        *(counts.get(outcome, 0) for outcome in OUTCOMES),
    )


def count_left_alone(uid: str, conversation: Any, items: list[dict]) -> None:
    """Count a late-words rebuild whose notes hold a task that no existing or deleted one matches.

    An upper limit on conversations with a missed task: the matcher is strict, so a reworded task
    counts too, and so does each rebuild or retry of one conversation. A failed count changes nothing.
    """
    try:
        if refresh_db.has_unmatched(uid, conversation.id, items):
            _emit({'late_unmatched': 1})
    except Exception as error:
        logger.warning('event=action_item_identity mode=late_count outcome=error type=%s', type(error).__name__)


def preserve(uid: str, conversation: Any, items: list[dict], trigger: Any, vectors: Callable) -> bool:
    if trigger not in (ProcessingTrigger.SMART_MERGE, ProcessingTrigger.SYNC_UPDATE):
        return False
    if not action_item_refresh_preserve_enabled():
        _emit({'disabled': 1})
        return False
    result = refresh_db.reconcile(
        uid,
        conversation.id,
        filter_extracted_items(uid, items),
        expected_revision=getattr(conversation, 'sync_content_revision', None),
    )
    if result is None:
        return False
    _emit(result['counts'])
    follow_notes(uid, conversation, result.get('notes'))
    # Read persisted rows at claim, after vectors. Never enqueue before durable task creation.
    # Vector payload uses current state on retry, not a possibly edited extraction.
    pending = result['pending']
    if pending:
        # Vector writes are projections only. Claim remains pending if persistence fails.
        from_rows = {item['id']: item for item in refresh_db.pending_rows(uid, conversation.id, pending)}
        vectors(uid, [{'action_item_id': tid, 'description': row['description']} for tid, row in from_rows.items()])
    deliverable = refresh_db.claim_delivery(uid, conversation.id, pending)
    if deliverable:
        ended_at = conversation_ended_at(conversation)
        submit_with_context(postprocess_executor, _deliver, uid, conversation.id, deliverable, ended_at, conversation)
    return True


def _deliver(uid: str, conversation_id: str, rows: list[dict], ended_at=None, conversation: Any = None) -> None:
    """Only tasks that this processing added get here, so only those are asked about, whatever its trigger."""
    if not may_send_tasks(uid, conversation_id):  # This may have waited long in the pool.
        return
    rows = task_dates.undelivered(refresh_db.pending_rows(uid, conversation_id, [item['id'] for item in rows]))
    send = partial(_send, uid, conversation_id, ended_at)
    task_dates.ask_then(uid, conversation, rows, send) if conversation is not None else send(rows)


def _send(uid: str, conversation_id: str, ended_at: Any, rows: Any, _dated: Any = None) -> None:
    if not may_send_tasks(uid, conversation_id):  # Again: the question took its time.
        return
    for row in rows:
        if row.get('due_at') and not late_reminder_passed(conversation_id, row['due_at']):
            dispatch_action_item_reminder(
                user_id=uid,
                action_item_id=row['id'],
                description=row['description'],
                due_at=row['due_at'].isoformat(),
                completed=bool(row.get('completed')),
                status=row.get('status'),
                deleted=bool(row.get('deleted')),
            )
    if skip_old_export('refresh', conversation_id, ended_at, rows):
        return  # The tasks stay in Omi; an old conversation never writes into the task app.
    asyncio.run(auto_sync_action_items_batch(uid, rows))


def transfer_donor(uid: str, donor_id: str, survivor_id: str) -> None:
    if not action_item_refresh_preserve_enabled():
        _emit({'disabled': 1})
        return
    result = refresh_db.reconcile(uid, survivor_id, [], expected_revision=None, donor_id=donor_id)
    if result is not None:
        _emit(result['counts'])
