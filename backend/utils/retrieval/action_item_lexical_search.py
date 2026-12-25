"""Pinecone Exit replacement for ns4 action-item search: bounded Firestore read + term overlap."""

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import database.action_items as action_items_db
from utils.memory_search_coverage import mark_search_incomplete
from utils.other.list_budget import ListReadBudget
from utils.retrieval.token_overlap import rank_by_overlap

# Two bounded, projected reads of tasks created in the lookback, newest first (indexed created_at
# order): recent completed rows, then open and legacy-open rows. Suggestions nobody accepted are
# Candidates in their own collection, so they never take up either limit (INV-TASK-2).
OPEN_SCAN_LIMIT = 1000
COMPLETED_SCAN_LIMIT = 50
LOOKBACK = timedelta(days=365)
# Both reads together. An account with rows from before the `completed` field needs a second pass
# over its newest tasks to find the open ones; this is what stops that pass on a huge account.
MAX_READS = 2200
MAX_SECONDS = 3.0
CUT_SHORT_MESSAGE = (
    f"Couldn't look at every task: only the newest {OPEN_SCAN_LIMIT:,} open and {COMPLETED_SCAN_LIMIT} finished tasks "
    'from the last year are searched. An older one may exist; use the task list to look further back.'
)


def lexical_search_action_item_ids(uid: str, query: str, *, limit: int) -> List[str]:
    """Return action-item ids ranked by query-term coverage (open before completed on ties).

    Reports to ``memory_search_coverage`` when a read stopped at one of its bounds.
    """
    if not (query or '').strip() or limit <= 0:
        return []
    since = datetime.now(timezone.utc) - LOOKBACK
    budget = ListReadBudget(
        deadline_monotonic=time.monotonic() + MAX_SECONDS, max_documents=MAX_READS, route='action-item-search'
    )
    done = action_items_db.get_action_items(
        uid, completed=True, start_date=since, limit=COMPLETED_SCAN_LIMIT, budget=budget
    )
    done_read = budget.docs_scanned
    rows: List[Dict[str, Any]] = action_items_db.get_action_items(
        uid,
        start_date=since,
        limit=OPEN_SCAN_LIMIT,
        probe_filtered_legacy=True,
        fill_with_completed=False,
        budget=budget,
    )
    # Count documents, not rows: deleted and hidden ones use up a read without being returned.
    open_read = budget.docs_scanned - done_read
    if budget.truncated or done_read >= COMPLETED_SCAN_LIMIT or open_read >= OPEN_SCAN_LIMIT:
        mark_search_incomplete()
    seen = {row.get('id') for row in rows}
    rows += [row for row in done if row.get('id') not in seen]
    live = [row for row in rows if row.get('id') and not row.get('deleted')]
    ranked = rank_by_overlap(query, live, lambda row: row.get('description'), limit=limit)
    return [str(row['id']) for row, _score in ranked]
