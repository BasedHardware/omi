"""The minutes of a deleted conversation that a save was refused for, so that their words cannot return another way.

A save that would put a deleted conversation back is refused by its id, and that id is only the start of its first
line. The same words planned with another recording, without one, or into a neighbouring card have another id. So the
owner's builder lease remembers what was refused:
``{deleted conversation id: {'start', 'end', 'since', 'recordings': [ids of recordings that wait for a card]}}``.

While the marker of that conversation stands and one of those recordings still waits, no other card may take what any
recording says in those minutes. A line that a mark (``deleted_spans``) hides is not said. Everything said at other
times is planned as before, by whichever recording. Only recordings that speak in the minutes are set aside together.
"""

from datetime import datetime, timedelta, timezone
from itertools import groupby, islice
from uuid import NAMESPACE_URL, uuid5

from utils.conversations.v3.outline import utc

FIELD = 'v3_refused_talks'
# Ids remembered per owner, of conversations and of their recordings: about 6 KiB of the lease, which also has room for
# full hold lists. Twice what can be held at a time.
LIMIT = 64
# Transient load mark: the refused talks in whose minutes the recording says something.
MARK = '_v3_refused_talks'
# ... and the deleted conversations that began where the recording starts to speak: {id: (when it began, the line)}.
BEGAN = '_v3_deleted_began'
# ... and the stretches of what it is planned without (_leave_out). A card claims the speech around them and not these,
# so that no later pass takes them for a part of that card.
LEFT_OUT = '_v3_left_out'
FOREVER = datetime.max.replace(tzinfo=timezone.utc)
DAY = timedelta(days=1)


def mark(recordings, talks):
    for recording in recordings.values() if talks else ():
        if recording.get('v3_pending') is not True:  # As in mark_deleted.
            said = waiting_lines(recording)
            _leave_out(recording, {line for line in said for talk in talks.values() if _speaks([line], talk)})
        said = lines(recording)
        if found := {cid: talk for cid, talk in talks.items() if _speaks(said, talk)}:
            recording.setdefault(MARK, {}).update(found)


def lines(recording):
    """When the recording says something that no deletion mark hides (as outline.stretches)."""
    marks = _times(recording.get('deleted_spans'))
    said = [_line(recording, segment) for segment in recording.get('transcript_segments') or ()]
    return [line for line in said if line and not any(line[0] < b and line[1] > a for a, b in marks)]


def _line(recording, segment):
    origin = utc(recording.get('started_at'))
    if origin is None or not str(segment.get('text') or '').strip():
        return None
    offset = float(segment.get('start') or 0)
    return tuple(origin + timedelta(seconds=s) for s in (offset, max(float(segment.get('end') or 0), offset)))


def _times(spans):
    """Those of the stored stretches that have both times."""
    found = [span for span in spans or () if isinstance(span, dict) and span.get('start') and span.get('end')]
    return [(utc(span['start']), utc(span['end'])) for span in found]


def waiting_lines(recording):
    """... and that is on no card yet."""
    placed = _placed(recording)
    return [(start, end) for start, end in lines(recording) if not any(a <= start and end <= b for a, b in placed)]


def starts(recording, gap):
    """The waiting lines with which the recording starts to speak after a silence. A conversation can have begun there."""
    waiting, silent_since, found = set(waiting_lines(recording)), None, []
    for start, end in sorted(lines(recording)) if waiting else ():
        if (silent_since is None or start > silent_since + gap) and (start, end) in waiting:
            found.append((start, end))
        silent_since = max(silent_since or end, end)
    return found


