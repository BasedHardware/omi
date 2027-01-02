"""Recap inputs: the finished conversations of the last few days that no earlier recap covered.

Coverage is a fact each recap records (``conversation_refs``, what it summarized), not
date arithmetic. A recording that syncs or finishes processing after the recap for
its start time is uncovered, so the next recap takes it.

Recaps written before coverage was recorded cover everything that started before they
ended, except the rows they carried as unfinished. That rule only matters while such a
recap is younger than ``LOOKBACK``.

``window_start``/``window_end`` remain on the stored recap: the range its stats count
(since the previous recap) and the fields shipped clients read.
"""

import inspect
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException

import database.conversations as conversations_db
import database.daily_summaries as daily_summaries_db
from database.conversation_markers import ConversationMarkersUnavailable
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.action_item_visibility import source_refs, visible_action_items
from utils.conversations.recap_cards import app_cards, whole_ids

logger = logging.getLogger(__name__)

LOOKBACK = timedelta(days=3)
MAX_ROWS = 1000
COVERAGE_BASIS = 'finished_conversations_in_no_earlier_recap'
_FINISHED = (None, 'completed')
_STORED_KEYS = (
    'window_start',
    'window_end',
    'window_basis',
    'covers_until',
    'carry_conversation_ids',
    'coverage_basis',
)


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


def recorded_ids(summary: Dict[str, Any]) -> List[str]:
    return [str(ref['id']) for ref in summary.get('conversation_refs') or [] if ref.get('id')]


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


def _may_cover(row: Dict[str, Any]) -> bool:
    return not (row.get('v3_quiet_repair') or is_pre_pairing_quarantined(row))


def may_read(row: Dict[str, Any]) -> bool:
    """What a calendar-day recap someone asks for may use."""
    return not row.get('is_locked') and _may_cover(row)


