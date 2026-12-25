"""Keep the lines of a phone upload that the server transcript has no words for.

A batch unit's transcript replaces every old line in its span. The phone may have uploaded exactly the sound the
server missed, so a line can be the only copy: it goes only if the server wrote the same words.
"""

import unicodedata
from bisect import bisect_left, bisect_right
from itertools import groupby
from operator import itemgetter

from utils.conversations.v3 import sync_offset, sync_repeats

RATE = 16000
SHORTEST_GAP_SECONDS = 1.0  # Shorter pauses are packet jitter, not a missing word.
LONGEST_LINE_SECONDS = 30.0  # The line builder's limit, so a line reaches no further past its unit.
MATCH_SECONDS = 10.0  # How far off a line the same words may sit, as in the card builder's ``sync_repeats``.
# In the two limits below, two characters of a script without spaces count as one word, as in ``sync_repeats``.
PHRASE_WORDS = 5  # So many words in a row that the server lacks are speech it missed, not another wording.
SHORT_LINE_WORDS = 3  # A shorter line is one of the words people say all the time ("yes", "okay").
SHORT_LINE_SECONDS = 3.0  # So it matches only a server line said at its time, give or take the clocks.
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
    # Lines that overlap are two speakers, or two transcripts of one sound: each strand is compared on its own.
    strands: list[list] = []
    for entry in sorted(placed, key=lambda entry: entry[:3]):
        strand = next((strand for strand in strands if strand[-1][1] <= entry[0]), None)
        strand.append(entry) if strand else strands.append([entry])
    heard = _heard(server)
    # The person deleted these words where the server heard them, so the phone's copy goes at any clock offset.
    unwanted = _heard(line for line in server if any(line['start'] < e and line['end'] > s for s, e in deleted))
    result = own
    for strand in strands:
        spoken = [_timed(line, start) for start, _, _, line in strand]
        for (start, end, _, line), words, paired in zip(strand, spoken, _paired(spoken, heard, MATCH_SECONDS)):
            if _in_gap(start, end, gaps):
                missed = 0 < _size(words) < SHORT_LINE_WORDS or not all(paired)
            else:
                missed = _lacks_phrase(words, paired)
            if missed and unwanted and _size(words) >= PHRASE_WORDS:
                missed = _lacks_phrase(words, _paired([words], unwanted, sync_offset.ANCHOR_REACH)[0])
            if not missed:
                result.append(line)
    return result


def _in_gap(start, end, gaps) -> bool:
    pairs = list(zip(gaps[::2], gaps[1::2]))
    silent = sum(max(0.0, min(end, high) - max(start, low)) for low, high in pairs)
    return silent >= SHORTEST_GAP_SECONDS or any(low <= (start + end) / 2 < high for low, high in pairs)


def _lacks_phrase(words, paired) -> bool:
    """Whether the server lacks a phrase of the line, or more than half of it."""
    runs = [(has, _size(word for word, _ in run)) for has, run in groupby(zip(words, paired), key=itemgetter(1))]
    missing = [size for has, size in runs if not has]
    return max(missing, default=0) >= PHRASE_WORDS or sum(missing) * 2 > _size(words)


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


def _heard(server) -> list[tuple[float, str, float, float]]:
    return sorted((at, word, line['start'], line['end']) for line in server for at, word in _timed(line))


def _clock_offset(lines, server):
    """The phone's clock can run tens of seconds off the server's; phrases both heard once give the offset."""
    split = lambda line: tuple(zip(*((word, at) for at, word in _timed(line)))) or ((), ())
    covers = [(line['start'], list(split(line)[0]), line['end'] - line['start']) for line in server]
    index = sync_offset.covering_index((start, words, span / len(words)) for start, words, span in covers if words)
    spoken = [tuple(map(list, split(line))) for line in lines]
    return sync_offset.shift(sync_offset.agreeing(sync_offset.anchors(spoken, index)))


def _paired(lines, heard, reach) -> list[list[bool]]:
    """Per word of the lines, whether the server wrote it: the same words pair in order, each server word only once,
    up to ``reach`` seconds off the line. Another word at the same time is no evidence that this one was heard."""
    instants = [at for at, *_ in heard]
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
                other, same, start, end = heard[j]
                pairs = same == word and (not short or start - SHORT_LINE_SECONDS <= at <= end + SHORT_LINE_SECONDS)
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
    flags, j = [], len(best) - 1
    for low, row in reversed(steps):
        j = min(j, low + len(row))
        while j > low and row[j - low - 1] == SKIPPED:
            j -= 1
        flags.append(j > low and row[j - low - 1] == PAIRED)
        j -= flags[-1]
    flags = iter(flags[::-1])
    return [[next(flags) for _ in words] for words in lines]
