"""Report what one rewrite of a conversation's tasks did, and settle what it owes.

``database.action_item_refresh.replace`` decides inside one commit. A generated task nobody touched is
the same task when its ``identity_key`` and due time are equal: the row is not written at all, so its id
stays what a task app or a reminder already knows. A task that was exported, linked to Apple Reminders,
finished, edited, typed or deleted is never replaced, and no new item repeats it. Nothing here crosses
conversations.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from database import conversations as conversations_db
from database.action_item_refresh import Rewrite
from models.structured import ActionItem
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.metrics import OMI_ACTION_ITEM_IDENTITY_TOTAL

logger = logging.getLogger(__name__)


def report(result: Rewrite, trigger: object) -> None:
    """One bounded metric per outcome and one log line per rewrite; never ids or task text."""
    counts = {
        'reused_identity': len(result.live) - len(result.created),
        'new': len(result.created),
        'kept': result.kept,
        'replaced': len(result.removed),
    }
    for outcome, count in counts.items():
        if count:
            OMI_ACTION_ITEM_IDENTITY_TOTAL.labels(outcome=outcome).inc(count)
    logger.info(
        'event=action_item_identity reused_identity=%d new=%d kept=%d replaced=%d trigger=%s',
        *counts.values(),
        trigger.value if isinstance(trigger, ProcessingTrigger) else 'unknown',
    )


def follow_notes(uid: str, conversation: Any, lines: list | None) -> None:
    """Carry the notes' task list that a task commit changed to the caller's copy and to search."""
    if lines is not None:
        conversation.structured.action_items = [ActionItem(**line) for line in lines if isinstance(line, dict)]
        conversations_db.sync_conversation_search_index_public(uid, conversation.id)


def cancel_replaced_reminders(uid: str, removed: list[dict[str, Any]], cancel: Callable[..., Any]) -> None:
    """Replaced rows may own client reminders, which only the deletion data message cancels (#5085)."""
    try:
        for row in removed:
            if row.get('due_at'):
                cancel(user_id=uid, action_item_id=row['id'], description='', completed=True, due_at=None)
    except Exception as error:
        # The rows are already written; a reminder send must never cost the extraction.
        logger.error('event=action_item_identity stage=reminder exception_type=%s', type(error).__name__)
