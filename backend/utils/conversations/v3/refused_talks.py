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
from itertools import islice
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
FOREVER = datetime.max.replace(tzinfo=timezone.utc)
DAY = timedelta(days=1)


def mark(recordings, talks):
    for recording in recordings.values() if talks else ():
        said = lines(recording)
        if found := {cid: talk for cid, talk in talks.items() if _speaks(said, talk)}:
            recording[MARK] = found


def lines(recording):
    """When the recording says something that no deletion mark hides (as outline.stretches)."""
    origin, said = utc(recording.get('started_at')), []
    marks = [(utc(span['start']), utc(span['end'])) for span in recording.get('deleted_spans') or ()]
    for segment in recording.get('transcript_segments') or ():
        if origin is None or not str(segment.get('text') or '').strip():
            continue
        offset = float(segment.get('start') or 0)
        start, end = (origin + timedelta(seconds=s) for s in (offset, max(float(segment.get('end') or 0), offset)))
        if not any(start < b and end > a for a, b in marks):
            said.append((start, end))
    return said


def waiting_lines(recording):
    """... and that is on no card yet."""
    placed = _placed(recording)
    return [(start, end) for start, end in lines(recording) if not any(a <= start and end <= b for a, b in placed)]


def starts(recording, gap):
    """The waiting lines with which the recording starts to speak after a silence. A conversation can have begun there."""
    if recording.get('v3_pending') is not True:
        return []
    waiting, silent_since, found = set(waiting_lines(recording)), None, []
    for start, end in sorted(lines(recording)) if waiting else ():
        if (silent_since is None or start > silent_since + gap) and (start, end) in waiting:
            found.append((start, end))
        silent_since = max(silent_since or end, end)
    return found


def mark_begun(uid, recordings, started, cid, marker, near):
    """Mark the recordings that start to speak within ``near`` of the start of a deleted conversation, which is a copy
    of its first words by another clock. ``started``: ``starts`` by recording. Only a card that the builder made counts:
    its marker says so, and the id of an older one does."""
    began = utc(marker.get('created_at'))
    if not (marker.get('v3_derived') or cid == str(uuid5(NAMESPACE_URL, f'v3:{uid}:{began.isoformat()}'))):
        return
    ended = utc(marker.get('finished_at'))
    for rid, said in started.items():
        # The mark of this conversation hides its words in the recording. What it says right after them is not deleted.
        own = any(span.get('conversation_id') == cid for span in recordings[rid].get('deleted_spans') or ())
        for line in said:
            inside = line[0] == began or ended and began <= line[0] < ended
            if inside if own else abs(line[0] - began) <= near:
                recordings[rid].setdefault(BEGAN, {})[cid] = began, line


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
            talk = {**remembered[cid], 'over': FOREVER}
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
    named = None if marker.get('has_merged_sources') else utc(marker.get('finished_at'))
    if named and named >= start:
        return {'start': start, 'end': named, 'over': named}
    deleted = utc(marker.get('deleted_at'))
    over = deleted if deleted and deleted > start else FOREVER
    return {'start': start, 'end': min(end, over), 'over': over}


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
    return [
        (claim['start'], claim['end'])
        for claim in recording.get('claims') or ()
        if claim.get('start') and claim.get('end') and cid in (None, claim.get('conversation_id'))
    ]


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
