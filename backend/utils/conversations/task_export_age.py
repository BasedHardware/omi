"""Automatic task export skips conversations that ended long ago.

A backlog drain can turn weeks-old audio into conversations today. Their tasks stay in Omi, but the
automatic export must not write them into the user's task app (Todoist, Google Tasks, Apple Reminders),
because an exported task cannot be taken back. A task the user exports by hand is not affected.

The age is the conversation's own end time, never the processing time. A conversation with no
readable time, or with a capture clock flagged untrusted, exports as before.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Sequence

from prometheus_client import Counter

from config.action_item_identity import auto_export_age_guard_enabled
from utils.conversations.lifecycle_clocks import utc

logger = logging.getLogger(__name__)

AUTO_EXPORT_MAX_AGE = timedelta(days=7)

OMI_TASK_AUTO_EXPORT_SKIPPED_TOTAL = Counter(
    'omi_task_auto_export_skipped_total',
    'Tasks not exported automatically to the task app because their conversation ended over 7 days ago',
    ['path'],
)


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


def too_old_to_auto_export(ended_at: datetime | None, now: datetime | None = None) -> bool:
    ended_at = utc(ended_at)
    if ended_at is None or not auto_export_age_guard_enabled():
        return False
    return (utc(now) or datetime.now(timezone.utc)) - ended_at > AUTO_EXPORT_MAX_AGE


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
