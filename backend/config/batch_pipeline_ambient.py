"""Ambient scheduling uses age at admission, never age at retry or publication."""

import math
import os
from datetime import datetime

MAX_LAG_SECONDS = 15 * 60
HEAD_WAIT_SECONDS = 10.0


def idle_only() -> bool:
    return os.getenv('BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED', 'true').strip().lower() != 'false'


def fast_merge() -> bool:
    return os.getenv('BATCH_PIPELINE_AMBIENT_FAST_MERGE_ENABLED', 'true').strip().lower() != 'false'


def seconds(value) -> float | None:
    if isinstance(value, datetime):
        value = value.timestamp()
    if type(value) in (int, float) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def deliberate(row: dict) -> bool:
    return any(
        row.get(field)
        for field in (
            'manual_end',
            'native_manual_end',
            'v3_manual_end',
            'v3_manual_end_requested',
            'v3_end_requested_at',
            'v3_manual_cut_at',
            'v3_native_manual_stop',
            'v3_native_manual_input_revision',
            'v3_finish_requested',
            'deliberate_finish',
            'direct_finish',
        )
    )


def capture_end(job: dict) -> float | None:
    if job.get('capture_time_trust') == 'untrusted' or 'invalid_capture_at' in job:
        return None
    # A long native recording closes once for all its units.
    end = seconds(job.get('record_finished_at'))
    if end is not None:
        return end
    start, duration = seconds(job.get('capture_at')), seconds(job.get('duration_seconds'))
    return start + duration if start and duration else None


def late(job: dict) -> bool:
    end, admitted = capture_end(job), seconds(job.get('enqueued_at'))
    return bool(end and admitted and admitted - end > MAX_LAG_SECONDS and not deliberate(job) and idle_only())


def fresh(end, admitted) -> bool:
    end, admitted = seconds(end), seconds(admitted)
    return end is not None and admitted is not None and 0 <= admitted - end <= MAX_LAG_SECONDS


def fresh_job(job: dict) -> bool:
    return not deliberate(job) and fresh(capture_end(job), job.get('enqueued_at'))


CLOCK = 'batch_ambient_clock'


def stamp_clock(incoming: dict, job: dict | None) -> None:
    if not job or deliberate(job):
        return
    end = capture_end(job)
    admitted = seconds(job.get('enqueued_at'))
    if end and admitted:
        incoming[CLOCK] = {'end': end, 'admitted': admitted}


def source_clock(row: dict) -> dict | None:
    """Only admission clocks. Transcript landing and summary start would censor slow captures."""
    if deliberate(row) or row.get('capture_time_trust') == 'untrusted':
        return None
    clock = row.get(CLOCK)
    if isinstance(clock, dict) and seconds(clock.get('end')) and seconds(clock.get('admitted')):
        return {'end': seconds(clock['end']), 'admitted': seconds(clock['admitted'])}
    end = seconds(row.get('sync_recorded_end_at')) or seconds(row.get('finished_at'))
    admitted = seconds(row.get('go_batch_last_accepted_at')) or seconds(row.get('record_admitted_at'))
    if end and admitted:
        return {'end': end, 'admitted': admitted}
    return None
