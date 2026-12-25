"""Bounded counts of what happens to a spoken task between the model's answer and the saved row.

Lives in ``config`` so the extraction schema (``models``) and the writers (``utils``) share one vocabulary.
Labels are fixed reasons; no task text, names or ids.
"""

import logging
from enum import StrEnum

from prometheus_client import Counter

logger = logging.getLogger(__name__)

OMI_ACTION_ITEM_EXTRACTION_DROPPED_TOTAL = Counter(
    'omi_action_item_extraction_dropped_total',
    'Model-extracted tasks not saved as new tasks, by TaskDropReason',
    ['reason'],
)
OMI_ACTION_ITEM_EXTRACTION_CHANGED_TOTAL = Counter(
    'omi_action_item_extraction_changed_total',
    'Model-extracted tasks saved or applied with a change, by TaskChangeReason',
    ['reason'],
)


class TaskDropReason(StrEnum):
    OTHER_OWNER = 'other_owner'
    STATUS_STATEMENT = 'status_statement'
    MALFORMED = 'malformed'  # no usable description, or a field of the wrong type
    NOT_A_REMINDER = 'not_a_reminder'  # tagged quoted, hypothetical, current_session, status or waiting_on
    MEDIA = 'media'  # the capture is not the owner's own conversation
    QUIET_REPAIR = 'quiet_repair'
    DUPLICATE = 'duplicate'  # already open, or repeated in the same answer
    CAPTURE_POLICY = 'capture_policy'  # the desktop proposal policy ignored it
    # An instruction about an existing task that was not carried out. It is never saved as a new task.
    EXISTING_NO_MATCH = 'existing_no_match'
    EXISTING_AMBIGUOUS = 'existing_ambiguous'
    EXISTING_LINKED = 'existing_linked'  # the to-do app owns the task
    EXISTING_NEWER = 'existing_newer'  # the task was made or edited after these words were said
    EXISTING_UNCHANGED = 'existing_unchanged'  # an update that names no usable date
    EXISTING_OLD_RECORDING = 'existing_old_recording'


class TaskChangeReason(StrEnum):
    DATE_NOT_QUOTED = 'date_not_quoted'  # the words given for the date are not in the transcript: date removed
    DATE_UNREADABLE = 'date_unreadable'  # words kept, no date
    DATE_NO_CLOCK = 'date_no_clock'  # words kept: no trusted recording time or no time zone
    DATE_PAST = 'date_past'  # day kept, no reminder
    DATE_OLD_RECORDING = 'date_old_recording'  # day kept, no reminder
    REMINDER_AS_TASK = 'reminder_as_task'  # the reminder claim failed validation: saved as an ordinary task
    LINKED_DATE_KEPT = 'linked_date_kept'  # the to-do app's date won
    EXISTING_COMPLETED = 'existing_completed'
    EXISTING_RESCHEDULED = 'existing_rescheduled'


def count_dropped(reason: TaskDropReason, count: int = 1) -> None:
    if count > 0:
        OMI_ACTION_ITEM_EXTRACTION_DROPPED_TOTAL.labels(TaskDropReason(reason).value).inc(count)
        logger.info('event=action_item_extraction_dropped reason=%s count=%d', TaskDropReason(reason).value, count)


def count_changed(reason: TaskChangeReason, count: int = 1) -> None:
    if count > 0:
        OMI_ACTION_ITEM_EXTRACTION_CHANGED_TOTAL.labels(TaskChangeReason(reason).value).inc(count)
        logger.info('event=action_item_extraction_changed reason=%s count=%d', TaskChangeReason(reason).value, count)
