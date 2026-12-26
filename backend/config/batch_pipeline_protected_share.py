"""Lease urgency only; never changes admission, merge membership or capture clocks."""

import math
import os

from config.refactor_modes import default_off

DEADLINE_SECONDS = 7200.0  # default protected window after capture end
MAX_SINCE_AGE_SECONDS = 7 * 86400.0
MAX_DURATION_SECONDS = 7200.0
READY_OWNER_BUDGET = 16
READY_PAGE_SIZE = 8
RETRY_PAGE_SIZE = 100


def enabled() -> bool:
    return default_off('BATCH_PIPELINE_PROTECTED_SHARE_ENABLED')


def share_percent() -> int:
    try:
        value = int(os.getenv('BATCH_PIPELINE_PROTECTED_SHARE_PERCENT', '25'))
    except ValueError:
        return 25
    return value if 1 <= value <= 100 else 25


def retry_reserve_percent() -> int:
    """Retry discovery keeps at least half of each page for oldest-due rows."""
    return min(share_percent(), 50)


def captured_since(now: float) -> float | None:
    """Optional absolute floor for the protected cohort (SCA-6173).

    ``BATCH_PIPELINE_PROTECTED_CAPTURED_SINCE`` (epoch seconds) also protects every
    capture that ended at or after it, so an incident's whole window outranks stock
    captured before it. Ignored when unset, malformed, in the future or older than
    ``MAX_SINCE_AGE_SECONDS``.
    """
    try:
        value = float(os.getenv('BATCH_PIPELINE_PROTECTED_CAPTURED_SINCE', ''))
    except ValueError:
        return None
    if not math.isfinite(value) or value > now or now - value > MAX_SINCE_AGE_SECONDS:
        return None
    return value


def lower_bound(now: float) -> float:
    """Earliest capture end the protected cohort can contain at ``now``."""
    since = captured_since(now)
    window = now - DEADLINE_SECONDS
    return window if since is None else min(window, since)


def capture_end(job: dict) -> float | None:
    """The original WorkItem clocks are immutable across enqueue/retry/repair.

    Receipt-clock recovery explicitly marks capture_time_trust=untrusted. Old
    rows without that marker retain their original capture clock, never enqueue
    or upload time. Bad/missing clocks fail closed without modifying the row.
    """
    start, duration = job.get('capture_at'), job.get('duration_seconds')
    if job.get('capture_time_trust') is not None:
        return None
    if not isinstance(start, (int, float)) or isinstance(start, bool):
        return None
    if not isinstance(duration, (int, float)) or isinstance(duration, bool):
        return None
    if not math.isfinite(start) or not math.isfinite(duration):
        return None
    if start <= 0 or not 0 < duration <= MAX_DURATION_SECONDS:
        return None
    end = start + duration
    return end if math.isfinite(end) else None


def eligible(job: dict, now: float) -> bool:
    end = capture_end(job)
    decision = job.get('compute_decision')
    return (
        end is not None
        and lower_bound(now) <= end <= now
        and job.get('merge_pending') is True
        and isinstance(decision, dict)
        and decision.get('outcome') in ('unattempted', 'allowed')
        and not job.get('last_policy_hold')
        and job.get('state') in ('ready', 'retry')
        and type(job.get('available_at')) in (int, float)
        and math.isfinite(job['available_at'])
        and job['available_at'] <= now
    )