def as_shown(uid: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows a recap may cover, as an app could read them.

    A locked row costs no read: whoever makes the recap leaves it out. Raises ConversationMarkersUnavailable when the
    others cannot be read now.
    """
    rows = [row for row in rows if _may_cover(row)]
    shown = {card['id']: card for card in app_cards(uid, [row for row in rows if not row.get('is_locked')])}
    cards = [row if row.get('is_locked') else shown.get(row.get('id')) for row in rows]
    return [card for card in cards if card is not None]


def tasks_as_shown(uid: str, tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The tasks a recap may list: those of no conversation, or of one that an app could read whole.

    A task with other sources must also pass the check of the app's task list.
    Raises ConversationMarkersUnavailable when the conversations cannot be read now.
    """
    ids = sorted({str(task['conversation_id']) for task in tasks if task.get('conversation_id')})
    whole = whole_ids(uid, ids, may_read)
    tasks = [task for task in tasks if not task.get('conversation_id') or str(task['conversation_id']) in whole]
    sourced = [index for index, task in enumerate(tasks) if source_refs(task)]
    try:
        shown = visible_action_items(uid, [{**tasks[index], 'id': index} for index in sourced], include_evidence=True)
    except HTTPException as exc:
        raise ConversationMarkersUnavailable('Task sources cannot be read now') from exc
    hidden = set(sourced) - {row['id'] for row in shown}
    return [task for index, task in enumerate(tasks) if index not in hidden]


def _accepts_cursor_page(reader: Any) -> bool:
    try:
        return 'cursor_page' in inspect.signature(reader).parameters
    except (TypeError, ValueError):
        return False


def _paged_conversations(
    uid: str, start: datetime, end: datetime, *, metadata_only: bool, complete: bool = False
) -> List[Dict[str, Any]]:
    offset = 0
    seen_ids: set[str] = set()
    collected: List[Dict[str, Any]] = []
    read = conversations_db.get_conversations
    use_cursor_page = not metadata_only and _accepts_cursor_page(read)
    while True:
        kwargs: Dict[str, Any] = dict(limit=MAX_ROWS, start_date=start, end_date=end, date_field='started_at')
        if metadata_only:
            kwargs['metadata_only'] = True
        if complete:
            kwargs['complete'] = True
        if offset:
            kwargs['offset'] = offset
        page_state: Optional[Dict[str, Any]] = {} if use_cursor_page else None
        if page_state is not None:
            kwargs['cursor_page'] = page_state
        page = read(uid, **kwargs) or []
        before = len(collected)
        for row in page:
            if row.get('id') is not None:
                row_id = str(row['id'])
                if row_id in seen_ids:
                    continue
                seen_ids.add(row_id)
            collected.append(row)
        if page_state is not None and 'has_more' in page_state:
            if not page_state['has_more']:
                break
            step = int(page_state.get('storage_rows') or 0)
            logger.warning(
                'recap_window_page_full uid=%s page_rows=%d storage_rows=%d offset=%d',
                uid,
                len(page),
                step,
                offset,
            )
            if step <= 0:
                logger.warning('recap_window_page_repeated uid=%s offset=%d', uid, offset)
                break
            offset += step
            continue
        if len(page) < MAX_ROWS:
            break
        logger.warning('recap_window_page_full uid=%s page_rows=%d offset=%d', uid, len(page), offset)
        if len(collected) == before:
            logger.warning('recap_window_page_repeated uid=%s offset=%d', uid, offset)
            break
        offset += len(page)
    return collected


def read_full_started_between(
    uid: str, start: datetime, end: datetime, *, complete: bool = False
) -> List[Dict[str, Any]]:
    return as_shown(uid, _paged_conversations(uid, start, end, metadata_only=False, complete=complete))


def read_started_between(
    uid: str, start: datetime, end: datetime, keep: Callable[[Dict[str, Any]], bool] = lambda row: True
) -> List[Dict[str, Any]]:
    """Visible rows a recap may cover that ``keep`` accepts, in start order.

    A projected pass picks the ids, so only the kept rows pay for a full read and their photos.
    """
    index = _paged_conversations(uid, start, end, metadata_only=True)
    ids = [str(row['id']) for row in index if keep(row)]
    rows = conversations_db.get_conversations_by_id(uid, ids) if ids else []
    return sorted(as_shown(uid, rows), key=lambda row: parse_utc(row.get('started_at')) or end)


def uncovered_inputs(
    uid: str, date_str: str, day_start_utc: datetime, now: datetime
) -> Tuple[datetime, List[Dict[str, Any]]]:
    """``(since, rows)``: where the previous recap ended, and the rows no recap has covered."""
    earliest = (datetime.strptime(date_str, '%Y-%m-%d').date() - LOOKBACK - timedelta(days=1)).isoformat()
    recaps = []
    offset = 0
    while True:
        page = daily_summaries_db.get_daily_summaries(uid, limit=10, offset=offset, start_date=earliest)
        recaps.extend(r for r in page if r.get('date', '') >= earliest and _completed(r) and r.get('date') != date_str)
        if len(page) < 10 or page[-1].get('date', '') < earliest:
            break
        offset += len(page)
    covered = {cid for recap in recaps for cid in recorded_ids(recap)}
    unrecorded = [recap for recap in recaps if recap.get('coverage_basis') != COVERAGE_BASIS]
    carried = {str(cid) for recap in unrecorded for cid in recap.get('carry_conversation_ids') or []}
    floor = max(filter(None, (recap_end(r, day_start_utc, date_str) for r in unrecorded)), default=None)

    def uncovered(row: Dict[str, Any]) -> bool:
        cid = str(row.get('id'))
        if row.get('status') not in _FINISHED or cid in covered:
            return False
        started = parse_utc(row.get('started_at'))
        return floor is None or cid in carried or started is None or started >= floor

    rows = read_started_between(uid, now - LOOKBACK, now, keep=uncovered)

    ends = list(filter(None, (recap_end(r, day_start_utc, date_str) for r in recaps)))
    since = max(max(ends), now - LOOKBACK) if ends else day_start_utc
    if since >= now:
        since = min(day_start_utc, now - timedelta(minutes=1))
    return since, rows


def recorded_rows(uid: str, summary: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The rows a recap recorded as its inputs, so regenerate re-reads exactly those.

    None for a calendar-day recap from before coverage was recorded: regenerate reads its day.
    """
    ids = recorded_ids(summary)
    if not ids or not (summary.get('window_start') or summary.get('coverage_basis') == COVERAGE_BASIS):
        return None
    rows = conversations_db.get_conversations_by_id(uid, ids) or []
    return as_shown(uid, rows)


def stored_fields(summary: Dict[str, Any]) -> Dict[str, Any]:
    """What a regenerate must keep: the store overwrites the whole document."""
    return {key: summary[key] for key in _STORED_KEYS if key in summary}


def stored_range(summary: Dict[str, Any]) -> Optional[Tuple[datetime, datetime]]:
    start, end = parse_utc(summary.get('window_start')), parse_utc(summary.get('window_end'))
    return (start, end) if start and end else None


def window_fields(start: datetime, end: datetime) -> Dict[str, Any]:
    return {
        'window_start': start.isoformat(),
        'window_end': end.isoformat(),
        'window_basis': 'since_previous_recap',
        'covers_until': end.isoformat(),
    }
