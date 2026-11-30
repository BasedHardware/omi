"""Late speech into a locked row: only when the grown row could not be stored intact does new speech move.

A locked row appends late speech as on main whenever the grown row stores intact (``size_check.prepare``). Past a
hard limit, or losing a speaker placement to the storage's caps, the row keeps what it published plus every new turn
inside its own claimed audio (only it can play them), as long as that is within the hard limits; the codec's compact
timing fallback keeps placements past full-evidence capacity, as on main. Only the speech main's own append dedupe
calls new and that lies outside the row's claims goes to continuations, cut by main's budget and the evidence budget,
untitled, and shown on Home as their owner was; when only evidence overflows, a continuation Home would hide stays on
the visible row instead, each line with its own placement where the storage's capacity rules say it costs none the
row keeps (``choose``), checked once on the commit's own bytes (``size_check.check``). A probe whose codec keeps failing leaves main's normal path.
"""

import json
import logging
import time
from copy import deepcopy

from models.transcript_segment import GROUPING_INTERNAL_FIELDS, strip_grouping_internal_fields
from utils.conversations import speaker_grouping_storage as storage
from utils.conversations.v3 import planner, size_check

logger = logging.getLogger(__name__)

# Transient (``_v3_``): a window of new late lines split off a locked row; it never time-matches a prior.
CONTINUATION_FIELD = '_v3_late_continuation'
# Persisted on a continuation the hard limits required: its owner, whose effective Home visibility it shows.
OWNER_FIELD = planner.HOME_OWNER_FIELD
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


def claimed(late, recordings, row_id, bounded=False):
    """(new lines whose audio lies inside ``row_id``'s claims on their recording, the rest). ``bounded`` (a card kept
    whole after losing evidence, at the bounded transcript reader's limits): none stay, so the card never outgrows that
    reader; every late turn, in its claims too, goes to continuations shown as it (the card plays that audio)."""
    if bounded:
        return [], list(late)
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
    writer reports its own degradation. ``'bounded'``: a card kept whole after losing evidence
    (``size_check.KEPT_WHOLE_FIELD``) that would pass the bounded transcript reader's limits; only such cards."""
    encoded, field, document, kept, failed, _ = size_check.prepare(uid, row, prior)
    if encoded is None or failed:
        return None
    if prior.get(size_check.KEPT_WHOLE_FIELD) and not size_check.bounded(uid, encoded, share=1.0):
        logger.info('event=v3_locked_late_append outcome=bounded_continuation field_bytes=%d', field)
        return 'bounded'
    if kept and size_check.storable(field, document):
        return None
    logger.info(
        'event=v3_locked_late_append outcome=continuation field_bytes=%d doc_bytes=%d evidence_kept=%s',
        field,
        document,
        kept,
    )
    return 'evidence' if size_check.storable(field, document) else 'hard'


def shown_as_owner(row, window, planned, existing):
    """Give a continuation its owner's effective Home visibility: the owner as planned in this pass (``planned``),
    else as loaded or read by id. It is persisted on every build while the owner stands, and the link is cleared once
    the owner is gone, keeping the owner's End receipt; its own classification and End are untouched
    (``planner._takes_end``)."""
    if window.get(OWNER_FIELD):
        row[OWNER_FIELD] = window[OWNER_FIELD]
    owner = planner.home_owner(row, planned, existing)
    if owner is None:
        return
    # The End receipt outlives the link: a removed owner's cut is never this row's to take (planner._takes_end).
    row[planner.HOME_CUT_FIELD] = owner.get(planner.CUT_FIELD) or row.get(planner.HOME_CUT_FIELD)
    if planner.owner_gone(owner):
        row.pop(OWNER_FIELD, None)
        return
    row.update({field: owner.get(field) for field in HOME_FIELDS})


def unplaced(line):
    """``line`` without its own speaker placement, so appending it cannot cost the row's stored placements."""
    segment = deepcopy(line['segment'])
    strip_grouping_internal_fields(segment)
    return {**line, 'segment': segment}


