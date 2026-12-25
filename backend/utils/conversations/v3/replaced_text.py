"""A finished card shows the words of a recording once when the recording's text is replaced (v3 projection only).

A recording first carries the phone's words. The server's own transcript of the same audio can replace them later,
with new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a
stored line, and ``planner.present_in`` knows a new line only by its id or by nearly the same whole text, so the
card showed every word twice: in the phone's line and in the server's. A server line that crosses the card's edge
even became a small card of its own, also when the card was deleted.

``repeats`` compares the recording's lines with the replaced ones: the card's stored lines that no loaded recording
holds any more. The words of both are aligned in order, at most ``sync_repeats.WINDOW`` apart in recorded time, and
each stored word answers for one new word, so a sentence said twice stays twice. A new line loses:

- a run of at least ``sync_repeats.MIN_REPEAT_WORDS`` aligned words, or a shorter one that is nearly the whole line;
- a few other words between two such runs, where the card has about as many of its own: two recognisers heard the
  same speech differently, and the stored wording stays;
- what is left between them when it is under ``sync_repeats.MIN_KEPT_WORDS`` words.

Every other word is new speech and is added. Stored lines are never changed or removed. A line its owner corrected is
compared by the words it was heard with (``original_text``) and keeps the correction. The answer depends only on the
stored card and its recordings, so the next pass decides the same.
"""

import logging
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from config.refactor_modes import default_on
from utils.conversations.final_pass_split import MAX_CHAIN, split_segment_id, unsplit_lines
from utils.conversations.v3 import sync_repeats
from utils.conversations.v3.sync_repeats import (
    _MIN_KEPT_WEIGHT,  # pyright: ignore[reportPrivateUsage] -- one definition of a repeat
    _MIN_REPEAT_WEIGHT,  # pyright: ignore[reportPrivateUsage]
    _token_weight,  # pyright: ignore[reportPrivateUsage]
    _tokens,  # pyright: ignore[reportPrivateUsage]
)

logger = logging.getLogger(__name__)

REPLACED_TEXT_ONCE_ENV = 'CONVERSATIONS_V3_REPLACED_TEXT_ONCE'
# The order of the lines can differ where people talk over each other. Each round aligns what the last one left.
_ROUNDS = 3
_PHRASE = 3  # words; shorter runs say nothing, except a short line that repeats this close to where it was said
_NEAR = 3.0  # seconds

_Span = tuple[datetime, datetime, str]
Repeats = dict[tuple[str, str], list[bool]]  # (recording, line id) -> per word of the line, whether it is new


def enabled() -> bool:
    """Default on (ops kill switch): off adds the replaced text's new lines whole, as before."""
    return default_on(REPLACED_TEXT_ONCE_ENV)


class _Word(NamedTuple):
    token: str
    at: float  # epoch seconds: the words are spread evenly over their line
    line: int


class _Run(NamedTuple):
    """New words ``new`` answered by stored words ``old`` (first, last); ``size`` pairs of the same word."""

    new: tuple[int, int]
    old: tuple[int, int]
    size: int


def _words(spans: list[_Span]) -> list[_Word]:
    found = []
    for line, (start, end, text) in enumerate(spans):
        tokens = _tokens(text)
        origin, span = start.timestamp(), (end - start).total_seconds()
        found.extend(_Word(token, origin + span / len(tokens) * (i + 0.5), line) for i, token in enumerate(tokens))
    return found


def _weight(words: list[_Word]) -> int:
    return sum(_token_weight(word.token) for word in words)


