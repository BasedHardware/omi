"""Pace of finished-artifact cleanup: rule ``batch_cleanup_pace``, rows per second for the whole fleet (SCA-8001).

Cleanup runs only on the serving maintenance leader and a due page holds rows of every account, so its pace is
one value, read through the "admits everyone" read of ``reliability_experiments`` on every maintenance tick. It
changes without a deploy, within the flag store's refresh:

    {"rows_per_second": N}                    N from 0 to DEFAULT_ROWS_PER_SECOND; 0 stops cleanup
    {"rows_per_second": N, "until": "<UTC>"}  N from 0 to MAX_ROWS_PER_SECOND until that time, which may be at
                                              most MAX_UNTIL_DAYS ahead; from then on the default applies

No rule, a rule that does not admit everyone, an unreadable store, or a payload that is not one of those shapes
reads as DEFAULT_ROWS_PER_SECOND, the shipped keep-pace value. A pace above the default needs an expiry, so a
drain pace ends on its date even if nobody lowers it. The ceiling stays below the roughly 500 writes a second a
sequentially indexed field takes (the deletes remove ``cleanup_after`` index entries in time order).
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import math

from prometheus_client import Gauge

from config import reliability_experiments

logger = logging.getLogger(__name__)

# Inflow is about 2.5M due rows a day (29 a second, 2026-12-10); 40 keeps pace with a third to spare.
DEFAULT_ROWS_PER_SECOND = 40.0
MAX_ROWS_PER_SECOND = 400.0
MAX_UNTIL_DAYS = 14
RATE_FIELD = 'rows_per_second'
UNTIL_FIELD = 'until'

PACE = Gauge(
    'omi_batch_pipeline_cleanup_pace_rows_per_second',
    'Rows per second finished-artifact cleanup may delete on this process, by where the value came from',
    ['source'],
    multiprocess_mode='livemax',
)
SOURCES = ('default', 'rule', 'expired', 'ignored')

# The last (payload, outcome) this process reported, so a rule edit is logged once and not on every tick.
_reported: list[tuple[str | None, str] | None] = [None]


def _until(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def payload_pace(payload: str | None, now: datetime) -> tuple[float, str]:
    """``(rows per second, source)`` a ``batch_cleanup_pace`` payload names at ``now``."""
    if payload is None:
        return DEFAULT_ROWS_PER_SECOND, 'default'
    try:
        value = json.loads(payload)
    except Exception:
        # Any text an operator can type; none of it may reach the loop that asks.
        return DEFAULT_ROWS_PER_SECOND, 'ignored'
    if not isinstance(value, dict):
        return DEFAULT_ROWS_PER_SECOND, 'ignored'
    rate = value.get(RATE_FIELD)
    if (
        not isinstance(rate, (int, float))
        or isinstance(rate, bool)
        or not math.isfinite(rate)
        or not 0 <= rate <= MAX_ROWS_PER_SECOND
    ):
        return DEFAULT_ROWS_PER_SECOND, 'ignored'
    if UNTIL_FIELD not in value:
        if rate > DEFAULT_ROWS_PER_SECOND:
            return DEFAULT_ROWS_PER_SECOND, 'ignored'  # A drain pace without an expiry is not accepted.
        return float(rate), 'rule'
    until = _until(value[UNTIL_FIELD])
    if until is None or until > now + timedelta(days=MAX_UNTIL_DAYS):
        return DEFAULT_ROWS_PER_SECOND, 'ignored'
    if now >= until:
        return DEFAULT_ROWS_PER_SECOND, 'expired'
    return float(rate), 'rule'


def rows_per_second(now: datetime) -> float:
    """The pace for this tick: the rule's payload while it admits everyone, else the default."""
    key = reliability_experiments.BATCH_CLEANUP_PACE_FLAG_KEY
    payload = reliability_experiments.payload_for_everyone(key)
    rate, source = payload_pace(payload, now)
    try:
        for name in SOURCES:
            PACE.labels(source=name).set(rate if name == source else 0)
    except Exception:  # Telemetry never changes the pace.
        pass
    if _reported[0] != (payload, source):
        _reported[0] = (payload, source)
        # The value only: the payload is an operator's text and is not echoed.
        logger.log(
            logging.WARNING if source == 'ignored' else logging.INFO,
            'event=batch_cleanup_pace outcome=%s rows_per_second=%g',
            source,
            rate,
        )
    return rate
