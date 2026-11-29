"""Hide the repeat of speech a device-sync line shares with the live transcript (v3 projection only).

A pendant keeps a safety copy of what it streams. When the live session drops, the copy syncs in later and
is transcribed a second time with different line breaks, so its lines straddle, cut short or extend the live
lines that already hold the same words. Intake dedupe keeps nearly all of it: whole-batch targeting cuts audio
only on strong proof, merge dedupe needs an identical tokenisation of eight or more tokens, lineage dedupe needs
capture proof and a live window covering every word, and ``outline.stretches`` drops another recording's line
only when it is 0.92 similar as a whole. The copy then shows beside the live lines it repeats.

``hide`` compares each ``sync:`` line with the projection's other lines by three-word phrases, as
``word_pieces.repeats_another_provider`` does (a contraction is one word), and in recorded time: a phrase counts
only against the same phrase of another line at most ``WINDOW`` away (word times are spread evenly over each
line's span). A repeat is a run of at least ``MIN_REPEAT_WORDS`` of the line's words that continues word by word
through the other lines (from the end of one into the start of the next): two phrases from unrelated sentences
never join into one. What is left of the line is kept when it is a run of at least ``MIN_KEPT_WORDS`` words
(speech only the copy heard) and hidden with the repeat when it is only a cut-off word or two at a line break.
Each phrase of another line accounts for one repeat, nearest first and in time order, so a sentence said again
after the live stream dropped stays.

Only what the conversation shows changes. A hidden line stays in the projection, marked ``HIDDEN``, and a trimmed
line keeps its segment id and recorded span with shorter text, so grouping, ownership, audio claims and playback
pieces are exactly as without this rule; ``planner.build`` leaves hidden lines out of the transcript. Stored
recording segments are never changed: ``CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE=off`` shows every line again on the
next projection.
"""

import bisect
import re
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Optional

from config.refactor_modes import default_on

SYNC_REPEAT_DEDUPE_ENV = 'CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE'
SYNC_SCOPE = 'sync:'
# Lines that never cover a sync line: other sync copies, and speech moved over from a legacy conversation
# (not known to be an independent capture).
NOT_COVERING = (SYNC_SCOPE, 'legacy-conversation:')
# How far apart in recorded time one phrase of the two captures may sit. The incident's two clocks differed by
# under 3 s; the even spread of words over a line adds a few seconds on a long line. A repeat said more than
# this after the speech it repeats is never matched to it.
WINDOW = timedelta(seconds=10)
# Six words, counting a contraction as one: two people can say a common five-word phrase ("I don't know what
# to") seconds apart, while a re-transcribed copy repeats whole clauses.
MIN_REPEAT_WORDS = 6
MIN_KEPT_WORDS = 3
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_CUT = ' … '


def enabled() -> bool:
    """Default on (ops kill switch): off shows every sync line on the next projection."""
    return default_on(SYNC_REPEAT_DEDUPE_ENV)


def _scope(segment: Mapping[str, Any]) -> str:
    return str(segment.get('speaker_id_scope') or '')


def is_sync(segment: Mapping[str, Any]) -> bool:
    return _scope(segment).startswith(SYNC_SCOPE)


def covers(segment: Mapping[str, Any]) -> bool:
    return not _scope(segment).startswith(NOT_COVERING)


# Set on a projection line whose words another capture already shows: kept for grouping, ownership and audio,
# left out of the transcript.
HIDDEN = '_sync_repeat_hidden'
_SPENT = '_sync_repeat_spent'
# Lines of one sync recording this close together are read as one stream: a copy that splits a sentence into short
# lines repeats it as a whole (``word_pieces`` joins one stream's pieces across the same pause).
STREAM_GAP = timedelta(seconds=3)


def _timed_phrases(start: datetime, end: datetime, tokens: list[str]) -> list[tuple[tuple[str, ...], float]]:
    """Each three-word phrase with the estimated instant (epoch seconds) of its first word."""
    origin, span = start.timestamp(), (end - start).total_seconds()
    step = span / len(tokens) if tokens else 0.0
    return [(tuple(tokens[i : i + 3]), origin + step * (i + 0.5)) for i in range(len(tokens) - 2)]


def _tokens(text: str) -> list[str]:
    return [match.group().lower() for match in _WORD.finditer(text or '')]


