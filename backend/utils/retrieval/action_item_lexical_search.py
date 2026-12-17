"""Pinecone Exit replacement for ns4 action-item search: bounded Firestore read + term overlap."""

from typing import Any, Dict, List

import database.action_items as action_items_db
from utils.retrieval.token_overlap import rank_by_overlap

# Projected list reads per search: newest open tasks first, then recent completed ones.
OPEN_SCAN_LIMIT = 100
COMPLETED_SCAN_LIMIT = 50


def lexical_search_action_item_ids(uid: str, query: str, *, limit: int) -> List[str]:
    """Return action-item ids ranked by query-term coverage (open before completed on ties)."""
    if not (query or '').strip() or limit <= 0:
        return []
    rows: List[Dict[str, Any]] = action_items_db.get_action_items(uid, completed=False, limit=OPEN_SCAN_LIMIT)
    rows += action_items_db.get_action_items(uid, completed=True, limit=COMPLETED_SCAN_LIMIT)
    live = [row for row in rows if row.get('id') and not row.get('deleted')]
    ranked = rank_by_overlap(query, live, lambda row: row.get('description'), limit=limit)
    return [str(row['id']) for row, _score in ranked]
