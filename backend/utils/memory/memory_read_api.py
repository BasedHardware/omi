"""Canonical memory read api module (WS-G8a).

Neutral ``memory_read_api`` is the source of truth. Legacy ``memory_read_api`` remains an importable alias.
"""

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from database.product_memory_items import filter_default_product_memory_items
from utils.memory.canonical_visibility_filter import filter_canonical_default_visible_items
from utils.memory.canonical_lineage import collapse_canonical_lineages
from models.product_memory import (
    MemoryAccessPolicy,
    MemoryLayer,
    MemoryItem,
    is_archive_access_eligible,
)

MemoryResult = Dict[str, Any]


def _tokens(query: str) -> set[str]:
    words = {token.lower() for token in (query or "").replace(".", " ").replace(",", " ").split()}
    # Words of two characters or fewer drop only beside a longer word, so "AI" alone still filters.
    return {token for token in words if len(token) > 2} or words


def _matches(query: str, content: str) -> bool:
    # Only a blank query matches everything; a query with no searchable word matches nothing.
    if not (query or "").strip():
        return True
    content_lower = (content or "").lower()
    return any(token in content_lower for token in _tokens(query))


def _coerce_product_memory_item(record: MemoryItem | Dict[str, Any]) -> MemoryItem:
    if isinstance(record, MemoryItem):
        return record
    return MemoryItem.model_validate(record)


def _tier_value(item: MemoryItem) -> str:
    return item.tier.value


def _product_memory_result(
    item: MemoryItem,
    *,
    agent_use: str,
    access_reason: str,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    return {
        "memory_id": item.memory_id,
        "memory_layer": "product_memory",
        "tier": _tier_value(item),
        "content": item.content or "",
        "lifecycle_status": item.status.value if hasattr(item.status, "value") else str(item.status),
        "processing_state": (
            item.processing_state.value if hasattr(item.processing_state, "value") else str(item.processing_state)
        ),
        "confidence": None,
        "visibility": item.visibility,
        "visibility_source": "memory_item.visibility",
        "source": item.evidence[0].source_id if item.evidence else None,
        "date": item.updated_at.isoformat(),
        "evidence": [evidence.model_dump(mode="json") for evidence in item.evidence],
        "agent_use": agent_use,
        "access_reason": access_reason,
        "superseded_by": None,
    }


def query_default_product_memory_items(
    query: str,
    records: Iterable[MemoryItem | Dict[str, Any]],
    *,
    policy: MemoryAccessPolicy,
    now: Optional[datetime] = None,
    view: str = 'released',
) -> List[Dict[str, Any]]:
    """Search memory product memory items for default-visible product output.

    Callers pass authoritative `memory_items`; this seam applies the product default
    memory filter before query matching, so stale Short-term and Archive records are
    never default-visible even when their content matches.
    """

    items = [_coerce_product_memory_item(record) for record in records]
    report = filter_default_product_memory_items(items, policy=policy, now=now)
    current_time = now or datetime.now(timezone.utc)
    visible_items = filter_canonical_default_visible_items(items, policy=policy, now=current_time)
    matching_items: List[MemoryItem] = []
    for item in visible_items:
        content = item.content or ""
        if not _matches(query, content):
            continue
        matching_items.append(item)

    results: List[MemoryResult] = []
    selected_items = collapse_canonical_lineages(
        matching_items,
        lineage_context=items,
        survivor_context=visible_items,
    )
    for item in selected_items:
        decision = report.decisions[item.memory_id]
        access_reason = decision.reason if decision.allowed else "default_memory_allowed"
        results.append(
            _product_memory_result(
                item,
                agent_use="default_access_memory",
                access_reason=access_reason,
                now=current_time,
            )
        )
    return results


def query_archive_product_memory_items(
    query: str,
    records: Iterable[MemoryItem | Dict[str, Any]],
    *,
    policy: MemoryAccessPolicy,
    now: Optional[datetime] = None,
    view: str = 'history',
) -> List[Dict[str, Any]]:
    """Search Archive product memory only for explicit archive-capable callers."""

    results: List[MemoryResult] = []
    for item in [_coerce_product_memory_item(record) for record in records]:
        if item.tier != MemoryLayer.archive:
            continue
        content = item.content or ""
        if not _matches(query, content):
            continue
        access = is_archive_access_eligible(item, policy, now=now)
        if not access.allowed:
            continue
        results.append(
            _product_memory_result(
                item,
                agent_use="explicit_archive_memory",
                access_reason=access.reason,
                now=now or datetime.now(timezone.utc),
            )
        )
    return results