def _align(new: list[_Word], old: list[_Word], shown: set[int], used: set[int]) -> list[tuple[int, int]]:
    """Pairs (new word, stored word) of the best alignment in order, without the ``shown`` and ``used`` ones.

    Two words pair when they are the same, at most ``WINDOW`` apart. A pair that continues the one before it counts
    more, and of equal alignments the one closest in time wins."""
    window = sync_repeats.WINDOW.total_seconds()
    places: dict[str, list[int]] = {}
    for j, word in enumerate(old):
        if j not in used:
            places.setdefault(word.token, []).append(j)
    best = [(0.0, -1)] * (len(old) + 1)  # Fenwick tree over the stored words: the best pair that ends before one
    pairs: list[tuple[int, int, int]] = []  # new word, stored word, the pair before
    ended: dict[tuple[int, int], tuple[float, int]] = {}
    for i, word in enumerate(new):
        found = []
        for j in places.get(word.token, ()) if i not in shown else ():
            apart = abs(old[j].at - word.at) / window
            if apart > 1:
                continue
            score, k = (0.0, -1), j
            while k > 0:
                score = max(score, best[k])
                k -= k & -k
            if (i - 1, j - 1) in ended:
                before = ended[i - 1, j - 1]
                score = max(score, (before[0] + 1, before[1]))
            found.append((j, (score[0] + 1 - apart / 100, len(pairs))))
            pairs.append((i, j, score[1]))
        for j, scored in found:
            ended[i, j] = scored
            k = j + 1
            while k <= len(old):
                best[k] = max(best[k], scored)
                k += k & -k
    result, at = [], max(ended.values(), default=(0.0, -1))[1]
    while at >= 0:
        i, j, at = pairs[at]
        result.append((i, j))
    return result[::-1]


def _runs(new: list[_Word], old: list[_Word], pairs: list[tuple[int, int]], sizes: Mapping[int, int]) -> list[_Run]:
    """Pairs that continue one another: a phrase, or all of a shorter line. Runs with only a few other words between
    them, about as many on both sides, are one run; a short line the card has no words for is not."""
    runs: list[_Run] = []
    for i, j in pairs:
        if runs and (runs[-1].new[1], runs[-1].old[1]) == (i - 1, j - 1):
            runs[-1] = _Run((runs[-1].new[0], i), (runs[-1].old[0], j), runs[-1].size + 1)
        else:
            runs.append(_Run((i, i), (j, j), 1))
    joined: list[_Run] = []
    for run in runs:
        (first, last), (left, right) = run.new, run.old
        whole_line = new[first].line == new[last].line and run.size == sizes[new[first].line]
        if run.size < _PHRASE and not (whole_line and abs(new[first].at - old[left].at) <= _NEAR):
            continue
        if joined:
            before = joined[-1]
            words, stored = new[before.new[1] + 1 : first], old[before.old[1] + 1 : left]
            in_lines = Counter(word.line for word in words)
            whole_lines = sum(count for line, count in in_lines.items() if count == sizes[line])
            if (
                max(len(words), len(stored)) <= min(before.size, run.size)
                and _weight(words) - _weight(stored) < _MIN_KEPT_WEIGHT
                and whole_lines <= len(stored)
            ):
                joined[-1] = _Run((before.new[0], last), (before.old[0], right), before.size + run.size)
                continue
        joined.append(run)
    return joined


def _shown(new: list[_Word], old: list[_Word]) -> set[int]:
    """The new words the stored ones already show."""
    shown: set[int] = set()
    used: set[int] = set()
    lines: dict[int, list[_Word]] = {}
    for word in new:
        lines.setdefault(word.line, []).append(word)
    sizes = {line: len(words) for line, words in lines.items()}
    for _ in range(_ROUNDS):
        before = len(shown)
        for run in _runs(new, old, _align(new, old, shown, used), sizes):
            first, last = run.new
            words, line = new[first : last + 1], lines[new[first].line]
            nearly_whole = new[last].line == new[first].line and (
                2 * len(words) >= len(line) and _weight(line) - _weight(words) < _MIN_KEPT_WEIGHT
            )
            if _weight(words) >= _MIN_REPEAT_WEIGHT or nearly_whole:
                shown.update(range(first, last + 1))
                used.update(range(run.old[0], run.old[1] + 1))
        if len(shown) == before:
            break
    return shown


def _new_words(new: list[_Word], shown: set[int]) -> list[bool]:
    """Per new word whether it is added: a run of new words that is long enough, across line breaks too. (A line
    without a shown word is not trimmed at all, however short.)"""
    kept = [False] * len(new)
    begin = 0
    for i in range(len(new) + 1):
        if i < len(new) and i not in shown:
            continue
        if _weight(new[begin:i]) >= _MIN_KEPT_WEIGHT:
            kept[begin:i] = [True] * (i - begin)
        begin = i + 1
    return kept


