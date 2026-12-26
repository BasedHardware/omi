"""A finished card does not show a line again when only its recording's text was replaced (v3 projection only).

A recording first carries the phone's words. The server's own transcript of the same audio can replace them later,
with new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a
stored line, and ``planner.present_in`` knows a new line only by its id or by nearly the same whole text, so the
card showed the words twice: in the phone's lines and in the server's. A server line that crosses the card's edge even
became a small card of its own, also when the card was deleted.

``repeats`` finds the new lines the card already shows word for word. It compares them with the replaced lines: the
card's stored lines that no loaded recording holds any more, in the time a recording it could read claims. A new line
is left out only when all of these hold:

- all its words stand there in a row, also across line breaks;
- its first and its last word are at most ``NEAR`` away in recorded time (for a deleted card ``sync_repeats.WINDOW``);
- they are at least ``sync_repeats.MIN_REPEAT_WORDS`` words, or whole stored lines: a "don't" or a "yes" inside another
  sentence proves nothing;
- no other new line was left out for the same stored words. A sentence said twice stays twice.

In doubt the words show twice: one other word, a missed one or a clock that is off, and the new line is added whole, as
before this rule. A line is never cut, and no wording is taken for another one. Stored lines are never changed or
removed. A line its owner corrected is compared by the words it was heard with (``original_text``) and keeps the
correction. Only the stored card and its recordings decide.
"""

import logging
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any, NamedTuple

from config.refactor_modes import default_on
from utils.conversations.final_pass_split import expand_split
from utils.conversations.v3 import sync_repeats
from utils.conversations.v3.sync_repeats import (
    _MIN_REPEAT_WEIGHT,  # pyright: ignore[reportPrivateUsage] -- one definition of a repeat
    _token_weight,  # pyright: ignore[reportPrivateUsage]
    _tokens,  # pyright: ignore[reportPrivateUsage]
)

logger = logging.getLogger(__name__)

REPLACED_TEXT_ONCE_ENV = 'CONVERSATIONS_V3_REPLACED_TEXT_ONCE'
NEAR = 2.0  # seconds; how far apart two texts may time one word, as in ``same_line``

Line = tuple[str, str]  # (recording, line id)
Hidden = frozenset[Line]
_Span = tuple[datetime, datetime, str]


def enabled() -> bool:
    """Default on (ops kill switch): off adds the replaced text's new lines whole, as before."""
    return default_on(REPLACED_TEXT_ONCE_ENV)


def key(line: Mapping[str, Any]) -> tuple[Any, Any]:
    """A projection line's place in ``repeats``."""
    return line['conversation_id'], line['segment'].get('id')


def report(hidden: Hidden) -> None:
    """One line per card a pass writes, with the count only."""
    if hidden:
        logger.info('event=v3_replaced_text_once hidden=%d', len(hidden))


def same_line(segment: Mapping[str, Any], old: Mapping[str, Any], *, fuzzy: bool = True) -> bool:
    """Whether ``segment`` has the text of the stored line ``old`` (``fuzzy``: nearly), as ``planner.present_in`` asks.

    Same words are a duplicate only when they overlap the stored line in time; a speaker repeating a sentence a few
    seconds later is new speech."""
    if segment['start'] > old.get('end', old['start']) + 2 or segment.get('end', segment['start']) < old['start'] - 2:
        return False
    text, stored = (' '.join(line.get('text', '').casefold().split()) for line in (segment, old))
    if text == stored:
        return True
    return fuzzy and len(text.split()) >= 6 and SequenceMatcher(None, text, stored).ratio() >= 0.92


class _Word(NamedTuple):
    token: str
    at: float  # epoch seconds: the words are spread evenly over their line
    starts: bool  # its line
    ends: bool


def _timed(span: _Span) -> dict[str, Any]:
    return {'start': span[0].timestamp(), 'end': span[1].timestamp(), 'text': span[2]}


def _words(span: _Span) -> list[_Word]:
    start, end, text = span
    tokens, long = _tokens(text), (end - start).total_seconds()
    last = len(tokens) - 1
    return [
        _Word(token, start.timestamp() + long * (i + 0.5) / len(tokens), i == 0, i == last)
        for i, token in enumerate(tokens)
    ]


