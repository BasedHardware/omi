"""Keep the lines of a phone upload that the server transcript has no words for.

A batch unit's transcript replaces every old line in its span. The phone may have uploaded exactly the sound the
server missed, so a line can be the only copy: it goes only if the server wrote about the same words.
"""

import unicodedata
from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
from itertools import groupby, islice, takewhile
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
SKIPPED_WORDS = 3  # The server wrote nothing in place of so many words in a row: it did not hear them,
LINE_SKIPPED = 1 / 4  # nor when it skipped more than this share of the line.
DELETED_SAME = 1 / 2  # A line near a deleted sentence, or of an unknown clock, with so many of its words can be a copy.
DELETED_EXACT = 4 / 5  # So can one with so many words anywhere, if no line near the sentence is its copy.
SHARED_SCOPES = (sync_repeats.BATCH_CONVERSATION_SCOPE, 'conversation:', 'legacy-conversation:')
UNPAIRED, PAIRED, PASSED = range(3)
NOWHERE = (float('inf'), float('-inf'))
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


def replaced(lines, server, gaps, deleted=(), spoken=(), stored=()) -> list[dict]:
    """The old lines the server transcript takes the place of; the others hold words it does not have.

    ``gaps`` are the unit's soundless seconds, ``deleted`` the spans the person deleted, ``spoken`` the instant of every
    word the server recognized, all on the lines' clock. ``stored`` are all lines of the recording: it still holds the
    text the person deleted.
    """
    # A line this same unit wrote on an earlier landing always goes.
    unit = {line.get(field) for line in server for field in ('id', 'speaker_id_scope')} - {None, ''}
    result = [line for line in lines if unit & {line.get('id'), line.get('speaker_id_scope')}]
    heard = _heard(server, spoken)
    gaps = list(zip(gaps[::2], gaps[1::2]))
    near = _touching(deleted)
    gone = lambda start, end: bool(near(start, end))
    unwanted = [
        _heard([line for line in transcript if gone(*_span(line))], spoken)
        for transcript in (server, *_transcripts(stored, ()).values())
    ]
    # The live lines and the upload are two transcripts of one sound: each is compared with all of the server's words.
    others = [line for line in lines if not unit & {line.get('id'), line.get('speaker_id_scope')}]
    for origin, group in _transcripts(others, stored).items():
        offset = _clock_offset(group, server, origin)
        placed = []
        for order, line in enumerate(group):
            late, sure = offset((line['start'] + line['end']) / 2)
            placed.append((line['start'] + late, line['end'] + late, order, line, sure))
        compared, used = _compared(placed, heard)
        copied = _copied_stretches(compared, unwanted, near)
        for (start, end, _, line, sure), words, found in compared:
            holes = [(low, high) for low, high in gaps if low < end and high > start]
            silent = sum(min(end, high) - max(start, low) for low, high in holes)
            # A line that can be a copy of deleted speech is replaced, as without an upload.
            beside, tiny = near(start, end, sync_offset.AGREE), _size(words) < TINY_LINE_WORDS
            share = DELETED_SAME if beside or not sure else DELETED_EXACT
            copy = any(
                share == DELETED_SAME or _size(words) >= PHRASE_WORDS and near(*of) - copied
                for speech in unwanted
                if (of := _copied(words, speech, share)) != NOWHERE
            )
            if gone(start, end) or gone(*_span(line)) or copy or not sure and (tiny and beside or beside - copied):
                missed = False
            elif any(low <= a and b <= high for low, high in gaps for a, b in ((start, end), _span(line))):
                missed = bool(words)  # Nobody else heard it, whatever the server wrote around the gap.
            else:
                missed = _lacks(words, found, heard, used) or (
                    silent >= EDGE_SECONDS and (words and tiny or _cut_off(words, found, holes))
                )
            if not missed:
                result.append(line)
    return result


def _touching(deleted):
    """The deleted stretches a time touches, as a set."""
    merged: list = []
    for start, end in sorted(deleted):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    ends = [end for _, end in merged]

    def near(start, end, margin=0.0):
        first = bisect_right(ends, start - margin)
        return {tuple(span) for span in takewhile(lambda span: span[0] < end + margin, islice(merged, first, None))}

    return near


def _copied_stretches(compared, unwanted, near) -> set:
    """The deleted stretches whose copy in this transcript was found next to them: at least half of what was said there.
    The copy of another one can stand near it in other words, or far off on the clock of another piece of the upload."""
    said: dict = {}
    for speech in unwanted:
        for span, words in groupby(speech, key=lambda word: next(iter(near(word[0], word[0])), None)):
            said.setdefault(span, []).append(_size(words))
    found: dict = {}
    for (start, end, *_), words, _ in compared if said else ():
        if beside := near(start, end, sync_offset.AGREE):
            for span in beside & {span for speech in unwanted for span in near(*_copied(words, speech, DELETED_SAME))}:
                found[span] = found.get(span, 0.0) + _size(words)
    return {span for span, size in found.items() if size >= DELETED_SAME * max(said[span])}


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
    scope = (line.get('provider_speaker') or {}).get('scope') or ''
    scope = scope if ':' in scope else line.get('speaker_id_scope') or ''
    if (line.get('audio_source') or {}).get('type') == 'sync':
        return 'upload'
    if scope.startswith(SHARED_SCOPES) or ':' not in scope:
        return 'unknown'
    return 'upload' if scope.startswith(('sync:', sync_repeats.BATCH_SCOPE)) else 'live'


