"""Bounded exact-source counters and live kill switch; no CPU intake imports."""

import threading

from prometheus_client import Counter
from config.batch_pipeline_source_reuse import enabled as enabled

EVENTS = Counter('omi_batch_pipeline_source_reuse_total', 'Observed exact-source reuse decisions', ['event'])
SECONDS = Counter(
    'omi_batch_pipeline_source_reuse_seconds_total', 'Observed source input seconds, not GPU wall time', ['event']
)


def observe(event: str, seconds: float = 0.0) -> None:
    if event not in {
        'reused',
        # A racer with no transcript aliased a no_recoverable_speech canonical (#28140).
        'empty_alias',
        'avoided_asr_input',
        'alias_wait',
        'alias_refusal',
        'uncovered_tail',
        'duplicate_projection_refusal',
        'custody_failure',
        'fallback',
    }:
        raise ValueError('closed source reuse event required')
    EVENTS.labels(event).inc()
    if seconds > 0:
        SECONDS.labels(event).inc(seconds)


# Source rows a walk has just found not ready while a duplicate unit waited on them (``alias_wait``):
# source row -> owner. Written by the walk's worker thread, taken by ``followup_push`` on the event
# loop. A hint held in memory: past the bound a note is dropped and the sweep finds the row as before.
WAIT_ROWS = 4096
_waits: dict[str, str] = {}
_waits_lock = threading.Lock()


def note_wait(owner_id, source_row) -> bool:
    """A duplicate of ``owner_id`` waits on ``source_row``. False when the note was not kept."""
    if not isinstance(owner_id, str) or not isinstance(source_row, str) or not owner_id or not source_row:
        return False
    with _waits_lock:
        if source_row not in _waits and len(_waits) >= WAIT_ROWS:
            return False
        _waits[source_row] = owner_id
    return True


def has_waits() -> bool:
    return bool(_waits)


def take_waits() -> dict[str, str]:
    global _waits
    with _waits_lock:
        waits, _waits = _waits, {}
    return waits
