"""Recap window: everything since the previous recap, not one calendar day.

A calendar-day recap generated at the user's hour (22:00 by default) never saw
the rest of that day, never saw recordings that synced or finished processing
later, and read only the newest 100 conversations. The since-last window ends
at generation time and starts where the previous recap ended, so nothing falls
between two recaps.

Inputs are conversations that started in the window plus the ones the previous
recap saw still unfinished (carried by id), deduplicated. A created_at range adds
nothing: sync and import rows store created_at as the audio start. A recording
that syncs after the recap covering its start time is still not picked up.

Kill switch: RECAP_WINDOW_MODE=calendar_day restores midnight-to-midnight.
"""

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import database.conversations as conversations_db
import database.daily_summaries as daily_summaries_db
from models.pre_pairing_quarantine import is_pre_pairing_quarantined

logger = logging.getLogger(__name__)

MODE_ENV = 'RECAP_WINDOW_MODE'
MAX_SPAN = timedelta(days=7)
PAGE_SIZE = 100
# A heavy recording day is a few hundred rows; the prompt budget trims further.
MAX_ROWS_PER_READ = 600
MAX_CARRY = 200
_UNFINISHED = ('in_progress', 'processing', 'merging')
WINDOW_KEYS = ('window_start', 'window_end', 'window_basis', 'carry_conversation_ids', 'covers_until')


_CALENDAR_DAY = {'calendar_day', 'off', 'false', 'no', '0'}
_SINCE_LAST = {'since_last', 'on', 'true', 'yes', '1', ''}
_warned: set = set()


def since_last_enabled() -> bool:
    value = os.getenv(MODE_ENV, 'since_last').strip().lower()
    if value in _CALENDAR_DAY:
        return False
    if value not in _SINCE_LAST and value not in _warned:
        _warned.add(value)
        logger.warning('recap_window_mode_unrecognized value=%s keeping=since_last', value[:32])
    return True


def parse_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _completed(row: Dict[str, Any]) -> bool:
    return row.get('status') in (None, 'generated')


def previous_recap(uid: str, date_str: str) -> Optional[Dict[str, Any]]:
    """Newest generated recap dated before ``date_str``."""
    before = (datetime.strptime(date_str, '%Y-%m-%d').date() - timedelta(days=1)).isoformat()
    for row in daily_summaries_db.get_daily_summaries(uid, limit=3, end_date=before):
        if _completed(row):
            return row
    return None


def recap_end(row: Dict[str, Any], day_start_utc: datetime, date_str: str) -> Optional[datetime]:
    """Where a stored recap's input stopped.

    A calendar-day recap stopped at its generation, but never past the end of its own
    local date: one created on demand today for an older date covered that date only.
    ``day_start_utc`` is local midnight of ``date_str`` (today); the recap's local day
    ends that many whole days earlier (a DST change in between moves it by an hour).
    """
    stored = parse_utc(row.get('window_end'))
    if stored:
        return stored
    created = parse_utc(row.get('generated_at')) or parse_utc(row.get('created_at'))
    try:
        day = datetime.strptime(str(row.get('date')), '%Y-%m-%d').date()
        today = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return created
    day_end = day_start_utc - timedelta(days=(today - day).days - 1)
    return min(created, day_end) if created else day_end


def resolve_window(
    previous: Optional[Dict[str, Any]], day_start_utc: datetime, now: datetime, date_str: str
) -> Tuple[datetime, datetime, List[str]]:
    """``[start, end)`` and the previous recap's unfinished ids to carry."""
    start = (recap_end(previous, day_start_utc, date_str) if previous else None) or day_start_utc
    start = max(start, now - MAX_SPAN)
    if start >= now:
        start = min(day_start_utc, now - timedelta(minutes=1))
    carry = list((previous or {}).get('carry_conversation_ids') or [])[:MAX_CARRY]
    return start, now, carry


def _read_all(uid: str, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    # A short page is not the end: hidden rows can cut a page short with more behind it.
    # Advance by the storage rows the page reports and stop only when it says it is done.
    rows: List[Dict[str, Any]] = []
    offset = 0
    while offset < MAX_ROWS_PER_READ:
        paging: Dict[str, Any] = {}
        page = (
            conversations_db.get_conversations(
                uid,
                limit=PAGE_SIZE,
                offset=offset,
                start_date=start,
                end_date=end,
                date_field='started_at',
                cursor_page=paging,
            )
            or []
        )
        rows.extend(page)
        advanced = int(paging.get('storage_rows') or 0)
        if not paging.get('has_more') or advanced <= 0:
            return rows
        offset += advanced
    logger.warning('recap_window_rows_capped rows=%d', len(rows))
    return rows


def may_read(row: Dict[str, Any]) -> bool:
    """What a calendar-day recap someone asks for may use."""
    return not (row.get('is_locked') or row.get('v3_quiet_repair') or is_pre_pairing_quarantined(row))


def read_window_conversations(
    uid: str, start: datetime, end: datetime, carry_ids: List[str]
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Window inputs, plus the ids still unfinished now (the next recap carries them)."""
    by_id: Dict[str, Dict[str, Any]] = {
        str(row.get('id')): row for row in _read_all(uid, start, end) if not is_pre_pairing_quarantined(row)
    }
    missing = [cid for cid in carry_ids if cid not in by_id]
    if missing:
        for row in conversations_db.get_conversations_by_id(uid, missing) or []:
            if not is_pre_pairing_quarantined(row):
                by_id.setdefault(str(row.get('id')), row)
    rows = sorted(
        (row for row in by_id.values() if not row.get('v3_quiet_repair')),
        key=lambda r: parse_utc(r.get('started_at')) or end,
    )
    unfinished = [str(r.get('id')) for r in rows if r.get('status') in _UNFINISHED][:MAX_CARRY]
    return rows, unfinished


def stored_window(summary: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The window fields a regenerate must keep, or None for a calendar-day recap."""
    if not (parse_utc(summary.get('window_start')) and parse_utc(summary.get('window_end'))):
        return None
    return {key: summary[key] for key in WINDOW_KEYS if key in summary}


def regenerate_inputs(uid: str, summary: Dict[str, Any]) -> Tuple[datetime, datetime, List[Dict[str, Any]]]:
    """Regenerate re-reads the recap's own window; it never turns back into a day."""
    start, end = parse_utc(summary['window_start']), parse_utc(summary['window_end'])
    assert start is not None and end is not None
    rows, _carry = read_window_conversations(uid, start, end, list(summary.get('carry_conversation_ids') or []))
    return start, end, rows


# Detail a share link must not expose: the hourly screen-use timeline.
_PRIVATE_STATS = ('watching_by_hour',)


def public_projection(summary: Dict[str, Any], fields: set) -> Dict[str, Any]:
    """The allowlisted fields of a shared recap, without private nested stats."""
    public = {key: value for key, value in summary.items() if key in fields}
    if isinstance(public.get('stats'), dict):
        public['stats'] = {key: value for key, value in public['stats'].items() if key not in _PRIVATE_STATS}
    return public


def window_fields(start: datetime, end: datetime, carry_ids: List[str]) -> Dict[str, Any]:
    return {
        'window_start': start.isoformat(),
        'window_end': end.isoformat(),
        'window_basis': 'since_previous_recap',
        'carry_conversation_ids': carry_ids,
        'covers_until': end.isoformat(),
    }
