"""Notes rebuilds that Go asks for when words join a conversation after its notes were requested.

``go_late`` on the outbox row (backend-go/internal/adapters/batchfollow, ``lateRequest``) marks them.
Python sync, smart merge and v3 never set it, so none of this applies to their rebuilds.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from config.refactor_modes import go_late_notes_rebuild_enabled
from database import action_item_refresh
from utils.conversations import summary_delivery


def switched_off(row: Mapping[str, Any]) -> bool:
    """Whether the kill switch drops this row: late words alone asked for it, and nothing joined it since.

    A dropped request is settled, not held, so turning the switch on again releases nothing.
    """
    asked = (row.get('go_late') or {}).get('version')
    if asked is None or asked != row.get('version') or row.get('summary_repair'):
        return False
    return not go_late_notes_rebuild_enabled()


@contextmanager
def applied(row: Mapping[str, Any]) -> Iterator[None]:
    """Decide what the rebuild may do with tasks before it writes, for as long as it runs."""
    late = row.get('go_late')
    rules = None
    if late:
        rules = {
            'conversation_id': row['conversation_id'],
            'keep_tasks': action_item_refresh.keeps_tasks(
                row['uid'],
                row['conversation_id'],
                earlier_notes_made_any=late.get('tasks') == 'keep',
                effects_only=bool(row.get('effects_only')),
            ),
            'quiet': late.get('quiet') is True,
        }
    token = summary_delivery.LATE_CONTEXT.set(rules)
    try:
        yield
    finally:
        summary_delivery.LATE_CONTEXT.reset(token)
