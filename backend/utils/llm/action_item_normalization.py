"""Resolve the spoken dates of extracted tasks, shared by every extraction route."""

from datetime import datetime, timezone
from typing import Any, List

from config.action_item_counts import count_changed
from models.structured import ActionItem  # type: ignore[reportAttributeAccessIssue]  # SDK/fallback export is runtime-complete.
from utils.conversations.spoken_due import SAID, SpokenClock, resolve_said


def normalize_action_item_due_dates(
    action_items: List[ActionItem], *, clock: SpokenClock, now: datetime
) -> List[ActionItem]:
    """Every task is kept; only its date can be resolved, reduced to a day, or removed."""
    for action_item in action_items:
        due: Any = getattr(action_item, 'due', None)
        if due is None:
            if action_item.due_at is not None and action_item.due_at.tzinfo is None:
                action_item.due_at = action_item.due_at.replace(tzinfo=timezone.utc)
            continue
        if due.kind == 'unresolved' and (due.reason or '').startswith(SAID):
            due, change = resolve_said(due, action_item.source_segment_ids, clock=clock, now=now)
            action_item.due = due
            if change is not None:
                count_changed(change)
        action_item.due_at = due.instant if due is not None and due.kind == 'instant' else None
    return action_items
