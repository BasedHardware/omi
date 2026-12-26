"""A finished card does not show a line again when only its recording's text was replaced (v3 projection only).

A recording first carries the phone's words. The server's own transcript of the same audio can replace them later,
with new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a
stored line, and ``planner.present_in`` knows a new line only by its id or by nearly the same whole text, so the
card showed the words twice: in the phone's lines and in the server's. A server line that crosses the card's edge even
became a small card of its own, also when the card was deleted.

``repeats`` finds the new lines the card already shows word for word. It compares them with the replaced lines: the
card's stored lines that no loaded recording holds any more, in the time a recording it could read claims. A new line
is left out only when all of these hold:

- all its words, digits and signs stand there in a row, also across line breaks;
- its first and its last word are at most ``NEAR`` away in recorded time (six words or more of a deleted card:
  ``sync_repeats.WINDOW``). The words between them have no times of their own;
- they are at least ``sync_repeats.MIN_REPEAT_WORDS`` words, or whole stored lines: a "don't" or a "yes" inside another
  sentence proves nothing;
- nobody else can have said them: around each of these stored lines the other new lines hold less than half of its words
  (``_said_by_others``). Where the server heard a sentence twice, the card shows it stored and new;
- leaving it out takes no other line from the card: ``planner.build`` shows all new lines where a quality guard would.

In doubt the words show twice: one other word, a missed one, a clock that is off or the same words again, and the new
line is added whole, as before this rule. A line is never cut, and no wording is taken for another one. Stored lines
are never changed or removed. A line its owner corrected is compared by the words it was heard with
(``original_text``) and keeps the correction. Only the stored card and its recordings decide.
"""

import logging
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any, NamedTuple

import regex

from config.refactor_modes import default_on
from utils.conversations.final_pass_split import expand_split, unsplit_lines
from utils.conversations.v3 import sync_repeats
from utils.conversations.v3.sync_repeats import (
    _MIN_REPEAT_WEIGHT,  # pyright: ignore[reportPrivateUsage] -- one definition of a repeat
    _token_weight,  # pyright: ignore[reportPrivateUsage]
    WORD,
)

logger = logging.getLogger(__name__)

REPLACED_TEXT_ONCE_ENV = 'CONVERSATIONS_V3_REPLACED_TEXT_ONCE'
NEAR = 2.0  # seconds; how far apart two texts may time one word, as in ``same_line``
# A word, one digit of a script ``WORD`` leaves out, a sign that is said ("%", "$", a minus) or a mark inside a number.
_SAID = regex.compile(
    WORD.pattern + r'|[\p{N}\p{S}%‰#&@*/]|[-\u2212](?=\p{N})|(?<=\p{N})\p{P}(?=\p{N})', flags=regex.VERSION1
)

Line = tuple[str, str]  # (recording, line id)
Hidden = frozenset[Line]
_Span = tuple[datetime, datetime, str]


def enabled() -> bool:
    """Default on (ops kill switch): off adds the replaced text's new lines whole, as before."""
    return default_on(REPLACED_TEXT_ONCE_ENV)


def key(line: Mapping[str, Any]) -> tuple[Any, Any]:
    """A projection line's place in ``repeats``."""
    return line['conversation_id'], line['segment'].get('id')


def report(hidden: int) -> None:
    """One line per card a pass writes, with the count only."""
    if hidden:
        logger.info('event=v3_replaced_text_once hidden=%d', hidden)


def as_heard(segment: Mapping[str, Any]) -> Mapping[str, Any]:
    """The line with the words it was heard with. A loaded card shows its corrected lines corrected."""
    heard = segment.get('original_text')
    return segment if heard is None else {**segment, 'text': heard}


