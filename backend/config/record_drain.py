"""Process capacity for record admission; never part of a job's policy snapshot."""

import os
from datetime import datetime
import math

from config.batch_pipeline import Priority, FRESH_CAPTURE_LAG_SECONDS
from config.record_latency import recent_record_end
from config.refactor_modes import default_on


def record_intake_age_priority_enabled() -> bool:
    return os.getenv('RECORD_INTAKE_AGE_PRIORITY_ENABLED', 'true').strip().lower() not in {'false', 'off', '0'}


def record_intake_extended_fresh_enabled() -> bool:
    return default_on('RECORD_INTAKE_EXTENDED_FRESH_ENABLED')


def capture_age_priority(age: float) -> Priority:
    """FRESH within the fresh bar, RECENT within a week, else DEEP. Unknown ages never fill the fresh ring."""
    if not math.isfinite(age) or age < 0:
        return Priority.RECENT
    if age <= FRESH_CAPTURE_LAG_SECONDS:
        return Priority.FRESH
    return Priority.RECENT if age <= 604800 else Priority.DEEP


def record_intake_priority(finished_at, now: float, *, gpu: bool = False) -> Priority:
    """Use the recording's end, so a long recording just ended stays fresh."""
    if not record_intake_age_priority_enabled():
        return Priority.FRESH
    if not isinstance(finished_at, datetime) or finished_at.tzinfo is None:
        return Priority.RECENT  # Unknown clocks must not fill the fresh ring.
    if gpu and record_intake_extended_fresh_enabled() and recent_record_end(finished_at, now):
        return Priority.FRESH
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
    """How long a privacy-blocked row leaves a bounded scan through a fence-exempt defer (privacy ruling faf00e).

    One window for both such defers: a record_pending row off the drain page, and an overflow-stamped
    ready row out of the overflow pump's scan (#27881). Kill switch: 0 restores the previous behavior
    for both (the blocked row stays due and is retried every pass).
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


# Admission refusals that a 60 s retry cannot clear: the audio is not durable
# yet (late tail or finish), or the retained capture is deterministically
# refused. Each attempt re-lists the conversation and re-downloads every pack's
# custody manifest; at a flat 60 s a stuck backlog re-read ~1.1k manifests/s
# fleet-wide (2026-12-03, SCA-6215). Transient store, staging, attest and
# partial-continuation failures keep the 60 s retry. The ceiling bounds both a
# late tail that lands without a seal wake and the residual defer after the
# kill switch is turned off to 15 minutes.
# Serving off (SCA-7495): the drain only resumes or routes to Go; a row Go cannot
# take stays record_pending until serving returns, so it backs off like a refusal.
PYTHON_SERVING_OFF = 'python batch serving off'
# Strict admission listing (raw_audio_read): an uncovered raw pack is unreadable.
# A custody manifest can still land after the media, so both back off by age.
RAW_CAPTURE_NO_MANIFEST = 'raw capture has no unique custody manifest'
UNCOVERED_RAW_INVALID = 'uncovered raw capture is invalid'
# The recording can do without its unreadable pack once nothing has changed for a while (record_raw_gaps).
RAW_GAP_NOT_SETTLED = 'unreadable raw capture not settled yet'
FAILURE_BACKOFF_REASONS = frozenset(
    {
        PYTHON_SERVING_OFF,
        RAW_CAPTURE_NO_MANIFEST,
        UNCOVERED_RAW_INVALID,
        RAW_GAP_NOT_SETTLED,
        'retained capture not durable yet',
        'retained capture tail not durable yet',
        'retained capture finish missing',
        'retained capture unit budget exceeded',
        'retained capture reference budget exceeded',
        'retained audio source exceeds size budget',
        'invalid retained audio size',
        'retained capture checksum mismatch',
        'invalid encrypted audio frame',
        'truncated encrypted audio length',
        'conflicting retained audio overlap',
        'retained source has no aligned audio',
        'unit has no capture end',
    }
)
# Not-ready reasons can clear on their own (serving returns, the tail lands);
# every other backoff reason is a deterministic refusal of the retained capture
# and is dead-lettered instead of retried every 15 minutes forever.
TRANSIENT_RECORD_ADMISSION_BACKOFF = frozenset(
    {
        PYTHON_SERVING_OFF,
        RAW_CAPTURE_NO_MANIFEST,
        UNCOVERED_RAW_INVALID,
        RAW_GAP_NOT_SETTLED,
        'retained capture not durable yet',
        'retained capture tail not durable yet',
        'retained capture finish missing',
    }
)
DETERMINISTIC_RECORD_ADMISSION_REFUSALS = FAILURE_BACKOFF_REASONS - TRANSIENT_RECORD_ADMISSION_BACKOFF
# A custody manifest lands with its media; one still missing a day after the
# row was queued will not arrive, so the strict raw refusals turn deterministic.
RAW_REFUSAL_GRACE_SECONDS = 86400
AGED_RECORD_ADMISSION_REFUSALS = frozenset({RAW_CAPTURE_NO_MANIFEST, UNCOVERED_RAW_INVALID})


def deterministic_record_admission_refusal(message: str, age_seconds: float) -> bool:
    """A refusal the same retained capture repeats forever: dead-letter it."""
    return message in DETERMINISTIC_RECORD_ADMISSION_REFUSALS or (
        message in AGED_RECORD_ADMISSION_REFUSALS and age_seconds >= RAW_REFUSAL_GRACE_SECONDS
    )


FAILURE_RETRY_STEPS = ((600, 60), (3600, 300))
FAILURE_RETRY_MAX_SECONDS = 900


def failure_backs_off(error: BaseException) -> bool:
    """Only a ValueError whose exact text is a not-ready or deterministic refusal."""
    return type(error) is ValueError and str(error) in FAILURE_BACKOFF_REASONS


def record_drain_failure_backoff_enabled() -> bool:
    """Kill switch: RECORD_DRAIN_FAILURE_BACKOFF=false/0/off/no restores the flat 60 s retry for failed admissions."""
    return default_on('RECORD_DRAIN_FAILURE_BACKOFF')


# SCA-6215: the same unchanged listing refusing the same tail this many times in
# a row proves the next walk refuses too, so admission skips its download. Aged
# rows have no seal wake and retried every 15 min, re-reading Coldline audio.
TAIL_NOT_DURABLE = 'retained capture tail not durable yet'
TAIL_REFUSAL_REUSE_MIN_REFUSALS = 3


def record_tail_refusal_reuse_enabled() -> bool:
    """Kill switch: RECORD_TAIL_REFUSAL_REUSE=false/0/off/no restores the full download on every retry."""
    return default_on('RECORD_TAIL_REFUSAL_REUSE')


def failure_retry_delay(age_seconds: float) -> int:
    """Retry delay for a row whose admission failed, by its record_pending age."""
    return _retry_delay(FAILURE_RETRY_STEPS, FAILURE_RETRY_MAX_SECONDS, age_seconds)


# SCA-6215: a strict inventory refusal counts objects against a fixed limit, so
# more audio cannot clear it (769 recordings retried every 15 min, 61k attempts/day,
# 312 manifest GETs each). Young rows keep the fast steps, in case the listing was
# merely racing the upload; after an hour the row retries daily. A seal wake still
# pulls it forward, and the certified retry marker lets a repair wake it at once.
INVENTORY_LIMIT_RETRY_MAX_SECONDS = 86400


def inventory_limit_retry_delay(age_seconds: float) -> int:
    """Retry delay for a row refused by a strict inventory count limit, by its record_pending age."""
    return _retry_delay(FAILURE_RETRY_STEPS, INVENTORY_LIMIT_RETRY_MAX_SECONDS, age_seconds)


# SCA-6215: an operator releases recordings that hit the 4096-object admission limit (long all-day
# captures) one reviewed batch at a time. A released row carries RECORD_INVENTORY_RELEASE_FIELD and
# lists up to INVENTORY_RELEASE_MAX_COUNT objects, at most INVENTORY_RELEASE_CONCURRENCY at once per
# drain pass (an inventory of that size holds tens of MB), at backlog priority. Contract:
# docs/listen_pusher_pipeline/changes/2026-12-22-inventory-limit-release.md.
INVENTORY_LIMIT_MARK_FIELD = 'record_inventory_limited_at'
RECORD_INVENTORY_RELEASE_FIELD = 'record_inventory_release'
INVENTORY_ADMISSION_MAX_COUNT = 4096
INVENTORY_RELEASE_MAX_COUNT = 16384
INVENTORY_RELEASE_CONCURRENCY = 2


def inventory_release_enabled() -> bool:
    """Kill switch: RECORD_INVENTORY_RELEASE=false/0/off/no ignores every release marker (rows list at 4096 again)."""
    return default_on('RECORD_INVENTORY_RELEASE')


def inventory_released(pending) -> bool:
    return isinstance(pending.get(RECORD_INVENTORY_RELEASE_FIELD), dict) and inventory_release_enabled()


def record_drain_idle_without_progress_enabled() -> bool:
    """A full page that admitted nothing keeps the idle wait instead of rescanning at once.

    Kill switch: RECORD_DRAIN_IDLE_WITHOUT_PROGRESS=off restores "every full page runs again".
    """
    return os.getenv('RECORD_DRAIN_IDLE_WITHOUT_PROGRESS', 'on').strip().lower() != 'off'


def record_drain_woken_first_enabled() -> bool:
    """Kill switch: RECORD_DRAIN_WOKEN_FIRST=false/0/off/no restores one shuffled page with no order between rows."""
    return default_on('RECORD_DRAIN_WOKEN_FIRST')
