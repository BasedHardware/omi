"""Process capacity for record admission; never part of a job's policy snapshot."""

import os
from datetime import datetime
import math

from config.batch_pipeline import Priority, FRESH_CAPTURE_LAG_SECONDS


def record_intake_age_priority_enabled() -> bool:
    return os.getenv('RECORD_INTAKE_AGE_PRIORITY_ENABLED', 'true').strip().lower() not in {'false', 'off', '0'}


def capture_age_priority(age: float) -> Priority:
    """FRESH within the fresh bar, RECENT within a week, else DEEP. Unknown ages never fill the fresh ring."""
    if not math.isfinite(age) or age < 0:
        return Priority.RECENT
    if age <= FRESH_CAPTURE_LAG_SECONDS:
        return Priority.FRESH
    return Priority.RECENT if age <= 604800 else Priority.DEEP


def record_intake_priority(finished_at, now: float) -> Priority:
    """Use the recording's end, so a long recording just ended stays fresh."""
    if not record_intake_age_priority_enabled():
        return Priority.FRESH
    if not isinstance(finished_at, datetime) or finished_at.tzinfo is None:
        return Priority.RECENT  # Unknown clocks must not fill the fresh ring.
    return capture_age_priority(now - finished_at.timestamp())


def _drain_setting(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(1, min(value, maximum))


def record_drain_batch() -> int:
    return _drain_setting('RECORD_DRAIN_BATCH', 100, 500)


def record_drain_concurrency() -> int:
    return _drain_setting('RECORD_DRAIN_CONCURRENCY', 16, 64)


def record_drain_lease_seconds() -> int:
    """How long a selected row stays invisible to other replicas' drain pages."""
    return max(60, _drain_setting('RECORD_DRAIN_LEASE_SECONDS', 900, 3600))


def record_drain_privacy_defer_seconds() -> int:
    """How long a privacy-blocked record_pending row leaves the drain page (privacy ruling faf00e).

    Kill switch: 0 restores the previous behavior (the blocked row stays due and is retried every pass).
    """
    try:
        value = int(os.getenv('RECORD_DRAIN_PRIVACY_DEFER_SECONDS', '900'))
    except ValueError:
        value = 900
    return max(0, min(value, 86400))


# A record_pending row whose capture upload/finalization barrier is still open cannot be
# admitted until its conversation completes and its upload sessions close. Retrying every
# 60 s re-read ~19k such rows per minute (2026-11-07). Young rows keep the fast retry.
BARRIER_RETRY_STEPS = ((600, 60), (86400, 900))
BARRIER_RETRY_MAX_SECONDS = 3600


def record_drain_barrier_backoff_enabled() -> bool:
    """Kill switch: RECORD_DRAIN_BARRIER_BACKOFF=off restores the flat 60 s retry."""
    return os.getenv('RECORD_DRAIN_BARRIER_BACKOFF', 'on').strip().lower() != 'off'


def _retry_delay(steps, maximum: int, age_seconds: float) -> int:
    for limit, delay in steps:
        if age_seconds < limit:
            return delay
    return maximum


def barrier_retry_delay(age_seconds: float) -> int:
    """Retry delay for a barrier-blocked row by its record_pending age."""
    return _retry_delay(BARRIER_RETRY_STEPS, BARRIER_RETRY_MAX_SECONDS, age_seconds)


# A record_pending row whose admission fails for any other reason (missing tail,
# retained capture not durable yet, a staging or attest error) re-lists the
# conversation and re-downloads every pack's custody manifest on each attempt.
# At a flat 60 s that was ~1.1k manifest reads/s fleet-wide (2026-12-03,
# SCA-6215). Young rows keep the fast retry; transient errors on young rows
# are unaffected.
FAILURE_RETRY_STEPS = ((600, 60), (3600, 300), (86400, 900))
FAILURE_RETRY_MAX_SECONDS = 3600


def record_drain_failure_backoff_enabled() -> bool:
    """Kill switch: RECORD_DRAIN_FAILURE_BACKOFF=false/0/off/no restores the flat 60 s retry for failed admissions."""
    from config.refactor_modes import default_on

    return default_on('RECORD_DRAIN_FAILURE_BACKOFF')


def failure_retry_delay(age_seconds: float) -> int:
    """Retry delay for a row whose admission failed, by its record_pending age."""
    return _retry_delay(FAILURE_RETRY_STEPS, FAILURE_RETRY_MAX_SECONDS, age_seconds)


def record_drain_idle_without_progress_enabled() -> bool:
    """A full page that admitted nothing keeps the idle wait instead of rescanning at once.

    Kill switch: RECORD_DRAIN_IDLE_WITHOUT_PROGRESS=off restores "every full page runs again".
    """
    return os.getenv('RECORD_DRAIN_IDLE_WITHOUT_PROGRESS', 'on').strip().lower() != 'off'
