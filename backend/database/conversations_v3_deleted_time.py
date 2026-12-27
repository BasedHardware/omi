"""Keep deletion decisions local to the lines they cover.

A cut or a claim names its recording. A clock match on another recording only raises a question. Keep that
line out of the plan (including playback and silent Finish) and keep the source owed until there is evidence.
Nothing from the transcript is added to a marker, a waiting record, a metric or a log.
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database.conversation_tombstones import COLLECTION, removed_by_merge
from utils.conversations.v3 import Conflict, metrics, policy
from utils.conversations.v3.outline import instant, utc
from utils.conversations.v3.planner import unowned_spans
from utils.conversations.v3.receipt_copy import ANCHOR

CLOCKS = policy.CAPTURE_SKEW
LONGEST = timedelta(hours=12)
RECHECK = timedelta(hours=24)
MARKER_FIELDS = (
    'created_at',
    'deleted_at',
    'finished_at',
    'v3_derived',
    'has_merged_sources',
    'sync_merged_into',
    'kept_by_merge',
)
# Transient planning fields. Only WAIT_UNTIL is saved, with the ordinary pending obligation.
LEFT_OUT = '_v3_left_out'
LINES = '_v3_left_out_lines'
WAIT = '_v3_deletion_wait_until'
WAIT_UNTIL = 'v3_deletion_wait_until'
CHECK = '_v3_deletion_check'
LEFT_OUT_LINES = Counter(
    'omi_conversations_v3_deleted_time_lines_total',
    'Confirmed deleted lines on settlement, or ambiguous lines when a recording enters deletion wait',
    ['place'],
)


def leave_out(client, uid, recordings, *, existing=None, rebuilding=False):
    """Filter before any outline or claim planning, including both kinds of operator rebuild."""
    said = {
        rid: [_time(row, segment) for segment in row.get('transcript_segments') or ()]
        for rid, row in recordings.items()
    }
    for rid, row in recordings.items():
        if row.get(WAIT_UNTIL) and not any(said[rid]):
            # Empty transcript reads cannot turn a waiting Finish into a silent card.
            if rebuilding:
                raise Conflict('target_deleted')
            row[LINES] = {'waiting': 0}
            wait(row)
    times = sorted(time for times in said.values() for time in times if time)
    if not times or (
        existing
        and not rebuilding
        and all(_already_placed(recordings[rid], lines, existing) for rid, lines in said.items())
    ):
        return
    windows = _windows(times)
    markers = _markers(client, uid, windows)
    # All sources share one small, content-free read set. Even a negative read must survive until the save.
    check = (windows, markers)
    evidence = _evidence(recordings, said, markers) if markers else {}
    for rid, recording in recordings.items():
        if any(said[rid]):
            recording[CHECK] = check
            if markers:
                _leave_out(recording, said[rid], markers, evidence)
            if rebuilding and recording.get(WAIT):
                # A repair must not convert a donor, retire a published row or touch the live queue on a guess.
                raise Conflict('target_deleted')


def _already_placed(recording, lines, existing):
    """One live card already owns this recording's entire spoken interval, including any gaps.
    Its deletion changes a row the projection transaction already fences by revision.
    """
    times = [line for line in lines if line]
    if not times:
        return True
    if recording.get(WAIT_UNTIL):
        return False
    left, right = min(a for a, _ in times), max(b for _, b in times)
    for claim in recording.get('claims') or ():
        card = existing.get(claim.get('conversation_id')) or {}
        if not card.get('deleted') and recording['id'] in (card.get('v3_recording_ids') or ()):
            start, end = instant(claim.get('start')), instant(claim.get('end'))
            if start and end and start <= left and right <= end:
                return True
    return False


def verify(client, uid, recordings, transaction):
    """An intervening delete can name a different ID than every row this batch plans to write."""
    check = next((row[CHECK] for row in recordings.values() if CHECK in row), None)
    if check:
        windows, expected = check
        if _markers(client, uid, windows, transaction=transaction) != expected:
            raise Conflict('source_changed')


def wait(recording):
    due = instant(recording.get(WAIT_UNTIL))
    now = datetime.now(timezone.utc)
    recording[WAIT] = due if due and due > now else now + RECHECK


def count(recordings):
    """Only a successful transition counts. A retry in the same wait counts nothing."""
    for recording in recordings:
        if recording.get(WAIT):
            if not recording.get(WAIT_UNTIL):
                metrics.SET_ASIDE.labels('deleted_time', 'waiting').inc()
                LEFT_OUT_LINES.labels('waiting').inc(recording[LINES]['waiting'])
        elif recording.get('v3_pending') and recording.get('status') == 'completed':
            for place, lines in (recording.get(LINES) or {}).items():
                LEFT_OUT_LINES.labels(place).inc(lines)


def _windows(times):
    windows = []
    for start, end in times:
        left, right = start - LONGEST - CLOCKS, end + CLOCKS
        if windows and left <= windows[-1][1]:
            windows[-1][1] = max(windows[-1][1], right)
        else:
            windows.append([left, right])
    return windows


def _markers(client, uid, windows, *, transaction=None):
    markers = client.collection('users').document(uid).collection(COLLECTION)
    return {
        marker.id: marker.to_dict() or {}
        for left, right in windows
        for marker in markers.where(filter=FieldFilter('created_at', '>=', left))
        .where(filter=FieldFilter('created_at', '<=', right))
        .select(MARKER_FIELDS)
        .stream(**({'transaction': transaction} if transaction is not None else {}))
    }


def _words(segment):
    return ' '.join(str(segment['text']).casefold().split())


def _evidence(recordings, said, markers):
    """Only a whole line explicitly cut from a loaded source can attest to a copy on a different source."""
    evidence = defaultdict(list)
    for rid, row in recordings.items():
        for span in row.get('deleted_spans') or ():
            cid = span.get('conversation_id')
            if cid not in markers or not span.get('start') or not span.get('end'):
                continue
            for line, segment in zip(said[rid], row.get('transcript_segments') or ()):
                if line and utc(span['start']) <= line[0] and line[1] <= utc(span['end']):
                    words = _words(segment)
                    if len(set(words.split())) >= ANCHOR:
                        row['_v3_exact_capture_input'] = True
                        evidence[cid, words].append((rid, line))
    return evidence


def _leave_out(recording, times, markers, evidence):
    marks = recording.get('deleted_spans') or ()
    claims = recording.get('claims') or ()
    placed = _spans(
        c for c in claims if c.get('conversation_id') not in markers or removed_by_merge(markers[c['conversation_id']])
    )
    hidden = _spans(marks)
    waiting = {
        index
        for index, time in enumerate(times)
        if time
        and not any(start <= time[0] and time[1] <= end for start, end in placed)
        and not any(time[0] < end and time[1] > start for start, end in hidden)
    }
    left, inside, beside, confirmed = [], set(), set(), set()
    for cid, marker in markers.items():
        own = _spans(span for span in (*marks, *claims) if span.get('conversation_id') == cid)
        began, ended = _deleted_time(marker, own)
        if ended is None:
            continue
        within = {index for index in waiting if _meet(times[index], (began, ended))}
        near = {
            index
            for index in (waiting - within if not own else ())
            if began - CLOCKS <= times[index][0] and times[index][1] <= ended + CLOCKS
        }
        for index in within | near:
            start, end = times[index]
            words = _words(recording['transcript_segments'][index])
            if any(a <= start and end <= b for a, b in own) or any(
                rid != recording['id'] and abs(a - start) <= CLOCKS and abs(b - end) <= CLOCKS
                for rid, (a, b) in evidence.get((cid, words), ())
            ):
                confirmed.add(index)
        lines = [times[index] for index in within | near]
        left.append((min([began, *(start for start, _ in lines)]), max([ended, *(end for _, end in lines)])))
        inside |= within
        beside |= near
    out = inside | beside
    if out:
        recording[LINES] = {'inside': len(inside & confirmed), 'beside': len((beside - inside) & confirmed)}
        if uncertain := out - confirmed:
            recording[LINES]['waiting'] = len(uncertain)
            wait(recording)
        recording['transcript_segments'] = [
            segment for index, segment in enumerate(recording['transcript_segments']) if index not in out
        ]
    if left:
        kept = [*placed, *(times[index] for index in waiting - out)]
        recording[LEFT_OUT] = [span for start, end in left for span in unowned_spans(start, end, kept)]


def _deleted_time(marker, own):
    """A merge redirect is not a deletion. A user-deleted merge still protects its recorded window."""
    began, ended = instant(marker.get('created_at')), instant(marker.get('finished_at'))
    if began is None or removed_by_merge(marker):
        return began, None
    if marker.get('v3_derived') is not True and ended and not marker.get('has_merged_sources'):
        return began, None  # A modern, non-speech marker, including silent Finish.
    if not ended or ended < began:
        # Legacy markers have no end. A deletion cannot precede the speech it removed. This is an outer
        # bound for uncertainty only; it authorizes neither discarding a line nor clearing the pending mark.
        deleted = instant(marker.get('deleted_at'))
        bound = min(began + LONGEST, deleted) if deleted and deleted >= began else began + LONGEST
        ended = max((end for _, end in own), default=bound)
    return began, ended


def _time(recording, segment):
    if not str(segment.get('text') or '').strip():
        return None
    start = float(segment.get('start') or 0)
    end = max(float(segment.get('end') or 0), start)
    return tuple(utc(recording['started_at']) + timedelta(seconds=seconds) for seconds in (start, end))


def _spans(stored):
    return [(utc(span['start']), utc(span['end'])) for span in stored if span.get('start') and span.get('end')]


def _meet(line, span):
    """Whether they share time. One without length counts where it stands."""
    point = line[0] == line[1] or span[0] == span[1]
    return line[0] < span[1] and span[0] < line[1] or point and line[0] <= span[1] and span[0] <= line[1]