def _segments(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The row's lines. A recording that was merged, discarded, deleted or could not be read arrives undecoded."""
    lines = row.get('transcript_segments')
    return [line for line in lines if isinstance(line, dict)] if isinstance(lines, list) else []


def _span(segment: Mapping[str, Any], origin: datetime) -> _Span:
    start = float(segment.get('start') or 0)
    end = max(float(segment.get('end') or 0), start)
    text = str(segment.get('original_text') or segment.get('text') or '')
    return origin + timedelta(seconds=start), origin + timedelta(seconds=end), text


def _replaced(card: Mapping[str, Any], held: set[Any]) -> list[_Span]:
    """The card's stored lines that no loaded recording holds any more (``held``: the ids they hold)."""
    stored = {s['id']: s for s in _segments(card) if s.get('id')}
    # The later pieces of a line the final pass split have ids of their own.
    still = {piece['id'] for sid in stored if sid in held for piece in expand_split(sid, stored)}
    return [_span(line, card['started_at']) for sid, line in stored.items() if sid not in still]


def repeats(cards: Iterable[Mapping[str, Any]], recordings: Mapping[str, Any]) -> dict[str, Hidden]:
    """Card id -> its recordings' new lines that the finished card already shows word for word in replaced ones."""
    if not enabled():
        return {}
    held = {s.get('id') for recording in recordings.values() for s in _segments(recording)}
    found = {}
    for card in cards:
        replaced = _replaced(card, held)
        if replaced and (hidden := _compare(card, replaced, recordings)):
            found[card['id']] = hidden
    return found


def _compare(card: Mapping[str, Any], replaced: list[_Span], recordings: Mapping[str, Any]) -> Hidden:
    on_card, claimed, new = {s.get('id') for s in _segments(card)}, [], {}
    for rid, recording in recordings.items():
        # Only a recording whose audio this card holds can have replaced its text here.
        claims = [(c['start'], c['end']) for c in recording.get('claims') or () if c['conversation_id'] == card['id']]
        origin = recording.get('started_at') or recording.get('recorded_start')
        # The words of one that is gone or arrived undecoded are not known to be replaced: nothing here can say so.
        if not claims or origin is None or not isinstance(recording.get('transcript_segments'), list):
            continue
        claimed += claims
        new.update(
            {(rid, s['id']): _span(s, origin) for s in _segments(recording) if s.get('id') not in {None, *on_card}}
        )
    replaced = [span for span in replaced if any(a <= span[0] + (span[1] - span[0]) / 2 <= b for a, b in claimed)]
    stored: list[_Word] = []
    lines = []
    for span in sorted(replaced):
        begin = len(stored)
        stored += _words(span)
        lines.append((_timed(span), range(begin, len(stored))))
    places: dict[str, list[int]] = {}
    for i, word in enumerate(stored):
        places.setdefault(word.token, []).append(i)
    # What an owner deleted must not come back because a clock is a little off.
    near = sync_repeats.WINDOW.total_seconds() if card.get('deleted') else NEAR
    found = []
    used: set[int] = set()
    for line, span in new.items():
        words, timed = _words(span), _timed(span)
        for old, run in lines:
            if same_line(timed, old):
                if [stored[i].token for i in run] == [word.token for word in words]:
                    found.append((False, abs(timed['start'] - old['start']), span[0], line, run))
                else:
                    used.update(run)  # the card's own check leaves this line out for these words
        for begin in places.get(words[0].token, []) if words else []:
            run = stored[begin : begin + len(words)]
            if [word.token for word in run] != [word.token for word in words]:
                continue
            whole = run[0].starts and run[-1].ends
            apart = max(abs(words[0].at - run[0].at), abs(words[-1].at - run[-1].at))
            if apart <= near and (whole or sum(_token_weight(w.token) for w in words) >= _MIN_REPEAT_WEIGHT):
                found.append((True, apart, span[0], line, range(begin, begin + len(words))))
    # First the lines the card's own check leaves out anyway, then the nearest.
    hidden: set[Line] = set()
    for _, _, _, line, run in sorted(found, key=lambda match: match[:4]):
        if line not in hidden and used.isdisjoint(run):
            hidden.add(line)
            used.update(run)
    return frozenset(hidden)
