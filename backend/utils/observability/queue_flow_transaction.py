"""Publish queue deltas after a Firestore transaction commits, discarding failed attempts."""

from collections import Counter
from contextlib import suppress
from contextvars import ContextVar
from functools import wraps
from typing import Any

from prometheus_client import Counter as MetricCounter

from utils.observability.queue_flow import observe_drain_age, record_queue_rows

_attempt: ContextVar[
    tuple[Any, Counter[tuple[str, str]], list[tuple[str, object, str]], list[MetricCounter]] | None
] = ContextVar('queue_flow_transaction_attempt', default=None)


def stage_queue_rows(
    transaction: Any, queue: str, event: str, count: int = 1, *, accepted_at: object = None, disposition: str = 'done'
) -> None:
    """Register an outcome on the transaction owning this attempt."""
    current = _attempt.get()
    if current is not None and current[0] is transaction and count > 0:
        current[1][queue, event] += count
        if count == 1 and accepted_at is not None and event in ('done', 'released'):
            current[2].append((queue, accepted_at, disposition))


def stage_counter(transaction: Any, counter: MetricCounter) -> None:
    """Increment only if this attempt commits."""
    current = _attempt.get()
    if current is not None and current[0] is transaction:
        current[3].append(counter)


def track_queue_transaction(transactional):
    """Wrap the SDK's transactional decorator (including injected test implementations)."""

    def decorate(operation):
        @wraps(operation)
        def run(transaction, *args, **kwargs):
            rows: Counter[tuple[str, str]] = Counter()

            counters: list[MetricCounter] = []
            ages: list[tuple[str, object, str]] = []

            @wraps(operation)
            def attempt(tx, *inner_args, **inner_kwargs):
                rows.clear()
                ages.clear()
                counters.clear()
                token = _attempt.set((tx, rows, ages, counters))
                try:
                    return operation(tx, *inner_args, **inner_kwargs)
                finally:
                    _attempt.reset(token)

            result = transactional(attempt)(transaction, *args, **kwargs)
            for (queue, event), count in rows.items():
                record_queue_rows(queue, event, count)
            for queue, accepted_at, disposition in ages:
                observe_drain_age(queue, accepted_at, disposition)
            for counter in counters:
                with suppress(Exception):
                    counter.inc()
            return result

        # SDK callers that invoke the raw body own the enclosing commit.
        setattr(run, 'to_wrap', operation)
        return run

    return decorate
