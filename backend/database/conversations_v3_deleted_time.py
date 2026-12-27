"""The time of a deleted conversation in the recordings that the builder plans.

A delete marks what the conversation had of each of its recordings (``deleted_spans``). That does not cover a copy from
a second device, a file that came later, or a piece that no card had yet: planned like any other speech, their words
would bring the conversation back, under its own id or another one. So every recording is planned without the time of
the deleted conversations around it. Words said then go to no card, and no card claims that time, so playback leaves
it out and text that comes later is checked again. What the recording says at other times is planned as usual. Nothing
waits and nothing is erased. A marker stays for good, and so does this.

What a card already has stays there. A marker without an end (written before Dec 27 2026) tells only the recordings of
its own conversation enough. For the others, and after a manual merge, the save is refused by the id alone, as before
(``target_deleted``).
"""

from datetime import timedelta

from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database.conversation_tombstones import COLLECTION, removed_by_merge
from utils.conversations.v3.outline import utc
from utils.conversations.v3.planner import unowned_spans

# Two devices time the same words up to this far apart. A line that lies wholly in this band beside a deleted
# conversation belongs to it when its recording also speaks during that conversation.
CLOCKS = timedelta(seconds=10)
# No conversation is longer than this, so one that began earlier has ended.
LONGEST = timedelta(hours=12)
MARKER_FIELDS = (
    'created_at',
    'finished_at',
    'v3_derived',
    'has_merged_sources',
    'sync_merged_into',
    'kept_by_merge',
)
# Transient load marks: the stretches of the recording that no card may claim, and how many of its lines they took.
LEFT_OUT = '_v3_left_out'
LINES = '_v3_left_out_lines'
LEFT_OUT_LINES = Counter(
    'omi_conversations_v3_deleted_time_lines_total',
    'Lines of finished recordings that went to no card because a deleted conversation has their time, by place: '
    'inside it, or beside it within the difference of two clocks',
    ['place'],
)


def leave_out(client, uid, recordings):
    """Plan the loaded ``recordings`` without the time of the deleted conversations around them."""
    said = {
        rid: [_time(row, segment) for segment in row.get('transcript_segments') or ()]
        for rid, row in recordings.items()
    }
    if markers := _markers(client, uid, sorted(time for times in said.values() for time in times if time)):
        for rid, recording in recordings.items():
            _leave_out(recording, said[rid], markers)


def count(recordings):
    """After a save that took these recordings off the queue."""
    for recording in recordings:
        if recording.get('v3_pending') and recording.get('status') == 'completed':
            for place, lines in (recording.get(LINES) or {}).items():
                LEFT_OUT_LINES.labels(place).inc(lines)


def _markers(client, uid, times):
    windows = []
    for start, end in times:
        if windows and start - LONGEST <= windows[-1][1]:
            windows[-1][1] = max(windows[-1][1], end + CLOCKS)
        else:
            windows.append([start - LONGEST, end + CLOCKS])
    markers = client.collection('users').document(uid).collection(COLLECTION)
    return {
        marker.id: marker.to_dict() or {}
        for left, right in windows
        for marker in markers.where(filter=FieldFilter('created_at', '>=', left))
        .where(filter=FieldFilter('created_at', '<=', right))
        .select(MARKER_FIELDS)
        .stream()
    }


def _leave_out(recording, times, markers):
    marks = recording.get('deleted_spans') or ()
    placed = _spans(claim for claim in recording.get('claims') or () if claim.get('conversation_id') not in markers)
    hidden = _spans(marks)
    waiting = {
        index
        for index, time in enumerate(times)
        if time
        and not any(start <= time[0] and time[1] <= end for start, end in placed)
        and not any(time[0] < end and time[1] > start for start, end in hidden)
    }
    left, inside, beside = [], set(), set()
    for cid, marker in markers.items():
        own = _spans(span for span in marks if span.get('conversation_id') == cid)
        began, ended = _deleted_time(marker, own)
        if ended is None:
            continue
        within = {index for index in waiting if _meet(times[index], (began, ended))}
        near = {
            index
            for index in (waiting - within if within and not own else ())
            if began - CLOCKS <= times[index][0] and times[index][1] <= ended + CLOCKS
        }
        lines = [times[index] for index in within | near]
        left.append((min([began, *(start for start, _ in lines)]), max([ended, *(end for _, end in lines)])))
        inside |= within
        beside |= near
    out = inside | beside
    if out:
        recording[LINES] = {'inside': len(inside), 'beside': len(beside - inside)}
        recording['transcript_segments'] = [
            segment for index, segment in enumerate(recording['transcript_segments']) if index not in out
        ]
    if left:
        kept = [*placed, *(times[index] for index in waiting - out)]
        recording[LEFT_OUT] = [span for start, end in left for span in unowned_spans(start, end, kept)]


def _deleted_time(marker, own):
    """When the conversation began and ended. One that a merge removed or made says neither."""
    began, ended = utc(marker.get('created_at')), utc(marker.get('finished_at'))
    if marker.get('has_merged_sources') or removed_by_merge(marker):
        return began, None
    if marker.get('v3_derived') is not True or ended is None:
        ended = max((end for _, end in own), default=None)
    return began, ended if ended and ended >= began else None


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
