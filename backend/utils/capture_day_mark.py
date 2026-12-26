"""One PostHog row per account per captured UTC day.

Phone capture events are sampled at ingestion, so they cannot answer per-account
questions such as "did this account capture on three of its first seven days".
``Capture Day Marked`` is sent the first time an account's own speech from a
given UTC day reaches a completed conversation. Nothing is accumulated and
nothing runs at day end: the only state is one Redis set-if-absent key per
uid and day.

The send is synchronous (``product_telemetry.SYNC_FAMILIES``): a mark that
PostHog did not accept gives the day's claim back, so the account's next
conversation from that day sends it again. That is at most one short request
per account per captured day, after the conversation is already stored.

Fail-open: a Redis error sends the mark anyway and records the shared fallback
signal. Readers count distinct account-days, so a repeated mark changes cost,
not the metric. A service with no admission key for the mark does nothing.
Kill switch: ``CAPTURE_DAY_MARK_ENABLED`` (on unless set to a false value).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import database.redis_db as redis_db
from utils.observability.fallback import record_fallback
from utils.product_telemetry import emit_product_event, get_server_posthog_client

logger = logging.getLogger(__name__)

CAPTURE_DAY_MARKED = 'Capture Day Marked'
MARK_SCHEMA_VERSION = 1
ENABLED_ENV = 'CAPTURE_DAY_MARK_ENABLED'
# Own speech only: imports and integration rows are not the account capturing.
CAPTURE_SOURCES = frozenset({'live', 'sync', 'desktop'})
# A phone can hold audio for days. Later conversations from the same captured
# day stay deduplicated for this long after the first one.
KEY_TTL_SECONDS = 8 * 86400
# A capture time further ahead than this is a clock error; the mark then uses now.
MAX_FUTURE_SKEW = timedelta(days=1)


def enabled() -> bool:
    raw = os.getenv(ENABLED_ENV)
    return raw is None or raw.strip().lower() not in {'0', 'false', 'off', 'no'}


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def mark_capture_day(
    uid: str,
    *,
    source: str,
    captured_at: Optional[datetime],
    discarded: bool = False,
    now: Optional[datetime] = None,
    claim: Optional[Callable[[str, str, int], bool]] = None,
    release: Optional[Callable[[str, str], None]] = None,
    emit: Optional[Callable[..., Any]] = None,
) -> bool:
    """Send the mark if this is the account's first kept conversation for that day.

    Returns True when a mark was sent. Never raises: this runs on the path that
    persists a completed conversation.
    """
    try:
        if not uid or discarded or source not in CAPTURE_SOURCES or not enabled():
            return False
        if emit is None and get_server_posthog_client(CAPTURE_DAY_MARKED) is None:
            return False
        current = _utc(now or datetime.now(timezone.utc))
        moment = _utc(captured_at) if captured_at is not None else current
        if moment > current + MAX_FUTURE_SKEW:
            moment = current
        day = moment.strftime('%Y-%m-%d')
        claimed = False
        try:
            first = claimed = bool((claim or redis_db.try_mark_capture_day)(uid, day, KEY_TTL_SECONDS))
        except Exception:  # noqa: BLE001 - telemetry must fail open
            record_fallback(
                component='capture_day_mark',
                from_mode='redis_claim',
                to_mode='send_unclaimed',
                reason='dependency_unavailable',
                outcome='degraded',
                log=logger,
            )
            first = True
        if not first:
            return False
        sent = (emit or emit_product_event)(
            uid=uid,
            event=CAPTURE_DAY_MARKED,
            properties={'source': source, 'capture_day': day, 'schema_version': MARK_SCHEMA_VERSION},
            timestamp=moment,
        )
        if not sent and claimed:
            # Not accepted: the day is still unmarked, so let the next conversation try.
            (release or redis_db.release_capture_day)(uid, day)
        return bool(sent)
    except Exception:  # noqa: BLE001 - a mark must never fail a conversation
        return False
