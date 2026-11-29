"""Late speech into a locked or frozen row: only speech the row does not hold, and only when it must, moves.

A locked row appends late speech as on main whenever the grown row stores intact (``size_check.prepare``). Past a
hard limit, or losing a speaker placement to the storage's caps, the row keeps exactly its stored version and only
speech it does not hold goes to continuations, cut by main's budget and the evidence budget, untitled. A frozen
row is always handled that way. A probe whose codec keeps failing leaves main's normal path.
"""

import logging

from utils.conversations.v3 import planner, size_check

logger = logging.getLogger(__name__)

# Transient (``_v3_``): a window of new late lines split off a locked row; it never time-matches a prior.
CONTINUATION_FIELD = '_v3_late_continuation'


def split(window, prior, recordings):
    """(lines ``prior`` already holds, genuinely new lines) of a window planned onto locked ``prior``.

    Held: its audio overlaps, by any amount, a span ``prior`` claims on its recording (``planner.claimed_overlap``,
    the frozen-ownership rule; a revised or re-issued turn, whatever its id, text or bounds now), or the row's own
    append dedupe recognises it. Only the rest is new speech.
    """
    present = planner.present_in(prior.get('transcript_segments') or [])
    origin = prior['started_at']
    claimed = {
        rid: [(c['start'], c['end']) for c in recording.get('claims') or [] if c.get('conversation_id') == prior['id']]
        for rid, recording in recordings.items()
    }
    held, late = [], []
    for line in window['lines']:
        covered = planner.claimed_overlap(claimed.get(line['conversation_id'], ()), line)
        segment = {
            **line['segment'],
            'start': (line['start'] - origin).total_seconds(),
            'end': (line['end'] - origin).total_seconds(),
        }
        (held if covered or present(segment) else late).append(line)
    return held, late


def overflows(uid, row, prior):
    """Whether the grown locked ``row`` would pass Firestore's hard limits or lose speaker evidence to capacity as the
    commit writes it. A codec that keeps failing (exception, encryption or authentication) is not an overflow: the
    row takes main's normal append path, and the writer reports its own degradation."""
    encoded, field, document, kept, failed, _ = size_check.prepare(uid, row, prior)
    if encoded is None or failed:
        return False
    if kept and size_check.storable(field, document):
        return False
    logger.info(
        'event=v3_locked_late_append outcome=continuation field_bytes=%d doc_bytes=%d evidence_kept=%s',
        field,
        document,
        kept,
    )
    return True


def continuations(window, late):
    """Finished windows of only the new lines, cut by main's estimate and the evidence budget, untitled."""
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
        continuation.pop('existing_id', None)
        result.append(continuation)
    return result
