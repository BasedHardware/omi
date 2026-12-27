"""Marks of deleted lines inside time a living conversation owns, where no deleted span can lie.

A mark names the line by its id, and by its time and a keyed hash of its words: a recording transcribed again gives
the same line a new id. The hash is keyed by ``ENCRYPTION_SECRET`` and the recording, so it says nothing by itself.
"""

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
import hashlib
import hmac
from typing import Any

from database.conversation_disclosure import UNMARKED, UNREAD_LINES
from utils.conversations.quality_text import tokens

# Beyond this many a mark is the id alone, so that they never crowd out the recording itself.
_FULL_MARKS = 1000
# The marks of a deletion may use half of the space that ``conversation_headroom`` keeps free.
RESERVE = 16 * 1024
# Beyond this many lines a conversation beside a deletion names only the time around them all.
_MOST_BESIDE = 100
# On a loaded recording: the lines that the conversations on it name, because it has no room to. Never stored.
_BESIDE = '_v3_unmarked_beside'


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
        if segment.get('id') and not any(start < right and end > left for left, right in cuts):
            lines.append({'id': segment['id'], 'start': start, 'end': end, 'text': segment.get('text')})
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
    """``UNMARKED`` entries for lines that got no mark: a reader cuts their times, a builder pass skips the lines."""
    if not lines:
        return []
    least = timedelta(milliseconds=1)  # a reader refuses a time without length
    found = [
        {
            'conversation_id': deleted_id,
            'id': line['id'],
            'start': line['start'],
            'end': max(line['end'], line['start'] + least),
            'text': _said(deleted_id, line['text']),
        }
        for line in lines
    ]
    if len(found) <= _MOST_BESIDE:
        return found
    start, end = min(mark['start'] for mark in found), max(mark['end'] for mark in found)
    return [{'conversation_id': deleted_id, 'start': start, 'end': end}]


def name_beside(recordings: Mapping[str, dict[str, Any]], cards: Iterable[Mapping[str, Any]]) -> None:
    """Let ``matcher`` skip on each loaded recording the lines that a conversation on it names."""
    for card in cards:
        if marks := card.get(UNMARKED):
            for rid in card.get('v3_recording_ids') or ():
                if rid in recordings:
                    recordings[rid][_BESIDE] = [*(recordings[rid].get(_BESIDE) or ()), *marks]


def carry_beside(rows: Iterable[dict[str, Any]], cards: Iterable[Mapping[str, Any]]) -> None:
    """A planned conversation takes over the entries that lie in its time, so that no later pass is without them."""
    marked = [card for card in cards if card.get(UNMARKED)]
    for row in rows if marked else ():
        start, end, known = row.get('started_at'), row.get('finished_at'), list(row.get(UNMARKED) or ())
        if row.get('deleted') or not start or not end:
            continue
        on = set(row.get('v3_recording_ids') or ())
        near = [
            mark
            for card in marked
            if on.intersection(card.get('v3_recording_ids') or ())
            for mark in card[UNMARKED]
            if mark['start'] < end and mark['end'] > start and mark not in known
        ]
        if near:
            row[UNMARKED] = [*known, *near]


def matcher(row: Mapping[str, Any]) -> Callable[[Mapping[str, Any], datetime, datetime], bool]:
    """Whether a stored line of ``row`` is a marked one."""
    marks, others = row.get(UNREAD_LINES) or (), row.get(_BESIDE) or ()
    if not marks and not others:
        return lambda segment, start, end: False
    ids = {mark['id'] for mark in (*marks, *others) if mark.get('id')}
    timed = [(row['id'], mark) for mark in marks if mark.get('text')]
    timed += [(mark['conversation_id'], mark) for mark in others]

    def matches(segment: Mapping[str, Any], start: datetime, end: datetime) -> bool:
        if segment.get('id') in ids:
            return True
        near = [(key, mark) for key, mark in timed if start < mark['end'] and end > mark['start']]
        said = {key: _said(key, segment.get('text')) for key in {key for key, _ in near}}
        return any(not mark.get('text') or mark['text'] == said[key] for key, mark in near)

    return matches
