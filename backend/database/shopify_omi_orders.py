"""``shopify_omi_orders/{order key}``: how many Omi devices are left in one paid Shopify order.

Written for ``utils.omi_buyers`` only. Both keys are keyed hashes made there; a document holds nothing
else about the order or its buyer:

- ``buyer``: keyed hash of the buyer's email.
- ``units``: Omi devices paid for and not refunded. 0 keeps the row, so a late delivery cannot revive it.
- ``at``: when that count was true. The newest fact wins, so a redelivered webhook changes nothing.

One row per order, not per email, because a Shopify refund names its order and never an email.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional, Sequence

from google.cloud.firestore_v1 import FieldFilter, transactional

from database._client import get_firestore_client, run_transactional

COLLECTION = 'shopify_omi_orders'
# Most rows one ``record`` call may carry: each is one read and at most one write of a transaction.
MAX_ROWS = 100
# Orders read per lookup. A reader with more than this many orders, all refunded, reads as no buyer.
LOOKUP_LIMIT = 20
_ERASE_PAGE = 200


@dataclass(frozen=True)
class OmiOrder:
    order: str
    buyer: str
    units: int
    at: datetime


def _client(firestore_client: Any | None) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def record(rows: Sequence[OmiOrder], *, firestore_client: Any | None = None) -> int:
    """Store each order's count unless a newer one is stored. An order with no Omi left is written only
    over an existing row. Returns how many rows changed."""
    if len(rows) > MAX_ROWS:
        raise ValueError(f'at most {MAX_ROWS} orders per call')
    if not rows:
        return 0
    client = _client(firestore_client)
    refs = {row.order: client.collection(COLLECTION).document(row.order) for row in rows}

    @transactional
    def _record(transaction) -> int:
        stored = {
            snapshot.id: snapshot.to_dict() or {}
            for snapshot in client.get_all(list(refs.values()), transaction=transaction)
            if snapshot.exists
        }
        changed = 0
        for row in rows:
            kept = stored.get(row.order)
            if kept is None and row.units <= 0:
                continue
            if kept is not None and (
                kept['at'] >= row.at or (kept['buyer'], kept['units']) == (row.buyer, max(0, row.units))
            ):
                continue
            transaction.set(refs[row.order], {'buyer': row.buyer, 'units': max(0, row.units), 'at': row.at})
            changed += 1
        return changed

    return run_transactional(client, _record)


def take_back(order: str, units: int, at: datetime, *, firestore_client: Any | None = None) -> bool:
    """Subtract refunded devices from a stored order. False when the order is not stored or its count
    already includes this refund."""
    client = _client(firestore_client)
    ref = client.collection(COLLECTION).document(order)

    @transactional
    def _take_back(transaction) -> bool:
        snapshot = ref.get(transaction=transaction)
        kept = snapshot.to_dict() if snapshot.exists else None
        if not kept or kept['at'] >= at:
            return False
        transaction.update(ref, {'units': max(0, kept['units'] - units), 'at': at})
        return True

    return run_transactional(client, _take_back)


def _orders_of(buyers: Sequence[str], limit: int, firestore_client: Any | None, timeout: Optional[float]) -> list[Any]:
    query = _client(firestore_client).collection(COLLECTION).where(filter=FieldFilter('buyer', 'in', list(buyers)))
    return list(query.limit(limit).stream(timeout=timeout))


def has_omi(buyers: Sequence[str], *, timeout: Optional[float] = None, firestore_client: Any | None = None) -> bool:
    """True when one of these buyers has an order with an Omi left in it."""
    if not buyers:
        return False
    rows = _orders_of(buyers, LOOKUP_LIMIT, firestore_client, timeout)
    return any((row.to_dict() or {}).get('units', 0) > 0 for row in rows)


def erase(buyers: Sequence[str], *, firestore_client: Any | None = None) -> int:
    """Account deletion: drop every row of these buyers."""
    client = _client(firestore_client)
    erased = 0
    while buyers and (rows := _orders_of(buyers, _ERASE_PAGE, client, None)):
        batch = client.batch()
        for row in rows:
            batch.delete(row.reference)
        batch.commit()
        erased += len(rows)
    return erased
