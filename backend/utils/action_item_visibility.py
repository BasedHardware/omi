"""Check source visibility at external reads, leaving internal cascade reads intact."""

from typing import Any

from fastapi import HTTPException

from database import conversation_markers
from utils.other.list_budget import ListReadBudget


def removed_action_item_sources(uid: str, ids: list[str], *, budget: ListReadBudget | None = None) -> set[str]:
    if not ids:
        return set()
    try:
        return conversation_markers.deleted_ids(uid, ids, budget=budget)
    except conversation_markers.ConversationMarkersUnavailable as exc:
        raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc


def visible_action_items(
    uid: str, rows: list[dict[str, Any]], *, budget: ListReadBudget | None = None
) -> list[dict[str, Any]]:
    """Check the source owner's live markers before projecting or copying task descriptions."""
    ids = [row['conversation_id'] for row in rows if row.get('conversation_id') is not None]
    removed = removed_action_item_sources(uid, ids, budget=budget)
    return [row for row in rows if row.get('conversation_id') not in removed] if removed else rows
