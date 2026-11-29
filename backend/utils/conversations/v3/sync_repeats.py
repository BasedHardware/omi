"""Hide the repeat of speech a device-sync line shares with the live transcript (v3 projection only).

A pendant keeps a safety copy of what it streams. When the live session drops, the copy syncs in later and
is transcribed a second time with different line breaks, so its lines straddle, cut short or extend the live
lines that already hold the same words. Intake dedupe keeps nearly all of it: whole-batch targeting cuts audio
only on strong proof, merge dedupe needs an identical tokenisation of eight or more tokens, lineage dedupe needs
capture proof and a live window covering every word, and ``outline.stretches`` drops another recording's line
only when it is 0.92 similar as a whole. The copy then shows beside the live lines it repeats.

``hide`` compares each ``sync:`` line with the projection's other lines by three-word phrases, as
``word_pieces.repeats_another_provider`` does (a contraction is one word), and in recorded time: a phrase counts only against the same
phrase of another line at most ``WINDOW`` away (word times are spread evenly over each line's span). A run of
at least ``MIN_REPEAT_WORDS`` words the other lines already hold is a repeat. What is left of the line is kept
when it is a run of at least ``MIN_KEPT_WORDS`` words (speech only the copy heard) and dropped when it is only
a cut-off word or two at a line break. Each phrase of another line accounts for one repeat, nearest first and
in time order, so a sentence said again after the live stream dropped stays. Stored segments are never changed:
``CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE=off`` shows every line again on the next projection.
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


def _timed_phrases(start: datetime, end: datetime, tokens: list[str]) -> list[tuple[tuple[str, ...], float]]:
    """Each three-word phrase with the estimated instant (epoch seconds) of its first word."""
    origin, span = start.timestamp(), (end - start).total_seconds()
    step = span / len(tokens) if tokens else 0.0
    return [(tuple(tokens[i : i + 3]), origin + step * (i + 0.5)) for i in range(len(tokens) - 2)]


def _tokens(text: str) -> list[str]:
    return [match.group().lower() for match in _WORD.finditer(text or '')]


class Cover:
    """A line that may hold a sync line's words: its recorded span and its unspent, timed phrases."""

    __slots__ = ('start', 'end', 'phrases')

    def __init__(self, start: datetime, end: datetime, text: str):
        self.start, self.end = start, end
        # An occurrence is None once spent.
        self.phrases: dict[tuple[str, ...], list[Optional[float]]] = {}
        for phrase, at in _timed_phrases(start, end, _tokens(text)):
            self.phrases.setdefault(phrase, []).append(at)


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
    """``line`` showing only the ``kept`` word runs, its span cut in proportion to the words it keeps."""
    text = line['text']
    pieces = []
    for begin, stop in kept:
        left, right = words[begin].start(), words[stop - 1].end()
        while right < len(text) and not text[right].isspace():
            right += 1  # closing punctuation of the last kept word
        pieces.append(text[left:right])
    shown = _CUT.join(pieces)
    span = line['end'] - line['start']
    start = line['start'] + span * (kept[0][0] / len(words))
    end = line['start'] + span * (kept[-1][1] / len(words))
    origin = line['start'] - timedelta(seconds=float(line['segment'].get('start') or 0))
    segment = dict(
        line['segment'], text=shown, start=(start - origin).total_seconds(), end=(end - origin).total_seconds()
    )
    return {**line, 'text': shown, 'start': start, 'end': end, 'segment': segment}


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


def _match(nearby: list[Cover], phrase: tuple[str, ...], at: float, taken: set) -> Optional[tuple[Cover, int]]:
    """The nearest unspent occurrence of ``phrase`` within ``WINDOW`` of ``at`` (not already ``taken``)."""
    best, best_gap = None, WINDOW.total_seconds()
    for cover in nearby:
        for index, when in enumerate(cover.phrases.get(phrase, ())):
            if when is None or (id(cover), phrase, index) in taken:
                continue
            if abs(when - at) <= best_gap:
                best, best_gap = (cover, index), abs(when - at)
    return best


def hide(
    lines: list[dict], covering: Iterable[Cover], *, spent: Iterable[dict] = (), report: Optional[dict] = None
) -> list[dict]:
    """``lines`` with the repeated words of each sync line removed (the line dropped when nothing new is left).

    ``lines`` are ``outline.stretches`` lines (recorded ``start``/``end``, ``text``, ``segment``). ``covering``
    are the non-sync lines the projection keeps, and the ones it hides for a deleted span (a deleted live line
    does not bring its sync copy back). ``spent`` are sync lines the projection already hides (an exact
    duplicate, a deleted span): they use up the phrases they repeat, in time order with ``lines``, and are not
    returned, so a later genuine repeat is not taken for their copy. ``report`` counts ``dropped`` and
    ``trimmed`` lines.
    """
    covering = sorted(covering, key=lambda c: c.start)
    if not covering or not any(is_sync(line['segment']) for line in lines):
        return lines
    starts = [c.start for c in covering]
    longest = max(c.end - c.start for c in covering)
    hidden: list[dict[str, Any]] = [{**line, 'conversation_id': '', '_spent': True} for line in spent]
    pending: list[dict[str, Any]] = [*lines, *hidden]
    out: list[dict] = []
    for line in sorted(pending, key=lambda l: (l['start'], l['conversation_id'])):
        quiet = line.get('_spent', False)
        if not is_sync(line['segment']):
            out.append(line)
            continue
        words = list(_WORD.finditer(line['text']))
        tokens = [match.group().lower() for match in words]
        nearby = _nearby(covering, starts, longest, line) if len(tokens) >= MIN_REPEAT_WORDS else []
        taken: set = set()
        matched: list[tuple[int, Cover, tuple[str, ...], int]] = []
        covered = [False] * len(tokens)
        for position, (phrase, at) in enumerate(_timed_phrases(line['start'], line['end'], tokens) if nearby else ()):
            found = _match(nearby, phrase, at, taken)
            if found is not None:
                taken.add((id(found[0]), phrase, found[1]))
                matched.append((position, found[0], phrase, found[1]))
                covered[position : position + 3] = [True, True, True]
        repeated = [False] * len(tokens)
        for begin, stop in _runs(covered, True):
            if stop - begin >= MIN_REPEAT_WORDS:
                repeated[begin:stop] = [True] * (stop - begin)
        if not any(repeated):
            if not quiet:
                out.append(line)
            continue
        for position, cover, phrase, index in matched:
            if all(repeated[position : position + 3]):
                cover.phrases[phrase][index] = None  # spent: this occurrence is accounted for
        if quiet:
            continue
        kept = [run for run in _runs(repeated, False) if run[1] - run[0] >= MIN_KEPT_WORDS]
        if report is not None:
            key = 'trimmed' if kept else 'dropped'
            report[key] = report.get(key, 0) + 1
        if kept:
            out.append(_trimmed(line, words, kept))
    return out
