"""Automatic task export and automatic task creation skip conversations that ended long ago.

A backlog drain can turn weeks-old audio into conversations today. The automatic export must not write
their tasks into the user's task app (Todoist, Google Tasks, Apple Reminders), because an exported task
cannot be taken back. Nor may automatic processing create them as brand-new Omi tasks dated today: an
11-day-old promise surfaces as if it were made this morning. A task the user exports by hand, and tasks
from a conversation the user reprocesses, merges or opens, are not affected. The automatic summary retry
shares the user's reprocess path, but nobody asked for it, so it follows the age rule.

The age is the conversation's own end time, never the processing time. A conversation with no
readable time, or with a capture clock flagged untrusted, exports as before.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Sequence

from prometheus_client import Counter

from config.action_item_identity import auto_export_age_guard_enabled, creation_age_guard_enabled
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.processing_trigger import ProcessingTrigger

logger = logging.getLogger(__name__)

AUTO_EXPORT_MAX_AGE = timedelta(days=3)

OMI_TASK_AUTO_EXPORT_SKIPPED_TOTAL = Counter(
    'omi_task_auto_export_skipped_total',
    'Tasks not exported automatically to the task app because their conversation ended over 3 days ago',
    ['path'],
)
OMI_TASK_AUTO_CREATE_SKIPPED_TOTAL = Counter(
    'omi_task_auto_create_skipped_total',
    'Extracted tasks not created automatically because their conversation ended over 3 days ago',
    ['trigger'],
)
# A user acting on this conversation asked for its tasks now, however old it is.
USER_TRIGGERS = frozenset((ProcessingTrigger.USER_REPROCESS, ProcessingTrigger.MERGE, ProcessingTrigger.FIRST_OPEN))


def _field(conversation: Any, name: str) -> Any:
    if isinstance(conversation, dict):
        return conversation.get(name)
    return getattr(conversation, name, None)


def conversation_ended_at(conversation: Any) -> datetime | None:
    """The conversation's own end: recorded end, else finished, else started. None when unknown or untrusted."""
    if conversation is None or _field(conversation, 'capture_time_trust') == 'untrusted':
        return None
    for name in ('recorded_end', 'finished_at', 'started_at'):
        value = utc(_field(conversation, name))
        if value is not None:
            return value
    return None


def _older_than_max_age(ended_at: datetime | None, now: datetime | None = None) -> bool:
    ended_at = utc(ended_at)
    return ended_at is not None and (utc(now) or datetime.now(timezone.utc)) - ended_at > AUTO_EXPORT_MAX_AGE


def too_old_to_auto_export(ended_at: datetime | None, now: datetime | None = None) -> bool:
    return auto_export_age_guard_enabled() and _older_than_max_age(ended_at, now)


def skip_old_creation(
    conversation: Any, trigger: ProcessingTrigger | None, items: Sequence[object], *, automatic_retry: bool = False
) -> bool:
    """True when automatic processing must not create (or replace) this conversation's tasks; counts and logs."""
    asked_for = trigger in USER_TRIGGERS and not automatic_retry
    if not items or asked_for or not creation_age_guard_enabled():
        return False
    if not _older_than_max_age(conversation_ended_at(conversation)):
        return False
    OMI_TASK_AUTO_CREATE_SKIPPED_TOTAL.labels(trigger=trigger.value if trigger else 'none').inc(len(items))
    logger.info(
        'event=task_auto_create outcome=skipped_old conversation_id=%s trigger=%s tasks=%d',
        _field(conversation, 'id'),
        getattr(trigger, 'value', trigger),
        len(items),
    )
    return True


def skip_old_export(
    path: Literal['process_conversation', 'refresh'],
    conversation_id: str,
    ended_at: datetime | None,
    items: Sequence[object],
) -> bool:
    """True when this automatic export must not run; counts and logs the skipped tasks."""
    if not items or not too_old_to_auto_export(ended_at):
        return False
    OMI_TASK_AUTO_EXPORT_SKIPPED_TOTAL.labels(path=path).inc(len(items))
    logger.info(
        'event=task_auto_export outcome=skipped_old path=%s conversation_id=%s tasks=%d',
        path,
        conversation_id,
        len(items),
    )
    return True