class Cover:
    """A line that may hold a sync line's words: its recorded span, its length and its unspent, timed phrases."""

    __slots__ = ('start', 'end', 'size', 'order', 'phrases')

    def __init__(self, start: datetime, end: datetime, text: str):
        self.start, self.end = start, end
        tokens = _tokens(text)
        self.size = len(tokens)
        self.order = 0  # position among the covering lines in recorded order (set by ``hide``)
        # phrase -> [[instant, word position]]; the instant is None once the occurrence is spent.
        self.phrases: dict[tuple[str, ...], list[list[Any]]] = {}
        for position, (phrase, at) in enumerate(_timed_phrases(start, end, tokens)):
            self.phrases.setdefault(phrase, []).append([at, position])


def _runs(flags: list[bool], value: bool) -> list[tuple[int, int]]:
    """``[start, stop)`` index runs where ``flags`` equals ``value``."""
    runs, begin = [], None
    for index, flag in enumerate([*flags, not value]):
        if flag == value and begin is None:
            begin = index
        elif flag != value and begin is not None:
            runs.append((begin, index))
            begin = None
    return runs


def _trimmed(line: dict, words: list[re.Match], kept: list[tuple[int, int]]) -> dict:
    """``line`` showing only the ``kept`` word runs. Its segment id and recorded span stay as stored."""
    text = line['text']
    pieces = []
    for begin, stop in kept:
        left, right = words[begin].start(), words[stop - 1].end()
        while right < len(text) and not text[right].isspace():
            right += 1  # closing punctuation of the last kept word
        pieces.append(text[left:right])
    shown = _CUT.join(pieces)
    return {**line, 'text': shown, 'segment': dict(line['segment'], text=shown)}


def _nearby(covering: list[Cover], starts: list[datetime], longest: timedelta, line: Mapping[str, Any]) -> list:
    """Covering lines whose span comes within ``WINDOW`` of ``line``'s."""
    low, high = line['start'] - WINDOW, line['end'] + WINDOW
    found = []
    index = bisect.bisect_right(starts, high)
    while index > 0:
        index -= 1
        if covering[index].start < low - longest:
            break
        if covering[index].end >= low:
            found.append(covering[index])
    return found


def _after(word: tuple[int, int], sizes: list[int]) -> tuple[int, int]:
    """The covering word that follows ``(cover order, word position)``: the next word, else the next line's first."""
    order, position = word
    return (order, position + 1) if position + 1 < sizes[order] else (order + 1, 0)


def _match(nearby: list[Cover], phrase: tuple[str, ...], at: float, taken: set, follows: Optional[tuple[int, int]]):
    """The unspent occurrence of ``phrase`` within ``WINDOW`` of ``at`` (not already ``taken``) that continues
    the previous phrase's match (starting at ``follows``), else the nearest; ``(cover, slot)`` or None."""
    best, best_rank = None, None
    for cover in nearby:
        for slot, (when, position) in enumerate(cover.phrases.get(phrase, ())):
            if when is None or (id(cover), phrase, slot) in taken or abs(when - at) > WINDOW.total_seconds():
                continue
            rank = ((cover.order, position) != follows, abs(when - at))
            if best_rank is None or rank < best_rank:
                best, best_rank = (cover, slot), rank
    return best


def _streams(lines: list[dict]) -> list[list[dict]]:
    """Sync lines in recorded order, grouped into runs of one recording with pauses of at most ``STREAM_GAP``."""
    streams: list[list[dict]] = []
    last: dict[tuple[str, bool], list[dict]] = {}
    for line in lines:
        key = (line.get('conversation_id', ''), bool(line.get(_SPENT)))
        stream = last.get(key)
        if stream is not None and stream is streams[-1] and line['start'] - stream[-1]['end'] <= STREAM_GAP:
            stream.append(line)
        else:
            stream = [line]
            streams.append(stream)
            last[key] = stream
    return streams


