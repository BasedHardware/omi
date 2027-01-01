"""Phone reminders follow a task's sources, like the task lists."""

from datetime import datetime, timezone
from typing import Any

import database.action_items as action_items_db
from utils.action_item_visibility import TASK_SOURCE_FIELDS, task_sources, visible_action_items


def unsourced(uid: str, task: dict[str, Any]) -> bool:
    """Whether a reminder must not carry this task's text. A task that gets no reminder is not checked."""
    if task.get('completed') or task.get('deleted') or not task.get('due_at'):
        return False
    return not visible_action_items(uid, [task], include_evidence=True)


def cancel_unsourced_reminders(uid: str, conversation_id: str) -> None:
    """Cancel the phone reminders of tasks that this delete left without a source. The tasks stay stored."""
    from utils.notifications import sync_action_item_reminder

    due = action_items_db.get_action_items(
        uid, completed=False, due_start_date=datetime.now(timezone.utc), extra_fields=TASK_SOURCE_FIELDS
    )
    linked = [task for task in due if conversation_id in task_sources(task)]
    shown = {task['id'] for task in visible_action_items(uid, linked, include_evidence=True)}
    for task in linked:
        if task['id'] not in shown:
            sync_action_item_reminder(
                user_id=uid, action_item_id=task['id'], description='', completed=True, due_at=None
            )
