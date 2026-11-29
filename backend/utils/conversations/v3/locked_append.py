"""Late speech into a locked row: only when the grown row could not be stored intact does new speech move.

A locked row owns late lines through its claims, containment or an owner End's reach, and main appends them.
That append is kept for every row that stores intact. Only when the grown row, as the commit writes it (codec
and stamps, ``size_check.prepare``), would pass Firestore's hard limits or lose a speaker placement it carries
(the storage's per-unit, total or unit-count caps) does the locked row keep exactly what it published (its
transcript and claims), and the genuinely new speech go to continuation rows. A frozen prior (a published row
whose rebuild would pass a hard limit) is left unwritten the same way. "New" is decided by the same append dedupe the
row's own build uses (``planner.present_in``: ids, revised ids and overlapping equivalent text). Continuations
are cut by main's estimate budget and the evidence budget, so each one stores intact, and carry no title or
sections of their own. A probe whose encode fails leaves main's normal path.
"""

import logging
from copy import deepcopy

from utils.conversations.v3 import planner, size_check

logger = logging.getLogger(__name__)

# Transient (``_v3_``): a window of new late lines split off a locked row; it never time-matches a prior.
CONTINUATION_FIELD = '_v3_late_continuation'


def split(window, prior, recordings):
    """(lines ``prior`` already holds, genuinely new lines) of a window planned onto locked ``prior``.

    Held: inside a span ``prior`` already claims on the line's recording (a revised or re-issued line it published,
    whatever its id or text now), or recognised by the row's own append dedupe. Only the rest is new speech.
    """
    present = planner.present_in(prior.get('transcript_segments') or [])
    origin = prior['started_at']
    claimed = {
        rid: [(c['start'], c['end']) for c in recording.get('claims') or [] if c.get('conversation_id') == prior['id']]
        for rid, recording in recordings.items()
    }
    held, late = [], []
    for line in window['lines']:
        covered = any(a <= line['start'] and line['end'] <= b for a, b in claimed.get(line['conversation_id'], ()))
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


def as_locked(prior):
    """``prior`` as the builder sees a locked row: its stored transcript and claims are retained, new lines appended."""
    return {
        **prior,
        'status': 'completed' if prior.get('status') == 'in_progress' else prior.get('status'),
        'v3_unlocked': False,
    }


def keep_published(row, prior):
    """The row writes exactly the transcript ``prior`` published: claimed lines re-issued under new ids or text are
    held, never appended again."""
    row['transcript_segments'] = deepcopy(prior.get('transcript_segments') or [])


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
