"""Aggregate the canonical search page check, once per attempt and without caller labels."""

from contextlib import suppress
from time import monotonic
from typing import TypeVar

from prometheus_client import Counter, Histogram

from database.conversation_markers import MarkerReads
from database.conversation_sources import visible_records
from utils.metric_collectors import reuse_or_create

T = TypeVar('T')
_EVENTS = reuse_or_create(
    Counter, 'omi_memory_search_visibility_events_total', 'Canonical search page checks and results', ['measure']
)
_SECONDS = reuse_or_create(
    Histogram,
    'omi_memory_search_visibility_seconds',
    'Time checking canonical search sources',
    [],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1, 2, 4),
)


def visible_search_records(uid: str, rows: list[T], *, client, budget=None) -> list[T]:
    reads = MarkerReads()
    start = monotonic()
    visible = None
    try:
        visible = visible_records(uid, rows, client=client, budget=budget, reads=reads)
        return visible
    finally:
        # Never treat a failed check as an empty result, or alter the exception.
        with suppress(Exception):
            _SECONDS.observe(monotonic() - start)
            _EVENTS.labels('reads').inc(reads.completed)
            if visible is None:
                _EVENTS.labels('failed').inc()
            else:
                _EVENTS.labels('checked').inc()
                _EVENTS.labels('before').inc(len(rows))
                _EVENTS.labels('after').inc(len(visible))
                _EVENTS.labels('emptied').inc(int(bool(rows) and not visible))
