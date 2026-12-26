"""Count transcript fragments once per configured destination, independently of read retries."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from prometheus_client import Counter

_fragments = Counter(
    'omi_live_transcript_fragments_total',
    'Transcript segments by final destination outcome.',
    ['destination', 'outcome'],
)


@dataclass
class _Delivery:
    outcome: str = 'failed'


_current: ContextVar[_Delivery | None] = ContextVar('live_delivery', default=None)


def outcome(value: str):
    # run_blocking carries the context to the read worker. A successful HTTP
    # response stays delivered even when its follow-up notification is skipped.
    delivery = _current.get()
    if delivery is not None and delivery.outcome != 'delivered':
        delivery.outcome = value


def record(destination: str, count: int, result: str):
    if count:
        _fragments.labels(destination, result).inc(count)


@contextmanager
def observe():
    delivery = _Delivery()
    token = _current.set(delivery)
    try:
        yield delivery
    finally:
        _current.reset(token)


@contextmanager
def fragments(destination: str, count: int):
    with observe() as delivery:
        try:
            yield
        finally:
            record(destination, count, delivery.outcome)
