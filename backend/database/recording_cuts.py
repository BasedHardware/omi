"""What a deleted card leaves on the recordings it was cut from.

The planners only read. A delete commits their writes together with the card's tombstone.
"""

from datetime import timedelta
from typing import Any

from database.audio_timeline import playback_origin

# A deleted interval whose cut still waits for the erasure. Only the vendor send check reads it.
SEND_BLOCKED = 'send_blocked_spans'

# All a delete needs of a recording. The rest of the document can hold a long transcript.
CUT_FIELDS = [
    'recording',
    'status',
    'started_at',
    'audio_files',
    'claims',
    'deleted_spans',
    SEND_BLOCKED,
    'v3_pending',
    'v3_backfill_run',
    'v3_backfill_deleted_copies',
    'v3_audio_purge_pending',
    'v3_audio_erased',
]


# All it needs of the other conversations on them.
TIME_FIELDS = ['started_at', 'finished_at', 'deleted']


def _outside(intervals, cuts):
    for left, right in cuts:
        apart = [(start, end) for start, end in intervals if end <= left or start >= right]
        met = [(start, end) for start, end in intervals if end > left and start < right]
        rest = [part for start, end in met for part in ((start, left), (right, end)) if part[0] < part[1]]
        intervals = sorted([*apart, *rest])
    return intervals


def _merged(spans):
    out = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def _surviving(intervals, protected):
    """What of ``intervals`` may be erased. Unknown surviving coverage is not permission to erase."""
    return [] if any(edge is None for span in protected for edge in span) else _outside(intervals, protected)


def _timed(spans):
    return [span for span in spans if None not in span]


def _lasting(spans):
    """The spans that name a time and last. Everything on a recording is hidden by a mark on it that does neither."""
    return [(start, end) for start, end in _timed(spans) if start < end]


def _widened(span):
    """A claim of one instant holds words too. A mark a millisecond around it hides them, and nothing else."""
    start, end = span
    if start is None or start != end:
        return span
    return start - timedelta(milliseconds=1), end + timedelta(milliseconds=1)


def _played(row, rid, recording):
    """When the card plays this recording: ``None`` for a piece that says no time, or whose file was replaced."""
    for piece in row.get('recording_pieces') or []:
        if piece.get('recording_id') != rid:
            continue
        try:
            file = next(af for af in recording.get('audio_files') or [] if af.get('id') == piece.get('audio_file_id'))
            origin = playback_origin(file, recording)
            yield origin and tuple(origin + timedelta(seconds=piece[edge]) for edge in ('start', 'end'))
        except (ArithmeticError, AttributeError, KeyError, StopIteration, TypeError, ValueError):
            yield None


def _maybe_played(own, plays, claimed, whole):
    """What it may have played too. A piece without a time may be all it ``claimed`` anywhere. A recording that does not
    say when it was claimed, or no longer does because the deletion runs again, may be all the card's time."""
    if not own or any(None in span for span in own):
        yield whole
    if None in plays:
        yield from claimed or [whole]


def _windows(client, coll, ids, transaction):
    """When each of these conversations runs. A deleted or missing one protects nothing."""
    refs = [coll.document(cid) for cid in sorted(ids)]
    found = client.get_all(refs, field_paths=TIME_FIELDS, transaction=transaction) if refs else ()
    rows = {doc.id: doc.to_dict() or {} for doc in found if doc.exists}
    return {cid: (row.get('started_at'), row.get('finished_at')) for cid, row in rows.items() if not row.get('deleted')}


def _spans(recording, conversation_id, whole):
    """When the card claims this recording, and when each other conversation does."""
    own, others = [], {}
    for claim in recording.get('claims') or []:
        if claim['conversation_id'] == conversation_id:
            own.append((claim.get('start', whole[0]), claim.get('end', whole[1])))
        else:
            others.setdefault(claim['conversation_id'], []).append((claim.get('start'), claim.get('end')))
    return own, others


def _own_intervals(own, known, lent, whole, others, windows):
    """What goes of one recording: the card's claims there, and the sound it plays or may have played (``lent``)."""
    protected = [span for spans in others.values() for span in spans]
    if others:
        # Beside a living conversation only a time that lasts is marked: any other mark would hide all of it.
        claims = own or known
        intervals = _surviving(_lasting(map(_widened, claims)), protected)
        # A claim that touches an instant leaves no room there for a mark that lasts. A bare mark hides that
        # conversation, and without one its next line across the instant would show the deleted word.
        instants = [span for span in _timed(claims) if span[0] == span[1]]
        intervals += _surviving([span for span in instants if not _surviving([_widened(span)], protected)], protected)
    else:
        intervals = _timed(own or [whole])
    # A conversation shows nothing across a deletion on a recording it names, so what was not claimed goes only
    # outside the whole time of the others here.
    living = [windows[cid] for cid in others if cid in windows]
    return intervals + _surviving(lent, [*protected, *living, *intervals])


