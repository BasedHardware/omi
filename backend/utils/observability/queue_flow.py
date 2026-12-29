"""Best-effort, bounded row accounting. Call after the durable operation commits."""

import atexit
from bisect import bisect_left
from collections import Counter as Counts
from datetime import datetime, time, timezone
import json
import logging
import math
import os
from threading import Lock, Timer
from time import time as epoch_time

from prometheus_client import Counter, Gauge, Histogram
from prometheus_client.utils import floatToGoString

from config.queue_flow import DRAIN_AGE_BUCKETS, DRAIN_DISPOSITIONS, EVENTS, HOLDS, QUEUES

logger = logging.getLogger(__name__)
ROWS = Counter('omi_queue_rows_total', 'Durable queue row transitions and unproductive visits', ['queue', 'event'])
DRAIN_AGE = Histogram(
    'omi_queue_drain_age_seconds',
    'Seconds from immutable admission to durable disposition',
    ['queue', 'disposition'],
    buckets=DRAIN_AGE_BUCKETS,
)
_BOUND_LABELS = tuple(floatToGoString(bound) for bound in (*DRAIN_AGE_BUCKETS, math.inf))
REVIEW_BY = Gauge('omi_queue_hold_review_by_seconds', 'UTC deadline for an owner to review a hold', ['hold', 'owner'])

# Cloud Run and short-lived jobs need a push surface. One bounded delta per
# touched label pair per flush; no logging, network or Firestore IO per row.
# Each flush line becomes a log-based metric point per (resource, labels) series,
# billed as Metric Volume: at 60s these two metrics were ~41 MiB/day (~$9.6/day,
# 2026-12-18). Every reader takes increase()[>=1h] offset 10m, so a 300s flush
# changes no alert. Rollback: QUEUE_FLOW_FLUSH_SECONDS=60.
_pending: Counts[tuple[str, str]] = Counts()
# Exclusive bins in memory. The exporter emits a complete cumulative bucket vector,
# including zeros, so combining sources cannot manufacture or erase a lower bound.
_age_bins: dict[tuple[str, str], list[int]] = {}
_lock = Lock()
_timer: Timer | None = None


def _enabled() -> bool:
    return os.getenv('QUEUE_FLOW_METRICS_ENABLED', 'true').lower() not in {'0', 'false', 'off', 'no'}


def _flush() -> None:
    global _timer
    with _lock:
        batch = _pending.copy()
        _pending.clear()
        age_bins = _age_bins.copy()
        _age_bins.clear()
        _timer = None
    for (queue, event), count in batch.items():
        try:
            print(json.dumps({'metric': 'omi_queue_rows', 'queue': queue, 'event': event, 'rows': count}), flush=True)
        except Exception:
            logger.warning('event=queue_flow_export_failed', exc_info=False)

    for (queue, disposition), bins in age_bins.items():
        cumulative = 0
        for bound, count in zip(_BOUND_LABELS, bins):
            cumulative += count
            try:
                print(
                    json.dumps(
                        {
                            'metric': 'omi_queue_drain_age_bucket_rows',
                            'queue': queue,
                            'disposition': disposition,
                            'upper': bound,
                            'rows': cumulative,
                        }
                    ),
                    flush=True,
                )
            except Exception:
                logger.warning('event=queue_flow_export_failed')
                break


def _schedule_flush_locked() -> None:
    global _timer
    if _timer is None:
        timer = Timer(_flush_seconds(), _flush)
        timer.daemon = True
        timer.start()
        _timer = timer


def _flush_seconds() -> float:
    # Keep it under the readers' 10m offset, or a flush lands after the window closes.
    return float(os.getenv('QUEUE_FLOW_FLUSH_SECONDS', '300'))


def _log_export() -> bool:
    return bool(os.getenv('K_SERVICE') or os.getenv('CLOUD_RUN_JOB') or os.getenv('QUEUE_FLOW_LOG_EXPORT') == 'true')


def observe_drain_age(queue: str, accepted_at: object, disposition: str) -> None:
    """One observation per committed row with an immutable, trusted seconds clock."""
    try:
        if not _enabled() or accepted_at is None:
            return
        if queue not in QUEUES or disposition not in DRAIN_DISPOSITIONS:
            raise ValueError('invalid label')
        if isinstance(accepted_at, datetime):
            if accepted_at.utcoffset() is None:
                return
            accepted_at = accepted_at.timestamp()
        if not isinstance(accepted_at, (int, float)) or isinstance(accepted_at, bool):
            return
        age = epoch_time() - accepted_at
        if accepted_at <= 0 or not math.isfinite(age) or age < 0:
            return
        if _log_export():
            with _lock:
                key = (queue, disposition)
                bins = _age_bins.get(key)
                if bins is None:
                    bins = _age_bins[key] = [0] * len(_BOUND_LABELS)
                bins[bisect_left(DRAIN_AGE_BUCKETS, age)] += 1
                _schedule_flush_locked()
        else:
            DRAIN_AGE.labels(queue, disposition).observe(age)
    except Exception:
        logger.warning('event=queue_flow_drain_age_dropped')


atexit.register(_flush)


def record_queue_rows(
    queue: str, event: str, count: int = 1, *, accepted_at: object = None, disposition: str = 'done'
) -> None:
    try:
        if not _enabled():
            return
        if queue not in QUEUES or event not in EVENTS or type(count) is not int or count < 0:
            raise ValueError('invalid queue transition')
        if _log_export():
            with _lock:
                _pending[(queue, event)] += count
                _schedule_flush_locked()
        else:
            ROWS.labels(queue, event).inc(count)
        if count == 1 and accepted_at is not None and event in ('done', 'released'):
            observe_drain_age(queue, accepted_at, disposition)
    except Exception:
        # An invalid argument may contain a user identifier. Never log it.
        logger.warning('event=queue_flow_metric_dropped')


def publish_hold_reviews() -> None:
    if _enabled():
        for hold in HOLDS:
            if hold.review_by is not None:
                deadline = datetime.combine(hold.review_by, time.min, tzinfo=timezone.utc)
                REVIEW_BY.labels(hold.name, hold.owner).set(deadline.timestamp())
