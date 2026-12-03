"""When each End request reached the server, kept for every account (measurement only).

The End instant used to be stored only for accounts with experiment ``end_open_conversation``
(``v3_manual_cut_at``), and only an app with its own flag on sends the tap time. So the time from End to
a title or a summary could not be measured the same way for accounts with and without the experiment.
The arrival of the End request at the server exists for every account and every app build. ``note``
keeps it for a few hours in Redis; ``match`` finds the request that ended a conversation; ``at_summary``
feeds the series of ``metrics.observe_end_request`` and hands the instant to the summary pass's own
settle write, which stamps it on the row (``v3_end_requested_at``).

No experiment is read here and nothing in the product reads what is kept: a missing note, a missing match
or a Redis fault changes no End, no builder pass and no write. Every call is bounded by the client's
timeout and never raises.
"""

import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from utils.conversations.v3 import metrics, policy
from utils.summary_quality import valid_title

logger = logging.getLogger(__name__)

# Twice the largest bucket of the series: a summary later than that is counted as missing its request.
KEEP = timedelta(hours=12)
# Newest requests kept per account; a retried or repeated End takes one each.
MAX_PER_ACCOUNT = 32
# The window a conversation's End request must arrive in, around its last speech (``finished_at``).
# Speech is stamped by the phone's clock and the request by the server's, so a request may read as slightly
# earlier than the last speech. With the default timing a conversation closes by itself five minutes after
# its last speech, so an End that comes before its first summary is not later than that plus a builder
# pass and a slow or retried request.
EARLY = timedelta(seconds=60)
LATE = timedelta(minutes=10)
REDIS_TIMEOUT_SECONDS = 0.25


@lru_cache(maxsize=1)
def _client() -> Any:
    from database.redis_connection import create_bounded_redis_client

    return create_bounded_redis_client(REDIS_TIMEOUT_SECONDS)


def _key(uid: str) -> str:
    from utils.sync import stage as sync_stage

    return sync_stage.redis_key(f'v3_end_requests:{uid}')


def note(uid: str, at: datetime | None = None) -> None:
    """Keep the arrival instant of one End request. Every account, whatever its experiments; never raises."""
    try:
        score = (policy.capture_clock(at) or datetime.now(timezone.utc)).timestamp()
        key = _key(uid)
        pipe = _client().pipeline(transaction=False)
        pipe.zadd(key, {f'{score:.3f}': score})
        pipe.zremrangebyscore(key, '-inf', score - KEEP.total_seconds())
        pipe.zremrangebyrank(key, 0, -(MAX_PER_ACCOUNT + 1))
        pipe.expire(key, int(KEEP.total_seconds()))
        pipe.execute()
    except Exception as error:
        logger.warning('event=v3_end_request outcome=note_error exception_type=%s', type(error).__name__)


def match(uid: str, finished_at, now: datetime | None = None, *, started_at=None) -> datetime | None:
    """The End request that ended a conversation whose last speech is ``finished_at``, or None.

    The earliest kept request that arrived no earlier than ``EARLY`` before the last speech, no earlier than
    the conversation's first speech (``started_at``, when given) and no later than ``LATE`` after the last
    speech. Earliest, because a repeated or retried End follows the one the person pressed. The first-speech
    bound keeps the End of the conversation before this one out when this one is shorter than ``EARLY``.
    None when nothing was kept in the window, the times are unusable, or on any fault; never raises.
    """
    try:
        finished = policy.capture_clock(finished_at) if isinstance(finished_at, datetime) else None
        if finished is None:
            return None
        low = finished - EARLY
        started = policy.capture_clock(started_at) if isinstance(started_at, datetime) else None
        if started is not None:
            low = max(low, started)
        high = min(finished + LATE, policy.capture_clock(now) or datetime.now(timezone.utc))
        if high < low:
            return None
        found = _client().zrangebyscore(_key(uid), low.timestamp(), high.timestamp(), start=0, num=1, withscores=True)
        if not found:
            return None
        at = datetime.fromtimestamp(float(found[0][1]), timezone.utc)
        return at if low <= at <= high else None
    except Exception as error:
        logger.warning('event=v3_end_request outcome=match_error exception_type=%s', type(error).__name__)
        return None


def at_summary(uid: str, row, stored_at: datetime | None, result=None) -> dict[str, Any]:
    """For a summary pass about to settle ``row``: observe the End series and return the settle's extra arguments.

    ``row`` is the conversation as the pass loaded it, ``stored_at`` when the pass stored its summary (None
    when it wrote none) and ``result`` the conversation it stored. Only a user-ended derived row that is
    not backfilled and not a rewrite is looked at, the same rows for every account. The series are observed
    once, by the pass that stored the row's first summary. The returned ``end_requested_at`` (absent when
    the row already carries the stamp or no request was found) rides ``settle_processing``'s own write.
    Never raises.
    """
    try:
        if not (row.get('v3_derived') and row.get('manual_end') and metrics.summary_latency_eligible(row)):
            return {}
        known = row.get(metrics.END_REQUESTED_FIELD)
        known = policy.capture_clock(known) if isinstance(known, datetime) else None
        requested = known or match(uid, row.get('finished_at'), started_at=row.get('started_at'))
        if stored_at is not None and metrics.first_summary_store(row):
            title_at = row.get(metrics.FIRST_TITLE_FIELD)
            if not isinstance(title_at, datetime):
                # No stamp: either this summary gave the row its first valid title, or the title is older
                # than the stamp and its time is not known.
                had_title = valid_title((row.get('structured') or {}).get('title'))
                new_title = valid_title(getattr(getattr(result, 'structured', None), 'title', None))
                title_at = stored_at if new_title and not had_title else None
            metrics.safe_metric(lambda: metrics.observe_end_request(uid, requested, stored_at, title_at))
            logger.info('event=v3_end_request outcome=%s', 'matched' if requested is not None else 'missing')
        return {'end_requested_at': requested} if requested is not None and known is None else {}
    except Exception as error:
        logger.warning('event=v3_end_request outcome=summary_error exception_type=%s', type(error).__name__)
        return {}
