"""Closed-capture-month policy shared by the controller and worker."""

from datetime import datetime, timezone
import math
import os

from config.policy.kill_switches import kill_switch

RELEASE_PAGE = 25
READY_TARGET = 5000
PROMOTE_AGE = 45 * 86400


def rollover_enabled() -> bool:
    return kill_switch('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', log=False)


def enabled() -> bool:
    return rollover_enabled() and kill_switch('BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED', log=False)


def capture_cutoff(now: float) -> float:
    return (
        datetime.fromtimestamp(now - 600, timezone.utc)
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )


def capture_period(capture_at: float) -> str:
    return datetime.fromtimestamp(capture_at, timezone.utc).strftime('%Y-%m')


def trustworthy_capture(job, now):
    if 'invalid_capture_at' in job:
        return None  # A scheduling surrogate never becomes a capture clock on replay.
    value = job.get('capture_at')
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 < value <= now:
        return None
    return value


def promotion_reason(job, now):
    from utils.batch_pipeline.input_retention import invalid_staged_clock, staged_enqueue

    if (job.get('idle_backlog') or {}).get('invalid_clocks'):
        return 'invalid_clocks'
    staged = staged_enqueue(job)
    capture = trustworthy_capture(job, now)
    if invalid_staged_clock(job):
        if capture is None:
            return 'invalid_clocks'
        if capture >= capture_cutoff(now):
            return 'waiting_for_month'
        return 'capture_age' if capture <= now - PROMOTE_AGE else None
    if staged is not None and staged <= now - PROMOTE_AGE:
        return 'day_45'
    return None


def llm_mode() -> str:
    value = os.getenv('BATCH_IDLE_BACKLOG_LLM_MODE', 'title_emoji_full_on_open')
    if value in {'deterministic', 'title_emoji', 'title_emoji_full_on_open', 'full'}:
        return value
    from utils.observability.fallback import record_fallback

    record_fallback(
        component='sync_dispatch',
        from_mode='invalid_idle_llm_mode',
        to_mode='deterministic',
        reason='other',
        outcome='degraded',
    )
    return 'deterministic'


def stamp_idle_contributor(incoming, job, clock):
    marker = (job or {}).get('idle_backlog')
    if marker:
        incoming['_batch_idle_marker'] = dict(
            mode=llm_mode(), period=marker['period'], opened_at=None, projected_at=clock()
        )
