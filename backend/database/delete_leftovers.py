"""Daily read-only count of owner deletes that left the conversation stored."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import logging
import time
from typing import Any

from google.cloud.firestore import FieldFilter
from prometheus_client import Gauge

from database._client import get_data_plane_firestore_client
from database.conversation_tombstones import COLLECTION
from database.firestore_read_origin import read_origin
from database.redis_connection import create_bounded_redis_client

logger = logging.getLogger(__name__)
# An interrupted delete is due after 15 minutes. After two hours it should be gone.
GRACE = timedelta(hours=2)
WINDOW = timedelta(days=1)
MAX_MARKERS = 60_000
_PAGE = 300
_REFRESH_SECONDS = 300  # how often a process copies the stored count into its gauges
_RESULT_KEY = 'omi:conversation_delete:leftovers:v1'
_RUN_KEY = 'omi:conversation_delete:leftovers:run:v1'
_RUN_SECONDS = 3600  # a failed count is tried again after this
_last_refresh = 0.0

LEFTOVERS = Gauge(
    'omi_conversation_delete_leftovers',
    'Conversations deleted in the counted day that are still stored, outside a legal hold',
    ['state'],
)
DELETIONS = Gauge('omi_conversation_delete_leftovers_checked', 'Deletion records the last daily count looked at')
OBSERVED_AT = Gauge('omi_conversation_delete_leftovers_observed_at_seconds', 'Unix time of the last daily count')


@lru_cache(maxsize=1)
def _redis_client():
    return create_bounded_redis_client(0.25)


def count_leftovers(*, now: datetime | None = None, firestore_client: Any = None) -> dict[str, int]:
    """One day of deletion records against the rows they name. ``hidden`` rows carry ``deleted``."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    until = (now or datetime.now(timezone.utc)) - GRACE
    query = (
        client.collection_group(COLLECTION)
        .where(filter=FieldFilter('deleted_at', '>=', until - WINDOW))
        .where(filter=FieldFilter('deleted_at', '<', until))
        .order_by('deleted_at')
        .select(['legal_hold_deferred'])
        .limit(MAX_MARKERS)
    )
    counts: Counter = Counter(checked=0, visible=0, hidden=0)
    refs: list[Any] = []

    def check() -> None:
        for row in client.get_all(refs, field_paths=['deleted', 'recording', 'sync_merged_into']):
            values = (row.to_dict() or {}) if row.exists else {}
            # A raw recording and a merge source are kept on purpose until their own purge.
            if row.exists and not values.get('recording') and not values.get('sync_merged_into'):
                counts['hidden' if values.get('deleted') else 'visible'] += 1
        refs.clear()

    for marker in list(query.stream(timeout=120)):
        counts['checked'] += 1
        owner = marker.reference.parent.parent
        if owner is None or (marker.to_dict() or {}).get('legal_hold_deferred') is True:
            continue
        refs.append(owner.collection('conversations').document(marker.id))
        if len(refs) >= _PAGE:
            check()
    if refs:
        check()
    return dict(counts)


def publish_delete_leftovers() -> None:
    """One process counts once a day; every process shows that count."""
    global _last_refresh
    if time.monotonic() - _last_refresh < _REFRESH_SECONDS:
        return
    _last_refresh = time.monotonic()
    try:
        redis = _redis_client()
        stored = redis.get(_RESULT_KEY)
        if stored is None:
            if not redis.set(_RUN_KEY, '1', nx=True, ex=_RUN_SECONDS):
                return
            with read_origin('job:publish_conversation_delete_leftovers'):
                result = {**count_leftovers(), 'at': time.time()}
            redis.set(_RESULT_KEY, json.dumps(result), ex=int(WINDOW.total_seconds()))
            logger.info(
                'event=conversation_delete_leftovers checked=%d visible=%d hidden=%d',
                result['checked'],
                result['visible'],
                result['hidden'],
            )
        else:
            result = json.loads(stored)
        for state in ('visible', 'hidden'):
            LEFTOVERS.labels(state).set(result[state])
        DELETIONS.set(result['checked'])
        OBSERVED_AT.set(result['at'])
    except Exception as error:  # noqa: BLE001 - a missing count leaves the old one, with its time
        logger.warning('conversation delete leftovers unavailable error_type=%s', type(error).__name__)
