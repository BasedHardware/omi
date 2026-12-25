"""Keep the lines of a phone upload that the server transcript has no words for.

A batch unit's transcript replaces every old line in its span. The phone may have uploaded exactly the sound the
server missed, so a line can be the only copy: it goes only if the server wrote about the same words.
"""

import unicodedata
from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
from itertools import groupby
from operator import itemgetter

from utils.conversations.v3 import sync_offset, sync_repeats

RATE = 16000
SHORTEST_GAP_SECONDS = 1.0  # Shorter pauses are packet jitter, not a missing word.
LONGEST_LINE_SECONDS = 30.0  # The line builder's limit, so a line reaches no further past its unit.
MATCH_SECONDS = 10.0  # How far off a line the same words may sit, as in the card builder's ``sync_repeats``.
EDGE_SECONDS = 0.3  # Lines that overlap less follow each other. A line that is silent for longer touches a gap.
# In the limits below, two characters of a script without spaces count as one word, as in ``sync_repeats``.
TINY_LINE_WORDS = 3  # A shorter line ("yes", "okay") has too few words to tell it from another one.
SHORT_LINE_WORDS = 8  # A shorter line is made of words people say all the time ("I do not know"), so it matches
SHORT_LINE_SECONDS = 3.0  # only words the server wrote at its time, give or take the clocks,
SHORT_LINE_MISSING = 1 / 3  # and may miss no more of them than this.
LINE_MISSING = 1 / 2  # Another wording of a longer line: the server lacks up to half of its words,
PHRASE_WORDS = 5  # but not so many in a row,
WRITTEN = 3 / 4  # and it wrote at least this many words, the same or others, in the time of the line.
DELETED_SAME = 4 / 5  # A line with so many words of a deleted sentence is that sentence.
UNPAIRED, PAIRED, SKIPPED = range(3)


def has_upload(row) -> bool:
    """Every phone upload that joins a recording stores the end of the sound it brought; so does a late live line."""
    return row.get('sync_recorded_end_at') is not None


def sound_gaps(units) -> list[list[float]]:
    """Each unit's soundless time as flat [start, end) epoch pairs, reaching one line past its edges."""
    sound = []
    for start, _, references in units:
        for ref in sorted(references, key=lambda item: item['start_frame']):
            begin = start + ref['start_frame'] / RATE
            end = begin + ref['frames'] / RATE
            if sound and begin - sound[-1][1] < SHORTEST_GAP_SECONDS:
                sound[-1][1] = max(sound[-1][1], end)
            else:
                sound.append([begin, end])
    edges = [float('-inf'), *(edge for run in sound for edge in run), float('inf')]
    gaps = list(zip(edges[::2], edges[1::2]))
    result = []
    for start, duration, _ in units:
        low, high = start - LONGEST_LINE_SECONDS, start + duration + LONGEST_LINE_SECONDS
        near = [(max(begin, low), min(end, high)) for begin, end in gaps if begin < high and end > low]
        result.append([round(edge, 3) for gap in near for edge in gap])
    return result


def replaced(lines, server, gaps, deleted=()) -> list[dict]:
    """The old lines the server transcript takes the place of; the others hold words it does not have.

    ``gaps`` are the unit's soundless seconds, ``deleted`` the spans the person deleted, on the lines' clock.
    """
    # A line this same unit wrote on an earlier landing always goes.
    unit = {line.get(field) for line in server for field in ('id', 'speaker_id_scope')} - {None, ''}
    own = [line for line in lines if unit & {line.get('id'), line.get('speaker_id_scope')}]
    lines = [line for line in lines if not unit & {line.get('id'), line.get('speaker_id_scope')}]
    offset = _clock_offset(lines, server)
    placed = []
    for order, line in enumerate(lines):
        late = offset((line['start'] + line['end']) / 2)
        placed.append((line['start'] + late, line['end'] + late, order, line))
    # Lines of one transcript that overlap are two speakers, so each server word stands for one of them only.
    # Two transcripts of one sound (the live lines, an upload) are each compared with all of its words.
    transcripts: dict = {}
    for entry in sorted(placed, key=lambda entry: entry[:3]):
        strands = transcripts.setdefault(entry[3].get('speaker_id_scope'), [])
        strand = next((strand for strand in strands if strand[-1][1] <= entry[0] + EDGE_SECONDS), None)
        strand.append(entry) if strand else strands.append([entry])
    gaps = list(zip(gaps[::2], gaps[1::2]))
    # The person deleted these words where the server heard them, so the phone's copy goes at any clock offset.
    unwanted = _heard(line for line in server if any(line['start'] < e and line['end'] > s for s, e in deleted))
    result, written = own, _heard(server)
    for strands in transcripts.values():
        entries = [entry for strand in strands for entry in strand]
        low = min(start for start, *_ in entries) - 2 * MATCH_SECONDS
        high = max(end for _, end, *_ in entries) + 2 * MATCH_SECONDS
        heard = _between(written, low, high)
        for strand in strands:
            spoken = [_timed(line, start) for start, _, _, line in strand]
            pairs = _paired(spoken, heard, MATCH_SECONDS)
            for (start, end, _, line), words, found in zip(strand, spoken, pairs):
                silent = sum(max(0.0, min(end, high) - max(start, low)) for low, high in gaps)
                if any(low <= a and b <= high for low, high in gaps for a, b in ((start, end), _span(line))):
                    missed = bool(words)  # Nobody else heard it, whatever the server wrote around the gap.
                elif silent >= EDGE_SECONDS:
                    missed = 0 < _size(words) < TINY_LINE_WORDS or None in found
                else:
                    missed = _lacks(words, found) or _wrote_less(words, found, heard, start, end)
                if not missed or _repeats(words, unwanted):
                    result.append(line)
            used = {match for found in pairs for match in found}
            heard = [word for index, word in enumerate(heard) if index not in used]
    return result