def _compared(placed, heard):
    """Every line with its words and, per word, the index of the server word it is, or None; and all those indexes."""
    # Lines of one transcript that overlap are two speakers, so each server word stands for one of them only, or they
    # are one sound that was uploaded twice.
    strands: list = []
    for entry in sorted(placed, key=lambda entry: (entry[0], -entry[1], entry[2])):
        strand = next((strand for strand in strands if strand[-1][1] <= entry[0] + EDGE_SECONDS), None)
        strand.append(entry) if strand else strands.append([entry])
    used: set = set()
    result: list = []
    for strand in strands:
        words = [_timed(line, start) for start, _, _, line, _ in strand]
        pairs = _paired(words, heard, MATCH_SECONDS)
        if used.intersection(match for found in pairs for match in found):
            own = [index for index, copy in enumerate(_again(pairs, heard, used)) if not copy]
            free = [index for index in range(len(heard)) if index not in used]
            again = _paired([words[index] for index in own], [heard[index] for index in free], MATCH_SECONDS)
            for index, found in zip(own, again):
                pairs[index] = [None if match is None else free[match] for match in found]
        used.update(match for found in pairs for match in found if match is not None)
        result.extend(zip(strand, words, pairs))
    return result, used


def _again(pairs, heard, used) -> list[bool]:
    """Which lines are a sound that was uploaded twice: most of what the server wrote of the line is phrases that an
    overlapping line already stands for. Two people do not say one phrase at once. A line with fewer words in a row goes
    with the lines around it."""
    copies: list = []
    for found in pairs:
        matches = _size(heard[match] for match in found if match is not None)
        runs = [
            _size(heard[match] for match in run)
            for same, run in groupby(found, key=lambda match: match is not None and match in used)
            if same
        ]
        phrases = sum(run for run in runs if run >= PHRASE_WORDS)
        copies.append(phrases > matches / 2 or (None if sum(runs) > matches / 2 else False))
    sure = [copy for copy in copies if copy is not None]
    result, passed = [], 0
    for copy in copies:
        passed += copy is not None
        result.append(any(sure[max(passed - 1, 0) : passed + 1]) if copy is None else copy)
    return result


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


def _span(line) -> tuple[float, float]:
    return line['start'], line['end']


def _copied(words, unwanted, share) -> tuple[float, float]:
    """When a stretch of the deleted speech was said that is about as long as the line and has enough of its words, in
    order; or ``NOWHERE``."""
    if not unwanted or not words:
        return NOWHERE
    line, reach = [word for _, word, _ in words], sync_offset.ANCHOR_REACH
    low = bisect_left(unwanted, words[0][0] - reach, key=itemgetter(0))
    said = unwanted[low : bisect_right(unwanted, words[-1][0] + reach, key=itemgetter(0))]
    known = set(line)
    for first in (first for first, (_, word, _) in enumerate(said) if word in known):
        stretch = [(at, word) for at, word, _ in said[first : first + len(line) + 2] if word in known]
        if len(stretch) >= share * len(line):
            blocks = SequenceMatcher(None, line, [word for _, word in stretch], autojunk=False).get_matching_blocks()
            if sum(block.size for block in blocks) >= share * len(line):
                return stretch[0][0], stretch[-1][0]
    return NOWHERE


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
    """A line's middle -> how far its clock is off the server's, and whether that is certain.

    The phone's clock can run minutes off. Phrases both heard once give the offset; the live lines share the server's.
    """
    if origin == 'live':
        return lambda at: (0.0, True)
    split = lambda line: ([word for _, word, _ in _timed(line)], [at for at, *_ in _timed(line)])
    covers = [(line['start'], split(line)[0], line['end'] - line['start']) for line in server]
    index = sync_offset.covering_index((start, words, span / len(words)) for start, words, span in covers if words)
    kept = sync_offset.agreeing(sync_offset.anchors([split(line) for line in lines], index))
    offset, instants = sync_offset.shift(kept), [at for at, _ in kept]

    def off(at):
        near = min((abs(anchor - at) for anchor in instants), default=float('inf')) <= sync_offset.LOCAL_REACH
        # Lines of an unknown origin can be the live ones and the upload's, on two clocks.
        return offset(at), near and origin == 'upload'

    return off


def _paired(lines, heard, reach) -> list[list[int | None]]:
    """Per word of the lines, which server word it is: the same words pair in order, each server word only once,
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
    matches = iter(found[::-1])
    return [[next(matches) for _ in words] for words in lines]
