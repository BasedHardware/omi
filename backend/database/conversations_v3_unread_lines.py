"""Marks of deleted lines inside time a living conversation owns, where no deleted span can lie.

A mark names the line by its id, and by its time and a keyed hash of its words: a recording transcribed again gives
the same line a new id. The hash is keyed by ``ENCRYPTION_SECRET`` and the recording, so it says nothing by itself.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
import hashlib
import hmac
from typing import Any

from database.conversation_disclosure import UNREAD_LINES
from utils.conversations.quality_text import tokens

# Beyond this many a mark is the id alone, so that they never crowd out the recording itself.
_FULL_MARKS = 1000
# The marks of a deletion may use half of the space that ``conversation_headroom`` keeps free.
RESERVE = 16 * 1024
# Beyond this many lines a conversation beside a deletion names the others by their ids alone.
_MOST_BESIDE = 100
# One document names no more lines than this; a line without an id takes the room of four. Beyond it the deletion with the
# most lines is named by its time instead. 5,000 ids take about 190 KB of the 1 MB a deletion marker can have.
_MOST_NAMED = 5000
_NAMELESS = 4
# On a loaded recording: the lines that the conversations on it name, because it has no room to. Never stored.
BESIDE = '_v3_unmarked_beside'


def _said(rid: str, text: Any) -> str:
    from utils import encryption  # needs the secret on import, which reading an outline does not

    words = ' '.join(tokens(text))
    return hmac.new(encryption.ENCRYPTION_SECRET, f'{rid}\n{words}'.encode(), hashlib.sha256).hexdigest()


def uncovered(gone: Mapping[str, Any], spans: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The lines of the deleted conversation that none of its ``spans`` covers, on the wall clock."""
    origin, cuts = (
        gone.get('started_at'),
        [(span['start'], span['end']) for span in spans if span.get('start') and span.get('end')],
    )
    if origin is None:
        return []
    lines = []
    for segment in gone.get('transcript_segments') or []:
        start, end = (origin + timedelta(seconds=float(segment.get(key) or 0)) for key in ('start', 'end'))
        if not any(start < right and end > left for left, right in cuts):
            lines.append({'id': segment.get('id'), 'start': start, 'end': end, 'text': segment.get('text')})
    return lines


def marked(ref: Any, recording: Mapping[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The patch that adds ``lines`` to a recording, by id alone when it is nearly full; None without room for that."""
    from database.conversation_headroom import needs_space  # imports utils.encryption, see _said

    known = list(recording.get(UNREAD_LINES) or [])
    ids = {mark['id'] for mark in known}
    new = [line for line in lines if line['id'] not in ids]
    if not new:
        return {}
    for room in (max(0, _FULL_MARKS - len(known)), 0):
        marks = [{**line, 'text': _said(ref.id, line['text'])} for line in new[:room]]
        patch = {UNREAD_LINES: [*known, *marks, *({'id': line['id']} for line in new[room:])]}
        if not needs_space({**recording, **patch}, ref.id, RESERVE):
            return patch
    return None


def beside(deleted_id: str, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``UNMARKED`` entries for lines that got no mark: a reader and a builder pass leave out these lines alone. One
    without an id takes everything said in its time."""
    if not lines:
        return []
    least = timedelta(milliseconds=1)  # a reader refuses a time without length
    timed = [
        {'conversation_id': deleted_id, 'start': line['start'], 'end': max(line['end'], line['start'] + least)}
        for line in lines
        if not line['id']
    ]
    timed = limited(timed)
    found = [
        {
            'conversation_id': deleted_id,
            'ids': [line['id']],
            'start': line['start'],
            'end': max(line['end'], line['start'] + least),
            'text': _said(deleted_id, line['text']),
        }
        for line in lines
        if line['id']
    ]
    if rest := found[_MOST_BESIDE:]:
        ids = [mark['ids'][0] for mark in rest]
        reach = {'start': min(mark['start'] for mark in rest), 'end': max(mark['end'] for mark in rest)}
        return [*timed, *found[:_MOST_BESIDE], {'conversation_id': deleted_id, 'ids': ids, **reach}]
    return [*timed, *found]


def limited(marks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``marks`` (``UNMARKED``) as they are, or with one time instead of the lines of the deletions that name the most:
    living lines said between its first and its last line are left out with them."""
    named = Counter[str]()
    for mark in marks:
        named[mark['conversation_id']] += len(mark.get('ids') or ()) or _NAMELESS
    while sum(named.values()) > _MOST_NAMED:
        cid, lines = named.most_common(1)[0]
        if lines <= _NAMELESS:
            break  # a deletion each, and nothing shorter to say
        own = [mark for mark in marks if mark['conversation_id'] == cid]
        time = {'start': min(mark['start'] for mark in own), 'end': max(mark['end'] for mark in own)}
        marks = [*(mark for mark in marks if mark['conversation_id'] != cid), {'conversation_id': cid, **time}]
        named[cid] = _NAMELESS
    return marks


def unknown(deleted_id: str, gone: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The entry for a conversation whose words could not be read: all of its time, living lines with it."""
    start, end = gone.get('started_at'), gone.get('finished_at')
    return [{'conversation_id': deleted_id, 'start': start, 'end': end}] if start and end and start < end else []


def matcher(row: Mapping[str, Any]) -> Callable[[Mapping[str, Any], datetime, datetime], bool]:
    """Whether a stored line of ``row`` is a marked one."""
    marks, others = row.get(UNREAD_LINES) or (), row.get(BESIDE) or ()
    if not marks and not others:
        return lambda segment, start, end: False
    ids = {mark['id'] for mark in marks}.union(*(mark.get('ids') or () for mark in others))
    timed = [(row['id'], mark) for mark in marks if mark.get('text')]
    timed += [(mark['conversation_id'], mark) for mark in others if mark.get('text') or not mark.get('ids')]

    def matches(segment: Mapping[str, Any], start: datetime, end: datetime) -> bool:
        if segment.get('id') in ids:
            return True
        near = [(key, mark) for key, mark in timed if start < mark['end'] and end > mark['start']]
        said = {key: _said(key, segment.get('text')) for key in {key for key, _ in near}}
        return any(not mark.get('text') or mark['text'] == said[key] for key, mark in near)

    return matches
