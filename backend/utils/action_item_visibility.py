"""Check source visibility at external reads, leaving internal cascade reads intact."""

from typing import Any

from fastapi import HTTPException

from database import conversation_markers
from utils.other.list_budget import ListReadBudget

# Leave one marker RPC window after even a slow full-history scan.
MARKER_RESERVE_SECONDS = conversation_markers.BATCH_READ_SECONDS


def removed_action_item_sources(uid: str, ids: list[str], *, budget: ListReadBudget | None = None) -> set[str]:
    if not ids:
        return set()
    try:
        return conversation_markers.deleted_ids(uid, ids, budget=budget)
    except conversation_markers.PartialMarkerCheck:
        raise
    except conversation_markers.ConversationMarkersUnavailable as exc:
        raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc


def visible_action_items(
    uid: str, rows: list[dict[str, Any]], *, budget: ListReadBudget | None = None
) -> list[dict[str, Any]]:
    """Check the source owner's live markers before projecting or copying task descriptions."""
    ids = [row['conversation_id'] for row in rows if row.get('conversation_id') is not None]
    try:
        removed = removed_action_item_sources(uid, ids, budget=budget)
    except conversation_markers.PartialMarkerCheck as exc:
        if budget is None:
            raise HTTPException(status_code=503, detail='Action items temporarily unavailable') from exc
        # Stop at the first unchecked row, even if later rows are standalone
        # or repeat a verified ID. The caller must signal a partial page.
        budget.mark_partial()
        visible: list[dict[str, Any]] = []
        for row in rows:
            source = row.get('conversation_id')
            if source is not None and source not in exc.checked:
                break
            if source not in exc.deleted:
                visible.append(row)
        return visible
    return [row for row in rows if row.get('conversation_id') not in removed] if removed else rows
