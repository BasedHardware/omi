"""Explicit partial-record contract; complete seals retain their existing proof."""

from datetime import datetime, timezone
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
# The allowance has a day of its own. For an hour the recordings that wait longest are listed, then those have their turn,
# and what is left goes to whoever asks.
NEXT_PAGE_OPENS_SECONDS = 2 * 3600
NEXT_PAGE_LISTING_SECONDS = 3600
NEXT_PAGE_TURNS_SECONDS = 7 * 3600
NEXT_PAGE_MAX_LISTED = 200
NEXT_PAGE_CLOSED_MONTH_DAYS = 3
REASONS = frozenset({'tail_lagging', 'budget_limit', 'tail_lost_or_unproven'})


def enabled():
    return os.getenv('RECORD_AUDIO_PARTIAL_ENABLED', 'true').strip().lower() != 'false'


def next_page_day(now):
    """The allowance's day and the seconds since it began, at 02:00 UTC."""
    start, elapsed = divmod(now - NEXT_PAGE_OPENS_SECONDS, 86400)
    return datetime.fromtimestamp(start * 86400, timezone.utc), elapsed


def next_page_daily_units(now):
    """Units per day, for everyone together, admitted behind a page with open units. 0 keeps pages strictly serial.

    Always 0 from the last day of a month until the 4th of the next, 02:00 UTC. A new month starts the 72 hours again after
    which a late page is free (``late_part``), and a page let in on the last day may be charged after midnight.
    """
    if datetime.fromtimestamp(now + 86400, timezone.utc).day == 1:
        return 0
    if min(datetime.fromtimestamp(now, timezone.utc).day, next_page_day(now)[0].day) <= NEXT_PAGE_CLOSED_MONTH_DAYS:
        return 0
    try:
        return max(0, int(os.getenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '') or DEFAULT_NEXT_PAGE_DAILY_UNITS))
    except ValueError:
        return DEFAULT_NEXT_PAGE_DAILY_UNITS


def next_page_account_units(limit):
    """The share of one account. One page always fits."""
    return max(PAGE_UNITS, limit // 5)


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
