"""Explicit partial-record contract; complete seals retain their existing proof."""

import os

WAIT_SECONDS = 1800
MAX_SOURCES = 8192
MAX_UNITS = 8192
UNIT_SECONDS = 300
UNIT_REFERENCES = 256
PAGE_UNITS = 128
INVENTORY_POLL_SECONDS = 3600
# Allow scheduler jitter after the hourly check is due, but never bridge a whole missed poll.
MINUTES_PROOF_LIMIT = 2 * INVENTORY_POLL_SECONDS
INVENTORY_IDLE_SECONDS = 24 * 3600
RECEIPT_RENEW_SECONDS = 14 * 24 * 3600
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


def minutes_unbroken(mark, now):
    mark = mark or {}
    proven = mark.get('proven_at')
    if proven is None or not mark.get('generation') or mark.get('since') is None:
        return False
    return mark['since'] <= proven == mark.get('checked_at') and 0 <= now - proven < MINUTES_PROOF_LIMIT


def rearmed_run(run, now):
    """The run after a wake: list the stored audio again.

    A page of an unfinished run may already be recognized but not yet covered. Planning again now would recognize and
    bill its audio twice, so the run goes on and lists again when it is done.
    """
    run = {key: value for key, value in run.items() if key != 'retired_at'}
    if (run.get('minutes') or {}).get('generation') and not minutes_unbroken(run['minutes'], now):
        run.pop('minutes', None)
    if run.get('complete') is False:
        return {**run, 'rescan_pending': True}
    return {**run, 'next_inventory_at': now, 'inventory_changed_at': now, 'complete': True, 'fingerprint': ''}


def repair_due(row, now):
    """Age permits fresh proof, never removal of a partial custody barrier."""
    from datetime import datetime

    mark = row.get('record_audio_partial') or {}
    stamp = mark.get('repair_attempted_at') or mark.get('finished_partial_at') or mark.get('finished_at')
    return bool(
        isinstance(stamp, datetime) and stamp.tzinfo is not None and now - stamp.timestamp() >= INVENTORY_POLL_SECONDS
    )


def receipt_expiring(ledger, now):
    """Whether a page's content ledger is close enough to its expiry to be renewed."""
    from datetime import datetime

    expires = ledger.get('expires_at')
    return isinstance(expires, datetime) and expires.timestamp() - now < RECEIPT_RENEW_SECONDS
