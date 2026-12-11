"""Validate task conversation links only inside the authenticated account."""

from utils.conversations.layer import read_product as read_product_conversation
from collections.abc import Mapping, Sequence
from typing import Any

from config.refactor_modes import default_on
from database.ports.action_items import TaskRelationshipConflictError
from database import conversations as conversations_db
from database.ports.action_items import TaskSourceValidationError as TaskSourceValidationError

SOURCE_LINKS_ENABLED_ENV = 'ACTION_ITEM_SOURCE_LINKS_ENABLED'


def validate_task_sources(uid: str, items: Sequence[Mapping[str, Any]], *, summary_promotion: bool = False) -> None:
    if not default_on(SOURCE_LINKS_ENABLED_ENV):
        return
    checked: set[str] = set()
    for item in items:
        sources = [item.get('conversation_id')]
        sources.extend(ref.get('id') for ref in item.get('provenance', ()) if ref.get('kind') == 'conversation')
        for source in sources:
            if source is None:
                continue  # Explicit standalone tasks have no conversation source.
            if not isinstance(source, str) or not source.strip() or '/' in source:
                raise TaskSourceValidationError('Task source conversation is unavailable.')
            if source in checked:
                continue
            # Never search another account to distinguish foreign from missing.
            row = read_product_conversation(conversations_db.get_conversation, uid, source)
            if not row or row.get('deleted'):
                raise TaskSourceValidationError('Task source conversation is unavailable.')
            if summary_promotion and row.get('waiting_on_input_hash'):
                # Stale clients can try to promote a promise while its task link is being saved.
                # A create response would let their rollback delete a task they never created.
                summaries = (row.get('structured') or {}).get('action_items') or ()
                if any(
                    isinstance(entry, Mapping)
                    and entry.get('capture_owner') == 'other'
                    and entry.get('description') == item.get('description')
                    for entry in summaries
                ):
                    raise TaskRelationshipConflictError('Refresh the conversation to use its linked task.')
            checked.add(source)
