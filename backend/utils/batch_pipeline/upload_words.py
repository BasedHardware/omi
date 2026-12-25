"""Keep the lines of a phone upload that the server transcript has no words for.

A batch unit's transcript replaces every old line in its span. The phone may have uploaded exactly the sound the
server missed, so a line can be the only copy: it goes only if the server wrote about the same words.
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
EDGE_SECONDS = 0.3  # Lines that overlap less follow each other. A line that is silent for longer touches a gap.
# In the limits below, two characters of a script without spaces count as one word, as in ``sync_repeats``.
TINY_LINE_WORDS = 3  # A shorter line ("yes", "okay") has too few words to tell it from another one.
SHORT_LINE_WORDS = 8  # A shorter line is made of words people say all the time ("I do not know"), so it matches
SHORT_LINE_SECONDS = 3.0  # only words the server heard at its time, give or take the clocks,
SHORT_LINE_MISSING = 1 / 3  # and may miss no more of them than this.
LINE_MISSING = 1 / 2  # Another wording of a longer line: the server lacks up to half of its words,
PHRASE_WORDS = 5  # but not so many in a row.
SAME_LATE_SECONDS = 0.75  # The lines of one copy are as late as each other, give or take this.
PIECE_OVERLAP_SECONDS = 2.0  # Pieces of an upload that overlap no more than this follow each other.
SKIPPED_WORDS = 3  # The server wrote nothing in place of so many words in a row: it did not hear them,
LINE_SKIPPED = 1 / 4  # nor when it skipped more than this share of the line.
SHARED_SCOPES = (sync_repeats.BATCH_CONVERSATION_SCOPE, 'conversation:', 'legacy-conversation:')
UNPAIRED, PAIRED, PASSED = range(3)
Word = tuple[float, str, object]  # When it was said, the word, and which voice said it.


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


def replaced(lines, server, gaps, spoken=(), stored=()) -> list[dict]:
    """The old lines the server transcript takes the place of; the others hold words it does not have.

    ``gaps`` are the unit's soundless seconds and ``spoken`` the instant of every word the server recognized, all on the
    lines' clock. ``stored`` are all lines of the recording.
    """
    # A line this same unit wrote on an earlier landing always goes.
    unit = {line.get(field) for line in server for field in ('id', 'speaker_id_scope')} - {None, ''}
    result = [line for line in lines if unit & {line.get('id'), line.get('speaker_id_scope')}]
    heard = _heard(server, spoken)
    gaps = list(zip(gaps[::2], gaps[1::2]))
    # The live lines and the upload are two transcripts of one sound: each is compared with all of the server's words.
    others = [line for line in lines if not unit & {line.get('id'), line.get('speaker_id_scope')}]
    for origin, group in _transcripts(others, stored).items():
        offset = _clock_offset(group, server, origin)
        placed = []
        for order, line in enumerate(group):
            late = offset((line['start'] + line['end']) / 2)
            placed.append((line['start'] + late, line['end'] + late, order, line))
        compared, used = _compared(placed, heard)
        for (start, end, _, line), words, found in compared:
            holes = [(low, high) for low, high in gaps if low < end and high > start]
            silent = sum(min(end, high) - max(start, low) for low, high in holes)
            if any(
                low <= a and b <= high for low, high in gaps for a, b in ((start, end), (line['start'], line['end']))
            ):
                missed = bool(words)  # Nobody else heard it, whatever the server wrote around the gap.
            else:
                missed = _lacks(words, found, heard, used) or (
                    silent >= EDGE_SECONDS
                    and (words and _size(words) < TINY_LINE_WORDS or _cut_off(words, found, holes))
                )
            if not missed:
                result.append(line)
    return result


def _transcripts(lines, stored) -> dict[str, list[dict]]:
    """The lines by where they come from. The speaker pass writes one scope on all lines of a recording and marks
    the uploaded ones, so in a recording with an uploaded line the unmarked ones are live; else nobody can tell."""
    unmarked = 'live' if any(_origin(line) == 'upload' for line in (*lines, *stored)) else 'unknown'
    found: dict[str, list[dict]] = {}
    for line in lines:
        origin = _origin(line)
        found.setdefault(unmarked if origin == 'unknown' else origin, []).append(line)
    return found


def _origin(line) -> str:
    scope = _scope(line)
    if (line.get('audio_source') or {}).get('type') == 'sync':
        return 'upload'
    if not scope:
        return 'unknown'
    return 'upload' if scope.startswith(('sync:', sync_repeats.BATCH_SCOPE)) else 'live'


def _scope(line) -> str:
    """Which transcript the line was written by, or an empty text where only the speaker pass's own scope is left."""
    scope = (line.get('provider_speaker') or {}).get('scope') or ''
    scope = scope if ':' in scope else line.get('speaker_id_scope') or ''
    return '' if scope.startswith(SHARED_SCOPES) or ':' not in scope else scope


