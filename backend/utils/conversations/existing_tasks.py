"""Carry out "that one is done" and "move that one to Friday" on a task the person already has.

The model names the task by its exact words; the server finds it. Acting needs certainty: exactly one open task with
that description, not owned by a to-do app, not made or edited after the words were said, from a recent recording
with a trusted clock. Anything less changes nothing and is counted. Neither instruction ever becomes a new task.
"""

from datetime import datetime
import logging
from typing import Any, Callable, Mapping, Optional, Sequence

import database.action_items as action_items_db
from config.action_item_counts import TaskChangeReason, TaskDropReason, count_changed, count_dropped
from utils.conversations.spoken_due import is_old
from utils.conversations.task_export_age import conversation_ended_at

logger = logging.getLogger(__name__)


def names_existing_task(item: Any) -> bool:
    return getattr(item, 'candidate_action', None) in ('update', 'complete')


def linked_to_app(row: Mapping[str, Any]) -> bool:
    """A to-do app holds, or is about to receive, this task: it decides the date and the completion."""
    return any(row.get(name) for name in ('exported', 'export_platform', 'apple_reminder_id', 'sync_requested'))


def find_target(
    uid: str, item: Any, conversation: Any, now: datetime
) -> tuple[Optional[dict[str, Any]], TaskDropReason]:
    """The one open task this instruction certainly means, or None and why not."""
    ended = conversation_ended_at(conversation)
    if is_old(ended, now):
        return None, TaskDropReason.EXISTING_OLD_RECORDING
    if getattr(item, 'capture_owner', None) == 'other':
        return None, TaskDropReason.OTHER_OWNER
    segments = {getattr(row, 'id', None) for row in getattr(conversation, 'transcript_segments', None) or ()}
    if not segments.intersection(getattr(item, 'source_segment_ids', None) or ()):
        return None, TaskDropReason.EXISTING_NO_MATCH
    rows = action_items_db.get_active_action_items_by_description(uid, item.description, limit=2)
    if len(rows) != 1:
        return None, TaskDropReason.EXISTING_AMBIGUOUS if rows else TaskDropReason.EXISTING_NO_MATCH
    row = rows[0]
    if row.get('is_locked') or getattr(item, 'target_task_id', None) not in (None, '', row['id']):
        return None, TaskDropReason.EXISTING_NO_MATCH
    if linked_to_app(row):
        return None, TaskDropReason.EXISTING_LINKED
    touched = [row.get('created_at'), row.get('updated_at') or row.get('created_at')]
    if ended is None or not all(isinstance(at, datetime) and at <= ended for at in touched):
        return None, TaskDropReason.EXISTING_NEWER
    if item.candidate_action == 'update' and (item.due_at is None or item.due_at == row.get('due_at')):
        return None, TaskDropReason.EXISTING_UNCHANGED
    return row, TaskDropReason.EXISTING_NO_MATCH


def with_targets(uid: str, conversation: Any, items: Sequence[Any], now: datetime) -> list[Any]:
    """For proposals the person reviews: instructions with a certain target carry its id, the others are dropped."""
    kept = []
    for item in items:
        if names_existing_task(item):
            row, reason = find_target(uid, item, conversation, now)
            if row is None:
                count_dropped(reason)
                continue
            item.target_task_id = row['id']
        kept.append(item)
    return kept


def apply_to_existing(uid: str, conversation: Any, now: datetime, sync_reminder: Callable[..., Any]) -> None:
    """Complete or reschedule the certain matches. A retry finds the task already changed and does nothing."""
    for item in conversation.structured.action_items:
        if not names_existing_task(item):
            continue
        row, reason = find_target(uid, item, conversation, now)
        if row is None:
            count_dropped(reason)
            continue
        completed = item.candidate_action == 'complete'
        if completed:
            done = action_items_db.mark_action_item_completed(uid, row['id'])
        else:
            due = item.due.model_dump(mode='python') if item.due else None
            done = action_items_db.update_action_item(uid, row['id'], {'due_at': item.due_at, 'due': due})
        if not done:
            count_dropped(TaskDropReason.EXISTING_NO_MATCH)
            continue
        count_changed(TaskChangeReason.EXISTING_COMPLETED if completed else TaskChangeReason.EXISTING_RESCHEDULED)
        try:
            sync_reminder(
                user_id=uid,
                action_item_id=row['id'],
                description=row.get('description', ''),
                completed=completed,
                due_at=row.get('due_at') if completed else item.due_at,
            )
        except Exception as error:  # the task is already changed; a reminder send must not fail the summary
            logger.error('event=existing_task stage=reminder exception_type=%s', type(error).__name__)