def _replaced(card: Mapping[str, Any], held: set[Any]) -> list[_Span]:
    """The card's stored lines that no loaded recording holds any more (``held``: the ids they hold)."""
    stored = card.get('transcript_segments') or []
    if all(s.get('id') in held or not s.get('id') for s in stored):
        return []
    # The later pieces of a line the final pass split have ids of their own.
    pieces = {split_segment_id(s['id'], k) for s in stored if s.get('id') in held for k in range(1, MAX_CHAIN)}
    gone = [s for s in stored if s.get('id') and s['id'] not in held | pieces]
    return sorted((_span(s, card['started_at']) for s in gone), key=lambda span: span[:2])


def _span(segment: Mapping[str, Any], origin: datetime) -> _Span:
    start = float(segment.get('start') or 0)
    end = max(float(segment.get('end') or 0), start)
    text = str(segment.get('original_text') or segment.get('text') or '')
    return origin + timedelta(seconds=start), origin + timedelta(seconds=end), text


def repeats(cards: Iterable[Mapping[str, Any]], recordings: Mapping[str, Any]) -> dict[str, Repeats]:
    """Card id -> which words of its recordings' new lines the finished card does not show yet. Only cards whose
    text was replaced, and only lines they show at least in part."""
    if not enabled():
        return {}
    held = {s.get('id') for r in recordings.values() for s in r.get('transcript_segments') or ()}
    found = {}
    for card in cards:
        replaced = _replaced(card, held)
        if replaced and (words := _compare(card, replaced, recordings)):
            hidden = sum(not any(kept) for kept in words.values())
            logger.info('event=v3_replaced_text_once hidden=%d trimmed=%d', hidden, len(words) - hidden)
            found[card['id']] = words
    return found


def _compare(card: Mapping[str, Any], replaced: list[_Span], recordings: Mapping[str, Any]) -> Repeats:
    stored = card['transcript_segments']
    on_card = {s.get('id'): _span(s, card['started_at'])[2].strip() for s in [*stored, *unsplit_lines(stored)]}
    slack = sync_repeats.WINDOW
    result: Repeats = {}
    for rid, recording in recordings.items():
        # Only a recording whose audio this card holds can have replaced its text here.
        claims = [
            (c['start'] - slack, c['end'] + slack)
            for c in recording.get('claims') or ()
            if c['conversation_id'] == card['id']
        ]
        origin = recording.get('started_at') or recording.get('recorded_start')
        if not claims or origin is None:
            continue

        def near(span: _Span) -> bool:
            return any(a <= span[1] and span[0] <= b for a, b in claims)

        lines = [
            (s['id'], span)
            for s in recording.get('transcript_segments') or ()
            # A line the card holds in full needs no answer and takes none. One it holds in part is compared again.
            if s.get('id') and on_card.get(s['id']) != (span := _span(s, origin))[2].strip() and near(span)
        ]
        lines.sort(key=lambda line: line[1][:2])
        new, old = _words([span for _, span in lines]), _words([span for span in replaced if near(span)])
        shown = _shown(new, old) if new and old else set()
        kept = _new_words(new, shown)
        begin = 0
        for sid, count in ((sid, len(_tokens(span[2]))) for sid, span in lines):
            if not shown.isdisjoint(range(begin, begin + count)):
                result[rid, sid] = kept[begin : begin + count]
            begin += count
    return result


def trim(lines: Iterable[dict], words: Mapping[tuple[str, str], list[bool]]) -> list[dict]:
    """``lines`` with only the words the card does not show yet; one it shows in full is marked
    ``sync_repeats.HIDDEN``. ``words``: the card's entry of ``repeats``."""
    result = []
    for line in lines:
        kept = words.get((line['conversation_id'], line['segment'].get('id')))
        if kept is not None:
            own = list(sync_repeats.WORD.finditer(line['text']))
            if not any(kept):
                line = {**line, sync_repeats.HIDDEN: True}
            elif len(own) == len(kept):  # another rule may have trimmed the line already
                line = sync_repeats.trim_to_words(line, own, kept)
        result.append(line)
    return result
