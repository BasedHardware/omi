"""Owner-scoped reads of cloud-held (``allowance_held``) batch units (SCA-6157 C). No IO at import.

Every read is bounded and keyed by one owner. The summary is one COUNT+SUM
aggregation; the manual process route pages the owner's newest held units, or
one conversation's units.
"""

from typing import Any

from google.cloud.firestore_v1 import FieldFilter, Query

from database.batch_pipeline_allowance_hold import STATE
from database.firestore_retry import FIRESTORE_NO_RETRY

PAGE_SIZE = 100
CONVERSATION_LIMIT = 256
ROW_FIELDS = ('segment_id', 'capture_at', 'duration_seconds', 'conversation_id', 'state')


def seconds_of(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if value == value and value >= 0 else 0.0


def held_totals(store: Any, owner_key: str, *, timeout: float) -> tuple[int, float]:
    """Count and audio seconds of one owner's held units: one aggregation read per 1,000 index entries."""
    result = (
        store.client.collection(f'{store.namespace}_jobs')
        .where(filter=FieldFilter('state', '==', STATE))
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .count(alias='count')
        .sum('duration_seconds', alias='seconds')
        .get(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    )
    values = {aggregate.alias: aggregate.value for row in result for aggregate in row}
    return int(seconds_of(values.get('count'))), seconds_of(values.get('seconds'))


def newest_held_page(store: Any, owner_key: str, after: list | None, limit: int, *, timeout: float) -> list[dict]:
    """One page of the owner's held units, newest capture first; ``after`` is the last row's (capture_at, segment_id)."""
    query = (
        store.client.collection(f'{store.namespace}_jobs')
        .where(filter=FieldFilter('state', '==', STATE))
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .order_by('capture_at', direction=Query.DESCENDING)
        .order_by('segment_id', direction=Query.DESCENDING)
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    docs = (
        query.select(list(ROW_FIELDS))
        .limit(max(1, min(limit, PAGE_SIZE)))
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    )
    return [doc.to_dict() or {} for doc in docs]


def conversation_rows(store: Any, uid: str, conversation_id: str, *, timeout: float) -> list[dict]:
    """One conversation's units for this owner (any state; the caller keeps the held ones).

    Same owner/conversation equality shape as ``batch_pipeline_admission_view.read_jobs``.
    """
    docs = (
        store.client.collection(f'{store.namespace}_jobs')
        .where(filter=FieldFilter('owner_id', '==', uid))
        .where(filter=FieldFilter('conversation_id', '==', conversation_id))
        .select(list(ROW_FIELDS))
        .limit(CONVERSATION_LIMIT)
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    )
    return [doc.to_dict() or {} for doc in docs]
