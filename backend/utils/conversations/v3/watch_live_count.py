"""Count what the builder would show if live Apple Watch recordings became its sources. Changes nothing.

A live Watch recording is stored as an ordinary conversation, while the file the Watch sends later for the same
minutes is a builder source, so the same talk can show as two conversations. Before live Watch recordings are let
in (``triggers.admits_new``), this answers on real pairs: would the two become one conversation, and how often would
a sentence still show twice?

``observe_pass`` runs inside a live builder pass, only while ``CONVERSATIONS_V3_WATCH_LIVE_MODE`` is ``shadow``. For each
iPhone sync recording the pass is about to place, it reads the live Watch conversations of the same minutes, plans
both together in memory with the real ``outline.stretches``, and counts. It writes nothing, returns nothing to the
pass, never raises, and puts no text and no identifier in a metric or a log. ``serve`` does not exist here: any
value but ``shadow`` is off.

Reading the counters: a recording is judged again each time new words land in it, so read shares, not totals.
``one_card`` is only a pair whose live conversation was still open when the file's words are placed. One that had
closed is ``closed``, or ``closed_day`` past the day in which late speech may join a finished card
(``planner._absorbing``): today's rules can give such a file its own card, so its ``repeats`` are lines a person may
see twice and the rest of its ``lines`` are words only the file holds. Its other line counts say what planning the two
together would do. ``placed_before`` is a recording that already has a card and gets more words after the close: which
card it has cannot be told here.
``joins`` marks pairs Go Batch would put into the live row itself once that row is a source (``scanDevice`` in
backend-go/internal/adapters/batchconv/session.go), replacing the live words of the same span; the line counts of
such a pair describe the builder's answer only.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from functools import partial
from typing import Any, Mapping, Optional

from config.refactor_modes import mode
from database import conversations_v3_watch_live as store
from utils.conversations.v3 import metrics, outline, sync_repeats
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)

WATCH_LIVE_MODE_ENV = 'CONVERSATIONS_V3_WATCH_LIVE_MODE'
# One pass judges at most this many recordings; each costs one bounded query.
MAX_COPIES = 4
# How far apart two lines may sit and still be the same speech. Wider than ``sync_repeats.WINDOW``, whose misses
# this must see: the Watch file's clock can run several seconds off the live one.
NEAR = timedelta(seconds=30)
# A line is a repeat when this share of its words, in order, is in the other recording's lines near it.
REPEAT_SHARE = 0.6
# Shorter lines ("yes", "okay then") are said again too often to call a repeat (weights: ``sync_repeats``).
MIN_LINE_WEIGHT = 6
# How long after its end a finished card may still take late speech (``planner._absorbing``).
LATE_JOIN = timedelta(days=1)


@dataclass(frozen=True)
class Verdict:
    outcome: str
    joins: bool = False
    lines: int = 0  # the copy's lines with words
    repeats: int = 0  # of those, the ones the live recording also holds: they show twice today
    hidden: int = 0
    trimmed: int = 0
    twice: int = 0  # still shown twice when planned together
    lost: int = 0  # hidden although the live recording does not hold them


def enabled() -> bool:
    return mode(WATCH_LIVE_MODE_ENV) == 'shadow'


def _words(row: Mapping[str, Any]) -> bool:
    return any(str(s.get('text') or '').strip() for s in row.get('transcript_segments') or ())


def _span(row: Mapping[str, Any]) -> tuple[Optional[datetime], Optional[datetime]]:
    return outline.utc(row.get('started_at')), outline.utc(row.get('finished_at'))


def is_copy(row: Mapping[str, Any]) -> bool:
    """A sync recording from an iPhone that this pass places. The server labels a Watch file like a pendant's, so
    the live Watch conversation beside it is what tells them apart."""
    return bool(
        row.get('v3_pending')
        and outline.device_sync_landing(row)
        and str(row.get('client_device_id') or '').startswith('ios_')
        and all(_span(row))
        and _words(row)
    )


def _recorded(rows: list[dict]) -> list[dict]:
    """Every line with words, on its recorded clock, before any rule drops, hides or trims it."""
    lines = []
    for row in rows:
        origin = outline.utc(row['started_at'])
        for segment in row.get('transcript_segments') or ():
            if text := str(segment.get('text') or '').strip():
                start = float(segment.get('start') or 0)
                end = max(float(segment.get('end') or 0), start)
                lines.append({'start': origin + timedelta(seconds=start), 'end': origin + timedelta(seconds=end),
                              'text': text, 'segment': segment})  # fmt: skip
    return lines


def _place(line: Mapping[str, Any]) -> tuple:
    """What a planned line keeps from its recorded one, trimmed or not."""
    return line['start'], line['end'], line['segment'].get('id')


def _in(group: Mapping[str, Any], lines: list[dict]) -> bool:
    start, end = group['lines'][0]['start'] - NEAR, group['end'] + NEAR
    return any(start < line['end'] and line['start'] < end for line in lines)


def _recording(live: Mapping[str, Any], now: datetime, lock_delay: timedelta) -> bool:
    """Still taking words. A live Watch recording whose connection dropped can stay ``in_progress`` for days."""
    ended = outline.utc(live.get('finished_at'))
    return live.get('status') == 'in_progress' and (ended is None or now - ended < lock_delay)


def _would_join(live: Mapping[str, Any], copy: Mapping[str, Any]) -> bool:
    """Go Batch's ``scanDevice`` and ``liveOverlap``, had the live row been a source."""
    return (
        live.get('client_device_id') == copy.get('client_device_id')
        and not live.get('uses_custom_stt')
        and not live.get('sync_batch_session_id')
    )


