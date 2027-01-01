# LIFECYCLE: permanent
"""Request-local evidence and ordering for mixed canonical/historical reads."""

import os
from datetime import timezone
from typing import Any, Dict, List, Optional, Set

from fastapi import HTTPException

from database.conversation_sources import memory_conversation_ids
from database.memory_list_index import MemoryListIndexState
from models.memories import MemoryDB
from models.product_memory import MemoryItemStatus
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_get_all, budgeted_stream_list


class CompatibilityReadState:
    """Reuse metadata and status evidence only within one admitted list read."""

    def __init__(self, uid: str) -> None:
        self.index = MemoryListIndexState(uid)
        self.statuses: Dict[str, MemoryItemStatus] = {}
        self.status_ids_read: Set[str] = set()


def memory_sort_key(memory: MemoryDB) -> tuple[float, str]:
    value = getattr(memory, "updated_at", None) or getattr(memory, "created_at", None)
    if value is None:
        timestamp = float("-inf")
    else:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        timestamp = value.timestamp()
    return (-timestamp, memory.id)


def next_historical_scan_limit(current: int, *, step: int, max_window: int) -> int:
    """Grow the adaptive historical scan at least geometrically.

    Every expansion round re-reads the whole newest-first prefix from the
    start, so a linear step makes one page cost O(rounds x prefix): a fully
    suppressed account at window=500 stepped 500, 1000, ... 5000 and read
    27,500 documents over 55 queries for a single page. Doubling keeps the
    light case identical (the first expansion is still ``current + step``)
    and bounds the heavy case to a logarithmic number of rescans.
    """
    grown = max(current + max(1, int(step)), current * 2)
    return min(max_window, grown)


def developer_deep_paging(budget: ListReadBudget, window: int) -> bool:
    return (
        window >= 1000
        and budget.route == 'developer-memories'
        # A probe shortened by another scan cap cannot prove collection exhaustion.
        and not budget.scan_cap_enabled
        and not budget.strict_documents
        and os.getenv('OMI_DEV_MEMORY_DEEP_PAGING_ENABLED', '').strip().lower() != 'false'
    )


def checkable_memory_prefix(page: List[MemoryDB], budget: Optional[ListReadBudget]) -> List[MemoryDB]:
    """Bound source checks after merging and hydrating both memory stores."""
    if budget is None:
        return page
    available = budget.remaining_documents if budget.exhaustion_reason is None else 0
    if budget.available_scan_rows is not None:
        available = min(available, budget.available_scan_rows)
    ids: Set[str] = set()
    for index, memory in enumerate(page):
        ids.update(key for key in memory_conversation_ids(memory) if isinstance(key, str) and key)
        # deleted_ids can also probe before point reads when documents remain.
        probe = len(ids) >= 10 and budget.remaining_documents > len(ids)
        # A marker miss still requires checking the current source for cuts and locks.
        if 2 * len(ids) + int(probe) > available:
            budget.mark_partial()
            return page[:index]
    return page


def developer_status_snapshots(
    client: Any, uid: str, memory_ids: List[str], budget: Optional[ListReadBudget]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Avoid hundreds of serial 30-ID queries before source verification."""
    fields = ['status', 'suppression']

    def read(collection: Any, keys: List[str]) -> dict[str, Any]:
        if not keys:
            return {}
        # A sparse collection can be exhausted for the cost of the empty
        # IN queries alone. A full probe never proves absence.
        cap = (len(keys) + 29) // 30 + 1
        snapshots = budgeted_stream_list(collection.select(fields).limit(cap), budget)
        if not snapshots and budget is not None:
            budget.charge(1)
        if len(snapshots) < cap:
            wanted = set(keys)
            return {row.id: row for row in snapshots if row.id in wanted}

        # Dense collections can contain unrelated IDs. Require a hit or miss
        # for every requested key before accepting any absence.
        found = {}
        for start in range(0, len(keys), 500):
            refs = [collection.document(key) for key in keys[start : start + 500]]
            batch = budgeted_get_all(client, refs, budget, field_paths=fields)
            if len(batch) != len(refs) or {row.reference.path for row in batch} != {ref.path for ref in refs}:
                raise HTTPException(status_code=503, detail="Canonical memory unavailable")
            found.update((row.id, row) for row in batch if row.exists)
        return found

    try:
        owner = client.collection('users').document(uid)
        items = read(owner.collection('memory_items'), memory_ids)
        overrides = read(
            owner.collection('memory_historical_overrides'), [key for key in memory_ids if key not in items]
        )
        return items, overrides
    except (HTTPException, ListReadBudgetExhausted):
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