def mark_deleted(uid, recordings, said, started, cid, marker, near):
    """Mark the waiting recordings that say something in the minutes of a deleted conversation: ``said`` are their
    waiting lines and ``started`` their ``starts``, by recording. One that starts to speak within ``near`` before them is
    a copy of its first words by another clock. A marker without an end tells only where the conversation began, so that
    a start within ``near`` counts on both sides. Two recordings are planned without those lines instead: one that still
    goes on cannot wait for its end with all that follows, and one that waits for nothing was saved without them before,
    as a copy of what was deleted. Only a card that the builder made counts: its marker says so, and the id of an older
    one does."""
    began = utc(marker.get('created_at'))
    if not (marker.get('v3_derived') or cid == str(uuid5(NAMESPACE_URL, f'v3:{uid}:{began.isoformat()}'))):
        return
    ended = _named_end(marker, began)
    for rid, waiting in said.items():
        recording = recordings[rid]
        # The mark of this conversation hides its words in the recording. What it says beside them is not deleted.
        own = any(span.get('conversation_id') == cid for span in recording.get('deleted_spans') or ())
        inside = {line for line in waiting if ended and _meet(line[0], line[1], began, ended)}
        after = timedelta() if own or ended else near
        beside = {
            line
            for line in started.get(rid, ())
            if line not in inside and (timedelta() if own else -near) <= line[0] - began <= after
        }
        if recording.get('v3_pending') is not True or (ended and recording.get('status') == 'in_progress'):
            _leave_out(recording, inside | beside if ended else ())
            continue
        if inside:
            recording.setdefault(MARK, {})[cid] = {'start': began, 'end': ended, 'over': ended}
        for line in beside:
            recording.setdefault(BEGAN, {})[cid] = began, line


def _leave_out(recording, said):
    if said:
        runs = groupby(sorted(lines(recording)), key=lambda line: line in said)
        left = [list(run) for out, run in runs if out]
        recording.setdefault(LEFT_OUT, []).extend((run[0][0], max(end for _, end in run)) for run in left)
        segments = recording['transcript_segments']
        recording['transcript_segments'] = [each for each in segments if _line(recording, each) not in said]


def begun(rows, recordings, near):
    """The deleted conversations whose first words a planned card takes with earlier speech, from a copy that begins a
    moment before or after, or into a card the owner has: {id: {'start', 'recordings': those that start with it}}."""
    found = {}
    for rid, recording in recordings.items():
        for cid, (began, (start, end)) in (recording.get(BEGAN) or {}).items():
            if any(row['started_at'] - near <= end and start <= row['finished_at'] for row in rows):
                found.setdefault(cid, {'start': began, 'recordings': []})['recordings'].append(rid)
    return found


def returning(rows, recordings):
    """The refused talks whose minutes a planned card would show under another id. What the card had is not new."""
    found = set()
    for row in rows:
        for rid in row.get('_v3_claims') or ():
            talks = (recordings.get(rid) or {}).get(MARK) or {}
            taken = _taken(row, rid, recordings) if talks else ()
            found |= {cid for cid, talk in talks.items() if cid != row['id'] and _speaks(taken, talk)}
    return found


def refusal(markers, rows, existing, recordings, *, begins, sources, gap):
    """What a save was refused for: each deleted conversation of ``markers`` that a new card would show, with its
    minutes and the waiting recordings that speak in them, oldest first. ``begins``: from ``begun``. ``sources(row)``
    names the documents of a planned card."""
    remembered = {cid: talk for row in recordings.values() for cid, talk in (row.get(MARK) or {}).items()}
    planned = {row['id']: row for row in rows}
    waiting = {rid: row for rid, row in recordings.items() if row.get('v3_pending') is True}
    order = sorted(waiting, key=lambda rid: (waiting[rid].get('started_at') or FOREVER, rid))
    said = {rid: waiting_lines(waiting[rid]) for rid in order}
    refused = {}
    for cid, marker in markers.items():
        # Recordings that wait with it whatever they say in its minutes: they start with it by another clock, or stand
        # behind the card and say nothing that has a time.
        part = set((begins.get(cid) or {}).get('recordings', ()))
        if cid in existing:
            continue
        if cid in remembered:
            talk = {'over': FOREVER, **remembered[cid]}
        elif cid in planned:
            row = planned[cid]
            talk = _bounded(marker, row['started_at'], row['finished_at'])
            part |= {rid for rid in sources(row) & waiting.keys() if not lines(waiting[rid])}
        elif cid in begins:
            start = begins[cid]['start']
            # Another recording that speaks just before the talk began was not a part of it.
            before = lambda rid: rid not in part and any(a < start <= b + gap for a, b in lines(waiting[rid]))
            talk = _bounded(marker, start, follow(start, [said[rid] for rid in order if not before(rid)], gap, FOREVER))
        else:
            continue
        refused[cid] = {
            **{name: talk[name] for name in ('start', 'end', 'over')},
            'recordings': [rid for rid in order if rid in part or _speaks(said[rid], talk)],
        }
    return refused


