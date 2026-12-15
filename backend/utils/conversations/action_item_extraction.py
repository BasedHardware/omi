"""Apply extraction guards before either replacement, refresh or candidate capture."""

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from config.action_item_extraction_policy import (
    UNKNOWN_OWNERS,
    OWNER_ALIASES,
    clearly_other_owner,
    clearly_status,
    waiting_on_enabled,
    normalized_name,
)
from database.auth import get_user_full_name
from utils.conversations import waiting_on
from utils.metrics import OMI_ACTION_ITEM_EXTRACTION_DROPPED_TOTAL

logger = logging.getLogger(__name__)


def _field(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)


def filter_extracted_items(uid: str, items: Sequence[Any], *, verified: bool | None = None) -> list[Any]:
    """Only the task writer passes a verified extraction decision."""
    reminders = [item for item in items if _field(item, 'reminder_intent') is not None]
    items = [item for item in items if _field(item, 'reminder_intent') is None]
    named = any(
        normalized_name(_field(item, 'owner_name')) not in UNKNOWN_OWNERS | OWNER_ALIASES
        for item in items
        if verified is None or _field(item, 'capture_owner') != 'other'
    )
    profile_name = get_user_full_name(uid) if named else None
    kept = []
    counts = {'other_owner': 0, 'status_statement': 0}
    for item in items:
        owner_name = _field(item, 'owner_name')
        if verified is not None and _field(item, 'capture_owner') == 'other':
            if verified and waiting_on.promise_shaped(item) and not clearly_status(_field(item, 'description')):
                kept.append(item)
            else:
                counts['other_owner'] += 1
        elif clearly_other_owner(owner_name, profile_name):
            counts['other_owner'] += 1
        elif clearly_status(_field(item, 'description')):
            counts['status_statement'] += 1
        else:
            kept.append(item)
    for reason, count in counts.items():
        if count:
            OMI_ACTION_ITEM_EXTRACTION_DROPPED_TOTAL.labels(reason=reason).inc(count)
            logger.info('event=action_item_extraction_dropped reason=%s count=%d', reason, count)
    return reminders + kept


def action_items_for_write(
    uid: str, conversation: Any, now: datetime, canonical_fields: Callable[[Any, Any], dict[str, Any]]
) -> list[dict[str, Any]]:
    """Project only admitted extraction items to the shared initial/refresh write payload."""
    from utils.conversations.media_consumers import is_excluded

    if not conversation.id:
        raise ValueError('extracted action items require conversation provenance')
    if is_excluded(uid, conversation, consumer='action_items'):
        return []
    structured = conversation.structured
    proof = getattr(structured, '_waiting_on_input_hash', None) or getattr(conversation, 'waiting_on_input_hash', None)
    verified = None
    if proof or waiting_on_enabled():
        verified = bool(
            proof
            and waiting_on.eligible(conversation)
            and proof == waiting_on.evidence_hash(conversation, structured.action_items)
        )
    return [
        {
            'description': action_item.description,
            'completed': action_item.completed,
            'created_at': action_item.created_at or now,
            'updated_at': action_item.updated_at or now,
            'due_at': action_item.due_at,
            'completed_at': action_item.completed_at,
            'is_locked': conversation.is_locked,
            **canonical_fields(action_item, conversation),
            **({'waiting_on': action_item.owner_name} if verified and waiting_on.promise_shaped(action_item) else {}),
            'conversation_id': conversation.id,
        }
        for action_item in filter_extracted_items(uid, structured.action_items, verified=verified)
        if _field(action_item, 'reminder_intent') is None
    ]
