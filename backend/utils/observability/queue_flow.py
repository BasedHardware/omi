"""Best-effort, bounded row accounting. Call after the durable operation commits."""

import atexit
from collections import Counter as Counts
from datetime import datetime, time, timezone
import json
import logging
import os
from threading import Lock, Timer

from prometheus_client import Counter, Gauge

from config.queue_flow import EVENTS, HOLDS, QUEUES

logger = logging.getLogger(__name__)
ROWS = Counter('omi_queue_rows_total', 'Durable queue row transitions and unproductive visits', ['queue', 'event'])
REVIEW_BY = Gauge('omi_queue_hold_review_by_seconds', 'UTC deadline for an owner to review a hold', ['hold', 'owner'])

# Cloud Run and short-lived jobs need a push surface. One bounded delta per
# touched label pair per minute; no logging, network or Firestore IO per row.
_pending: Counts[tuple[str, str]] = Counts()
_lock = Lock()
_timer: Timer | None = None


def _enabled() -> bool:
    return os.getenv('QUEUE_FLOW_METRICS_ENABLED', 'true').lower() not in {'0', 'false', 'off', 'no'}


def _flush() -> None:
    global _timer
    with _lock:
        batch = _pending.copy()
        _pending.clear()
        _timer = None
    for (queue, event), count in batch.items():
        try:
            print(json.dumps({'metric': 'omi_queue_rows', 'queue': queue, 'event': event, 'rows': count}), flush=True)
        except Exception:
            logger.warning('event=queue_flow_export_failed', exc_info=False)


def _buffer(queue: str, event: str, count: int) -> None:
    global _timer
    with _lock:
        _pending[(queue, event)] += count
        if _timer is None:
            timer = Timer(60, _flush)
            timer.daemon = True
            timer.start()
            _timer = timer


atexit.register(_flush)


def record_queue_rows(queue: str, event: str, count: int = 1) -> None:
    try:
        if not _enabled():
            return
        if queue not in QUEUES or event not in EVENTS or type(count) is not int or count < 0:
            raise ValueError('invalid queue transition')
        if os.getenv('K_SERVICE') or os.getenv('CLOUD_RUN_JOB') or os.getenv('QUEUE_FLOW_LOG_EXPORT') == 'true':
            _buffer(queue, event, count)
        else:
            ROWS.labels(queue, event).inc(count)
    except Exception:
        # An invalid argument may contain a user identifier. Never log it.
        logger.warning('event=queue_flow_metric_dropped')


def publish_hold_reviews() -> None:
    if _enabled():
        for hold in HOLDS:
            if hold.review_by is not None:
                deadline = datetime.combine(hold.review_by, time.min, tzinfo=timezone.utc)
                REVIEW_BY.labels(hold.name, hold.owner).set(deadline.timestamp())
