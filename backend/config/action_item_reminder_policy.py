"""Canonical task lifecycle admission for existing reminder transports."""

from datetime import date as Date, datetime, time, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from models.action_item import TaskStatus
from models.task_due import TaskDue


def task_day_bounds(due: TaskDue | dict | None) -> tuple[datetime, datetime] | None:
    """UTC bounds of a local calendar day, including short and long DST days."""
    if not due:
        return None
    try:
        value = TaskDue.model_validate(due)
        if value.kind != 'date' or not value.date or not value.timezone:
            return None
        start = datetime.combine(Date.fromisoformat(value.date), time.min, ZoneInfo(value.timezone))
        return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None  # A malformed legacy due must not break the whole list.


def effective_due_at(due_at, due):
    if due_at is not None:
        return due_at
    bounds = task_day_bounds(due)
    return bounds[0] if bounds else None


def action_item_reminder_lifecycle_allows_delivery(
    *, completed: bool, status: Optional[str] = None, deleted: bool = False
) -> bool:
    """Missing status keeps legacy behavior; explicit non-active state never arms.

    Canonical cancelled/superseded tasks have completed=False, so completion is
    not a substitute for lifecycle. Unknown explicit states fail closed too.
    """
    return not completed and not deleted and (status is None or status == TaskStatus.active)


def should_schedule_action_item_reminder(
    *, completed: bool, due_at: Any, due: Any = None, status: Optional[str] = None, deleted: bool = False
) -> bool:
    return bool(effective_due_at(due_at, due)) and action_item_reminder_lifecycle_allows_delivery(
        completed=completed, status=status, deleted=deleted
    )