def _compared(placed, heard):
    """Every line with its words and, per word, the index of the server word it is, or None; and those indexes, each
    with the instant the phone has for the word."""
    # Lines of one transcript that overlap are two speakers, so each server word stands for one of them only, or they
    # are one sound that was uploaded twice. So the lines of each upload stay together. Where nothing tells the uploads
    # apart, the lines of a copy do: they are as late as each other.
    strands: list = []
    instants = [at for at, *_ in heard]
    placed = sorted(placed, key=lambda entry: (entry[3]['start'], -entry[3]['end'], entry[2]))
    upload = _uploads([entry[3] for entry in placed])
    for entry in placed:
        line, late = _timed(entry[3], entry[0]), None
        if _overlap(entry[3], placed) >= 1 / 2:
            late = _late(entry, _paired([line], heard, MATCH_SECONDS)[0], instants, heard)
        for entries, words, lates in strands:
            last = entries[-1][3]
            same = upload[_scope(last)] == upload[_scope(entry[3])]
            if same and last['end'] <= entry[3]['start'] + EDGE_SECONDS and _as_late(lates[-1], late):
                break
        else:
            strands.append(([], [], [None]))
            entries, words, lates = strands[-1]
        entries.append(entry)
        words.append(line)
        lates.append(lates[-1] if late is None else late)
    used: dict[int, float] = {}
    said: dict[int, set] = {}  # Per upload, the server words that its lines are so far.
    result: list = []
    for order, (entries, words, _) in enumerate(strands):
        pairs = _paired(words, heard, MATCH_SECONDS)
        whose = upload[_scope(entries[0][3])]
        known = said.get(whose, set()) if whose else set()
        said[whose] = known.union(match for found in pairs for match in found if match is not None)
        if any(match in used for found in pairs for match in found):
            copies = _again(entries, pairs, heard, used, strands[:order], known)
            own = [index for index, copy in enumerate(copies) if not copy]
            free = [index for index in range(len(heard)) if index not in used]
            again = _paired([words[index] for index in own], [heard[index] for index in free], MATCH_SECONDS)
            for index, found in zip(own, again):
                pairs[index] = [None if match is None else free[match] for match in found]
        for entry, found in zip(entries, pairs):
            used.update({match: at for (at, *_), match in zip(_timed(entry[3]), found) if match is not None})
        result.extend(zip(entries, words, pairs))
    return result, used


def _uploads(lines) -> dict[str, int]:
    """Which upload of the sound each unit is a piece of: the pieces of one follow each other, those of another lie over
    them. 0 where nothing tells the units apart."""
    spans: dict[str, tuple] = {}
    for line in lines:
        start, end = spans.get(_scope(line), (line['start'], line['end']))
        spans[_scope(line)] = min(start, line['start']), max(end, line['end'])
    spans.pop('', None)
    result, ends = {'': 0}, [float('inf')]
    for scope, (start, end) in sorted(spans.items(), key=itemgetter(1)):
        follows = (index for index, last in enumerate(ends) if last <= start + PIECE_OVERLAP_SECONDS)
        result[scope] = upload = next(follows, len(ends))
        if upload == len(ends):
            ends.append(end)
        ends[upload] = max(ends[upload], end)
    return result


