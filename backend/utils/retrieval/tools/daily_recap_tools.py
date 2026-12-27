"""Chat tool that reads the user's stored daily recaps for a multi-day range.

A heavy user records over a thousand conversations a week, and the conversation tools hand the model
at most ``MAX_CONVERSATIONS_FOR_LLM`` of them, newest first, so a week summary only saw the last day.
The daily recap already condenses each local day; one recap per day keeps a week to a few thousand
tokens. Days without a recap are listed so the model can fall back to conversation retrieval.
"""

from __future__ import annotations

import calendar
import contextvars
import logging
import re
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Tuple, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool  # type: ignore[reportUnknownVariableType]  # langchain @tool decorator partially typed
from prometheus_client import Counter, Histogram

import database.daily_summaries as daily_summaries_db
from database.recap_sources import OWNER
from config.chat_daily_recaps import MAX_RECAP_RANGE_DAYS, tool_enabled
from models.daily_summary import DailySummaryResponse
from utils.daily_summary_validation import DailySummaryUnavailable, validate_daily_summaries
from utils.model_text import UNTRUSTED_LEGEND, DisplayClock, untrusted_block
from utils.retrieval.chat_scope import apply_chat_scope_dates, chat_scope_from_config
from utils.retrieval.transcript_recall import SOURCE_CONVERSATIONS, UNKNOWN_SOURCE
from utils.retrieval.turn_refs import register_record_ref
from utils.user_clock import clock_for_turn

logger = logging.getLogger(__name__)

try:
    from utils.retrieval.agentic import agent_config_context
except ImportError:
    agent_config_context = contextvars.ContextVar('agent_config', default=None)

# Production readback: outcome per call, day coverage, and the size the model actually receives.
OMI_CHAT_RECAP_TOOL_TOTAL = Counter(
    'omi_chat_recap_tool_total',
    'Chat daily-recap tool calls by bounded outcome',
    ['outcome'],
)
OMI_CHAT_RECAP_TOOL_DAYS_TOTAL = Counter(
    'omi_chat_recap_tool_days_total',
    'Local days requested through the chat daily-recap tool, by whether a recap was found',
    ['state'],
)
OMI_CHAT_RECAP_TOOL_RESULT_TOKENS = Histogram(
    'omi_chat_recap_tool_result_tokens',
    'Estimated tokens in one chat daily-recap tool result',
    buckets=(250, 500, 1000, 2000, 4000, 8000, 16000, 32000),
)
# Closed label sets, bound once so idle processes export zero-valued children.
_OUTCOME_COUNTERS = {
    'complete': OMI_CHAT_RECAP_TOOL_TOTAL.labels(outcome='complete'),
    'partial': OMI_CHAT_RECAP_TOOL_TOTAL.labels(outcome='partial'),
    'none': OMI_CHAT_RECAP_TOOL_TOTAL.labels(outcome='none'),
    'invalid': OMI_CHAT_RECAP_TOOL_TOTAL.labels(outcome='invalid'),
    'error': OMI_CHAT_RECAP_TOOL_TOTAL.labels(outcome='error'),
}
_RECAP_DAYS = OMI_CHAT_RECAP_TOOL_DAYS_TOTAL.labels(state='recap')
_MISSING_DAYS = OMI_CHAT_RECAP_TOOL_DAYS_TOTAL.labels(state='missing')

# Bounds on what one day contributes. A week stays well under the conversation tool's budget.
MAX_RESULT_CHARS = 60000
_HEADLINE_CHARS = 200
_OVERVIEW_CHARS = 1200
_COMPACT_OVERVIEW_CHARS = 300
_ITEM_CHARS = 300
_MAX_HIGHLIGHTS = 6
_MAX_DECISIONS = 5
_MAX_QUESTIONS = 5
_MAX_ACTION_ITEMS = 5
# Regeneration overwrites in place, but older writers could leave two documents for one date.
_READ_SLACK_FACTOR = 2

_PLAIN_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _agent_config() -> Optional[Dict[str, Any]]:
    try:
        return agent_config_context.get()
    except LookupError:
        return None


