"""How long after it ended a v3 conversation is first opened: ``omi_conversations_v3_first_opens_total{age}``.

An explicit open is a detail read or summary stream sent with ``X-Omi-Recording-Detail: 1``, never a status
poll. Measurement only: nothing is read from or written to Firestore, and the conversation is not touched (a
write to it would change its revision under a builder pass). One Redis ``SET NX`` per open, off the request
path, decides whether this is the first; only the first counts. The key lives ``SEEN_SECONDS`` (30 days), so a
conversation opened again after that counts again. When Redis is unavailable nothing is counted.
"""

import logging
from datetime import datetime, timedelta, timezone

from database import redis_db
from utils.conversations.v3 import metrics
from utils.executors import db_executor, submit_with_context

logger = logging.getLogger(__name__)
SEEN_SECONDS = 30 * 24 * 60 * 60


def age_bucket(row, now: datetime) -> str:
    since = row.get('finished_at') or row.get('started_at')
    if not isinstance(since, datetime):
        return 'gt7d'
    age = now - since
    if age < timedelta(hours=1):
        return 'lt1h'
    if age < timedelta(days=1):
        return '1to24h'
    return '1to7d' if age < timedelta(days=7) else 'gt7d'


def record(uid: str, row, opened_at: datetime) -> None:
    try:
        key = f"v3:first_open:{uid}:{row['id']}"
        if redis_db.request_deadline_redis_client().set(key, '1', ex=SEEN_SECONDS, nx=True):
            metrics.FIRST_OPENS.labels(age_bucket(row, opened_at)).inc()
    except Exception as error:
        logger.warning('event=v3_first_open outcome=error exception_type=%s', type(error).__name__)


def note(uid: str, row) -> None:
    """Called on an explicit open with the row the request loaded. Never raises and never waits."""
    try:
        if row.get('v3_derived') and row.get('id'):
            submit_with_context(db_executor, record, uid, row, datetime.now(timezone.utc))
    except Exception as error:
        logger.warning('event=v3_first_open outcome=not_queued exception_type=%s', type(error).__name__)
