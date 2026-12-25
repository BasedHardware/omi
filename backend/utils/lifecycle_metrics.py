"""Bounded, content-free lifecycle observations; failures never advance freshness."""

import logging
import math
import threading
from collections.abc import Callable
from datetime import datetime, timezone

from prometheus_client import Gauge, REGISTRY

DEFAULT_REFRESH_SECONDS = 300
PAGE_LIMIT = 1000
COHORT_SECONDS = 86400
# A rolling 24h window alone includes known 8-24h incident stock.
COHORT_START = datetime(2026, 11, 4, 9, 27, tzinfo=timezone.utc).timestamp()


def seconds(value):
    if isinstance(value, datetime):
        value = value.timestamp()
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('finite lifecycle clock required')
    return float(value)


class PhaseMetrics:
    """One bounded source, serialized across its supervised refresh callers.

    Count is a lower bound when truncated. Age is only for entries in the
    configured recent cohort; it never includes historical stock.
    """

    def __init__(
        self,
        prefix,
        labels,
        *,
        registry=REGISTRY,
        gauge_factory: Callable[..., Gauge] = Gauge,
        refresh_seconds: float = DEFAULT_REFRESH_SECONDS,
    ):
        self.age = gauge_factory(
            prefix + '_new_oldest_age_seconds', 'Oldest recent-cohort state entry age', labels, registry=registry
        )
        self.count = gauge_factory(
            prefix + '_count', 'Bounded stock count; lower bound when truncated', labels, registry=registry
        )
        self.truncated = gauge_factory(
            prefix + '_scan_truncated', 'Bound reached or a lifecycle clock is unknown', labels, registry=registry
        )
        self.observed = gauge_factory(
            prefix + '_observed_at_seconds', 'Last successful lifecycle observation', registry=registry
        )
        self._stage = prefix
        self._refresh_seconds = refresh_seconds
        self._lock = threading.Lock()
        self._due = 0.0

    def reset(self):
        with self._lock:
            for gauge in (self.age, self.count, self.truncated):
                gauge.clear()
            self.observed.set(0)
            self._due = 0.0

    def refresh(self, now, sample):
        if not self._lock.acquire(blocking=False):
            return
        try:
            if now < self._due:
                return
            self._due = now + self._refresh_seconds
            try:
                rows = sample()
            except Exception as error:
                if isinstance(error, AttributeError):
                    attribute = getattr(error, 'name', None)
                    if not isinstance(attribute, str) or not attribute.isascii() or not attribute.isidentifier():
                        attribute = 'unknown'
                    attribute = attribute[:64]
                    logging.getLogger(__name__).warning(
                        'event=lifecycle_sample outcome=unavailable stage=%s exception_type=%s missing_attribute=%s',
                        self._stage,
                        type(error).__name__,
                        attribute,
                    )
                else:
                    logging.getLogger(__name__).warning(
                        'event=lifecycle_sample outcome=unavailable stage=%s exception_type=%s',
                        self._stage,
                        type(error).__name__,
                    )
                return
            for label, (age, count, truncated) in rows.items():
                self.age.labels(label).set(age)
                self.count.labels(label).set(count)
                self.truncated.labels(label).set(int(truncated))
            self.observed.set(now)
        finally:
            self._lock.release()


def cohort_age(rows, field, now, lookback=COHORT_SECONDS):
    clocks = [seconds(row[field]) for row in rows]
    return max((now - clock for clock in clocks if now - lookback <= clock <= now), default=0)