def _as_scope_bound(value: Optional[str], clock: DisplayClock, *, end: bool) -> Tuple[Optional[str], Optional[str]]:
    """Turn a tool date into an aware ISO bound; a bare YYYY-MM-DD means that whole local day."""
    if value is None:
        return None, None
    stripped = value.strip()
    if not stripped:
        return None, None
    if _PLAIN_DATE.match(stripped):
        try:
            day = date.fromisoformat(stripped)
        except ValueError:
            return None, f'Invalid date: {stripped}. Use YYYY-MM-DD.'
        moment = datetime.combine(day, time(23, 59, 59) if end else time(0, 0, 0), tzinfo=clock.tz)
        return moment.isoformat(), None  # not-model-facing: aware scope bound for apply_chat_scope_dates
    try:
        parsed = datetime.fromisoformat(stripped.replace('Z', '+00:00'))
    except ValueError:
        return None, f'Invalid date: {stripped}. Use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS+HH:MM.'
    if parsed.tzinfo is None:
        # Never let astimezone() read a naive bound in the server's zone.
        return None, (
            "Date must include timezone in YYYY-MM-DDTHH:MM:SS+HH:MM form "
            f"(e.g. '2024-01-19T15:00:00-08:00'), or be a plain YYYY-MM-DD local day: {stripped}"
        )
    return stripped, None


def _local_day(value: str, clock: DisplayClock, *, end: bool) -> date:
    moment = datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(clock.tz)
    # An exclusive end at local midnight belongs to the previous day.
    if end and moment.time() == time(0, 0, 0):
        return moment.date() - timedelta(days=1)
    return moment.date()


def resolve_recap_days(
    scope: Optional[Dict[str, Any]],
    start_date: Optional[str],
    end_date: Optional[str],
    clock: DisplayClock,
    *,
    today: date,
) -> Tuple[Optional[date], Optional[date], List[str], Optional[str]]:
    """Return ``(first_day, last_day, notes, error)`` as local dates in ``clock``.

    The requested bounds are intersected with the chat scope the same way the conversation tools do,
    then mapped to the user's calendar days. Ranges longer than ``MAX_RECAP_RANGE_DAYS`` keep the most
    recent days and say so.
    """
    start_bound, err = _as_scope_bound(start_date, clock, end=False)
    if err:
        return None, None, [], err
    end_bound, err = _as_scope_bound(end_date, clock, end=True)
    if err:
        return None, None, [], err

    start_bound, end_bound, err = apply_chat_scope_dates(scope, start_bound, end_bound)
    if err:
        return None, None, [], err

    try:
        first = _local_day(start_bound, clock, end=False) if start_bound else None
        last = _local_day(end_bound, clock, end=True) if end_bound else None
    except ValueError as error:
        return None, None, [], f'Invalid date format ({error}). Use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS+HH:MM.'

    if last is None:
        last = today
    if first is None:
        first = last - timedelta(days=6)
    if first > last:
        return None, None, [], 'start_date is after end_date.'

    notes: List[str] = []
    if (last - first).days + 1 > MAX_RECAP_RANGE_DAYS:
        capped_first = last - timedelta(days=MAX_RECAP_RANGE_DAYS - 1)
        notes.append(
            f'[Range capped at {MAX_RECAP_RANGE_DAYS} days: showing {_ymd(capped_first)} to '
            f'{_ymd(last)}. Days {_ymd(first)} to {_ymd(capped_first - timedelta(days=1))} '
            'were not read; call again with an earlier end_date for them.]'
        )
        first = capped_first
    return first, last, notes, None


def _ymd(day: date) -> str:
    """A local calendar day for the model; the result header names the user's zone."""
    return day.isoformat()  # self-describing: a zone-free calendar date in the zone the header names