def _bounded(marker, start, end):
    """The minutes of the deleted conversation, and when it was over at the latest. Markers name its end since
    Dec 27 2026, but the card of a manual merge has the times of one of its sources only."""
    if named := _named_end(marker, start):
        return {'start': start, 'end': named, 'over': named}
    deleted = utc(marker.get('deleted_at'))
    over = deleted if deleted and deleted > start else FOREVER
    return {'start': start, 'end': min(end, over), 'over': over}


def _named_end(marker, start):
    named = None if marker.get('has_merged_sources') else utc(marker.get('finished_at'))
    return named if named and named >= start else None


def follow(end, said, gap, over):
    """Where a talk ends that goes on with every line of ``said`` (a list per recording) without a silence of ``gap``."""
    for left, right in sorted(line for each in said for line in each):
        if left <= end + gap and left < over:
            end = max(end, right)
    return end


def with_unloaded(talk, said, gap):
    """The talk with the waiting recordings a pass did not load, ``said`` by id: what goes on with it is a part of it, as
    if it had been loaded, and what speaks in its minutes waits with it."""
    part = [each for each in said.values() if each and min(each)[0] >= talk['start']]
    end = follow(talk['end'], part, gap, talk['over'])
    talk = {**talk, 'end': min(end, talk['over'])}
    found = [rid for rid, each in said.items() if _speaks(each, talk)]
    return {**talk, 'recordings': [*talk['recordings'], *found]}


def merged(stored, refused, settled, now, loaded=frozenset()):
    """The lease's entries with ``refused`` added, the new ones first within LIMIT, without ``settled`` recordings and
    without those that the refused pass ``loaded`` and that say nothing in the minutes any more.
    A talk keeps the minutes of its first refusal: what is said beside them later is not a part of it."""
    stored, talks, room = stored or {}, {}, LIMIT
    for cid in {**refused, **stored}:
        known, new = stored.get(cid) or {}, refused.get(cid) or {}
        speaking = new.get('recordings', ())
        gone = settled | (loaded.difference(speaking) if new else frozenset())
        names = dict.fromkeys([*known.get('recordings', ()), *speaking])
        names = list(islice((rid for rid in names if rid not in gone), max(room - 1, 0)))
        if names:
            room -= 1 + len(names)
            times = known or {'start': new['start'], 'end': new['end'], 'since': now}
            talks[cid] = {**times, 'recordings': names}
    return talks


def together(talks, refused):
    """The recordings to set aside: of the earliest refused talk, and of every other one that shares a recording."""
    left = {cid: talks[cid] for cid in refused if cid in talks}
    if not left:
        return ()
    group = list(left.pop(min(left, key=lambda cid: (left[cid]['start'], cid)))['recordings'])
    while more := [cid for cid, talk in left.items() if set(group) & set(talk['recordings'])]:
        for cid in more:
            group += left.pop(cid)['recordings']
    return tuple(dict.fromkeys(group))


def names(talks):
    return {rid for talk in (talks or {}).values() for rid in talk['recordings']}


def long_waits(talks, refused, now, long):
    """The recordings of the refused talks that wait since ``long`` ago, with when that began. Each talk once a day."""
    found = {}
    for cid in refused.keys() & talks.keys():
        talk = talks[cid]
        if now - talk['since'] >= long and now - (talk.get('counted') or talk['since']) >= DAY:
            talk['counted'] = now
            for rid in talk['recordings']:
                found[rid] = min(found.get(rid, now), talk['since'])
    return found


def _speaks(said, talk):
    return any(_meet(start, end, talk['start'], talk['end']) for start, end in said)


def _placed(recording, cid=None):
    """What cards have of the recording, or only the card ``cid``."""
    claims = [claim for claim in recording.get('claims') or () if isinstance(claim, dict)]
    return _times(claim for claim in claims if cid in (None, claim.get('conversation_id')))


def _taken(row, rid, recordings):
    """What the recording says that the planned card takes from it and did not have before."""
    recording, spans = recordings.get(rid) or {}, row['_v3_claims'][rid]
    own = _placed(recording, row['id'])
    return [
        (start, end)
        for start, end in lines(recording)
        if any(_meet(start, end, span['start'], span['end']) for span in spans)
        and not any(a <= start and end <= b for a, b in own)
    ]


def _meet(start: datetime, end: datetime, left: datetime, right: datetime) -> bool:
    """Whether two stretches share time; one without length counts where it stands."""
    return start < right and left < end or (start == end or left == right) and start <= right and left <= end
