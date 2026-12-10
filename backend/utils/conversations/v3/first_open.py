"""How long after it ended a v3 conversation is first opened: ``omi_conversations_v3_first_opens_total{age}``.

An explicit open is a detail read or summary stream sent with ``X-Omi-Recording-Detail: 1``, never a status
poll. The first one stamps ``v3_first_opened_at`` on the conversation and counts once. Measurement only: the
stamp is written off the request path and a failure changes nothing the request returns.
"""

import logging
from datetime import datetime, timedelta, timezone

from database import conversations_v3_first_open as store
from utils.conversations.v3 import metrics
from utils.executors import db_executor, submit_with_context

logger = logging.getLogger(__name__)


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


def record(uid: str, row, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    try:
        if store.stamp(uid, row['id'], now):
            metrics.FIRST_OPENS.labels(age_bucket(row, now)).inc()
    except Exception as error:
        logger.warning('event=v3_first_open outcome=error exception_type=%s', type(error).__name__)


def note(uid: str, row) -> None:
    """Called on an explicit open with the row the request loaded. Never raises and never waits."""
    try:
        if row.get('v3_derived') and row.get('id') and not row.get(store.FIELD):
            submit_with_context(db_executor, record, uid, row)
    except Exception as error:
        logger.warning('event=v3_first_open outcome=not_queued exception_type=%s', type(error).__name__)
