"""Apply extraction guards before either replacement, refresh or candidate capture."""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from config.action_item_counts import TaskDropReason, count_changed, count_dropped
from config.action_item_extraction_policy import (
    UNKNOWN_OWNERS,
    OWNER_ALIASES,
    clearly_other_owner,
    clearly_status,
    normalized_name,
)
from database.auth import get_user_full_name
from utils.conversations.existing_tasks import names_existing_task
from utils.conversations.relevance_content import exclude_from_derived
from utils.conversations.spoken_due import is_old, settle
from utils.conversations.task_export_age import conversation_ended_at
from utils.conversations.v3 import policy


def _field(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)


def filter_extracted_items(uid: str, items: Sequence[Any]) -> list[Any]:
    named = any(normalized_name(_field(item, 'owner_name')) not in UNKNOWN_OWNERS | OWNER_ALIASES for item in items)
    profile_name = get_user_full_name(uid) if named else None
    kept = []
    dropped: Counter[TaskDropReason] = Counter()
    for item in items:
        intent = _field(item, 'reminder_intent')
        if intent is not None and _field(intent, 'kind') != 'explicit_reminder':
            dropped[TaskDropReason.NOT_A_REMINDER] += 1  # the model itself says nobody asked for this
        elif clearly_other_owner(_field(item, 'owner_name'), profile_name):
            dropped[TaskDropReason.OTHER_OWNER] += 1
        elif intent is None and clearly_status(_field(item, 'description')):
            dropped[TaskDropReason.STATUS_STATEMENT] += 1
        else:
            kept.append(item)
    for reason, count in dropped.items():
        count_dropped(reason, count)
    return kept


def settled_due(action_item: Any, conversation: Any, now: datetime) -> dict[str, Any]:
    """The due fields to save now: a retry hours or days after the notes must not remind about a day that is over."""
    due = getattr(action_item, 'due', None)
    if due is None:
        return {'due_at': action_item.due_at}
    due, change = settle(due, now=now, old=is_old(conversation_ended_at(conversation), now))
    if change is not None:
        count_changed(change)
    return {'due_at': due.instant, 'due': due.model_dump(mode='python')}


def admits_tasks(uid: str, conversation: Any) -> bool:
    """False, and counted, when the recording is not the owner's own conversation."""
    if not exclude_from_derived(uid, conversation, consumer='action_items'):
        return True
    count_dropped(TaskDropReason.MEDIA, len(conversation.structured.action_items))
    return False


def action_items_for_write(
    uid: str, conversation: Any, now: datetime, canonical_fields: Callable[[Any, Any], dict[str, Any]]
) -> list[dict[str, Any]]:
    """Project only admitted extraction items to the shared initial/refresh write payload."""
    from utils.conversations.media_consumers import is_excluded

    if not conversation.id:
        raise ValueError('extracted action items require conversation provenance')
    items = conversation.structured.action_items
    if is_excluded(uid, conversation, consumer='action_items'):
        count_dropped(TaskDropReason.MEDIA, len(items))
        return []
    if policy.flag(conversation, 'v3_quiet_repair'):
        count_dropped(TaskDropReason.QUIET_REPAIR, len(items))
        return []
    # A task the person already has is changed by ``existing_tasks``, never written again as a new one.
    creates = filter_extracted_items(uid, [item for item in items if not names_existing_task(item)])
    due_fields = [settled_due(item, conversation, now) for item in creates]
    return [
        {
            'description': action_item.description,
            'completed': action_item.completed,
            'created_at': action_item.created_at or now,
            'updated_at': action_item.updated_at or now,
            **due,
            'completed_at': action_item.completed_at,
            'is_locked': conversation.is_locked,
            **canonical_fields(action_item, conversation),
            'due_confidence': 1.0 if due['due_at'] else None,
            'conversation_id': conversation.id,
        }
        for action_item, due in zip(creates, due_fields)
    ]
