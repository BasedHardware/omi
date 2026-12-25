"""A finished card shows the words of a recording once when the recording's text is replaced (v3 projection only).

A recording first carries the phone's words. The server's own transcript of the same audio can replace them later,
with new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a
stored line, and ``planner.present_in`` knows a new line only by its id or by nearly the same whole text, so the
card showed every word twice: in the phone's line and in the server's. A server line that crosses the card's edge
even became a small card of its own, also when the card was deleted.

``repeats`` compares the recording's lines with the replaced ones: the card's stored lines that no loaded recording
holds any more, in the time a recording it could read claims. The words of both are aligned in order, at most
``sync_repeats.WINDOW`` apart in recorded time. Each stored word answers for one new word, also across recordings that
follow one another, so a sentence said twice stays twice; only two recordings of the same moment share an answer. For
the same reason ``planner.present_in`` does not find a stored line that has answered again by its text. A new line
loses:

- a run of at least ``sync_repeats.MIN_REPEAT_WORDS`` aligned words, or a shorter one that is nearly the whole line
  (one or two other words inside it do not end the run);
- other words next to such a run that sound like what the card has at that moment (``_alike``): two recognisers heard
  the same speech differently, and the stored wording stays. A number in digits is never another wording.

Every other word is new speech and is added, even a single one: "call the doctor" on the card and "call the doctor at
three" in the new text add "at three". So is a sentence that only shares its place with another one.

Where the two texts time the same speech further apart than the window, the words show twice, as before this rule.
Guessing that difference from repeated phrases (``sync_offset``) hid sentences people really said again.

Stored lines are never changed or removed. A line its owner corrected is compared by the words it was heard with
(``original_text``) and keeps the correction. The answer depends only on the stored card and its recordings. The next
pass finds the lines this one added by their ids; at worst it adds one more short word, it never hides more.
"""

import logging
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any, NamedTuple

from config.refactor_modes import default_on
from utils.conversations.final_pass_split import expand_split, unsplit_lines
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
_NEAR = 3.0  # seconds; also how far apart two wordings of one moment can be
# Share of the same letters in order. Two wordings of one speech measured 0.6 to 1 on 14 of 17 samples ("fifty" and
# "15" have none); 99 of 100 pairs of different speech stayed under 0.5 from three words on, 0.6 for one word.
_SAME_LETTERS = 0.6
_LONGEST_WORDING = 40  # words

_Span = tuple[datetime, datetime, str]
_Claim = tuple[datetime, datetime]
_Lines = list[tuple[tuple[str, str], _Span]]  # of (recording, line id), in recorded order
Repeats = dict[tuple[str, str], list[bool]]  # (recording, line id) -> per word of the line, whether it is new


class Compared(NamedTuple):
    """What ``repeats`` found for one card: the new lines that lose a word, and the ids of the stored lines whose words
    stand for them. Such a line has given its answer: ``planner.present_in`` must not find it again by its text."""

    words: Repeats
    answered: frozenset[str]


NOTHING = Compared({}, frozenset())


def enabled() -> bool:
    """Default on (ops kill switch): off adds the replaced text's new lines whole, as before."""
    return default_on(REPLACED_TEXT_ONCE_ENV)


class _Word(NamedTuple):
    token: str
    at: float  # epoch seconds: the words are spread evenly over their line
    line: int  # its index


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


def _align(
    new: list[_Word], old: list[_Word], shown: set[int], used: set[int], taken: Mapping[int, float]
) -> list[tuple[int, int]]:
    """Pairs (new word, stored word) of the best alignment in order, without the ``shown`` and ``used`` ones.

    Two words pair when they are the same, at most ``WINDOW`` apart. A stored word another recording has ``taken``
    pairs only with a word of that same moment. A pair that continues the one before it counts more, and of equal
    alignments the one closest in time wins."""
    window = sync_repeats.WINDOW.total_seconds()
    places: dict[str, list[tuple[float, int]]] = {}
    for j, word in enumerate(old):
        if j not in used:
            places.setdefault(word.token, []).append((word.at, j))
    for instants in places.values():
        instants.sort()
    best = [(0.0, -1)] * (len(old) + 1)  # Fenwick tree over the stored words: the best pair that ends before one
    pairs: list[tuple[int, int, int]] = []  # new word, stored word, the pair before
    ended: dict[tuple[int, int], tuple[float, int]] = {}
    for i, word in enumerate(new):
        found = []
        near = places.get(word.token, []) if i not in shown else []
        begin, stop = bisect_left(near, (word.at - window, -1)), bisect_right(near, (word.at + window, len(old)))
        for at, j in near[begin:stop]:
            if abs(taken.get(j, word.at) - word.at) > _NEAR:
                continue
            apart = abs(at - word.at) / window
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


