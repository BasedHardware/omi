"""Local Firestore proof for a bounded inline tail and sealed transcript parts.

The caller supplies a bounded batch of synthetic turns, its expected revision,
and the exact claims from the planner. The lab exercises storage and cleanup
without changing any serving entry point.
"""

from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json

from database import conversations
from utils.conversations import speaker_grouping_storage
from utils.firestore_document_size import estimate_firestore_document_bytes

MAX_DOCUMENT_BYTES = 1_048_576
MAX_FIELD_BYTES = 1_048_487
PART_BYTES = 384 * 1024
MAX_SEALED_PARTS = 128
MAX_TOUCHED_PARTS = 8


class StaleTranscript(ValueError):
    """The caller must reload the current revision and decide whether to retry."""


@dataclass(frozen=True)
class Operations:
    reads: int
    writes: int


def _encode(uid, segments):
    protected = deepcopy(segments)
    speaker_grouping_storage.protect_segments(protected, uid)
    return {
        'transcript_segments': conversations._protect_json_value(
            protected, uid, 'enhanced'
        ),  # pyright: ignore[reportPrivateUsage]
        'transcript_segments_compressed': True,
    }


def _decode(uid, row):
    return conversations.decode_transcript_segments_verified(
        uid, row['transcript_segments'], row['transcript_segments_compressed']
    )


def _check_size(ref, row, budget=MAX_DOCUMENT_BYTES):
    if (
        len(row['transcript_segments']) + 1 > MAX_FIELD_BYTES
        or estimate_firestore_document_bytes(row, ref.path) > budget
    ):
        raise ValueError('encoded transcript document exceeds its byte budget')


def _part(card, number):
    return card.collection('transcript_parts').document(str(number))


def _revision(snapshot, expected):
    row = snapshot.to_dict()
    if row is None or row.get('deleted') or row.get('transcript_revision', 0) != expected:
        raise StaleTranscript('transcript revision unavailable')
    return row


def _append(uid, card, row, turns, bounds, part_bytes):
    tail = _decode(uid, row)
    ordered = sorted(tail + turns, key=lambda segment: segment['start'])
    joined = _encode(uid, ordered)
    part_ref = _part(card, len(bounds))
    if estimate_firestore_document_bytes(joined, part_ref.path) <= part_bytes or not tail:
        _check_size(part_ref, joined, part_bytes)
        return {**joined, 'tail_start': ordered[0]['start']}, None
    if len(bounds) >= MAX_SEALED_PARTS:
        raise ValueError('too many sealed transcript parts')
    if turns[0]['start'] < tail[-1]['start']:
        raise ValueError('repartitioning an edited tail exceeds the prototype budget')
    sealed = {key: row[key] for key in joined}
    _check_size(part_ref, sealed, part_bytes)
    new_tail = _encode(uid, turns)
    _check_size(_part(card, len(bounds) + 1), new_tail, part_bytes)
    return {
        **new_tail,
        'sealed_starts': [*bounds, tail[0]['start']],
        'sealed_parts': len(bounds) + 1,
        'tail_start': turns[0]['start'],
    }, (part_ref, sealed)


def _group_turns(row, turns, bounds):
    if not bounds:
        return {}, turns
    # After rollover the inline tail is part len(bounds). Assign gaps to
    # the preceding part, and starts shared with a boundary to the next.
    splits = [*bounds[1:], row['tail_start']]
    by_part = defaultdict(list)
    for turn in turns:
        by_part[bisect_right(splits, turn['start'])].append(turn)
    tail = by_part.pop(len(bounds), [])
    return by_part, tail


def stage_speech(
    tx,
    card,
    claim,
    *,
    uid,
    expected_revision,
    turns,
    recording_id,
    claim_spans,
    part_bytes=PART_BYTES,
):
    """Stage changed parts and the exact planner claim together in the lab.

    A stale expected revision only succeeds when the same claim already
    records its publication. That retry reads the receipt once and stages
    no writes. The caller reuses the same claim ref for one logical change.
    """
    if not turns:
        return Operations(0, 0)
    if not 0 < part_bytes <= MAX_DOCUMENT_BYTES:
        raise ValueError('invalid part byte budget')
    if not claim_spans or not recording_id:
        raise ValueError('recording and planner claim spans are required')
    if any(a['start'] > b['start'] for a, b in zip(turns, turns[1:])):
        raise ValueError('turns must be in transcript order')

    snapshot = card.get(transaction=tx)
    published_revision = expected_revision + 1
    digest = sha256(json.dumps(turns, sort_keys=True).encode()).hexdigest()
    receipt = {
        'conversation_id': card.id,
        'recording_id': recording_id,
        'revision': published_revision,
        'turns_digest': digest,
        'spans': claim_spans,
    }
    try:
        row = _revision(snapshot, expected_revision)
    except StaleTranscript:
        current = snapshot.to_dict()
        if (
            current
            and not current.get('deleted')
            and current.get('transcript_revision', 0) >= published_revision
            and claim.get(transaction=tx).to_dict() == receipt
        ):
            return Operations(2, 0)
        raise

    bounds = row.get('sealed_starts', [])
    grouped, tail = _group_turns(row, turns, bounds)
    if len(grouped) > MAX_TOUCHED_PARTS:
        raise ValueError('too many transcript parts in one publication')

    replacements = []
    for number, late_turns in grouped.items():
        part_ref = _part(card, number)
        previous = part_ref.get(transaction=tx).to_dict()
        if previous is None:
            raise StaleTranscript('sealed transcript data missing')
        combined = sorted(_decode(uid, previous) + late_turns, key=lambda segment: segment['start'])
        part_row = _encode(uid, combined)
        _check_size(part_ref, part_row, part_bytes)
        replacements.append((part_ref, part_row))

    patch = {'transcript_revision': published_revision}
    new_part = None
    if tail:
        tail_patch, new_part = _append(uid, card, row, tail, bounds, part_bytes)
        patch.update(tail_patch)
    _check_size(card, {**row, **patch})

    for part_ref, part_row in replacements:
        tx.set(part_ref, part_row)
    if new_part is not None:
        tx.create(*new_part)
    tx.update(card, patch)
    tx.create(claim, receipt)
    return Operations(1 + len(grouped), 2 + len(replacements) + int(new_part is not None))


def read_part(tx, card, *, uid, expected_revision, number):
    """Read one part, or the inline tail, from one consistent snapshot."""
    row = _revision(card.get(transaction=tx), expected_revision)
    count = row.get('sealed_parts', 0)
    if not 0 <= number <= count:
        raise ValueError('transcript part out of range')
    if number == count:
        return _decode(uid, row), Operations(1, 0)
    part = _part(card, number).get(transaction=tx).to_dict()
    if part is None:
        raise StaleTranscript('sealed transcript data missing')
    return _decode(uid, part), Operations(2, 0)


def sweep_deleted_parts(tx, card, *, limit):
    """Erase one bounded batch after the tombstone fences all publication.

    Discovery uses the whole child collection, including unreferenced parts.
    The obligation completes only in a transaction that finds it empty.
    """
    if not 0 < limit <= MAX_SEALED_PARTS:
        raise ValueError('invalid sweep size')
    row = card.get(transaction=tx).to_dict()
    if row is None or not row.get('deleted'):
        raise StaleTranscript('erasure fence is missing')
    if row.get('parts_erased'):
        return True
    parts = list(card.collection('transcript_parts').limit(limit).stream(transaction=tx))
    if parts:
        for snapshot in parts:
            tx.delete(snapshot.reference)
        return False
    tx.update(card, {'parts_erased': True})
    return True
