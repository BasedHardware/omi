"""Local Firestore proof for a bounded inline tail and sealed transcript parts.

The caller supplies a single bounded batch of synthetic turns, the expected
revision, and the recording claim for that batch. This deliberately sits in
the lab: serving admission, ownership routing, and erasure use separate code.
"""

from copy import deepcopy
from dataclasses import dataclass

from database import conversations
from utils.conversations import speaker_grouping_storage
from utils.firestore_document_size import estimate_firestore_document_bytes

MAX_DOCUMENT_BYTES = 1_048_576
MAX_FIELD_BYTES = 1_048_487
PART_BYTES = 384 * 1024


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


def stage_speech(
    tx,
    card,
    claim,
    *,
    uid,
    expected_revision,
    turns,
    sealed_part=None,
    part_bytes=PART_BYTES,
):
    """Stage one append or a late insert within a known sealed part.

    Appends read the card and may seal its existing tail. A late insert reads
    one additional document. Claim identity comes from the caller. Use a
    transaction so a concurrent revision or existing claim rejects all writes.
    """
    if not turns:
        return Operations(0, 0)
    if not 0 < part_bytes <= MAX_DOCUMENT_BYTES:
        raise ValueError('invalid part byte budget')

    row = _revision(card.get(transaction=tx), expected_revision)
    count = row.get('sealed_parts', 0)
    patch = {'transcript_revision': expected_revision + 1}
    part_ref, part_row = None, None
    reads = 1
    if sealed_part is None:
        tail = _decode(uid, row)
        if tail and turns[0]['start'] < tail[-1]['start']:
            raise ValueError('append precedes the inline tail')
        joined = _encode(uid, tail + turns)
        next_part = _part(card, count)
        if estimate_firestore_document_bytes(joined, next_part.path) > part_bytes and tail:
            part_ref = next_part
            part_row = {key: row[key] for key in joined}
            patch.update(_encode(uid, turns), sealed_parts=count + 1)
        else:
            patch.update(joined)
        following_part = _part(card, patch.get('sealed_parts', count))
        _check_size(following_part, {key: patch[key] for key in joined}, part_bytes)
    else:
        if not 0 <= sealed_part < count:
            raise ValueError('sealed part does not exist')
        part_ref = _part(card, sealed_part)
        previous = part_ref.get(transaction=tx).to_dict()
        reads += 1
        if previous is None:
            raise StaleTranscript('sealed transcript data missing')
        segments = _decode(uid, previous)
        if any(not segments[0]['start'] <= turn['start'] <= segments[-1]['start'] for turn in turns):
            raise ValueError('late turns extend beyond the selected part')
        part_row = _encode(uid, sorted(segments + turns, key=lambda segment: segment['start']))

    _check_size(card, {**row, **patch})
    if part_ref is not None:
        _check_size(part_ref, part_row, part_bytes)
        if sealed_part is None:
            tx.create(part_ref, part_row)
        else:
            tx.set(part_ref, part_row)
    tx.update(card, patch)
    tx.create(
        claim,
        {
            'conversation_id': card.id,
            'start': turns[0]['start'],
            'end': max(turn['end'] for turn in turns),
        },
    )
    return Operations(reads, 2 + int(part_ref is not None))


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
