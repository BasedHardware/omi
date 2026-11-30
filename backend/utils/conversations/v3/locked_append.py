"""Late speech into a locked row: only when the grown row could not be stored intact does new speech move.

A locked row appends late speech as on main whenever the grown row stores intact (``size_check.prepare``). Past a
hard limit, or losing a speaker placement to the storage's caps, the row keeps what it published plus every new turn
inside its own claimed audio (only it can play them), as long as that is within the hard limits; the codec's compact
timing fallback keeps placements past full-evidence capacity, as on main. Only the speech main's own append dedupe
calls new and that lies outside the row's claims goes to continuations, cut by main's budget and the evidence budget,
untitled, and shown on Home as their owner was; when only evidence overflows, a continuation Home would hide stays on
the visible row instead, each line with its own placement unless that costs one the row already keeps. A probe whose codec keeps failing leaves main's normal path.
"""

import logging
from copy import deepcopy

from models.transcript_segment import strip_grouping_internal_fields
from utils.conversations.v3 import planner, size_check

logger = logging.getLogger(__name__)

# Transient (``_v3_``): a window of new late lines split off a locked row; it never time-matches a prior.
CONTINUATION_FIELD = '_v3_late_continuation'
# Persisted on a continuation the hard limits required: its owner, whose effective Home visibility it shows.
OWNER_FIELD = 'v3_home_owner'
HOME_FIELDS = ('home_hidden', 'home_hidden_reason')


def split(window, prior):
    """(lines ``prior`` already holds, genuinely new lines) by the row's own append dedupe (``planner.present_in``:
    ids, revised ids and overlapping equivalent text)."""
    present = planner.present_in(prior.get('transcript_segments') or [])
    origin = prior['started_at']
    held, late = [], []
    for line in window['lines']:
        segment = {
            **line['segment'],
            'start': (line['start'] - origin).total_seconds(),
            'end': (line['end'] - origin).total_seconds(),
        }
        (held if present(segment) else late).append(line)
    return held, late


def claimed(late, recordings, row_id):
    """(new lines whose audio lies inside ``row_id``'s claims on their recording, the rest)."""
    inside, rest = [], []
    for line in late:
        spans = [
            (c['start'], c['end'])
            for c in (recordings.get(line['conversation_id']) or {}).get('claims') or []
            if c['conversation_id'] == row_id
        ]
        (inside if any(a <= line['start'] and line['end'] <= b for a, b in spans) else rest).append(line)
    return inside, rest


def overflows(uid, row, prior):
    """``'hard'`` if the grown locked ``row`` would pass Firestore's hard limits, ``'evidence'`` if it is within them
    but loses speaker evidence to capacity, as the commit writes it; else None. A codec that keeps failing
    (exception, encryption or authentication) is not an overflow: the row takes main's normal append path, and the
    writer reports its own degradation."""
    encoded, field, document, kept, failed, _ = size_check.prepare(uid, row, prior)
    if encoded is None or failed:
        return None
    if kept and size_check.storable(field, document):
        return None
    logger.info(
        'event=v3_locked_late_append outcome=continuation field_bytes=%d doc_bytes=%d evidence_kept=%s',
        field,
        document,
        kept,
    )
    return 'evidence' if size_check.storable(field, document) else 'hard'


def shown_as_owner(row, window, existing):
    """Give a continuation its owner's effective Home visibility, on every build while the owner stands; its own
    classification and End ownership are untouched."""
    owner = existing.get(window.get(OWNER_FIELD) or row.get(OWNER_FIELD) or '')
    if owner and not owner.get('deleted'):
        row.update({field: owner.get(field) for field in HOME_FIELDS}, **{OWNER_FIELD: owner['id']})


def unplaced(line):
    """``line`` without its own speaker placement, so appending it cannot cost the row's stored placements."""
    segment = deepcopy(line['segment'])
    strip_grouping_internal_fields(segment)
    return {**line, 'segment': segment}


def placed(uid, row, prior):
    """Line indices whose placement ``row``'s commit bytes keep, or None if they fail the codec or a hard limit."""
    encoded, field, document, _, failed, _ = size_check.prepare(uid, row, prior)
    if encoded is None or failed or not size_check.storable(field, document):
        return None
    return size_check.placed(uid, row, encoded)


def storable(uid, row, prior):
    """Whether ``row`` is within Firestore's hard limits as the commit writes it (a codec fault: the writer decides)."""
    encoded, field, document, _, failed, _ = size_check.prepare(uid, row, prior)
    return encoded is None or failed or size_check.storable(field, document)


def continuations(window, late, owner=None):
    """Finished windows of only the new lines, cut by main's estimate and the evidence budget, untitled. ``owner``:
    the locked row the hard limits split them from; they show its effective Home visibility from their first write
    (``OWNER_FIELD``, ``shown_as_owner``), whatever their own classification, as main's append to it would."""
    if not late:
        return []
    parts = planner._capped(  # pyright: ignore[reportPrivateUsage]
        late, size_cap=True, budget=planner.MAIN_TRANSCRIPT_BUDGET
    )
    result = []
    for part in parts:
        continuation = {
            **window,
            'lines': part,
            'title': '',
            'line': '',
            'sections': [],
            'people': [],
            'finished': True,
            'manual_end': False,
            'native_manual_end': False,
            '_held_provisional': False,
            '_defer_lock': False,
            CONTINUATION_FIELD: True,
        }
        if owner is not None:
            continuation[OWNER_FIELD] = owner['id']
        continuation.pop('existing_id', None)
        result.append(continuation)
    return result
