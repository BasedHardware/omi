"""Explicit partial-record contract; complete seals retain their existing proof."""

import os

WAIT_SECONDS = 1800
MAX_SOURCES = 8192
MAX_UNITS = 8192
UNIT_SECONDS = 300
UNIT_REFERENCES = 256
PAGE_UNITS = 128
INVENTORY_POLL_SECONDS = 3600
INVENTORY_IDLE_SECONDS = 24 * 3600
RECEIPT_RENEW_SECONDS = 14 * 24 * 3600
DEFAULT_NEXT_PAGE_DAILY_UNITS = 20 * PAGE_UNITS
REASONS = frozenset({'tail_lagging', 'budget_limit', 'tail_lost_or_unproven'})


def enabled():
    return os.getenv('RECORD_AUDIO_PARTIAL_ENABLED', 'true').strip().lower() != 'false'


def next_page_daily_units():
    """Units per UTC day, for everyone together, admitted behind a page with open units. 0 keeps pages strictly serial."""
    try:
        return max(0, int(os.getenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '') or DEFAULT_NEXT_PAGE_DAILY_UNITS))
    except ValueError:
        return DEFAULT_NEXT_PAGE_DAILY_UNITS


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
