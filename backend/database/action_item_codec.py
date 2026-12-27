"""Shared task row normalization for ordinary writes and conditional inverses."""

from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict

from database.read_boundary import parse_payload_strict
from models.task_due import TaskDue

logger = logging.getLogger(__name__)


def prepare_action_item_for_write(action_item_data: Dict[str, Any], *, partial: bool = False) -> Dict[str, Any]:
    """Prepare action item data for writing to database"""
    action_item_data = dict(action_item_data)
    if partial and 'due_at' in action_item_data and 'due' not in action_item_data:
        action_item_data['due'] = None
    due_payload = action_item_data.get('due')
    if due_payload is not None:
        due: TaskDue = parse_payload_strict(TaskDue, due_payload, document_path='action_items/<write>/due')
        action_item_data['due'] = due.model_dump(mode='python')
        action_item_data['due_at'] = due.instant if due.kind == 'instant' else None
    if not partial or 'status' in action_item_data or 'completed' in action_item_data:
        status = action_item_data.get('status')
        completed = action_item_data.get('completed')
        if status is None:
            status = 'completed' if completed is True else 'active'
            action_item_data['status'] = status
        if completed is None:
            action_item_data['completed'] = status == 'completed'
        elif completed != (status == 'completed'):
            raise ValueError('completed must agree with canonical status')
    if not partial:
        action_item_data.setdefault('owner', 'unknown')
        action_item_data.setdefault('source', 'legacy')
        action_item_data.setdefault('provenance', [])
        action_item_data.setdefault('sort_order', 0)
        action_item_data.setdefault('indent_level', 0)
    else:
        for field in ('description', 'owner', 'source', 'provenance', 'sort_order', 'indent_level', 'exported'):
            if field in action_item_data and action_item_data.get(field) is None:
                action_item_data.pop(field)
    # Normalize date fields to timezone-aware UTC datetimes. These can arrive as
    # ISO strings or datetime objects from tool-/LLM-created action items (extraction
    # models use plain ``datetime``, not ``AwareDatetime``). Firestore rejects
    # tz-naive datetimes, and a failed batch create on the fire-and-forget
    # postprocess path silently drops extracted tasks. Mirror
    # ``api_key_metadata._coerce_utc_datetime`` / ``mcp_action_items.parse_due_at``:
    # parse strings tolerantly, attach UTC to naive values, drop only malformed
    # / out-of-range values (ValueError or OverflowError from UTC normalization)
    # so a single bad field cannot 500 the whole create/update or batch.
    for date_field in ('created_at', 'updated_at', 'due_at', 'completed_at'):
        value = action_item_data.get(date_field)
        if value is None or value == '':
            if date_field in action_item_data and value == '':
                action_item_data.pop(date_field, None)
            continue
        try:
            if isinstance(value, datetime):
                parsed = value
            elif isinstance(value, str):
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            else:
                logger.warning(
                    "Dropping non-datetime %s type=%s on action item write",
                    date_field,
                    type(value).__name__,
                )
                action_item_data.pop(date_field, None)
                continue

            # OverflowError: boundary aware values whose offset conversion leaves
            # Python's datetime range (same tolerance as api_key_metadata).
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            else:
                parsed = parsed.astimezone(timezone.utc)
        except (OverflowError, ValueError):
            logger.warning("Dropping malformed %s=%r on action item write", date_field, value)
            action_item_data.pop(date_field, None)
            continue
        action_item_data[date_field] = parsed

    return action_item_data


def prepare_action_item_for_read(action_item_data: Dict[str, Any]) -> Dict[str, Any]:
    """Prepare action item data for reading from database"""
    # `completed` may be missing OR explicitly null (legacy/partial writes). setdefault
    # won't overwrite an existing null, so drop it first and let status derive a concrete
    # bool — strict client parsers reject a null `completed` and drop the whole page.
    if action_item_data.get('completed') is None:
        action_item_data.pop('completed', None)
    action_item_data.setdefault('status', 'completed' if action_item_data.get('completed') else 'active')
    action_item_data.setdefault('completed', action_item_data['status'] == 'completed')
    action_item_data.setdefault('owner', 'unknown')
    action_item_data.setdefault('source', 'legacy')
    action_item_data.setdefault('provenance', [])
    action_item_data.setdefault('sort_order', 0)
    action_item_data.setdefault('indent_level', 0)
    for field in ['created_at', 'updated_at', 'due_at', 'completed_at']:
        value = action_item_data.get(field)
        if not value:
            continue
        if hasattr(value, 'timestamp'):
            action_item_data[field] = datetime.fromtimestamp(value.timestamp(), tz=timezone.utc)
        elif isinstance(value, str):
            # Legacy/externally-written rows (webhook syncs, migrations, pre-normalization
            # writes) can still hold a raw ISO string. Downstream sort keys (e.g.
            # ``_action_item_list_sort_key``) compare this field against datetimes and crash
            # with a TypeError on a string, so coerce here or drop it rather than 500ing
            # every reader of this document.
            try:
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                action_item_data[field] = parsed.astimezone(timezone.utc)
            except (ValueError, OverflowError):
                action_item_data.pop(field, None)
    return action_item_data


# What an automatic export writes on a task: its own marker plus the ``updated_at`` of that write.
_EXPORT_MARKER_FIELDS = frozenset(
    {
        'exported',
        'export_platform',
        'export_date',
        'external_task_id',
        'apple_reminder_id',
        'sync_requested',
        'updated_at',
    }
)


def same_task_apart_from_export(current: Dict[str, Any], expected: Dict[str, Any]) -> bool:
    """True when ``current`` is still the ``expected`` row, or differs only by an export that landed since."""
    if any(current.get(field) and not expected.get(field) for field in ('exported', 'sync_requested')):
        current, expected = (
            {field: value for field, value in row.items() if field not in _EXPORT_MARKER_FIELDS}
            for row in (current, expected)
        )
    return json.dumps(current, sort_keys=True, default=str) == json.dumps(expected, sort_keys=True, default=str)