def _between(words, low, high) -> list[tuple[float, str]]:
    return words[bisect_left(words, low, key=itemgetter(0)) : bisect_right(words, high, key=itemgetter(0))]


def _span(line) -> tuple[float, float]:
    return line['start'], line['end']


def _lacks(words, found) -> bool:
    """Whether the server lacks a phrase of the line, or too many of its words."""
    runs = groupby(zip(words, found), key=lambda pair: pair[1] is None)
    missing = [_size(word for word, _ in run) for lacks, run in runs if lacks]
    size = _size(words)
    share = SHORT_LINE_MISSING if size < SHORT_LINE_WORDS else LINE_MISSING
    return max(missing, default=0) >= PHRASE_WORDS or sum(missing) > share * size


def _wrote_less(words, found, heard, start, end) -> bool:
    """Whether the server wrote noticeably fewer words than the line has, in the same time on its own clock."""
    ends = [(heard[match][0], at) for (at, _), match in zip(words, found) if match is not None]
    if not ends:
        return bool(words)
    written = _between(heard, start + ends[0][0] - ends[0][1], end + ends[-1][0] - ends[-1][1])
    return _size(written) < WRITTEN * _size(words)


def _repeats(words, unwanted) -> bool:
    """Whether the line is a deleted sentence: nearly the same words in one stretch of about its length.

    A line under a phrase needs all of its words there, and one or two words say nothing.
    """
    size = _size(words)
    if not unwanted or size < TINY_LINE_WORDS:
        return False
    share, spare = (DELETED_SAME, 2) if size >= PHRASE_WORDS else (1, 0)
    line, reach = [word for _, word in words], sync_offset.ANCHOR_REACH
    said = [word for _, word in _between(unwanted, words[0][0] - reach, words[-1][0] + reach)]
    known = set(line)
    for first in (first for first, word in enumerate(said) if word in known):
        stretch = [word for word in said[first : first + len(line) + spare] if word in known]
        if len(stretch) >= share * len(line):
            blocks = SequenceMatcher(None, line, stretch, autojunk=False).get_matching_blocks()
            if sum(block.size for block in blocks) >= share * len(line):
                return True
    return False


def _size(words) -> float:
    weight = sync_repeats._token_weight  # pyright: ignore[reportPrivateUsage]
    return sum(weight(word) for _, word in words) / 2


def _timed(line, start=None) -> list[tuple[float, str]]:
    """The line's words with their instants, spread evenly: stored lines have no word times."""
    words = [
        word.casefold() for word in sync_repeats.WORD.findall(unicodedata.normalize('NFC', line.get('text') or ''))
    ]
    start, step = line['start'] if start is None else start, (line['end'] - line['start']) / max(len(words), 1)
    return [(start + step * (index + 0.5), word) for index, word in enumerate(words)]


def _heard(server) -> list[tuple[float, str]]:
    return sorted(word for line in server for word in _timed(line))


def _clock_offset(lines, server):
    """The phone's clock can run tens of seconds off the server's; phrases both heard once give the offset."""
    split = lambda line: tuple(zip(*((word, at) for at, word in _timed(line)))) or ((), ())
    covers = [(line['start'], list(split(line)[0]), line['end'] - line['start']) for line in server]
    index = sync_offset.covering_index((start, words, span / len(words)) for start, words, span in covers if words)
    spoken = [tuple(map(list, split(line))) for line in lines]
    return sync_offset.shift(sync_offset.agreeing(sync_offset.anchors(spoken, index)))


def _paired(lines, heard, reach) -> list[list[int | None]]:
    """Per word of the lines, which server word it is: the same words pair in order, each server word only once,
    up to ``reach`` seconds off the line. Another word at the same time is no evidence that this one was heard."""
    instants = [at for at, _ in heard]
    best, steps = [0.0], []  # best[j]: the best score so far with the first j server words.
    for words in lines:
        if not words:
            continue
        short = _size(words) < SHORT_LINE_WORDS
        low = bisect_left(instants, words[0][0] - reach)
        high = max(low, bisect_right(instants, words[-1][0] + reach))
        best.extend([best[-1]] * (high + 1 - len(best)))
        for at, word in words:
            row, before = [], best[low]
            for j in range(low, high):
                other, same = heard[j]
                pairs = same == word and (not short or abs(other - at) <= SHORT_LINE_SECONDS)
                score = before + 1 - abs(other - at) / 1000 if pairs else 0.0  # Of equal pairings the nearest wins.
                before = best[j + 1]
                if pairs and score > max(before, best[j]):
                    best[j + 1] = score
                    row.append(PAIRED)
                elif best[j] > before:
                    best[j + 1] = best[j]
                    row.append(SKIPPED)
                else:
                    row.append(UNPAIRED)
            steps.append((low, row))
    found, j = [], len(best) - 1
    for low, row in reversed(steps):
        j = min(j, low + len(row))
        while j > low and row[j - low - 1] == SKIPPED:
            j -= 1
        paired = j > low and row[j - low - 1] == PAIRED
        j -= paired
        found.append(j if paired else None)
    matches = iter(found[::-1])
    return [[next(matches) for _ in words] for words in lines]
