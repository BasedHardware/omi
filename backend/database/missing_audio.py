"""Reads and the daily limit behind accepting audio the server never received (SCA-9435)."""

import math
from datetime import datetime, timezone

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import redis_db
from database.conversation_tombstones import COLLECTION as DELETED

MAX_RECORDINGS = 32
MAX_DELETIONS = 64
_TTL = 2 * 86400


def overlapping_recordings(transaction, user_ref, start: datetime, end: datetime) -> list[tuple[str, dict]]:
    """Every conversation row that touches [start, end], in any state. One more than the limit means too many."""
    query = (
        user_ref.collection('conversations')
        .where(filter=FieldFilter('finished_at', '>=', start))
        .where(filter=FieldFilter('started_at', '<=', end))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .select(['started_at', 'finished_at', 'v3_derived'])
        .limit(MAX_RECORDINGS + 1)
    )
    return [(found.id, found.to_dict() or {}) for found in query.stream(transaction=transaction)]


def deletions_since(transaction, user_ref, since: datetime) -> list[dict]:
    """What is left of recordings deleted after ``since``. One more than the limit means too many."""
    query = (
        user_ref.collection(DELETED)
        .where(filter=FieldFilter('deleted_at', '>=', since))
        .select(['started_at', 'created_at', 'has_merged_sources'])
        .limit(MAX_DELETIONS + 1)
    )
    return [found.to_dict() or {} for found in query.stream(transaction=transaction)]


def take_daily_seconds(seconds: float, limit: float) -> bool:
    """Reserve ``seconds`` of today's service-wide limit, or say no. An unreadable count raises."""
    key = f'missing_audio:accepted_seconds:{datetime.now(timezone.utc):%Y-%m-%d}'
    amount = math.ceil(seconds)
    total = redis_db.r.incrby(key, amount)
    redis_db.r.expire(key, _TTL)
    if total <= limit:
        return True
    redis_db.r.decrby(key, amount)
    return False
