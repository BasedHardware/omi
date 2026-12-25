"""Explicit partial-record contract; complete seals retain their existing proof."""

import os

from config.record_drain import TAIL_REFUSAL_REUSE_MIN_REFUSALS

WAIT_SECONDS = 1800
SEALED_TAIL_MAX_AGE_SECONDS = 7 * 24 * 3600
MAX_SOURCES = 8192
MAX_UNITS = 8192
UNIT_SECONDS = 300
UNIT_REFERENCES = 256
PAGE_UNITS = 128
INVENTORY_POLL_SECONDS = 3600
INVENTORY_IDLE_SECONDS = 24 * 3600
REASONS = frozenset({'tail_lagging', 'budget_limit', 'tail_lost_or_unproven'})


def enabled():
    return os.getenv('RECORD_AUDIO_PARTIAL_ENABLED', 'true').strip().lower() != 'false'


def partial_barrier(row):
    mark = row.get('record_audio_partial')
    return bool(
        isinstance(mark, dict)
        and type(mark.get('version')) is int
        and mark.get('version') == 1
        and mark.get('reason') in REASONS
        and mark.get('upload_revision') == row.get('record_upload_revision')
        and mark.get('finished_at') == row.get('finished_at')
    )


def sealed_short_tail(row, job, now):
    """A recent sealed recording that admission keeps refusing because its stored audio ends before the finish.

    The count covers one unchanged listing, so no later audio or finish arrived. A Go claim owns the
    recording's text and is never replaced here. Recordings that finished more than a week ago stay as they
    are, so that deploying this does not transcribe every old one at once.
    """
    from datetime import datetime

    refusals, finish = job.get('record_tail_refusals'), row.get('finished_at')
    return (
        isinstance(finish, datetime)
        and finish.tzinfo is not None
        and now - finish.timestamp() <= SEALED_TAIL_MAX_AGE_SECONDS
        and job.get('state') == 'record_pending'
        and type(refusals) is int
        and refusals >= TAIL_REFUSAL_REUSE_MIN_REFUSALS
        and not (job.get('go_native_record') or {}).keys() - {'lookup'}
    )


def repair_due(row, now):
    """Age permits fresh proof, never removal of a partial custody barrier."""
    from datetime import datetime

    mark = row.get('record_audio_partial') or {}
    stamp = mark.get('repair_attempted_at') or mark.get('finished_partial_at') or mark.get('finished_at')
    return bool(
        isinstance(stamp, datetime) and stamp.tzinfo is not None and now - stamp.timestamp() >= INVENTORY_POLL_SECONDS
    )
