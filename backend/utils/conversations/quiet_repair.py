"""Write a repaired card's tasks without entering any delivery or replacement path."""

from datetime import datetime, timezone

from utils.conversations.action_item_extraction import action_items_for_write
from utils.conversations.lifecycle_clocks import utc
from utils.task_intelligence.conversation_capture import canonical_conversation_fields


def prepare_tasks(uid, conversation):
    now = datetime.now(timezone.utc)
    tasks = action_items_for_write(uid, conversation, now, canonical_conversation_fields)
    said = utc(conversation.finished_at) or now
    for task in tasks:
        task['created_at'] = min(utc(task.get('created_at')) or now, said)  # An old commitment must not look new.
        due = utc(task.get('due_at'))
        if due and due > now:
            task['held_due_at'] = due
            task.pop('due_at')
            task.pop('due', None)
            task['due_confidence'] = None
    # The embedded list is also served to installed clients.
    for item in conversation.structured.action_items:
        due = utc(item.due_at) or utc(getattr(getattr(item, 'due', None), 'instant', None))
        if due and due > now:
            item.due_at = item.due = None
    return tasks
