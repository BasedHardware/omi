"""Automatic refresh orchestration. Persistence precedes vectors, claim, and delivery.

Existing rows never enter task-app delivery or reminder rescheduling. This includes
Apple-linked tasks: preserving their original IDs and fields avoids replacement's
last-writer-wins problem. Delivery of newly added rows is claimed once, not retried
on an ambiguous provider outcome. The legacy writer handles all other triggers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from config.action_item_identity import action_item_refresh_preserve_enabled
from utils.conversations import task_dates
from database import action_item_refresh as refresh_db, action_items as action_items_db
from database.vector_db import vector_index_available
from utils.conversations.action_item_extraction import filter_extracted_items, keep_only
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


_REFRESHING = (ProcessingTrigger.SMART_MERGE, ProcessingTrigger.SYNC_UPDATE)


def upsert_action_item_vectors_checked(
    uid: str,
    conversation_id: str,
    items: list[dict[str, Any]],
    vectors: Callable[..., Any],
    *,
    index_available: Callable[[], bool] | None = None,
) -> Any:
    indexed = vectors(uid, items)
    available = vector_index_available if index_available is None else index_available
    if items and indexed == 0 and available():
        raise RuntimeError(f'Action item vector batch upsert failed for uid={uid} conversation={conversation_id}')
    return indexed


def preserve(uid: str, conversation: Any, items: list[dict], trigger: Any, vectors: Callable) -> bool:
    if trigger not in (*_REFRESHING, ProcessingTrigger.MERGE):
        return False
    # Always on for a manual merge: the other writer would repeat the tasks its owner brought along.
    merged = trigger is ProcessingTrigger.MERGE
    if not merged and not action_item_refresh_preserve_enabled():
        _emit({'disabled': 1})
        return False
    try:
        result = refresh_db.reconcile(
            uid,
            conversation.id,
            filter_extracted_items(uid, items),
            expected_revision=getattr(conversation, 'sync_content_revision', None),
            merged=merged,
        )
    except refresh_db.RefreshConversationUnavailable:
        if merged:
            return True  # Deleted by now, so it gets none.
        raise
    if result is None:
        return merged  # A merge without tasks has nothing to write either.
    _emit(result['counts'])
    follow_notes(uid, conversation, result.get('notes'))
    # Read persisted rows at claim, after vectors. Never enqueue before durable task creation.
    # Vector payload uses current state on retry, not a possibly edited extraction.
    pending = result['pending']
    if pending:
        # Vector writes are projections only. Claim remains pending if persistence fails.
        from_rows = {item['id']: item for item in refresh_db.pending_rows(uid, conversation.id, pending)}
        upsert_action_item_vectors_checked(
            uid,
            conversation.id,
            [{'action_item_id': tid, 'description': row['description']} for tid, row in from_rows.items()],
            vectors,
        )
    deliverable = refresh_db.claim_delivery(uid, conversation.id, pending)
    if deliverable:
        ended_at = conversation_ended_at(conversation)
        submit_with_context(
            postprocess_executor,
            _deliver,
            uid,
            conversation.id,
            deliverable,
            ended_at,
            conversation,
            not merged,
        )
    return True


def _deliver(
    uid: str, conversation_id: str, rows: list[dict], ended_at: Any, conversation: Any, ask_dates: bool = True
) -> None:
    """Recheck the survivor for all deliveries. Only automatic refreshes ask for spoken dates."""
    from utils.conversations import generation_disclosure

    if conversation is None or not generation_disclosure.conversation_allowed(uid, conversation):
        return
    rows = task_dates.undelivered(refresh_db.pending_rows(uid, conversation_id, [item['id'] for item in rows]))

    def after_question(current, _dated):
        if (
            may_send_tasks(uid, conversation_id)
            and generation_disclosure.conversation_allowed(uid, conversation)
            and generation_disclosure.current(uid, conversation, check_marker=False)
        ):
            _send(uid, conversation_id, ended_at, current)

    if not ask_dates or not task_dates.undated(conversation, rows):
        return after_question(rows, {})
    if may_send_tasks(uid, conversation_id):
        task_dates.ask_then(uid, conversation, rows, after_question)


def _send(uid: str, conversation_id: str, ended_at: Any, rows: Any) -> None:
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


def carry_touched(uid: str, source_id: str, target_id: str, *, removing: bool = False) -> tuple[list[dict], list[dict]]:
    """Keep what the owner did with a source's tasks through a manual merge.

    Returns the merged notes' own copies of them, now hidden, and the source's other tasks, with ``removing`` deleted.
    Both still have reminders and vectors.
    """
    moved, copies, rest = refresh_db.carry_touched(uid, source_id, target_id, removing=removing)
    for row in moved:
        if row.get('completed') and not row.get('deleted'):  # The merged notes may list it as open.
            action_items_db.mirror_completion_to_conversation(uid, row['id'], True, row)
    return copies, rest


def drop_known(uid: str, conversation: Any) -> None:
    """Leave out of the notes in hand what a task the conversation has, or had, already says."""
    items = conversation.structured.action_items
    if not items:
        return
    said = [
        {
            'description': item.description,
            'provenance': [{'transcript_segment_ids': getattr(item, 'source_segment_ids', None) or []}],
        }
        for item in items
    ]
    try:
        new = refresh_db.are_new(uid, conversation.id, said)
    except Exception as error:  # A repeated suggestion is better than a lost one.
        logger.warning('event=action_item_identity mode=merge outcome=error type=%s', type(error).__name__)
        return
    keep_only(conversation, [item for item, is_new in zip(items, new) if is_new])
