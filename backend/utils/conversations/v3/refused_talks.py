"""The minutes a save was refused for, so that their words cannot return as another conversation.

A save that would put a deleted conversation back is refused by its id, and that id is only the start of its first
line. The same words planned with another recording, without one, or into a neighbouring card have another id. So the
owner's builder lease remembers what was refused, per recording:
``{recording id: {deleted conversation id: {'start', 'end', 'since'}}}``. While the marker of that conversation stands
and the recording still says something in those minutes, no other card may take them (``returning``). A recording says
nothing there once its ``deleted_spans`` cover the words.
"""

from datetime import datetime, timedelta
from itertools import islice

from utils.conversations.v3.outline import utc

FIELD = 'v3_refused_talks'
# Recordings remembered per owner.
LIMIT = 64
# Transient load mark: the recording's own entry of FIELD.
MARK = '_v3_refused_talks'


def planned(gone, rows, existing, recordings, sources):
    """What a refused save remembers: each new deleted conversation it planned, with its minutes, for every waiting
    recording behind it. ``sources(row)`` names the documents of a planned row."""
    talks = {}
    for row in rows:
        if row['id'] in gone and row['id'] not in existing:
            for rid in sources(row) - {row['id']}:
                if (recordings.get(rid) or {}).get('v3_pending') is True:
                    talks.setdefault(rid, {})[row['id']] = {'start': row['started_at'], 'end': row['finished_at']}
    return talks


def merged(stored, refused, settled, now):
    """The lease's entries with ``refused`` added, the new ones first within LIMIT, without ``settled`` recordings.
    A talk refused before keeps its widest minutes: a pass that loads fewer of its recordings plans it shorter."""
    kept = {rid: talks for rid, talks in (stored or {}).items() if rid not in settled}
    fresh = {}
    for rid, talks in refused.items():
        known = dict(kept.get(rid) or {})
        for cid, talk in talks.items():
            before = known.get(cid) or talk
            known[cid] = {
                'start': min(before['start'], talk['start']),
                'end': max(before['end'], talk['end']),
                'since': before.get('since') or now,
            }
        fresh[rid] = known
    return dict(islice({**fresh, **{rid: talks for rid, talks in kept.items() if rid not in fresh}}.items(), LIMIT))


def same_talk(state, met, held):
    """The recordings among ``held`` that were refused for the same deleted conversation as one in ``met``."""
    talks = state.get(FIELD) or {}
    deleted = {cid for rid in met for cid in talks.get(rid) or ()}
    return {rid for rid in held if deleted & (talks.get(rid) or {}).keys()}


def returning(rows, recordings):
    """The refused talks whose words a planned row would show under another id: {conversation id: recording ids}.

    It takes the minutes of such a word, from its recording or from another one: the outline drops a line that another
    recording repeats, and then only the copy is planned. Minutes the row already had are not taken again.
    """
    found = {}
    for source, recording in recordings.items():
        for cid, talk in (recording.get(MARK) or {}).items():
            words = _words(recording, talk)
            if words and any(_takes(row, recordings, words) for row in rows if row['id'] != cid):
                found.setdefault(cid, set()).add(source)
    return found


def _words(recording, talk):
    """When the recording says something in the talk's minutes that no deletion mark hides (as outline.stretches)."""
    origin, words = utc(recording.get('started_at')), []
    marks = [(utc(span['start']), utc(span['end'])) for span in recording.get('deleted_spans') or ()]
    for segment in recording.get('transcript_segments') or ():
        if origin is None or not str(segment.get('text') or '').strip():
            continue
        offset = float(segment.get('start') or 0)
        start, end = (origin + timedelta(seconds=s) for s in (offset, max(float(segment.get('end') or 0), offset)))
        if _meet(start, end, talk['start'], talk['end']) and not any(start < b and end > a for a, b in marks):
            words.append((start, end))
    return words


def _takes(row, recordings, words):
    for rid, spans in (row.get('_v3_claims') or {}).items():
        own = [
            (claim['start'], claim['end'])
            for claim in (recordings.get(rid) or {}).get('claims') or ()
            if claim.get('conversation_id') == row['id']
        ]
        for start, end in words:
            if any(_meet(start, end, span['start'], span['end']) for span in spans) and not any(
                a <= start and end <= b for a, b in own
            ):
                return True
    return False


def _meet(start: datetime, end: datetime, left: datetime, right: datetime) -> bool:
    """Whether two stretches share time; a line without length counts where it stands."""
    return start < right and left < end or start == end and left <= start <= right