def _alike(words: list[_Word], stored: list[_Word]) -> list[bool]:
    """Per word whether ``stored`` can be another wording of it: two recognisers often write the same sounds
    differently. None is when most letters differ; else a word is that has more than half of its letters there.
    "15" and "150" look alike and say different things, so a word with a digit never is."""
    if not stored or max(len(words), len(stored)) > _LONGEST_WORDING:
        return [False] * len(words)
    left, right = (''.join(word.token for word in side) for side in (words, stored))
    blocks = SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks()
    same = {at for block in blocks for at in range(block.a, block.a + block.size)}
    if 2 * len(same) < _SAME_LETTERS * (len(left) + len(right)):
        return [False] * len(words)
    result, begin = [], 0
    for word in words:
        end = begin + len(word.token)
        heard = 2 * len(same.intersection(range(begin, end))) > end - begin
        result.append(heard and not any(letter.isdigit() for letter in word.token))
        begin = end
    return result


def _runs(new: list[_Word], old: list[_Word], pairs: list[tuple[int, int]], sizes: Mapping[int, int]) -> list[_Run]:
    """Pairs that continue one another: a phrase, or all of a shorter line. One or two other words between them do not
    end a run, nor does another wording of the same speech."""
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
            if max(len(words), len(stored)) <= min(before.size, run.size) and (
                _weight(words) < _MIN_KEPT_WEIGHT or any(_alike(words, stored))
            ):
                joined[-1] = _Run((before.new[0], last), (before.old[0], right), before.size + run.size)
                continue
        joined.append(run)
    return joined


def _shown(new: list[_Word], old: list[_Word], taken: Mapping[int, float]) -> dict[int, int]:
    """The new words the card already shows, each with the stored word that shows it."""
    shown: dict[int, int] = {}
    lines: dict[int, list[_Word]] = {}
    for word in new:
        lines.setdefault(word.line, []).append(word)
    sizes = {line: len(words) for line, words in lines.items()}
    for _ in range(_ROUNDS):
        before = len(shown)
        pairs = _align(new, old, set(shown), set(shown.values()), taken)
        for run in _runs(new, old, pairs, sizes):
            first, last = run.new
            words, line = new[first : last + 1], lines[new[first].line]
            nearly_whole = new[last].line == new[first].line and (
                2 * len(words) >= len(line) and _weight(line) - _weight(words) < _MIN_KEPT_WEIGHT
            )
            if _weight(words) >= _MIN_REPEAT_WEIGHT or nearly_whole:
                shown.update((i, j) for i, j in pairs if first <= i <= last)
        if len(shown) == before:
            break
    return shown


def _reworded(
    new: list[_Word],
    old: list[_Word],
    shown: Mapping[int, int],
    taken: Mapping[int, float],
    wordings: Mapping[int, float],
) -> tuple[set[int], dict[int, float]]:
    """The new words the card has in another wording, beside those it shows; and the stored words of those wordings,
    each with the time it was said again. Those answer for nothing else, only for another wording (``wordings``) of
    the same moment."""
    found: set[int] = set()
    used: dict[int, float] = {}
    if not shown:
        return found, used
    answered = {*shown.values(), *taken}
    begin = 0
    for stop in [*sorted(shown), len(new)]:
        words, begin, first = new[begin:stop], stop + 1, begin
        if not words or len(words) > _LONGEST_WORDING:
            continue
        before, after = shown.get(first - 1), shown.get(stop)
        drift = new[first - 1].at - old[before].at if before is not None else new[stop].at - old[after or 0].at
        left, right = words[0].at - drift - _NEAR, words[-1].at - drift + _NEAR
        own = [
            j
            for j in range(0 if before is None else before + 1, len(old) if after is None else after)
            if j not in answered
            and left <= old[j].at <= right
            and abs(wordings.get(j, old[j].at + drift) - old[j].at - drift) <= _NEAR
        ]
        alike = _alike(words, [old[j] for j in own])
        found.update(first + k for k, same in enumerate(alike) if same)
        if any(alike):
            used.update((j, old[j].at + drift) for j in own)
    return found, used