def evidence(line):
    """The speaker-evidence fields of a late line's own segment."""
    return {key: line['segment'][key] for key in GROUPING_INTERNAL_FIELDS if key in line['segment']}


def _sidecar(segment, now):
    """(plaintext bytes, encrypted bytes) of the per-segment sidecar ``protect_segments`` writes for ``segment``, or
    None when it writes none."""
    values = {key: segment[key] for key in GROUPING_INTERNAL_FIELDS if key in segment and key != storage.FIELD}
    if values:
        if values.get('speaker_grouping_shadow'):
            values.setdefault('speaker_grouping_shadow_expires_at', now + storage.PREDICTION_TTL_SECONDS)
        size = len(json.dumps({'id': segment.get('id'), 'values': values}).encode())
        return size, planner._encrypted(size)  # pyright: ignore[reportPrivateUsage]
    existing = segment.get(storage.FIELD)
    return (
        None if existing is None else (0, len(existing) if isinstance(existing, str) else storage.MAX_ENCODED_BYTES + 1)
    )


def choose(row, extra):
    """(segment ids of ``extra`` whose own placement ``row`` can store without costing one it keeps, line indices the
    commit bytes are then expected to place), by the storage's own capacity rules, with no encode.

    ``row`` holds the late lines without their placements; ``extra`` maps their segment ids to their evidence, in
    order. While every per-segment sidecar fits (count, plaintext and encrypted totals), a line joins only if they
    all still fit; past that capacity the codec keeps only the timing fallback, so a line joins only if its timing
    evidence fits beside what is kept (the planner's exact tally, at the hard caps).
    """
    now = time.time()
    segments = row.get('transcript_segments') or []
    sizes = [_sidecar(segment, now) for segment in segments]
    count = sum(size is not None for size in sizes)
    plain = sum(size[0] for size in sizes if size is not None)
    encoded = sum(size[1] for size in sizes if size is not None)

    def fits(n, p, e):
        return n <= storage.MAX_SEGMENTS and p <= storage.MAX_BYTES and e <= storage.MAX_ENCODED_BYTES

    sidecars = fits(count, plain, encoded) and all(
        size is None or size[1] <= storage.MAX_ENCODED_BYTES for size in sizes
    )
    timing = planner._Evidence(share=1.0)  # pyright: ignore[reportPrivateUsage]
    expected = set()
    for index, segment in enumerate(segments):
        if sidecars:
            if size_check.placement(segment) is not None:
                expected.add(index)
            continue
        cost = planner._evidence_cost({'segment': segment})  # pyright: ignore[reportPrivateUsage]
        if cost is not None and timing.admits(cost):
            timing.add(cost)
            expected.add(index)
    index_of = {segment.get('id'): index for index, segment in enumerate(segments)}
    chosen = []
    for sid, fields in extra.items():
        segment = {'id': sid, **fields}
        if sidecars:
            size = _sidecar(segment, now)
            if size is None or index_of.get(sid, storage.MAX_SEGMENTS) >= storage.MAX_SEGMENTS:
                continue  # the reader reveals sidecars only on the first MAX_SEGMENTS lines
            if not fits(count + 1, plain + size[0], encoded + size[1]):
                continue
            count, plain, encoded = count + 1, plain + size[0], encoded + size[1]
        else:
            cost = planner._evidence_cost({'segment': segment})  # pyright: ignore[reportPrivateUsage]
            if cost is None or not timing.admits(cost):
                continue
            timing.add(cost)
        chosen.append(sid)
        if sid in index_of:
            expected.add(index_of[sid])
    return chosen, expected


def place(row, extra):
    """Give ``row``'s late lines the evidence ``choose`` allows, and record the choice for the commit's one real-codec
    check (``size_check.CHOICE``), which takes it off again if the bytes would lose a placement it expected."""
    chosen, expected = choose(row, extra)
    for segment in row.get('transcript_segments') or []:
        if segment.get('id') in chosen:
            segment.update(extra[segment['id']])
    row[size_check.CHOICE] = (set(chosen), expected)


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
