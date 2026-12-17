"""Pinecone Exit replacement for ns4 action-item search: bounded Firestore read + term overlap."""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import database.action_items as action_items_db
from utils.retrieval.token_overlap import rank_by_overlap

# Two bounded, projected reads of tasks created in the lookback, newest first (indexed created_at
# order): open and legacy-open rows (completed fill only a short open bucket), then recent completed
# rows read on their own so a large open backlog cannot crowd them out.
OPEN_SCAN_LIMIT = 100
COMPLETED_SCAN_LIMIT = 50
LOOKBACK = timedelta(days=365)


def lexical_search_action_item_ids(uid: str, query: str, *, limit: int) -> List[str]:
    """Return action-item ids ranked by query-term coverage (open before completed on ties)."""
    if not (query or '').strip() or limit <= 0:
        return []
    since = datetime.now(timezone.utc) - LOOKBACK
    rows: List[Dict[str, Any]] = action_items_db.get_action_items(
        uid, start_date=since, limit=OPEN_SCAN_LIMIT, probe_filtered_legacy=True
    )
    seen = {row.get('id') for row in rows}
    done = action_items_db.get_action_items(uid, completed=True, start_date=since, limit=COMPLETED_SCAN_LIMIT)
    rows += [row for row in done if row.get('id') not in seen]
    live = [row for row in rows if row.get('id') and not row.get('deleted')]
    ranked = rank_by_overlap(query, live, lambda row: row.get('description'), limit=limit)
    return [str(row['id']) for row, _score in ranked]