def _long(line: Mapping[str, Any]) -> bool:
    return sum(map(sync_repeats._token_weight, sync_repeats._tokens(line['text']))) >= MIN_LINE_WEIGHT


def _repeats(line: Mapping[str, Any], others: list[dict]) -> bool:
    if not _long(line):
        return False
    tokens = sync_repeats._tokens(line['text'])
    near = [
        token
        for other in others
        if other['start'] - NEAR <= line['end'] and line['start'] <= other['end'] + NEAR
        for token in sync_repeats._tokens(other['text'])
    ]
    blocks = SequenceMatcher(None, tokens, near, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks) >= REPEAT_SHARE * len(tokens)


def _card(copy: dict, sources: list[dict], now: datetime, silence_gap: timedelta, lock_delay: timedelta) -> str:
    """The outcome of a pair planned as one stretch: had the live recording's own card closed by now?"""
    said = _recorded([copy])
    first, last = min(line['start'] for line in said), max(line['end'] for line in said)
    beside = [
        group
        for group in outline.stretches(sources, now, silence_gap=silence_gap, lock_delay=lock_delay)
        if group['lines'][0]['start'] - silence_gap < last and first < group['end'] + silence_gap
    ]
    if not beside or not all(group['finished'] for group in beside):
        return 'one_card'
    if copy.get('claims'):
        return 'placed_before'
    return 'closed' if now - max(group['end'] for group in beside) <= LATE_JOIN else 'closed_day'


def judge(
    copy: dict,
    lives: Optional[list[dict]],
    now: datetime,
    *,
    silence_gap=outline.SILENCE,
    lock_delay=outline.SILENCE,
) -> Verdict:
    if lives is None:
        return Verdict('unknown')
    if not lives:
        return Verdict('no_live')
    if any(_recording(live, now, lock_delay) for live in lives):
        return Verdict('live_open')
    joins = any(_would_join(live, copy) for live in lives)
    if not any(_words(live) for live in lives):
        return Verdict('live_silent', joins)

    # The live row as a source: its words and clock, none of its own conversation's state.
    sources = [
        {key: live.get(key) for key in ('id', 'started_at', 'finished_at', 'client_device_id', 'transcript_segments')}
        | {'recording': True}
        for live in lives
    ]
    groups = outline.stretches([*sources, copy], now, silence_gap=silence_gap, lock_delay=lock_delay)
    mine = [line for group in groups for line in group['lines'] if line['conversation_id'] == copy['id']]
    live_lines = [line for group in groups for line in group['lines'] if line['conversation_id'] != copy['id']]
    recorded, said = _recorded([copy]), _recorded(sources)
    # Of two equal lines ``stretches`` keeps the one of the recording that sorts first and drops the other from every
    # group. So a dropped copy line is ``gone`` like a hidden one, and which card a side is in is read from the clock of
    # all its recorded lines (``_in``), dropped or not.
    shown = {_place(line): line for line in mine if not line.get(sync_repeats.HIDDEN)}
    gone = [line for line in recorded if _place(line) not in shown]
    together = any(_in(group, recorded) and _in(group, said) for group in groups)
    return Verdict(
        _card(copy, sources, now, silence_gap, lock_delay) if together else 'apart',
        joins,
        lines=len(recorded),
        repeats=sum(_repeats(line, said) for line in recorded),
        hidden=len(gone),
        trimmed=sum(_place(line) in shown and shown[_place(line)]['text'] != line['text'] for line in recorded),
        twice=sum(_repeats(line, live_lines) for line in shown.values()),
        lost=sum(_long(line) and not _repeats(line, said) for line in gone),
    )


def _count(verdict: Verdict) -> None:
    metrics.WATCH_LIVE_PAIRS.labels(verdict.outcome, 'yes' if verdict.joins else 'no').inc()
    for kind in ('lines', 'repeats', 'hidden', 'trimmed', 'twice', 'lost'):
        if amount := getattr(verdict, kind):
            metrics.WATCH_LIVE_LINES.labels(kind, verdict.outcome).inc(amount)


def _observed(uid: str, copy: dict, now: datetime, **timing: timedelta) -> Optional[Verdict]:
    try:
        if not is_copy(copy):
            return None
        lives = store.meeting(uid, *_span(copy))
        return judge(copy, lives, now, **timing)
    except Exception as error:
        # The type only: a message can carry a document path.
        logger.warning('event=v3_watch_live_count outcome=error exception_type=%s', type(error).__name__)
        return Verdict('error')


def observe(uid: str, eligible: list[dict], now: datetime, **timing: timedelta) -> None:
    """Judge and count this pass's copies. Blocking (one query each): run it on the database executor."""
    judged = 0
    for row in eligible:
        if judged == MAX_COPIES:
            return
        verdict = _observed(uid, row, now, **timing)
        if verdict is not None:
            judged += 1
            metrics.safe_metric(partial(_count, verdict))


async def observe_pass(
    uid: str, eligible: list[dict], now: datetime, silence_seconds: float, lock_seconds: float
) -> None:
    if enabled():
        timing = {'silence_gap': timedelta(seconds=silence_seconds), 'lock_delay': timedelta(seconds=lock_seconds)}
        await run_blocking(db_executor, observe, uid, eligible, now, **timing)
