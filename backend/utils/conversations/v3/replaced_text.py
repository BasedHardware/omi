"""A finished card shows the words of a recording once when the recording's text is replaced (v3 projection only).

A recording first carries the phone's words. The server's own transcript of the same audio can replace them later,
with new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a
stored line, and ``planner.present_in`` knows a new line only by its id or by nearly the same whole text, so the
card showed every word twice: in the phone's line and in the server's. A server line that crosses the card's edge
even became a small card of its own, also when the card was deleted.

``repeats`` compares the recording's lines with the replaced ones: the card's stored lines that no loaded recording
holds any more, in the time a recording it could read claims. The words of both are aligned in order. They are one
speech where the two texts time them at most ``_NEAR`` apart, or where the speech, up to its next silence, lasts longer
than they are apart: a sentence said again starts after it ended (``_same_speech``). Each stored word answers for one
new word, also across recordings that follow one another; only two recordings of the same moment share an answer. For
the same reason ``planner.present_in`` does not find a stored line compared here again by its text. A new line loses:

- a run of at least ``sync_repeats.MIN_REPEAT_WORDS`` aligned words, or a shorter one that is nearly the whole line
  (one or two other words inside it do not end the run);
- other words next to such a run that sound like what the card has at that moment (``_alike``): two recognisers heard
  the same speech differently, and the stored wording stays. A number in digits is never another wording.

Every other word is new speech and is added, even a single one: "call the doctor" on the card and "call the doctor at
three" in the new text add "at three". So is a sentence that only shares its place with another one.

A sentence said twice stays twice, except where the card has only one of two sayings, the new text only the other, and
nothing tells the two apart: they start at most ``_NEAR`` apart; or a clock is off by about as much; or they stand in a
line with a long silence, where only the first and the last word have a sure time. Otherwise the words show twice in
doubt, as before this rule: where a clock is off by more than ``WINDOW``, or by more than the speech lasts up to its
next silence, or by more than ``_NEAR`` in such a line. Guessing the clock's error from repeated phrases
(``sync_offset``) hid sentences people really said again.

Stored lines are never changed or removed. A line its owner corrected is compared by the words it was heard with
(``original_text``) and keeps the correction. The answer depends only on the stored card and its recordings. A line
this rule added in part keeps, on later passes, the stored words that stand for the rest of it.
"""

import logging
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from itertools import accumulate
from typing import Any, NamedTuple