def _segments(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The row's lines. A recording that was merged, discarded, deleted or could not be read arrives undecoded."""
    lines = row.get('transcript_segments')
    return [line for line in lines if isinstance(line, dict)] if isinstance(lines, list) else []


def _replaced(card: Mapping[str, Any], held: set[Any]) -> list[tuple[str, _Span]]:
    """The card's stored lines that no loaded recording holds any more (``held``: the ids they hold)."""
    stored = {s['id']: s for s in _segments(card) if s.get('id')}
    if stored.keys() <= held:
        return []
    # The later pieces of a line the final pass split have ids of their own.
    pieces = {piece['id'] for sid in stored if sid in held for piece in expand_split(sid, stored)}
    gone = [line for sid, line in stored.items() if sid not in held and sid not in pieces]
    return sorted(((line['id'], _span(line, card['started_at'])) for line in gone), key=lambda line: line[1][:2])


def _span(segment: Mapping[str, Any], origin: datetime) -> _Span:
    start = float(segment.get('start') or 0)
    end = max(float(segment.get('end') or 0), start)
    text = str(segment.get('original_text') or segment.get('text') or '')
    return origin + timedelta(seconds=start), origin + timedelta(seconds=end), text


def repeats(cards: Iterable[Mapping[str, Any]], recordings: Mapping[str, Any]) -> dict[str, Compared]:
    """Card id -> which words of its recordings' new lines the finished card does not show yet. Only cards whose
    text was replaced, and only lines that lose a word."""
    if not enabled():
        return {}
    held = {s.get('id') for recording in recordings.values() for s in _segments(recording)}
    found = {}
    for card in cards:
        replaced = _replaced(card, held)
        if replaced and (compared := _compare(card, replaced, recordings)).words:
            found[card['id']] = compared
    return found


def report(words: Repeats) -> None:
    """One line per card a pass writes, with counts only."""
    if words:
        hidden = sum(not any(kept) for kept in words.values())
        logger.info('event=v3_replaced_text_once hidden=%d trimmed=%d', hidden, len(words) - hidden)


def _in_turn(recordings: Iterable[tuple[_Claim, _Lines]]) -> list[_Lines]:
    """The lines of recordings that follow one another as one text: a sentence said again after a reconnect needs a
    stored line of its own. Recordings that overlap by more than ``_NEAR``, as two devices in one room do, stay apart.
    Each comes with the time of its whole text, so that a pass which finds some lines on the card groups alike.
    """
    texts: list[tuple[datetime, _Lines]] = []
    for (start, end), lines in sorted(recordings, key=lambda recording: recording[0]):
        for k, (stop, text) in enumerate(texts):
            if stop - start <= timedelta(seconds=_NEAR):
                texts[k] = (end, text + lines)
                break
        else:
            texts.append((end, lines))
    return [text for _, text in texts]


def _compare(card: Mapping[str, Any], replaced: list[tuple[str, _Span]], recordings: Mapping[str, Any]) -> Compared:
    stored = _segments(card)
    on_card = {s.get('id'): _span(s, card['started_at'])[2].strip() for s in [*stored, *unsplit_lines(stored)]}
    slack = sync_repeats.WINDOW
    heard: list[tuple[_Claim, _Lines]] = []
    claimed: list[_Claim] = []
    for rid, recording in recordings.items():
        # Only a recording whose audio this card holds can have replaced its text here.
        claims = [(c['start'], c['end']) for c in recording.get('claims') or () if c['conversation_id'] == card['id']]
        origin = recording.get('started_at') or recording.get('recorded_start')
        if not claims or origin is None:
            continue
        lines = [
            ((rid, s['id']), span)
            for s in _segments(recording)
            if s.get('id')
            if any(a - slack <= (span := _span(s, origin))[1] and span[0] <= b + slack for a, b in claims)
        ]
        if lines:
            claimed += claims
            time = min(span[0] for _, span in lines), max(span[1] for _, span in lines)
            # A line the card holds in full needs no answer and takes none. One it holds in part is compared again.
            lines = [line for line in lines if on_card.get(line[0][1]) != line[1][2].strip()]
            heard.append((time, sorted(lines, key=lambda line: line[1][:2])))
    # The words of a recording that is gone or arrived undecoded are not known to be replaced: nothing here can say so.
    replaced = [
        (sid, span) for sid, span in replaced if any(a <= span[0] + (span[1] - span[0]) / 2 <= b for a, b in claimed)
    ]
    words: Repeats = {}
    old = _words([span for _, span in replaced])
    answered: set[str] = set()
    taken: dict[int, float] = {}  # stored word -> when the recording it answers for said it
    wordings: dict[int, float] = {}  # the same, where the two wrote it differently
    for text in _in_turn(heard):
        new = _words([span for _, span in text])
        shown = _shown(new, old, {**wordings, **taken})
        reworded, used = _reworded(new, old, shown, taken, wordings)
        answered.update(replaced[old[j].line][0] for j in [*used, *shown.values()])
        taken = {**{j: new[i].at for i, j in shown.items()}, **taken}
        wordings = {**used, **wordings}
        begin = 0
        for line, (_, _, said) in text:
            kept = [i not in shown and i not in reworded for i in range(begin, begin + len(_tokens(said)))]
            begin += len(kept)
            if not all(kept):
                words[line] = kept
    return Compared(words, frozenset(answered))


def trim(lines: Iterable[dict], words: Mapping[tuple[str, str], list[bool]]) -> list[dict]:
    """``lines`` with only the words the card does not show yet; one it shows in full is marked
    ``sync_repeats.HIDDEN``. ``words``: those of the card's entry of ``repeats``."""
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
