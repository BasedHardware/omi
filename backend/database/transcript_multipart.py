"""Versioned reference for immutable Firestore transcript parts and an inline tail.

A manifest resolves one committed version even if another write updates the
parent while the parts are being fetched. Part IDs authenticate the exact
encoded payload and are scoped to the owner and conversation.
"""

from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import zlib
from typing import Mapping

from database._client import get_data_plane_firestore_client

FORMAT = 'omi_transcript_parts_v1'
COLLECTION = 'transcript_parts'
MAX_PARTS = 128
MAX_PART_BYTES = 384 * 1024
MAX_DECODED_PART_BYTES = 2 * 1024 * 1024
_DIGEST = re.compile(r'[0-9a-f]{64}')


class InvalidMultipartTranscript(ValueError):
    """The manifest or a referenced part cannot be verified."""


class MultipartSegments(list):
    """Encrypted sidecars must be revealed independently within each encoded part."""

    def __init__(self, parts):
        super().__init__()
        ends = []
        for part in parts:
            self.extend(part)
            ends.append(len(self))
        self.part_ends = tuple(ends)


def _blob(value):
    if isinstance(value, bytes) and 0 < len(value) <= MAX_PART_BYTES:
        return value
    if isinstance(value, str) and 0 < len(value) < MAX_PART_BYTES and value.isascii():
        return value
    raise InvalidMultipartTranscript('invalid encoded multipart transcript part')


def part_id(blob):
    value = _blob(blob)
    return sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def decode_part(uid, blob):
    from utils.encryption import decrypt

    value = _blob(blob)
    if isinstance(value, str):
        plaintext = decrypt(value, uid)
        if plaintext == value:
            raise InvalidMultipartTranscript('multipart transcript decryption failed')
        value = bytes.fromhex(plaintext)
    inflater = zlib.decompressobj()
    decoded = inflater.decompress(value, MAX_DECODED_PART_BYTES + 1)
    if len(decoded) > MAX_DECODED_PART_BYTES or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise InvalidMultipartTranscript('multipart transcript exceeds its decoded budget')
    segments = json.loads(decoded)
    if not isinstance(segments, list) or any(not isinstance(segment, dict) for segment in segments):
        raise InvalidMultipartTranscript('invalid multipart transcript turns')
    return segments


def is_multipart(value):
    return isinstance(value, Mapping) and value.get('format') == FORMAT


@dataclass(frozen=True)
class Manifest:
    conversation_id: str
    parts: tuple[str, ...]
    tail: str | bytes

    @classmethod
    def parse(cls, value):
        cid, parts = value.get('conversation_id'), value.get('parts')
        if not isinstance(cid, str) or not 0 < len(cid.encode()) <= 256 or cid in {'.', '..'} or '/' in cid:
            raise InvalidMultipartTranscript('invalid multipart transcript conversation')
        if (
            not isinstance(parts, list)
            or not 0 < len(parts) <= MAX_PARTS
            or any(not isinstance(part, str) or _DIGEST.fullmatch(part) is None for part in parts)
            or len(set(parts)) != len(parts)
        ):
            raise InvalidMultipartTranscript('invalid multipart transcript part index')
        return cls(cid, tuple(parts), _blob(value.get('tail')))

    def load_encoded(self, uid, *, firestore_client=None):
        client = firestore_client or get_data_plane_firestore_client()
        card = client.collection('users').document(uid).collection('conversations').document(self.conversation_id)
        parts = card.collection(COLLECTION)
        references = [parts.document(key) for key in self.parts]
        blobs = {}
        for snapshot in client.get_all(references):
            if not snapshot.exists or snapshot.id not in self.parts:
                raise InvalidMultipartTranscript('multipart transcript part unavailable')
            blob = _blob((snapshot.to_dict() or {}).get('blob'))
            if part_id(blob) != snapshot.id:
                raise InvalidMultipartTranscript('multipart transcript part integrity failed')
            blobs[snapshot.id] = blob
        if len(blobs) != len(self.parts):
            raise InvalidMultipartTranscript('multipart transcript part unavailable')
        return [*(blobs[key] for key in self.parts), self.tail]


def parts_for_removal(transaction, conversations, rows, *, limit):
    """Discover children before a revision-fenced direct parent removal.

    Ordinary inline rows keep their original transaction read budget.
    Reject the enclosing operation if it cannot erase every discovered part
    atomically with the parent.
    """
    parts = []
    for cid, row in rows:
        if not row.get('transcript_parts_present') and not is_multipart(row.get('transcript_segments')):
            continue
        collection = conversations.document(cid).collection(COLLECTION)
        remaining = limit - len(parts)
        page = list(collection.select([]).limit(remaining + 1).stream(transaction=transaction))
        if len(page) > remaining:
            raise InvalidMultipartTranscript('multipart transcript removal exceeds transaction budget')
        parts.extend(snapshot.reference for snapshot in page)
    return parts


# A storage candidate retains the existing encrypted inline payload for the
# transaction's privacy filter. The manifest and child writes replace it only
# after that fence, and never escape that transaction independently.
STAGED_FIELD = '_v3_staged_multipart'
PRIOR_FIELD = '_v3_prior_multipart'
INLINE_TARGET = 768 * 1024
_SEGMENTS_PER_PART = 96