def _late(entry, found, instants, heard, least=PHRASE_WORDS) -> float | None:
    """How much later than ``instants`` the phone has the line's phrases of ``least`` words the server wrote, if any."""
    late = []
    for paired, run in groupby(zip(_timed(entry[3]), found), key=lambda pair: pair[1] is not None):
        run = list(run)
        if paired and _size(heard[match] for _, match in run) >= least:
            late += [at - instants[match] for (at, *_), match in run]
    return sorted(late)[len(late) // 2] if late else None


def _overlap(line, strand) -> float:
    """The share of the line's time that lines of other units take up, on the phone's clock. One unit has a sound once."""
    start, end, scope = line['start'], line['end'], _scope(line)
    low = bisect_left(strand, start - LONGEST_LINE_SECONDS, key=lambda entry: entry[3]['start'])
    high = bisect_left(strand, end, key=lambda entry: entry[3]['start'])
    others = [other for *_, other in strand[low:high] if other is not line and (not scope or _scope(other) != scope)]
    shared = sum(max(0.0, min(end, other['end']) - max(start, other['start'])) for other in others)
    return shared / max(end - start, 0.1)


def _as_late(one, other) -> bool:
    return one is None or other is None or abs(one - other) <= SAME_LATE_SECONDS


def _again(entries, pairs, heard, used, earlier, known) -> list[bool]:
    """Which lines are a sound that was uploaded twice: most of what the server wrote of the line is phrases that an
    overlapping line already stands for. Someone who repeats a phrase at once says it about its own length later: that is
    no second copy, unless at least half of it and of another line near it, as late, is over the first one. Then he is
    another voice still if most of it is words that his own upload already has (``known``). A line with fewer words in a
    row goes with a copy."""
    late, whole, close, over = [], [], [], []
    for entry, found in zip(entries, pairs):
        matches = _size(heard[match] for match in found if match is not None)
        taken = [match if match in used else None for match in found]
        runs = [
            list(run)
            for same, run in groupby(zip(_timed(entry[3]), taken), key=lambda pair: pair[1] is not None)
            if same
        ]
        phrases = [run for run in runs if _size(heard[match] for _, match in run) >= PHRASE_WORDS]
        size = _size(heard[match] for run in phrases for _, match in run)
        whole.append(size > matches / 2)
        most = _size(heard[match] for match in taken if match is not None) > matches / 2
        late.append(_late(entry, taken, used, heard, PHRASE_WORDS if whole[-1] else 0) if most else None)
        length = max((run[-1][0][0] - run[0][0][0] for run in phrases), default=0.0)
        close.append(whole[-1] and abs(late[-1]) <= max(length, 1.0) / 2)
        voice = _size(heard[match] for run in phrases for _, match in run if match in known) > size / 2
        over.append(whole[-1] and not voice and any(_overlap(entry[3], strand) >= 1 / 2 for strand, *_ in earlier))
    lines = [line for *_, line in entries]

    def beside(index, reach, among):
        start, end = lines[index]['start'] - reach, lines[index]['end'] + reach
        low = bisect_left(lines, start - LONGEST_LINE_SECONDS, key=itemgetter('start'))
        return any(
            among[other] and other != index and lines[other]['end'] > start and _as_late(late[other], late[index])
            for other in range(low, bisect_left(lines, end, key=itemgetter('start')))
        )

    copies = [close[index] or over[index] and beside(index, LONGEST_LINE_SECONDS, over) for index in range(len(late))]
    return [
        copy or late[index] is not None and not whole[index] and beside(index, MATCH_SECONDS, copies)
        for index, copy in enumerate(copies)
    ]


def _lacks(words, found, heard, used) -> bool:
    """Whether the server lacks a phrase of the line, or too many of its words."""
    size, missing, skipped = _size(words), 0.0, 0.0
    for lacks, run in groupby(range(len(words)), key=lambda index: found[index] is None):
        run = list(run)
        if not lacks:
            continue
        lost = _size(words[run[0] : run[-1] + 1])
        silent = max(0.0, lost - _size(_instead(words, found, heard, used, run[0], run[-1])))
        if lost >= PHRASE_WORDS or silent >= SKIPPED_WORDS:
            return True
        missing, skipped = missing + lost, skipped + silent
    return missing > (SHORT_LINE_MISSING if size < SHORT_LINE_WORDS else LINE_MISSING) * size or (
        skipped > LINE_SKIPPED * size
    )


def _instead(words, found, heard, used, first, last) -> list[Word]:
    """What the same voices said, as the server wrote it, where it lacks the words from ``first`` to ``last``: other
    words of the transcript do not stand for them."""
    before = found[first - 1] if first else None
    after = found[last + 1] if last + 1 < len(found) else None
    voices = {heard[match][2] for match in (before, after) if match is not None}
    if before is None and after is None:
        return []
    # At an end of the line only one side is known: the other is as far off as the line has it.
    low = heard[after][0] - (words[last + 1][0] - words[first][0]) - 1 if before is None else heard[before][0]
    high = heard[before][0] + (words[last][0] - words[first - 1][0]) + 1 if after is None else heard[after][0]
    return [
        heard[index]
        for index in range(bisect_left(heard, low, key=itemgetter(0)), bisect_right(heard, high, key=itemgetter(0)))
        if heard[index][2] in voices and index not in used
    ]


def _cut_off(words, found, holes) -> bool:
    """Whether the server lacks a word said in a gap of its sound or right next to it."""
    return any(
        match is None and any(low - SHORT_LINE_SECONDS <= at <= high + SHORT_LINE_SECONDS for low, high in holes)
        for (at, *_), match in zip(words, found)
    )


def _size(words) -> float:
    weight = sync_repeats._token_weight  # pyright: ignore[reportPrivateUsage]
    return sum(weight(word) for _, word, _ in words) / 2


def _split(text) -> list[str]:
    return [word.casefold() for word in sync_repeats.WORD.findall(unicodedata.normalize('NFC', text or ''))]


def _timed(line, start=None) -> list[Word]:
    """The line's words with their instants, spread evenly: stored lines have no word times."""
    words = _split(line.get('text'))
    start, step = line['start'] if start is None else start, (line['end'] - line['start']) / max(len(words), 1)
    return [(start + step * (index + 0.5), word, line.get('speaker_id')) for index, word in enumerate(words)]


def _heard(server, spoken) -> list[Word]:
    """The server's words. A line can hold a long pause, so each word gets its own instant where it is known."""
    instants = sorted(((at, word) for at, text in spoken for word in _split(text)), key=itemgetter(0))
    result = []
    for line in server:
        low = bisect_left(instants, line['start'] - EDGE_SECONDS, key=itemgetter(0))
        high = bisect_right(instants, line['end'] + EDGE_SECONDS, key=itemgetter(0))
        for at, word, voice in _timed(line):
            match = next((index for index in range(low, high) if instants[index][1] == word), None)
            if match is not None:
                at, low = instants[match][0], match + 1
            result.append((at, word, voice))
    return sorted(result, key=itemgetter(0))


def _clock_offset(lines, server, origin):
    """A line's middle -> how far its clock is off the server's.

    The phone's clock can run minutes off. Phrases both heard once give the offset; the live lines share the server's.
    """
    if origin == 'live':
        return lambda at: 0.0
    split = lambda line: ([word for _, word, _ in _timed(line)], [at for at, *_ in _timed(line)])
    covers = [(line['start'], split(line)[0], line['end'] - line['start']) for line in server]
    index = sync_offset.covering_index((start, words, span / len(words)) for start, words, span in covers if words)
    return sync_offset.shift(sync_offset.agreeing(sync_offset.anchors([split(line) for line in lines], index)))


def _paired(lines, heard, reach) -> list[list[int | None]]:
    """Per word of the lines, which server word it is: the same words pair in order, each server word only once,
    up to ``reach`` seconds off the line. Another word at the same time is no evidence that this one was heard."""
    # In the order of the server's clock. The phone's can step back between two units.
    order = sorted(range(len(lines)), key=lambda index: lines[index][0][0] if lines[index] else 0.0)
    result: list = [[] for _ in lines]
    matches = iter(_matches([lines[index] for index in order], heard, reach))
    for index in order:
        result[index] = [next(matches) for _ in lines[index]]
    return result


def _matches(lines, heard, reach) -> list[int | None]:
    instants = [at for at, *_ in heard]
    best, steps = [0.0], []  # best[j]: the best score so far with the first j server words.
    for words in lines:
        if not words:
            continue
        short = _size(words) < SHORT_LINE_WORDS
        low = bisect_left(instants, words[0][0] - reach)
        high = max(low, bisect_right(instants, words[-1][0] + reach))
        best.extend([best[-1]] * (high + 1 - len(best)))
        for at, word, _ in words:
            row, before = [], best[low]
            for j in range(low, high):
                other, same, _ = heard[j]
                pairs = same == word and (not short or abs(other - at) <= SHORT_LINE_SECONDS)
                score = before + 1 - abs(other - at) / 1000 if pairs else 0.0  # Of equal pairings the nearest wins.
                before = best[j + 1]
                if pairs and score > max(before, best[j]):
                    best[j + 1] = score
                    row.append(PAIRED)
                elif best[j] > before:
                    best[j + 1] = best[j]
                    row.append(PASSED)
                else:
                    row.append(UNPAIRED)
            steps.append((low, row))
    found, j = [], len(best) - 1
    for low, row in reversed(steps):
        j = min(j, low + len(row))
        while j > low and row[j - low - 1] == PASSED:
            j -= 1
        paired = j > low and row[j - low - 1] == PAIRED
        j -= paired
        found.append(j if paired else None)
    return found[::-1]
