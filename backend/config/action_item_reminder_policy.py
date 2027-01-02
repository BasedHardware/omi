"""Canonical task lifecycle admission for existing reminder transports."""

from typing import Any, Optional

from models.action_item import TaskStatus
from models.task_due import task_day_bounds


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
