"""Provider-attempt telemetry for Integration's long Finish path."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from math import isfinite

from prometheus_client import Counter, Gauge

READY = Gauge(
    'omi_conversations_v3_fast_finish_scrape_ready',
    'Long Finish metrics registered on this application target',
    ['app_revision'],
)
AUDIO = Counter(
    'omi_conversations_v3_fast_finish_provider_audio_seconds',
    'Long Finish audio at provider boundaries, classified by billing evidence',
    ['provider', 'attempt', 'billing'],
)

_attempt: ContextVar[str | None] = ContextVar('long_finish_provider_attempt', default=None)


def register():
    if os.getenv('K_SERVICE') != 'backend-integration':
        return
    READY.labels(os.getenv('K_REVISION') or 'unknown').set(1)
    for provider, billing_states in (
        ('modulate', ('billable', 'unknown')),
        ('soniox', ('billable', 'unknown')),
        ('parakeet', ('self_hosted',)),
    ):
        for attempt in ('initial', 'retry', 'fallback', 'probe'):
            for billing in billing_states:
                AUDIO.labels(provider, attempt, billing)


@contextmanager
def attempt_scope(attempt: str | None):
    token = _attempt.set(attempt if os.getenv('K_SERVICE') == 'backend-integration' else None)
    try:
        yield
    finally:
        _attempt.reset(token)


@contextmanager
def fallback_scope():
    token = _attempt.set('fallback' if _attempt.get() is not None else None)
    try:
        yield
    finally:
        _attempt.reset(token)


def observe(provider: str, seconds: float, billing: str, *, fallback: bool = False):
    attempt = _attempt.get()
    if attempt is not None and isfinite(seconds) and seconds > 0:
        AUDIO.labels(provider, 'fallback' if fallback else attempt, billing).inc(seconds)
