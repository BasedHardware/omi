"""Socket-side telemetry for the listen conversation epoch (SCA-6366).

Closed label sets only; never uid or conversation identifiers. Writer-side
bump and commit-time metrics live in ``database.conversation_epoch``.
"""

from __future__ import annotations

from prometheus_client import Counter, Histogram

# Why the socket read (``on``) or would have read (``shadow``) the row this iteration.
REREAD_REASONS = (
    'bind',
    'epoch',
    'reset',
    'missing',
    'pending',
    'error',
    'degraded',
    'fallback',
    'confirm',
)
SHADOW_OUTCOMES = (
    'signalled',
    'missed',
    'spurious',
    'redis_error',
    'key_missing',
    'nonce_reset',
    'degraded',
    'fallback_only',
)
SHADOW_FIELDS = ('exists', 'status', 'producer', 'closed_flags', 'calendar', 'none')
DETECT_VIA = ('epoch', 'pending', 'fallback', 'reset', 'missing', 'error', 'degraded')

LISTEN_EPOCH_REREAD_TOTAL = Counter(
    'omi_listen_epoch_reread_total',
    'Listen lifecycle row reads by epoch mode and reason (shadow counts the reads serve would make)',
    ['mode', 'reason'],
)
LISTEN_EPOCH_SHADOW_TOTAL = Counter(
    'omi_listen_epoch_shadow_total',
    'shadow: the epoch decision against the authoritative 5 s poll; on: row changes a full read found, by trigger',
    ['outcome', 'field'],
)
LISTEN_EPOCH_DETECT_DELAY_SECONDS = Histogram(
    'omi_listen_epoch_detect_delay_seconds',
    'Simulated serve detection time minus the poll detection time, per real row change',
    ['via'],
    buckets=(0, 5, 10, 15, 20, 25, 30, 35, 45, 60, 120),
)


def bounded_reread_reason(reason: str) -> str:
    return reason if reason in REREAD_REASONS else 'other'


def bounded_shadow_outcome(outcome: str) -> str:
    return outcome if outcome in SHADOW_OUTCOMES else 'other'


def record_reread(mode: str, reason: str) -> None:
    if reason in REREAD_REASONS:
        LISTEN_EPOCH_REREAD_TOTAL.labels(mode=mode, reason=bounded_reread_reason(reason)).inc()


def record_shadow(outcome: str, field: str = 'none') -> None:
    if outcome in SHADOW_OUTCOMES and field in SHADOW_FIELDS:
        LISTEN_EPOCH_SHADOW_TOTAL.labels(outcome=bounded_shadow_outcome(outcome), field=field).inc()


def record_detect_delay(via: str, seconds: float) -> None:
    if via in DETECT_VIA:
        LISTEN_EPOCH_DETECT_DELAY_SECONDS.labels(via=via).observe(max(0.0, seconds))