def _plan_intervals(client, uid, conversation_id, row, found, field, transaction=None):
    """What goes of each recording that does not name the card in ``field`` yet, by recording id."""
    whole = (row.get('started_at'), row.get('finished_at'))
    spans = {snapshot.id: _spans(recording, conversation_id, whole) for snapshot, recording in found}
    claimed = _lasting(span for own, _ in spans.values() for span in own)
    plans = {}
    for snapshot, recording in found:
        rid = snapshot.id
        if any(s.get('conversation_id') == conversation_id for s in recording.get(field) or []):
            continue
        # The sound a card plays goes with it, also where it owns no words of this recording.
        plays, (own, others) = list(_played(row, rid, recording)), spans[rid]
        known = _merged(_lasting(filter(None, plays)))
        lent = _merged([*known, *_lasting(_maybe_played(own, plays, claimed, whole))])
        plans[rid] = own, known, lent, others
    sharers = {cid for _, _, lent, others in plans.values() if lent for cid in others}
    windows = _windows(client, _conversations(client, uid), sharers, transaction)
    return {
        rid: [
            {'conversation_id': conversation_id, 'start': start, 'end': end}
            for start, end in _own_intervals(own, known, lent, whole, others, windows)
        ]
        for rid, (own, known, lent, others) in plans.items()
    }


def lift_blocks(recording, conversation_ids):
    blocked = recording.get(SEND_BLOCKED) or []
    kept = [s for s in blocked if s.get('conversation_id') not in conversation_ids]
    return {SEND_BLOCKED: kept} if len(kept) < len(blocked) else {}


def _cut_patch(recording, conversation_id, intervals):
    claims = [c for c in recording.get('claims') or [] if c['conversation_id'] != conversation_id]
    spans = [*(recording.get('deleted_spans') or []), *intervals]
    patch: dict[str, Any] = {'claims': claims, 'deleted_spans': spans, **lift_blocks(recording, {conversation_id})}
    deleted_copies = list(recording.get('v3_backfill_deleted_copies') or [])
    if recording.get('v3_backfill_run') and conversation_id not in deleted_copies:
        # Undo must see this deletion even when surviving claims cover the interval (no span).
        deleted_copies.append(conversation_id)
    if deleted_copies:
        patch['v3_backfill_deleted_copies'] = deleted_copies
    if not recording.get('v3_audio_erased'):
        # A backfill donor is a legacy conversation hidden only for the spot check: deleting
        # a backfilled copy never erases the donor's audio or tombstones it; undo restores it.
        patch['v3_audio_purge_pending'] = (
            not claims
            and not recording.get('v3_pending')
            and not recording.get('v3_backfill_run')
            and recording.get('status') == 'completed'
        )
    return patch


def shows_deletion(recording):
    """Part of this recording was deleted, whether or not its cut is written yet."""
    return bool(recording.get('deleted_spans') or recording.get(SEND_BLOCKED))


def _conversations(client, uid):
    return client.collection('users').document(uid).collection('conversations')


def _recordings_of(client, uid, row):
    """The recordings a card was cut from, read without a lock: live speech rewrites them all the time."""
    if row.get('v3_claims_transferred_to'):
        return
    coll = _conversations(client, uid)
    ids = set(row.get('v3_recording_ids') or []) | {p['recording_id'] for p in row.get('recording_pieces') or []}
    if not ids:
        return
    for snapshot in client.get_all([coll.document(rid) for rid in sorted(ids)], field_paths=CUT_FIELDS):
        recording = snapshot.to_dict() or {}
        if recording.get('recording'):
            yield snapshot, recording


def plan_cut(client, uid, conversation_id, row, transaction):
    """The writes that release a deleted card from its recordings: ``[(reference, patch, version)]``. Reads only.

    Commit them with the card's tombstone, each only if its recording is still at
    ``version``. Between two commits a vendor send still sees the interval as live.
    ``row`` is the card as read in the caller's ``transaction``.

    A mark inside the time of a living conversation hides it, so the times of the others
    on these recordings are read in ``transaction`` too: none can grow into a mark before
    it commits. Only the builder writes them, never live speech.

    A cut may owe an audio purge, and the builder rewrites neighbours around it, so
    the caller must be allowed to erase now. Until then use ``plan_send_block``; the
    cut lifts that block in its own commit. A repeated delete writes neither twice.
    """
    found = list(_recordings_of(client, uid, row))
    intervals = _plan_intervals(client, uid, conversation_id, row, found, 'deleted_spans', transaction)
    return [
        (snapshot.reference, patch, snapshot.update_time)
        for snapshot, recording in found
        if (patch := _cut_patch(recording, conversation_id, intervals.get(snapshot.id, ())))
        and any(recording.get(field) != value for field, value in patch.items())
    ]


def plan_send_block(client, uid, conversation_id, row):
    """The writes that keep a deleted interval from vendors until its cut: ``[(reference, patch, None)]``.

    Commit them with the card's tombstone too. They only append, so they hold at any
    version of the recording. The caller's lock on the card's row keeps its claim in place.

    This is the interval a cut would mark now, the sound the card plays included. The cut
    works it out again, and spares what a living conversation holds by then. A block hides
    nothing, so the times of the others are read without a lock.
    """
    from google.cloud.firestore import ArrayUnion

    found = [
        (snapshot, recording)
        for snapshot, recording in _recordings_of(client, uid, row)
        if not any(s.get('conversation_id') == conversation_id for s in recording.get('deleted_spans') or [])
    ]
    intervals = _plan_intervals(client, uid, conversation_id, row, found, SEND_BLOCKED)
    return [
        (snapshot.reference, {SEND_BLOCKED: ArrayUnion(spans)}, None)
        for snapshot, _ in found
        if (spans := intervals.get(snapshot.id))
    ]
