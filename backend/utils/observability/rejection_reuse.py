"""Request-local attribution of L1 dispatches after rejection examples were filtered."""

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field

from prometheus_client import Counter

from utils.metric_collectors import reuse_or_create

_CALLS = reuse_or_create(
    Counter,
    'omi_memory_l1_filtered_example_calls_total',
    'L1 dispatches after a checkpoint miss with filtered examples, before provider retries.',
    ['attribution'],
)
for _reason in ('confirmed', 'unknown_cache'):
    _CALLS.labels(_reason)


@dataclass
class RejectionImpact:
    # For a local checkpoint comparison only. Never cache or send the unfiltered tuple.
    previous: tuple[str, ...] | None = field(default=None, repr=False)
    cache_already_filtered: bool = False
    reason: str | None = None

    def on_dispatch(self, guard: Callable[[], None] | None) -> Callable[[], None] | None:
        reason = self.reason
        if reason is None:
            return guard

        def check() -> None:
            if guard is not None:
                guard()
            with suppress(Exception):
                _CALLS.labels(reason).inc()

        return check