def prepare_write(uid, row, prior, encoded):
    """Plan all part mutations before opening a Firestore transaction."""
    from copy import deepcopy
    from hmac import digest
    from database import conversations
    from config import speaker_match_scores as match_scores
    from utils.agent_capabilities.transcripts import originals
    from utils.conversations import speaker_grouping_storage
    from utils.conversations.transcript_hash import canonicalize_transcript_segments_for_storage
    from utils.encryption import derive_key

    old = prior.get(PRIOR_FIELD, prior.get('transcript_segments'))
    inline = encoded.get('transcript_segments')
    if not is_multipart(old) and (not isinstance(inline, (str, bytes)) or len(inline) <= INLINE_TARGET):
        return None
    if not isinstance(inline, (str, bytes)):
        raise InvalidMultipartTranscript('multipart conversion requires encoded inline content')

    segments = deepcopy(row.get('transcript_segments'))
    if (
        not isinstance(segments, list)
        or not segments
        or any(not isinstance(segment, dict) or 'recurring_voice_id' in segment for segment in segments)
    ):
        raise InvalidMultipartTranscript('multipart conversion requires supported transcript evidence')
    if any('original_text' in segment for segment in segments):
        segments = originals(segments)
    for segment in segments:
        segment.pop(match_scores.FIELD, None)
    segments = canonicalize_transcript_segments_for_storage(segments)
    level = row.get('data_protection_level') or 'standard'
    if level not in {'standard', 'enhanced'}:
        raise InvalidMultipartTranscript('unsupported multipart transcript protection')

    old_parts = {}
    old_starts = []
    if is_multipart(old):
        previous = Manifest.parse(old)
        if previous.conversation_id != row['id']:
            raise InvalidMultipartTranscript('multipart transcript conversation changed')
        fingerprints = old.get('fingerprints')
        if isinstance(fingerprints, list) and all(isinstance(item, str) for item in fingerprints):
            old_parts = dict(zip(fingerprints, previous.parts))
        starts = old.get('starts')
        if (
            isinstance(starts, list)
            and len(starts) == len(previous.parts) + 1
            and all(isinstance(start, (float, int)) for start in starts)
            and starts == sorted(starts)
        ):
            old_starts = starts

    writes = {}
    fingerprints = []
    keys = []
    secret = derive_key(uid)

    def partition(batch):
        protected = deepcopy(batch)
        speaker_grouping_storage.protect_segments(protected, uid)
        verified = deepcopy(protected)
        if not speaker_grouping_storage.reveal_segments(verified, uid, report_rejection=False):
            raise InvalidMultipartTranscript('multipart speaker binding could not be verified')
        for before, after in zip(batch, verified):
            if before.get('provider_speaker') and before['provider_speaker'] != after.get('provider_speaker'):
                raise InvalidMultipartTranscript('multipart speaker binding could not be retained')
        if len(json.dumps(protected).encode()) <= MAX_DECODED_PART_BYTES:
            blob = conversations._protect_json_value(protected, uid, level)  # pyright: ignore[reportPrivateUsage]
        else:
            blob = None
        if blob is not None and len(blob) < MAX_PART_BYTES:
            for segment in verified:
                segment.pop(speaker_grouping_storage.FIELD, None)
            plain = json.dumps([level, verified], sort_keys=True, separators=(',', ':')).encode()
            yield digest(secret, plain, 'sha256').hex(), blob, batch[0]['start']
            return
        if len(batch) == 1:
            raise InvalidMultipartTranscript('an atomic transcript segment exceeds its part budget')
        middle = len(batch) // 2
        yield from partition(batch[:middle])
        yield from partition(batch[middle:])

    groups = [[] for _ in range(max(1, len(old_starts)))]
    for segment in segments:
        # Preserve the boundaries of independently encoded older parts.
        # Only a growing or edited part may need to split again.
        groups[bisect_right(old_starts[1:], segment['start'])].append(segment)
    parts = [
        item
        for group in groups
        for offset in range(0, len(group), _SEGMENTS_PER_PART)
        for item in partition(group[offset : offset + _SEGMENTS_PER_PART])
    ]
    if len(parts) == 1 and is_multipart(old):
        # A correction may shrink the transcript. Prior immutable parts stay
        # under this card for its eventual fenced erasure.
        return None
    if not 2 <= len(parts) <= MAX_PARTS + 1:
        raise InvalidMultipartTranscript('multipart transcript exceeds its routing budget')
    fingerprint, tail, tail_start = parts.pop()
    if is_multipart(old) and old.get('tail_fingerprint') == fingerprint:
        tail = _blob(old.get('tail'))
    for logical_hash, blob, _ in parts:
        key = old_parts.get(logical_hash)
        if key is None:
            key = part_id(blob)
            writes[key] = blob
        keys.append(key)
        fingerprints.append(logical_hash)
    manifest = {
        'format': FORMAT,
        'conversation_id': row['id'],
        'parts': keys,
        'tail': tail,
        'fingerprints': fingerprints,
        'starts': [*(start for _, _, start in parts), tail_start],
        'tail_fingerprint': fingerprint,
    }
    Manifest.parse(manifest)
    return {'manifest': manifest, 'writes': writes}