def compared(stored: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Every text of a card's stored lines that ``planner.present_in`` compares a new line with."""
    corrected = [s for s in stored if s.get('original_text') not in (None, s.get('text'))]
    heard = [as_heard(s) for s in stored]
    # A line the batch final pass split is still present by its pieces' joined text. The same speech recognised again
    # can say what was heard before or what the owner corrected it to.
    return [*heard, *unsplit_lines(heard), *corrected, *(unsplit_lines(stored) if corrected else ())]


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
    line: str  # the stored one's id


_Stored = tuple[float, float, list[str]]  # a stored line: its start, end and the words it was corrected to
_Said = tuple[Line | None, float, float, list[_Word]]  # a new line: its place, start, end and words


def _tokens(text: str) -> list[str]:
    return [unicodedata.normalize('NFC', match.group()).casefold() for match in _SAID.finditer(text)]


def _words(span: _Span, sid: str = '') -> list[_Word]:
    start, end, text = span
    tokens, long = _tokens(text), (end - start).total_seconds()
    last = len(tokens) - 1
    return [
        _Word(token, start.timestamp() + long * (i + 0.5) / len(tokens), i == 0, i == last, sid)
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


def _replaced(card: Mapping[str, Any], held: set[Any]) -> dict[str, _Span]:
    """The card's stored lines that no loaded recording holds any more (``held``: the ids they hold)."""
    stored = {s['id']: s for s in _segments(card) if s.get('id')}
    # The later pieces of a line the final pass split have ids of their own.
    still = {piece['id'] for sid in stored if sid in held for piece in expand_split(sid, stored)}
    return {sid: _span(line, card['started_at']) for sid, line in stored.items() if sid not in still}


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


def _compare(card: Mapping[str, Any], replaced: dict[str, _Span], recordings: Mapping[str, Any]) -> Hidden:
    stored = {s['id']: s for s in _segments(card) if s.get('id')}
    claimed: list[tuple[datetime, datetime]] = []
    new: list[tuple[Line | None, _Span]] = []  # None: a line that is never left out, but may use up stored words
    for rid, recording in recordings.items():
        origin = recording.get('started_at') or recording.get('recorded_start')
        # The words of one that is gone or arrived undecoded are not known to be replaced: nothing here can say so.
        if origin is None or not isinstance(recording.get('transcript_segments'), list):
            continue
        # Only a recording whose audio this card holds can have replaced its text here.
        claims = [(c['start'], c['end']) for c in recording.get('claims') or () if c['conversation_id'] == card['id']]
        claimed += claims
        ids = Counter(s.get('id') for s in _segments(recording))
        for s in _segments(recording):
            sid = s.get('id')
            line = (rid, sid) if claims and sid and sid not in stored and ids[sid] == 1 else None
            new.append((line, _span(s, origin)))
    words: list[_Word] = []
    lines: dict[str, _Stored] = {}
    for sid, span in sorted(replaced.items(), key=lambda item: item[1]):
        if any(a <= span[0] + (span[1] - span[0]) / 2 <= b for a, b in claimed):
            words += _words(span, sid)
            corrected = str(stored[sid].get('text') or '')
            lines[sid] = span[0].timestamp(), span[1].timestamp(), _tokens(corrected) if corrected != span[2] else []
    if not words:
        return frozenset()
    places: dict[str, list[int]] = {}
    for i, word in enumerate(words):
        places.setdefault(word.token, []).append(i)
    # What an owner deleted must not come back because a clock is a little off.
    far = sync_repeats.WINDOW.total_seconds() if card.get('deleted') else NEAR
    # Only lines around the card's replaced ones count: a stopped builder's waiting recordings bring many others.
    first = min(line[0] for line in lines.values()) - far - NEAR
    last = max(line[1] for line in lines.values()) + far + NEAR
    timed = ((line, span[0].timestamp(), span[1].timestamp(), span) for line, span in new)
    said = [(line, a, b, _words(span)) for line, a, b, span in timed if a <= last and b >= first]
    said.sort(key=lambda line: line[1])
    longest = max((b - a for _, a, b, _ in said), default=0)
    hidden: set[Line] = set()
    for n, (line, _, _, own) in enumerate(said):
        if line is None or not own:
            continue
        tokens = [word.token for word in own]
        long = sum(_token_weight(token) for token in tokens) >= _MIN_REPEAT_WEIGHT
        near = far if long else NEAR
        for begin in places.get(tokens[0], ()):
            run = words[begin : begin + len(own)]
            if (
                [word.token for word in run] == tokens
                and (long or (run[0].starts and run[-1].ends))
                and max(abs(own[0].at - run[0].at), abs(own[-1].at - run[-1].at)) <= near
                and not _said_by_others(n, run, lines, said, longest, near)
            ):
                hidden.add(line)
                break
    return frozenset(hidden)


def _said_by_others(
    n: int, run: list[_Word], stored: Mapping[str, _Stored], said: Sequence[_Said], longest: float, near: float
) -> bool:
    """Whether the other new lines around one of the run's stored lines hold half of its words too, however they are cut.

    Then those stored words may be another line's, and leaving this one out could take a saying from the card."""
    for sid in {word.line for word in run}:
        begin, end, corrected = stored[sid]
        # Every time a saying of this stored line may have, as ``same_line`` and ``near`` allow it, and ``NEAR`` more: where
        # the two texts' clocks differ, the wrong one of two sayings is the nearer one.
        first, last = begin - near - NEAR, end + near + NEAR
        low = bisect_left(said, first - longest, key=lambda line: line[1])
        high = bisect_right(said, last, key=lambda line: line[1])
        others = [word for m in range(low, high) if m != n and said[m][2] >= first for word in said[m][3]]
        heard = [word.token for word in sorted(others, key=lambda word: word.at)]
        # The same speech recognised again can also say what the owner corrected the line to.
        for tokens in ([word.token for word in run if word.line == sid], corrected):
            blocks = SequenceMatcher(None, tokens, heard, autojunk=False).get_matching_blocks()
            if tokens and 2 * sum(block.size for block in blocks) >= len(tokens):
                return True
    return False
