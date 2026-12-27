"""Bounded owner-only metadata reads for a legacy recording with no card ID."""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

NEARBY_LIMIT = 32


def touching_cards(
    client: Any, transaction: Any, uid: str, start: datetime, end: datetime, timeout: float
) -> list[str]:
    # Same index as missing_target_placement_reads.rows_touching. Two matches already rule out a unique owner.
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('finished_at', '>=', start))
        .where(filter=FieldFilter('started_at', '<=', end))
        .order_by('created_at', direction='DESCENDING')
        .select([])
        .limit(2)
    )
    return [doc.id for doc in query.stream(transaction=transaction, timeout=timeout, retry=None)]


def nearby_cards(
    client: Any, transaction: Any, uid: str, start: datetime, end: datetime, timeout: float
) -> list[tuple[str, dict]]:
    # Listen can stamp finished_at at creation. Check lifecycle state even outside the overlap index.
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('started_at', '>=', start))
        .where(filter=FieldFilter('started_at', '<=', end))
        .select(['finished_at', 'status', 'record_lane_owner', 'record_audio_closed'])
        .limit(NEARBY_LIMIT)
    )
    return [(doc.id, doc.to_dict() or {}) for doc in query.stream(transaction=transaction, timeout=timeout, retry=None)]