def _clip(text: Optional[str], limit: int) -> str:
    value = ' '.join(str(text or '').split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + '…'


def _bullets(label: str, values: List[str], limit: int) -> List[str]:
    kept = [value for value in values if value][:limit]
    if not kept:
        return []
    return [f'{label}:'] + [f'- {value}' for value in kept]


def _counts_line(recap: DailySummaryResponse) -> str:
    stats = recap.stats
    if stats is None:
        return ''
    parts = []
    if stats.total_conversations is not None:
        parts.append(f'{stats.total_conversations} conversations')
    if stats.total_duration_minutes is not None:
        parts.append(f'{stats.total_duration_minutes} min recorded')
    action_items = stats.action_items_count if stats.action_items_count is not None else stats.action_items_created
    if action_items is not None:
        parts.append(f'{action_items} action items')
    memories = stats.memories_learned_count if stats.memories_learned_count is not None else stats.memories_created
    if memories is not None:
        parts.append(f'{memories} memories')
    return 'Counts: ' + ', '.join(parts) if parts else ''


def _render_day(day: date, recap: DailySummaryResponse, *, compact: bool) -> str:
    lines = [f'Headline: {_clip(recap.headline, _HEADLINE_CHARS)}'] if recap.headline else []
    if recap.overview:
        overview_chars = _COMPACT_OVERVIEW_CHARS if compact else _OVERVIEW_CHARS
        lines.append(f'Overview: {_clip(recap.overview, overview_chars)}')
    if not compact:
        lines += _bullets(
            'Highlights',
            [
                _clip(': '.join(part for part in (h.topic, h.summary) if part), _ITEM_CHARS)
                for h in (recap.highlights or [])
            ],
            _MAX_HIGHLIGHTS,
        )
        lines += _bullets(
            'Decisions',
            [_clip(d.decision, _ITEM_CHARS) for d in (recap.decisions_made or [])],
            _MAX_DECISIONS,
        )
        lines += _bullets(
            'Open questions',
            [_clip(q.question, _ITEM_CHARS) for q in (recap.unresolved_questions or [])],
            _MAX_QUESTIONS,
        )
        lines += _bullets(
            'Action items',
            [_clip(a.description, _ITEM_CHARS) for a in (recap.action_items or [])],
            _MAX_ACTION_ITEMS,
        )
    counts = _counts_line(recap)
    if counts:
        lines.append(counts)
    body = '\n'.join(lines) or '(empty recap)'
    return f'### {calendar.day_abbr[day.weekday()]} {_ymd(day)}\n' + untrusted_block('daily_recap', body)


def _latest_per_day(recaps: List[DailySummaryResponse], first: date, last: date) -> Dict[date, DailySummaryResponse]:
    by_day: Dict[date, DailySummaryResponse] = {}
    for recap in recaps:
        try:
            day = date.fromisoformat(str(recap.date or ''))
        except ValueError:
            continue
        if day < first or day > last:
            continue
        current = by_day.get(day)
        if current is None or (
            recap.created_at and (current.created_at is None or recap.created_at > current.created_at)
        ):
            by_day[day] = recap
    return by_day


def _estimate_tokens(text: str) -> int:
    try:
        from utils.llm.clients import num_tokens_from_string

        return num_tokens_from_string(text)
    except Exception:  # tokenizer unavailable: a character estimate is enough for a size histogram
        return len(text) // 4


def render_recaps(
    first: date,
    last: date,
    by_day: Dict[date, DailySummaryResponse],
    clock: DisplayClock,
    notes: List[str],
    *,
    today: date,
) -> str:
    days = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
    missing = [day for day in days if day not in by_day]
    header = [
        f'Daily recaps for {_ymd(first)} to {_ymd(last)} (local dates, timezone {clock.name}): '
        f'{len(days) - len(missing)} of {len(days)} days have a recap.',
        'A recap condenses one day of conversations. Recaps are not conversations: do not cite them with [n] '
        'numbers; cite only conversations returned by the conversation tools.',
    ]
    if missing:
        listed = ', '.join(_ymd(day) for day in missing)
        header.append(
            f'Missing recaps: {listed}. For those days use get_conversations_tool or search_conversations_tool '
            "with that day's start_date and end_date"
            + (' (today has no recap until the day is over).' if today in missing else '.')
        )
    header += notes
    if by_day:
        header.append(UNTRUSTED_LEGEND)

    blocks: List[str] = []
    used = sum(len(line) + 1 for line in header)
    omitted: List[date] = []
    for day in days:
        recap = by_day.get(day)
        if recap is None:
            continue
        block = _render_day(day, recap, compact=False)
        if used + len(block) > MAX_RESULT_CHARS:
            block = _render_day(day, recap, compact=True)
        if used + len(block) > MAX_RESULT_CHARS:
            omitted.append(day)
            continue
        blocks.append(block)
        used += len(block) + 2
    if omitted:
        header.append(
            f'[Showing {len(blocks)} of {len(by_day)} recaps; the recaps for '
            f'{", ".join(_ymd(day) for day in omitted)} were omitted, not absent. '
            'Request a narrower range for them.]'
        )
    return '\n'.join(header) + ('\n\n' + '\n\n'.join(blocks) if blocks else '')


def _finish(outcome: str, result: str) -> str:
    _OUTCOME_COUNTERS[outcome].inc()
    OMI_CHAT_RECAP_TOOL_RESULT_TOKENS.observe(_estimate_tokens(result))
    return result


@tool
def get_daily_recaps_tool(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Read the user's daily recaps (one stored summary per local day) for a range of days.

    Use this FIRST for any question that spans more than one day: "summarize my week", "what did I do
    these days", "recap the last 5 days", or when the chat is scoped to a multi-day timeframe. Each
    recap gives the day's headline, overview, highlights, decisions, open questions, action items and
    counts, so a week costs a few thousand tokens instead of hundreds of conversations.

    Then use get_conversations_tool or search_conversations_tool only for detail the recaps do not
    give, or for days the result lists as missing a recap.

    Args:
        start_date: First local day, YYYY-MM-DD (or ISO with offset YYYY-MM-DDTHH:MM:SS+HH:MM). Default: 6 days before end_date.
        end_date: Last local day, inclusive, YYYY-MM-DD (or ISO with offset). Default: today.
    The range is capped at 31 days and always stays inside the chat's timeframe scope.

    Returns:
        One compact block per day with a recap, and the list of days without one.
    """
    if not tool_enabled():
        return 'Daily recaps are not available right now. Use get_conversations_tool for this range.'

    cfg = cast(Optional[Dict[str, Any]], config) or _agent_config()
    configurable: Any = (cfg or {}).get('configurable') if isinstance(cfg, dict) else None
    uid = configurable.get('user_id') if isinstance(configurable, dict) else None
    if not uid:
        return _finish('invalid', 'Error: User ID not found in configuration')

    scope = chat_scope_from_config(configurable)
    if scope and scope.get('conversation_id'):
        # Recaps summarize every conversation of a day; conversation hard-scope forbids that (#4515).
        return _finish(
            'invalid',
            'Error: Chat is scoped to a single conversation. Use get_conversations_tool or '
            'search_conversations_tool for that conversation; daily recaps are unavailable while '
            'conversation scope is active.',
        )

    clock = clock_for_turn(configurable, str(uid))
    today = datetime.now(clock.tz).date()
    first, last, notes, err = resolve_recap_days(scope, start_date, end_date, clock, today=today)
    if err or first is None or last is None:
        return _finish('invalid', f'Error: {err}')

    day_count = (last - first).days + 1
    try:
        rows = daily_summaries_db.get_daily_summaries(
            str(uid),
            limit=day_count * _READ_SLACK_FACTOR,
            start_date=first.isoformat(),  # not-model-facing: Firestore date filter
            end_date=last.isoformat(),  # not-model-facing: Firestore date filter
            reader=OWNER,
        )
        rows = daily_summaries_db.without_deleted_days(str(uid), rows)
    except Exception as error:
        logger.error('get_daily_recaps_tool read failed error_type=%s', type(error).__name__)
        return _finish('error', 'Daily recaps could not be read right now. Use get_conversations_tool for this range.')

    # A pending/failed/not_generated state row is not a recap (same rule as daily_recap.delivery_allowed);
    # leaving it out reports the day as missing so the model falls back to conversations.
    generated = [row for row in rows if row.get('status') in (None, 'generated')]
    try:
        recaps = validate_daily_summaries(generated, uid=str(uid), operation='chat_recap_tool')
    except DailySummaryUnavailable:
        recaps = []
    by_day = _latest_per_day(recaps, first, last)
    for day, recap in by_day.items():
        register_record_ref(configurable, 'daily_summaries', day.isoformat())  # not-model-facing: record id
        for ref in recap.conversation_refs or ():
            register_record_ref(configurable, SOURCE_CONVERSATIONS, ref.id)
        if not recap.conversation_refs:
            register_record_ref(configurable, UNKNOWN_SOURCE, 'any')

    _RECAP_DAYS.inc(len(by_day))
    _MISSING_DAYS.inc(day_count - len(by_day))
    outcome = 'complete' if len(by_day) == day_count else ('partial' if by_day else 'none')
    logger.info(
        'get_daily_recaps_tool uid=%s days=%d recaps=%d rows=%d outcome=%s',
        uid,
        day_count,
        len(by_day),
        len(rows),
        outcome,
    )
    return _finish(outcome, render_recaps(first, last, by_day, clock, notes, today=today))