from config.refactor_modes import default_on
from utils.conversations.final_pass_split import expand_split, unsplit_lines
from utils.conversations.v3 import sync_repeats
from utils.conversations.v3.sync_repeats import (
    _CUT,  # pyright: ignore[reportPrivateUsage]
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
_NEAR = 3.0  # seconds; how far apart two texts may time one moment
# Share of the same letters in order. Two wordings of one speech measured 0.6 to 1 on 14 of 17 samples ("fifty" and
# "15" have none); 99 of 100 pairs of different speech stayed under 0.5 from three words on, 0.6 for one word.
_SAME_LETTERS = 0.6
_LONGEST_WORDING = 40  # words
_SECONDS_A_WORD = 0.5  # slow speech; a line that lasts longer has a silence in it
_ROUNDING = timedelta(milliseconds=1)

_Span = tuple[datetime, datetime, str]
_Claim = tuple[datetime, datetime]
_Lines = list[tuple[tuple[str, str], _Span]]  # of (recording, line id), in recorded order
Repeats = dict[tuple[str, str], list[bool]]  # (recording, line id) -> per word of the line, whether it is new


class Compared(NamedTuple):
    """What ``repeats`` found for one card: the new lines that lose a word, and the ids of the stored lines they were
    compared with. Such a line has given its answer, also when it is that the new line is another speech:
    ``planner.present_in`` must not find it again by its text."""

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
    # Where a silence somewhere in the line can put the word. The line's first and its last word have a sure time.
    earliest: float
    latest: float


class _Run(NamedTuple):
    """New words ``new`` answered by stored words ``old`` (first, last); ``size`` pairs of the same word."""

    new: tuple[int, int]
    old: tuple[int, int]
    size: int


def _words(spans: list[_Span]) -> list[_Word]:
    found = []
    for line, (start, end, text) in enumerate(spans):
        tokens = _tokens(text)
        origin, span, last = start.timestamp(), (end - start).total_seconds(), len(tokens) - 1
        silence = max(0.0, span - _SECONDS_A_WORD * len(tokens))
        for i, token in enumerate(tokens):
            part = (i + 0.5) / len(tokens)
            at = origin + span * part
            earliest = origin + (span - silence) * part + (silence if i == last and i else 0.0)
            latest = earliest + (silence if 0 < i < last else 0.0)
            found.append(_Word(token, at, line, earliest, latest))
    return found


def _doubt(word: _Word) -> float:
    return word.latest - word.earliest


def _apart(new: _Word, old: _Word, drift: float = 0.0) -> float:
    """Seconds between the two at least, with the new text's clock ``drift`` ahead."""
    return max(0.0, new.earliest - drift - old.latest, old.earliest - new.latest + drift)


def _weight(words: list[_Word]) -> int:
    return sum(_token_weight(word.token) for word in words)


def _align(
    new: list[_Word],
    old: list[_Word],
    shown: set[int],
    used: set[int],
    refused: set[tuple[int, int]],
    taken: Mapping[int, float],
    first: set[int],
) -> list[tuple[int, int]]:
    """Pairs (new word, stored word) of the best alignment in order, without the ``shown`` and ``used`` words and the
    ``refused`` pairs.

    Two words pair when they are the same, at most ``WINDOW`` apart. A stored word another recording has ``taken``
    pairs only with a word of that same moment. A pair that continues the one before it counts more, and of equal
    alignments the one closest in time wins. The ``first`` words come before all others."""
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
            if abs(taken.get(j, word.at) - word.at) > _NEAR or (i, j) in refused:
                continue
            apart = abs(at - word.at) / window
            score, k = (0.0, -1), j
            while k > 0:
                score = max(score, best[k])
                k -= k & -k
            if (i - 1, j - 1) in ended:
                before = ended[i - 1, j - 1]
                score = max(score, (before[0] + 1, before[1]))
            worth = len(new) + len(old) if i in first else 1
            found.append((j, (score[0] + worth - apart / 100, len(pairs))))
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


def _alike(words: list[_Word], stored: list[_Word], drift: float) -> list[bool]:
    """Per word whether ``stored`` can be another wording of it: two recognisers often write the same sounds
    differently. None is when most letters differ; else a word is that has more than half of its letters there. Only
    letters of the same moment are compared, with the clock of ``words`` ``drift`` ahead: the same sounds at another one
    are said again. "15" and "150" look alike and say different things, so a word with a digit never is."""
    if not stored or max(len(words), len(stored)) > _LONGEST_WORDING:
        return [False] * len(words)
    left, right = ([(letter, word) for word in side for letter in word.token] for side in (words, stored))
    texts = (''.join(letter for letter, _ in side) for side in (left, right))
    same = {
        a + k
        for a, b, size in SequenceMatcher(None, *texts, autojunk=False).get_matching_blocks()
        for k in range(size)
        if _apart(left[a + k][1], right[b + k][1], drift) <= _NEAR
    }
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
    """Pairs that continue one another in both texts and in time: a phrase, or all of a shorter line. One or two other
    words between them do not end a run, nor does another wording of the same speech."""
    runs: list[_Run] = []
    for i, j in pairs:
        follows = bool(runs) and (runs[-1].new[1], runs[-1].old[1]) == (i - 1, j - 1) and _goes_on(new, i - 1, i)
        if follows and _steady(new, old, (i - 1, j - 1), (i, j)):
            runs[-1] = _Run((runs[-1].new[0], i), (runs[-1].old[0], j), runs[-1].size + 1)
        else:
            runs.append(_Run((i, i), (j, j), 1))
    joined: list[_Run] = []
    for run in runs:
        (first, last), (left, right) = run.new, run.old
        whole_line = new[first].line == new[last].line and run.size == sizes[new[first].line]
        if run.size < _PHRASE and not (whole_line and abs(new[first].at - old[left].at) <= _NEAR):
            continue
        if joined and _goes_on(new, joined[-1].new[1], first) and _together(new, old, joined[-1], run):
            before = joined[-1]
            words, stored = new[before.new[1] + 1 : first], old[before.old[1] + 1 : left]
            if max(len(words), len(stored)) <= min(before.size, run.size) and (
                _weight(words) < _MIN_KEPT_WEIGHT or any(_alike(words, stored, new[first].at - old[left].at))
            ):
                joined[-1] = _Run((before.new[0], last), (before.old[0], right), before.size + run.size)
                continue
        joined.append(run)
    return joined


def _goes_on(words: list[_Word], last: int, first: int) -> bool:
    """Whether the speech goes on from the word ``last`` to the word ``first``: no silence longer than ``_NEAR`` between
    their lines. Inside one line no word has a sure time."""
    return words[first].line == words[last].line or words[first].at - words[last].at <= _NEAR


def _end(new: list[_Word], old: list[_Word], pair: tuple[int, int], step: int) -> tuple[int, int]:
    """The last pair of the same words in a row from ``pair`` on (``step`` 1) or back (-1), before a line ends in either
    text. Those further out did not pair where the two texts time them too far apart; and a line's first and last word
    have a sure time, also when a silence inside it leaves the words of ``pair`` without one."""
    (i, j), (stop, end) = pair, (len(new), len(old)) if step > 0 else (-1, -1)
    while i + step != stop and j + step != end and new[i + step].token == old[j + step].token:
        if new[i + step].line != new[i].line or old[j + step].line != old[j].line:
            break
        i, j = i + step, j + step
    return i, j


def _steady(new: list[_Word], old: list[_Word], before: tuple[int, int], pair: tuple[int, int]) -> bool:
    """Whether the two texts are as far apart in time at ``pair`` as at the one ``before`` it. Where that changes, the
    two heard different times of one sentence."""
    (last, right), (i, j) = before, pair
    doubt = max(_doubt(new[i]) + _doubt(old[j]), _doubt(new[last]) + _doubt(old[right]))
    return abs(new[i].at - old[j].at - new[last].at + old[right].at) <= _NEAR + doubt


def _together(new: list[_Word], old: list[_Word], before: _Run, run: _Run) -> bool:
    """``_steady`` from the end of one run to the start of the next."""
    last, first = (before.new[1], before.old[1]), (run.new[0], run.old[0])
    return _steady(new, old, _end(new, old, last, 1), _end(new, old, first, -1))


def _same_speech(new: list[_Word], old: list[_Word], pairs: list[tuple[int, int]], runs: list[_Run]) -> set[_Run]:
    """The runs that are one speech in both texts. Said again, a passage starts after it ended, so its two times are
    further apart than it is long. Runs the two time further apart than ``_NEAR`` are one speech only where they, with
    those right before and after them that are as far apart, last longer than that (``_lasts``). What the new text also
    has where the stored one has it does not count: of a passage said three times each text can have two, and those last
    longer."""
    groups: list[list[_Run]] = []
    for run in runs:
        beside = bool(groups) and new[run.new[0]].at - new[groups[-1][-1].new[1]].at <= _NEAR
        if beside and _together(new, old, groups[-1][-1], run):
            groups[-1].append(run)
        else:
            groups.append([run])
    answer = dict(pairs)
    phrases: dict[tuple[str, ...], list[float]] = {}
    result: set[_Run] = set()
    for group in groups:
        ends = [_end(new, old, pair, step) for run in group for step, pair in zip((-1, 1), zip(run.new, run.old))]
        apart = max(_apart(new[i], old[j]) for i, j in ends)
        if apart <= _NEAR:
            result.update(group)
            continue
        if _lasts(new, group) < apart + _NEAR:
            continue
        for at, i in sorted((word.at, i) for i, word in enumerate(new)) if not phrases else ():
            phrases.setdefault(_phrase(new, i), []).append(at)
        twice = set()
        for i in (i for run in group for i in range(*run.new) if i in answer):
            at, said = old[answer[i]].at, phrases.get(_phrase(old, answer[i]), [])
            if bisect_left(said, at - _NEAR) < bisect_right(said, at + _NEAR):
                twice.update(range(i, i + _PHRASE + 1))  # up to a misheard word after it
        if _lasts(new, group, twice) >= apart + _NEAR:
            result.update(group)
    return result


def _lasts(new: list[_Word], runs: list[_Run], but: Collection[int] = ()) -> float:
    """Seconds of speech in the runs, without the words ``but`` and those a silence inside their line leaves without a
    sure time."""
    steps = ((new[i], new[i + 1]) for run in runs for i in range(*run.new) if i not in but)
    return sum(after.at - word.at for word, after in steps if max(_doubt(word), _doubt(after)) <= _NEAR)


def _phrase(words: list[_Word], at: int) -> tuple[str, ...]:
    return tuple(word.token for word in words[at : at + _PHRASE])


def _shown(
    new: list[_Word],
    old: list[_Word],
    taken: Mapping[int, float],
    wordings: Mapping[int, float],
    first: set[int],
    own: set[int],
) -> tuple[dict[int, int], set[int], dict[int, float]]:
    """The new words the card already shows, each with the stored word that shows it; and what ``_reworded`` adds."""
    shown: dict[int, int] = {}
    reworded: set[int] = set()
    used: dict[int, float] = {}
    refused: set[tuple[int, int]] = set()  # the longest alignment is not always the one of the same moment
    lines: dict[int, list[_Word]] = {}
    for word in new:
        lines.setdefault(word.line, []).append(word)
    sizes = {line: len(words) for line, words in lines.items()}
    for _ in range(_ROUNDS):
        before = len(shown), len(refused)
        skip, busy = {*shown, *reworded, *own}, {*shown.values(), *used}
        pairs = _align(new, old, skip, busy, refused, {**wordings, **taken}, first)
        runs = _runs(new, old, pairs, sizes)
        same = _same_speech(new, old, pairs, runs)
        for run in runs:
            begin, end = run.new
            if run not in same:
                refused.update((i, j) for i, j in pairs if begin <= i <= end)
                continue
            words, line = new[begin : end + 1], lines[new[begin].line]
            nearly_whole = new[end].line == new[begin].line and _weight(line) - _weight(words) < _MIN_KEPT_WEIGHT
            if _weight(words) >= _MIN_REPEAT_WEIGHT or nearly_whole:
                shown.update((i, j) for i, j in pairs if begin <= i <= end)
        if (len(shown), len(refused)) == before:
            break
        _reworded(new, old, shown, refused, taken, wordings, reworded, used)
    return shown, reworded, used


def _reworded(
    new: list[_Word],
    old: list[_Word],
    shown: Mapping[int, int],
    refused: set[tuple[int, int]],
    taken: Mapping[int, float],
    wordings: Mapping[int, float],
    found: set[int],
    used: dict[int, float],
) -> None:
    """Adds to ``found`` the new words the card has in another wording, right beside one it shows; and to ``used`` the
    stored words of those wordings, each with the time it was said again. Those answer for nothing else, only for
    another wording (``wordings``) of the same moment in another recording. Words ``refused`` as one speech are none,
    nor is speech with a phrase the stored text has at another moment (``_again``)."""
    if not shown:
        return
    answered = {*shown.values(), *taken}
    begin = 0
    for stop in [*sorted(shown), len(new)]:
        gap, begin = range(begin, stop), stop + 1
        if not gap or len(gap) > _LONGEST_WORDING or not found.isdisjoint(gap):
            continue
        before, after = shown.get(gap[0] - 1), shown.get(stop)
        free = [
            j
            for j in range(0 if before is None else before + 1, len(old) if after is None else after)
            if j not in answered
        ]
        for first, last in _spoken(new, gap):
            # How far apart the two texts time the shown word before this speech, or the one after it.
            beside = [] if before is None else [(gap[0] - 1, before, new[first].at - new[gap[0] - 1].at)]
            beside += [] if after is None else [(stop, after, new[stop].at - new[last].at)]
            k, j, away = min(beside, key=lambda word: word[2] > _NEAR)
            drift = new[k].at - old[j].at
            if away > _NEAR and abs(drift) > _NEAR:
                continue  # a word said long before or after, at two other times, says nothing of this moment
            left, right = new[first].at - drift - _NEAR, new[last].at - drift + _NEAR
            own = [
                j
                for j in free
                if j not in used
                and left <= old[j].at <= right
                and abs(wordings.get(j, old[j].at + drift) - old[j].at - drift) <= _NEAR
            ]
            if any((i, j) in refused or _again(new, old, i, j, drift) for i in range(first, last + 1) for j in own):
                continue
            alike = _alike(new[first : last + 1], [old[j] for j in own], drift)
            found.update(first + k for k, same in enumerate(alike) if same)
            if any(alike):
                used.update((j, old[j].at + drift) for j in own)


def _again(new: list[_Word], old: list[_Word], i: int, j: int, drift: float) -> bool:
    """Whether one phrase starts at both words, at two different times: somebody said it again."""
    if new[i].token != old[j].token or _apart(new[i], old[j], drift) <= _NEAR:
        return False
    return len(phrase := _phrase(new, i)) == _PHRASE and phrase == _phrase(old, j)


def _spoken(words: list[_Word], part: Iterable[int]) -> list[tuple[int, int]]:
    """``part`` of the words (first, last) where a silence longer than ``_NEAR`` ends one: speech on its two sides is
    not one wording."""
    spoken: list[tuple[int, int]] = []
    for i in part:
        if spoken and words[i].at - words[i - 1].at <= _NEAR:
            spoken[-1] = (spoken[-1][0], i)
        else:
            spoken.append((i, i))
    return spoken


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


def _on_card(line: _Span, stored: _Span | None) -> list[bool] | None:
    """Per word of ``line`` whether ``stored``, the card's line of the same id, shows it. None if that is no copy of the
    line: its whole text, or some of it at the same time (``trim`` and ``sync_repeats`` keep a line's id and time, a
    card that got a new start moves them by a rounding)."""
    words = _tokens(line[2])
    if stored is None or stored[2].strip() == line[2].strip():
        return None if stored is None else [True] * len(words)
    if any(abs(a - b) > _ROUNDING for a, b in zip(line[:2], stored[:2])):
        return None
    shown, begin = [False] * len(words), 0
    for piece in map(_tokens, stored[2].split(_CUT)):
        size = len(piece)
        at = next((i for i in range(begin, len(words)) if words[i : i + size] == piece), None)
        if at is None:
            return None
        begin = at + size
        shown[at:begin] = [True] * size
    return shown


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
    on_card = {s.get('id'): _span(s, card['started_at']) for s in [*stored, *unsplit_lines(stored)]}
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
            heard.append((time, sorted(lines, key=lambda line: line[1][:2])))
    # The words of a recording that is gone or arrived undecoded are not known to be replaced: nothing here can say so.
    replaced = [
        (sid, span) for sid, span in replaced if any(a <= span[0] + (span[1] - span[0]) / 2 <= b for a, b in claimed)
    ]
    words: Repeats = {}
    old = _words([span for _, span in replaced])
    taken: dict[int, float] = {}  # stored word -> when the recording it answers for said it
    wordings: dict[int, float] = {}  # the same, where the two wrote it differently
    for text in _in_turn(heard):
        new = _words([span for _, span in text])
        # A line the card holds is not added again. The words it shows there take no answer, the others keep theirs.
        held: dict[int, list[bool]] = {}
        for line, ((_, sid), span) in enumerate(text):
            if (on := _on_card(span, on_card.get(sid))) is not None:
                held[line] = on
        begins = [0, *accumulate(len(_tokens(span[2])) for _, span in text)]
        own = {begins[line] + k for line, on in held.items() for k, is_on in enumerate(on) if is_on}
        first = {begins[line] + k for line, on in held.items() for k, is_on in enumerate(on) if not is_on}
        shown, reworded, used = _shown(new, old, taken, wordings, first, own)
        taken = {**{j: new[i].at for i, j in shown.items()}, **taken}
        wordings = {**used, **wordings}
        for line, (key, _) in enumerate(text):
            kept = [i not in shown and i not in reworded for i in range(begins[line], begins[line + 1])]
            if line in held:
                kept = [all(held[line])] * len(kept)
            if not all(kept):
                words[key] = kept
    return Compared(words, frozenset(sid for sid, _ in replaced))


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
