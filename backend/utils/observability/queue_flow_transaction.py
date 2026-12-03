"""Publish queue deltas after a Firestore transaction commits, discarding failed attempts."""

from collections import Counter
from contextvars import ContextVar
from functools import wraps
from typing import Any

from utils.observability.queue_flow import record_queue_rows

_attempt: ContextVar[tuple[Any, Counter[tuple[str, str]]] | None] = ContextVar(
    'queue_flow_transaction_attempt', default=None
)


def stage_queue_rows(transaction: Any, queue: str, event: str, count: int = 1) -> None:
    """Register an outcome on the transaction owning this attempt."""
    current = _attempt.get()
    if current is not None and current[0] is transaction and count > 0:
        current[1][queue, event] += count


def track_queue_transaction(transactional):
    """Wrap the SDK's transactional decorator (including injected test implementations)."""

    def decorate(operation):
        @wraps(operation)
        def run(transaction, *args, **kwargs):
            rows: Counter[tuple[str, str]] = Counter()

            @wraps(operation)
            def attempt(tx, *inner_args, **inner_kwargs):
                rows.clear()
                token = _attempt.set((tx, rows))
                try:
                    return operation(tx, *inner_args, **inner_kwargs)
                finally:
                    _attempt.reset(token)

            result = transactional(attempt)(transaction, *args, **kwargs)
            for (queue, event), count in rows.items():
                record_queue_rows(queue, event, count)
            return result

        # SDK callers that invoke the raw body own the enclosing commit.
        setattr(run, 'to_wrap', operation)
        return run

    return decorate