def _repeated(stream, nearby, sizes, quiet):
    """Per word of ``stream`` (its lines' words in order): whether it is part of a repeat; spends what it repeats."""
    words = [(index, match) for index, line in enumerate(stream) for match in _WORD.finditer(line['text'])]
    tokens = [match.group().lower() for _, match in words]
    times = []
    for line in stream:
        count = len(_tokens(line['text']))
        origin, span = line['start'].timestamp(), (line['end'] - line['start']).total_seconds()
        times.extend(origin + span / count * (i + 0.5) for i in range(count))
    taken: set = set()
    matched: list[tuple[int, Cover, tuple[str, ...], int]] = []
    aligned: list[Optional[tuple[int, int]]] = [None] * len(tokens)  # the covering word each word repeats
    follows = None
    for position in range(len(tokens) - 2 if nearby else 0):
        phrase = tuple(tokens[position : position + 3])
        found = _match(nearby, phrase, times[position], taken, follows)
        follows = None
        if found is None:
            continue
        cover, slot = found
        taken.add((id(cover), phrase, slot))
        matched.append((position, cover, phrase, slot))
        start = cover.phrases[phrase][slot][1]
        follows = (cover.order, start + 1)  # a phrase lies inside one covering line
        for offset in range(3):
            if aligned[position + offset] is None:
                aligned[position + offset] = (cover.order, start + offset)
    # A repeat is a chain of words that follow one another in the covering lines too.
    repeated = [False] * len(tokens)
    begin = 0
    for index in range(1, len(tokens) + 1):
        previous = aligned[index - 1]
        current = aligned[index] if index < len(tokens) else None
        if previous is not None and current is not None and _after(previous, sizes) == current:
            continue
        if previous is not None and index - begin >= MIN_REPEAT_WORDS:
            repeated[begin:index] = [True] * (index - begin)
        begin = index
    for position, cover, phrase, slot in matched:
        if quiet or all(repeated[position : position + 3]):
            cover.phrases[phrase][slot][0] = None  # spent: this occurrence is accounted for
    return words, repeated


def hide(
    lines: list[dict], covering: Iterable[Cover], *, spent: Iterable[dict] = (), report: Optional[dict] = None
) -> list[dict]:
    """``lines`` with each sync line's repeat of other lines hidden: the line marked ``HIDDEN`` when nothing new
    is left, else its text trimmed to the new words.

    ``lines`` are ``outline.stretches`` lines (recorded ``start``/``end``, ``text``, ``segment``). ``covering``
    are the non-sync lines the projection keeps, and the ones it hides for a deleted span (a deleted live line
    does not bring its sync copy back). Consecutive lines of one sync recording are matched as one stream
    (``STREAM_GAP``), so a copy split into short lines still repeats the sentence it splits. ``spent`` are sync
    lines the projection already hides (an exact duplicate, a deleted span): in time order with ``lines``, they use
    up every phrase they match, however short, and are not returned, so a later genuine repeat is not taken for
    their copy. ``report`` counts ``hidden`` and ``trimmed`` lines.
    """
    covering = sorted(covering, key=lambda c: c.start)
    if not covering or not any(is_sync(line['segment']) for line in lines):
        return lines
    for order, cover in enumerate(covering):
        cover.order = order
    sizes = [cover.size for cover in covering]
    starts = [c.start for c in covering]
    longest = max(c.end - c.start for c in covering)
    pending: list[dict[str, Any]] = [*lines, *({**line, _SPENT: True} for line in spent)]
    pending.sort(key=lambda l: (l['start'], l.get('conversation_id', '')))
    shown: dict[int, dict] = {}
    for stream in _streams([line for line in pending if is_sync(line['segment'])]):
        quiet = bool(stream[0].get(_SPENT))
        span = {'start': stream[0]['start'], 'end': max(line['end'] for line in stream)}
        nearby = _nearby(covering, starts, longest, span)
        words, repeated = _repeated(stream, nearby, sizes, quiet)
        if quiet:
            continue
        for index, line in enumerate(stream):
            mine = [position for position, (owner, _) in enumerate(words) if owner == index]
            flags = [repeated[position] for position in mine]
            if not any(flags):
                continue
            kept = [run for run in _runs(flags, False) if run[1] - run[0] >= MIN_KEPT_WORDS]
            if report is not None:
                key = 'trimmed' if kept else 'hidden'
                report[key] = report.get(key, 0) + 1
            own = [match for owner, match in words if owner == index]
            shown[id(line)] = _trimmed(line, own, kept) if kept else {**line, HIDDEN: True}
    return [shown.get(id(line), line) for line in pending if not line.get(_SPENT)]
