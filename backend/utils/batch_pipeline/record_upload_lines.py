"""Compare phone-file lines with a final transcript on the recording clock."""

from bisect import bisect_left, bisect_right
import re

from prometheus_client import Counter

WORD_SHARE = 0.30  # Shared words can identify the same speech across small clock shifts.
DENSITY_SHARE = 0.50  # A sparse final line can span a separate phone utterance.
WINDOW_SHARE = 0.50  # Character sequences also match speech without word boundaries.


LANDINGS = Counter(
    'omi_record_upload_line_landings_total', 'Final transcripts compared with at least one phone-file line'
)
# Counted per attempt: a retried transaction counts again.
LINES = Counter(
    'omi_record_upload_lines_total',
    'Phone-file lines compared with a final transcript: kept, or the first check that replaced them',
    ['result'],
)
for _result in ('kept', 'timing', 'words', 'letters', 'blank'):
    LINES.labels(_result)


def _words(line):
    return [word for part in (line.get('text') or '').lower().split() if (word := re.sub(r'[\W_]', '', part))]


def _windows(letters):
    return [letters[i : i + 4] for i in range(len(letters) - 3)]


def _times(line, count):
    start, end = line['start'], line['end']
    return (start + (end - start) * (i + 0.5) / count for i in range(count))


LANDED = 'record_landed_units'


def landed_units(row: dict) -> set[str] | None:
    """Every server unit whose lines this recording ever received, or None when that is not known.

    A recording without a projection revision has had no landing. Later the list counts only while its revision is the
    recording's own: a landing by older code raises one and not the other. A merge can bring another recording's lines.
    """
    if row.get('sync_merged_from') or row.get('smart_merge') or (row.get('external_data') or {}).get('merge_metadata'):
        return None
    if not row.get('record_projection_revision'):
        return set()
    landed = row.get(LANDED) or {}
    return set(landed.get('scopes') or ()) if landed.get('revision') == row['record_projection_revision'] else None


def _is_upload(line: dict, scope: str, landed: set[str] | None) -> bool:
    if scope.startswith('sync:'):
        return True
    if not scope.startswith('final:batch:') or scope.startswith(('final:batch:conversation:', 'final:batch:silence:')):
        return False
    store = (line.get('provider_speaker') or {}).get('timing_store')
    return store == 'sync' or (store != 'batch' and landed is not None and scope not in landed)


def uncovered(lines: list[dict], added: list[dict], landed: set[str] | None) -> list[dict]:
    """Return original phone lines with little word, timing or character evidence in the final transcript.

    ``landed`` is ``landed_units`` of the recording: only a line proved to come from a phone file can stay.
    """
    scopes = {s.get('speaker_id_scope') for s in added} - {None, ''}
    ids = {s.get('id') for s in added} - {None, ''}
    evidence = []
    instants = []
    for other in added:
        words = _words(other)
        letters = ''.join(words)
        evidence.append((other['start'], other['end'], set(words), set(_windows(letters)), len(letters)))
        instants.extend(_times(other, len(words)))
    instants.sort()
    evidence.sort(key=lambda item: item[0])
    lows = [item[0] for item in evidence]
    longest = max((item[1] - item[0] for item in evidence), default=0)
    letter_times = None
    kept = []
    compared = 0
    for line in lines:
        scope = (line.get('provider_speaker') or {}).get('scope') or line.get('speaker_id_scope') or ''
        if line.get('id') in ids or scope in scopes:
            continue
        if not _is_upload(line, scope, landed):
            continue
        compared += 1
        words = _words(line)
        start, end = line['start'], line['end']
        if not words:
            LINES.labels('blank').inc()
            continue
        if bisect_right(instants, end) - bisect_left(instants, start) >= DENSITY_SHARE * len(words):
            LINES.labels('timing').inc()
            continue
        letters = ''.join(words)
        if ' ' not in line['text'] and len(letters) > 8:
            if letter_times is None:
                letter_times = sorted(
                    t for item in evidence for t in _times({'start': item[0], 'end': item[1]}, item[-1])
                )
            if bisect_right(letter_times, end) - bisect_left(letter_times, start) >= DENSITY_SHARE * len(letters):
                LINES.labels('timing').inc()
                continue
        nearby, surrounding = set(), set()
        around = slice(bisect_left(lows, start - 30 - longest), bisect_right(lows, end + 30))
        for low, high, tokens, windows, _ in evidence[around]:
            if low <= end + 10 and high >= start - 10:
                nearby.update(tokens)
            if high >= start - 30:
                surrounding.update(windows)
        if sum(word in nearby for word in words) >= WORD_SHARE * len(words):
            LINES.labels('words').inc()
            continue
        windows = _windows(letters)
        if windows and sum(window in surrounding for window in windows) >= WINDOW_SHARE * len(windows):
            LINES.labels('letters').inc()
            continue
        LINES.labels('kept').inc()
        kept.append(line)
    if compared:
        LANDINGS.inc()
    return kept
