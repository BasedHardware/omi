"""What a deleted card leaves on the recordings it was cut from.

The planners only read. A delete commits their writes together with the card's tombstone.
"""

from datetime import datetime
from typing import Any

# A deleted interval whose cut still waits for the erasure. Only the vendor send check reads it.
SEND_BLOCKED = 'send_blocked_spans'

# All a delete needs of a recording. The rest of the document can hold a long transcript.
CUT_FIELDS = [
    'recording',
    'status',
    'claims',
    'deleted_spans',
    'record_lane_owner',
    'sync_live_target',
    'capture_evidence.origin',
    SEND_BLOCKED,
    'v3_pending',
    'v3_backfill_run',
    'v3_backfill_deleted_copies',
    'v3_audio_purge_pending',
    'v3_audio_erased',
]


def _own_intervals(recording, conversation_id, row):
    """The card's intervals on this recording, less what another card's claim protects."""
    claims = recording.get('claims') or []
    whole = {'start': row.get('started_at'), 'end': row.get('finished_at')}
    own = [{**whole, **c} for c in claims if c['conversation_id'] == conversation_id] or [whole]
    intervals = [(c['start'], c['end']) for c in own if c['start'] is not None and c['end'] is not None]
    for claim in claims:
        if claim['conversation_id'] == conversation_id:
            continue
        protected_start, protected_end = claim.get('start'), claim.get('end')
        if protected_start is None or protected_end is None:
            # Unknown surviving coverage is not permission to erase.
            return []
        remaining = []
        for start, end in intervals:
            if end <= protected_start or start >= protected_end:
                remaining.append((start, end))
            else:
                if start < protected_start:
                    remaining.append((start, protected_start))
                if end > protected_end:
                    remaining.append((protected_end, end))
        intervals = remaining
    return [{'conversation_id': conversation_id, 'start': start, 'end': end} for start, end in intervals]


def lift_blocks(recording, conversation_ids):
    blocked = recording.get(SEND_BLOCKED) or []
    kept = [s for s in blocked if s.get('conversation_id') not in conversation_ids]
    return {SEND_BLOCKED: kept} if len(kept) < len(blocked) else {}


def _cut_patch(recording, conversation_id, row):
    claims = [c for c in recording.get('claims') or [] if c['conversation_id'] != conversation_id]
    spans = list(recording.get('deleted_spans') or [])
    if not any(s.get('conversation_id') == conversation_id for s in spans):
        spans.extend(_own_intervals(recording, conversation_id, row))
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


def written_by_merge(mark: dict) -> bool:
    """A merge leaves a mark for a card it removes. That is not a delete by the owner."""
    return bool(mark.get('kept_by_merge') or mark.get('sync_merged_into'))


def owner_deletions(client, uid, recording, transaction=None):
    """What its owner deleted of this recording: ``(intervals, until)``. Reads only.

    ``until`` is the last delete when no conversation from before it is left. The recording is then deleted whole up
    to that moment, like its audio, but not what was recorded later. A merge hands its claims on and marks what it
    removed, so neither is a delete by the owner. Undo can still restore a backfill donor, so a donor is only cut.
    """
    claims = recording.get('claims') or []
    spans = [*(recording.get('deleted_spans') or ()), *(recording.get(SEND_BLOCKED) or ())]
    ids = {row['conversation_id'] for row in (*claims, *spans)}
    owes_erasure = recording.get('v3_audio_purge_pending') or recording.get('v3_audio_erased')
    if not ids:
        if owes_erasure:  # Something was deleted, and its times were never known.
            raise ValueError('unknown_deleted_interval')
        return [], None
    marks = client.collection('users').document(uid).collection('deleted_conversations')
    refs = [marks.document(cid) for cid in sorted(ids)]
    found = {mark.id: mark for mark in client.get_all(refs, transaction=transaction) if mark.exists}
    merged = {cid for cid, mark in found.items() if written_by_merge(mark.to_dict() or {})}
    spans = [s for s in spans if s['conversation_id'] not in merged]
    # Until its erasure a deleted conversation keeps its claim, which must not shield what another deleted one held.
    waiting = {c['conversation_id'] for c in claims} & found.keys() - merged
    living = [c for c in claims if c['conversation_id'] not in waiting]
    if waiting and any(c.get('start') is None or c.get('end') is None for c in claims):
        raise ValueError('unknown_deleted_interval')
    for cid in sorted(waiting):
        own = [c for c in claims if c['conversation_id'] == cid]
        spans.extend(_own_intervals({'claims': [*own, *living]}, cid, {}))
    gone = {s['conversation_id'] for s in spans} | waiting
    if not gone and owes_erasure:
        raise ValueError('unknown_deleted_interval')
    if not gone or recording.get('v3_backfill_run') or gone - found.keys():
        return spans, None
    dates = [((found[cid].to_dict() or {}).get('deleted_at'), found[cid].create_time) for cid in gone]
    until = max(at if isinstance(at, datetime) else written for at, written in dates)
    # A conversation that began after the last delete says nothing about the time before it.
    older = any(c.get('start') is None or c['start'] < until for c in living)
    return spans, None if older else until


def _block_patch(recording, conversation_id, row):
    for spans in (recording.get(SEND_BLOCKED) or [], recording.get('deleted_spans') or []):
        if any(s.get('conversation_id') == conversation_id for s in spans):
            return {}
    from google.cloud.firestore import ArrayUnion

    spans = _own_intervals(recording, conversation_id, row)
    return {SEND_BLOCKED: ArrayUnion(spans)} if spans else {}


def recording_ids(row):
    return set(row.get('v3_recording_ids') or []) | {p['recording_id'] for p in row.get('recording_pieces') or []}


def _recordings_of(client, uid, row, sources):
    """The recordings a card was cut from, read without a lock: live speech rewrites them all the time."""
    if row.get('v3_claims_transferred_to'):
        return
    coll = client.collection('users').document(uid).collection('conversations')
    ids = recording_ids(row)
    if not ids:
        return
    for snapshot in client.get_all([coll.document(rid) for rid in sorted(ids)], field_paths=CUT_FIELDS):
        recording = snapshot.to_dict() or {}
        if sources is not None and len(sources) < 16:
            sources.append((snapshot, recording))
        if recording.get('recording'):
            yield snapshot, recording


def plan_cut(client, uid, conversation_id, row, *, sources=None):
    """The writes that release a deleted card from its recordings: ``[(reference, patch, version)]``. Reads only.

    Commit them with the card's tombstone, each only if its recording is still at
    ``version``. Between two commits a vendor send still sees the interval as live.
    ``row`` is the card as read in the caller's transaction.

    A cut may owe an audio purge, and the builder rewrites neighbours around it, so
    the caller must be allowed to erase now. Until then use ``plan_send_block``; the
    cut lifts that block in its own commit. A repeated delete writes neither twice.
    """
    return [
        (snapshot.reference, patch, snapshot.update_time)
        for snapshot, recording in _recordings_of(client, uid, row, sources)
        if (patch := _cut_patch(recording, conversation_id, row))
        and any(recording.get(field) != value for field, value in patch.items())
    ]


def plan_send_block(client, uid, conversation_id, row, *, sources=None):
    """The writes that keep a deleted interval from vendors until its cut: ``[(reference, patch, None)]``.

    Commit them with the card's tombstone too. They only append, so they hold at any
    version of the recording. The caller's lock on the card's row keeps its claim in place.
    """
    return [
        (snapshot.reference, patch, None)
        for snapshot, recording in _recordings_of(client, uid, row, sources)
        if (patch := _block_patch(recording, conversation_id, row))
    ]
