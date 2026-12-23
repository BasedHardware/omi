"""Versioned reference for immutable Firestore transcript parts and an inline tail.

A manifest resolves one committed version even if another write updates the
parent while the parts are being fetched. Part IDs authenticate the exact
encoded payload and are scoped to the owner and conversation.
"""

from bisect import bisect_right
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from functools import wraps
from hashlib import sha256
from hmac import compare_digest, digest
import json
import math
import re
from os import urandom
from time import monotonic
import zlib
from typing import Any, Callable, Mapping, ParamSpec, TypedDict, TypeVar

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.api_core.exceptions import DeadlineExceeded
from config.conversations_v3 import conversation_headroom_enabled, multipart_backfill_bound
from database._client import get_data_plane_firestore_client
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

FORMAT = 'omi_transcript_parts_v1'
ENCRYPTED_BODY_CODEC = 'owner_encrypted_binary_v2'
_NONCE_BYTES = 12
_MIN_ENCRYPTED_BODY_BYTES = _NONCE_BYTES + 16 + 1
COLLECTION = 'transcript_parts'
MAX_PARTS = 128
MAX_PART_BYTES = 384 * 1024
MAX_ATOMIC_BYTES = 896 * 1024
MAX_DECODED_PART_BYTES = 2 * 1024 * 1024
MAX_DECODED_TRANSCRIPT_BYTES = 16 * 1024 * 1024
READ_ATTEMPT_SECONDS = 30.0
_DIGEST = re.compile(r'[0-9a-f]{64}')


class InvalidMultipartTranscript(ValueError):
    """The manifest or a referenced part cannot be verified."""


class MultipartReadExpired(InvalidMultipartTranscript):
    """The parent read attempt can no longer authorize multipart hydration."""


@dataclass(frozen=True)
class ReadDeadline:
    expires_at: float

    @classmethod
    def start(cls, seconds: float = READ_ATTEMPT_SECONDS):
        return cls(monotonic() + min(seconds, READ_ATTEMPT_SECONDS))

    def expired(self) -> bool:
        return monotonic() >= self.expires_at

    def remaining(self) -> float:
        remaining = self.expires_at - monotonic()
        if remaining <= 0:
            raise MultipartReadExpired('Multipart transcript read deadline expired')
        return remaining


_READ_DEADLINE: ContextVar[ReadDeadline | None] = ContextVar('multipart_transcript_read_deadline', default=None)
_DOCUMENT_BUDGET: ContextVar[ListReadBudget | None] = ContextVar('multipart_transcript_document_budget', default=None)


@contextmanager
def use_document_budget(budget: ListReadBudget | None):
    if budget is None:
        yield
        return
    token = _DOCUMENT_BUDGET.set(budget)
    try:
        yield
    finally:
        _DOCUMENT_BUDGET.reset(token)


def current_read_deadline() -> ReadDeadline | None:
    return _READ_DEADLINE.get()


@contextmanager
def use_read_deadline(deadline: ReadDeadline):
    """Carry the original deadline through nested codecs and projection helpers."""
    active = current_read_deadline()
    effective = active if active and active.expires_at < deadline.expires_at else deadline
    token = _READ_DEADLINE.set(effective)
    try:
        yield effective
    finally:
        _READ_DEADLINE.reset(token)


_P = ParamSpec('_P')
_T = TypeVar('_T')


def bounded_read_attempt(fn: Callable[_P, _T]) -> Callable[_P, _T]:
    """Start the deadline before a synchronous operation acquires parent snapshots."""

    @wraps(fn)
    def read(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        with use_read_deadline(ReadDeadline.start()):
            return fn(*args, **kwargs)

    return read


def _blob(value, *, atomic=False):
    if isinstance(value, bytes) and 0 < len(value) <= (MAX_ATOMIC_BYTES if atomic else MAX_PART_BYTES):
        return value
    if isinstance(value, str) and 0 < len(value) < MAX_PART_BYTES and value.isascii():
        return value
    raise InvalidMultipartTranscript('invalid encoded multipart transcript part')


def part_id(blob):
    value = _blob(blob, atomic=True)
    return sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def _body_aad(uid: str, cid: str) -> bytes:
    return json.dumps([FORMAT, ENCRYPTED_BODY_CODEC, uid, cid], separators=(',', ':')).encode()


def _seal_part(secret: bytes, aad: bytes, encoded: bytes) -> bytes:
    nonce = urandom(_NONCE_BYTES)
    return nonce + AESGCM(secret).encrypt(nonce, zlib.compress(encoded), aad)


def _open_part(uid: str, cid: str, value: str | bytes) -> bytes:
    from utils.encryption import derive_key

    if not isinstance(value, bytes) or len(value) < _MIN_ENCRYPTED_BODY_BYTES:
        raise InvalidMultipartTranscript('invalid encrypted multipart body')
    try:
        return AESGCM(derive_key(uid)).decrypt(value[:_NONCE_BYTES], value[_NONCE_BYTES:], _body_aad(uid, cid))
    except InvalidTag:
        raise InvalidMultipartTranscript('multipart transcript decryption failed') from None


def _decode_part(uid, cid, codec, blob, limit):
    from utils.encryption import decrypt

    value = _blob(blob, atomic=codec == ENCRYPTED_BODY_CODEC)
    if codec == ENCRYPTED_BODY_CODEC:
        value = _open_part(uid, cid, value)
    elif isinstance(value, str):
        plaintext = decrypt(value, uid)
        if plaintext == value:
            raise InvalidMultipartTranscript('multipart transcript decryption failed')
        value = bytes.fromhex(plaintext)
    inflater = zlib.decompressobj()
    decoded = inflater.decompress(value, limit + 1)
    if len(decoded) > limit or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise InvalidMultipartTranscript('multipart transcript exceeds its decoded budget')
    segments = json.loads(decoded)
    if not isinstance(segments, list) or any(not isinstance(segment, dict) for segment in segments):
        raise InvalidMultipartTranscript('invalid multipart transcript turns')
    if len(blob) > MAX_PART_BYTES and len(segments) != 1:
        raise InvalidMultipartTranscript('oversized multipart body must be one turn')
    return segments, len(decoded)


def is_multipart(value):
    return isinstance(value, Mapping) and value.get('format') == FORMAT


@dataclass(frozen=True)
class Manifest:
    conversation_id: str
    parts: tuple[str, ...]
    tail: str | bytes
    decoded_sizes: tuple[int, ...]
    body_codec: str | None = None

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
        sizes = value.get('decoded_sizes')
        if sizes is None:
            sizes = [MAX_DECODED_PART_BYTES] * (len(parts) + 1)
        if (
            not isinstance(sizes, list)
            or len(sizes) != len(parts) + 1
            or any(type(size) is not int or not 0 < size <= MAX_DECODED_PART_BYTES for size in sizes)
        ):
            raise InvalidMultipartTranscript('invalid multipart transcript size index')
        tail = _blob(value.get('tail'))
        codec = value.get('body_codec')
        if codec is not None and (
            codec != ENCRYPTED_BODY_CODEC or not isinstance(tail, bytes) or len(tail) < _MIN_ENCRYPTED_BODY_BYTES
        ):
            raise InvalidMultipartTranscript('invalid multipart transcript body codec')
        return cls(cid, tuple(parts), tail, tuple(sizes), codec)

    def uses_encrypted_codec(self) -> bool:
        return self.body_codec == ENCRYPTED_BODY_CODEC

    def paging_revision(self, *, enhanced, compressed, correction_digest):
        # The tail type affects decoding independently of its bytes.
        identity = [
            'omi-mcp-multipart-paging-v2',
            FORMAT,
            self.conversation_id,
            self.parts,
            'ciphertext' if isinstance(self.tail, str) else 'bytes',
            part_id(self.tail),
            self.decoded_sizes,
            enhanced,
            compressed,
            correction_digest,
        ]
        if self.body_codec is not None:
            identity.append(self.body_codec)
        return sha256(json.dumps(identity, separators=(',', ':')).encode()).hexdigest()

    def decode(self, uid):
        deadline = current_read_deadline() or ReadDeadline.start()
        remaining = MAX_DECODED_TRANSCRIPT_BYTES
        for blob, size in zip(self.load_encoded(uid, deadline=deadline), self.decoded_sizes, strict=True):
            deadline.remaining()
            segments, decoded_bytes = _decode_part(
                uid, self.conversation_id, self.body_codec, blob, min(remaining, size)
            )
            remaining -= decoded_bytes
            deadline.remaining()
            yield segments

    def load_encoded(self, uid, *, firestore_client=None, deadline=None):
        blobs = self.load_parts(uid, self.parts, firestore_client=firestore_client, deadline=deadline)
        return [*(blobs[key] for key in self.parts), self.tail]

    def load_parts(self, uid, keys, *, firestore_client=None, deadline=None):
        deadline = deadline or current_read_deadline() or ReadDeadline.start()
        deadline.remaining()
        if not keys:
            return {}
        if not set(keys) <= set(self.parts):
            raise InvalidMultipartTranscript('multipart transcript contains an unknown part')
        client = firestore_client or get_data_plane_firestore_client()
        card = client.collection('users').document(uid).collection('conversations').document(self.conversation_id)
        parts = card.collection(COLLECTION)
        references = [parts.document(key) for key in keys]
        timeout = deadline.remaining()
        budget = _DOCUMENT_BUDGET.get()
        budget_timeout = None
        if budget is not None:
            if len(references) > budget.remaining_documents:
                budget.mark_exhausted('documents')
                raise ListReadBudgetExhausted('documents')
            budget_timeout = budget.rpc_timeout()
            # Reserve the full request, including misses and responses we cannot decode.
            budget.charge(len(references))
            timeout = min(timeout, budget_timeout)
        try:
            return self._load_part_snapshots(client, references, keys, deadline, timeout)
        except DeadlineExceeded as error:
            if budget is not None and budget_timeout == timeout:
                budget.mark_exhausted('deadline')
                raise ListReadBudgetExhausted('deadline') from error
            raise

    def _load_part_snapshots(self, client, references, keys, deadline, timeout):
        blobs = {}
        snapshots = client.get_all(references, timeout=timeout, retry=None)
        for snapshot in snapshots:
            deadline.remaining()
            if not snapshot.exists or snapshot.id not in keys:
                raise InvalidMultipartTranscript('multipart transcript part unavailable')
            blob = _blob((snapshot.to_dict() or {}).get('blob'), atomic=self.uses_encrypted_codec())
            if self.uses_encrypted_codec() and (not isinstance(blob, bytes) or len(blob) < _MIN_ENCRYPTED_BODY_BYTES):
                raise InvalidMultipartTranscript('multipart transcript part does not match its encrypted codec')
            if part_id(blob) != snapshot.id:
                raise InvalidMultipartTranscript('multipart transcript part integrity failed')
            blobs[snapshot.id] = blob
        deadline.remaining()
        if len(blobs) != len(keys):
            raise InvalidMultipartTranscript('multipart transcript part unavailable')
        return blobs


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
EVIDENCE_OVERFLOW = '_v3_multipart_evidence_overflow'
DOCUMENT_OVERFLOW = '_v3_multipart_document_overflow'
INLINE_TARGET = 768 * 1024
_SEGMENTS_PER_PART = 96


def has_recurring_links(row):
    return any(
        isinstance(segment, dict) and 'recurring_voice_id' in segment
        for segment in row.get('transcript_segments') or []
    )


def closed_private(row):
    """The closed pilot requires both ends of the claim to remain eligible."""
    return (
        row.get('status') == 'completed'
        and row.get('visibility', 'private') == 'private'
        and row.get('data_protection_level') != 'private'
        and not multipart_backfill_bound(row)
        and not is_pre_pairing_quarantined(row)
        and not any(
            row.get(k)
            for k in (
                'home_hidden',
                'v3_audio_purge_pending',
                'record_audio_removal_pending',
                'pre_pairing_quarantine_hold',
                'deleted_spans',
                'deleted_at',
                'v3_unlocked',
                'is_locked',
                'deleted',
                'discarded',
                'sync_merged_into',
                '_v3_absorbed',
            )
        )
    )


def closed_card(row):
    return row.get('v3_derived') is True and not row.get('recording') and closed_private(row)


def should_partition(row, prior, encoded):
    inline = encoded.get('transcript_segments')
    return bool(
        row.get('transcript_segments')
        and isinstance(inline, (str, bytes))
        and (
            is_multipart((prior or {}).get(PRIOR_FIELD))
            or (
                (len(inline) > INLINE_TARGET or row.get(EVIDENCE_OVERFLOW) or row.get(DOCUMENT_OVERFLOW))
                and not has_recurring_links(row)
            )
        )
    )


def _storage_segments(segments):
    from config import speaker_match_scores as match_scores
    from utils.agent_capabilities.transcripts import originals
    from utils.conversations.transcript_hash import canonicalize_transcript_segments_for_storage

    if not isinstance(segments, list) or any(not isinstance(segment, dict) for segment in segments):
        raise InvalidMultipartTranscript('multipart conversion requires supported transcript evidence')
    segments = deepcopy(segments)
    if any('original_text' in segment for segment in segments):
        segments = originals(segments)
    for segment in segments:
        segment.pop(match_scores.FIELD, None)
        # Recurring voice pointers are revocable. Existing multipart rows may
        # take more speech, but these optional pointers only persist inline.
        segment.pop('recurring_voice_id', None)
    return canonicalize_transcript_segments_for_storage(segments)


def _protect_part(uid, batch):
    from utils.conversations import speaker_grouping_storage

    protected = deepcopy(batch)
    speaker_grouping_storage.protect_segments(protected, uid)
    verified = deepcopy(protected)
    if not speaker_grouping_storage.reveal_segments(verified, uid, report_rejection=False) or any(
        before.get('provider_speaker') and before['provider_speaker'] != after.get('provider_speaker')
        for before, after in zip(batch, verified, strict=True)
    ):
        return None
    for segment in verified:
        segment.pop(speaker_grouping_storage.FIELD, None)
    return protected, verified


def _fingerprint(secret, level, verified):
    plain = json.dumps([level, verified], sort_keys=True, separators=(',', ':')).encode()
    return digest(secret, plain, 'sha256').hex()


def _by_starts(segments, starts):
    groups = [[] for _ in range(max(1, len(starts)))]
    cuts = starts[1:]
    for segment in segments:
        groups[bisect_right(cuts, segment['start'])].append(segment)
    return groups


def hydrate_replay(uid, raw, level, segments):
    """Reuse verified source segments and hydrate only the unmatched stored parts."""
    from utils.conversations.speaker_grouping_storage import MultipartSegments
    from utils.encryption import derive_key

    deadline = current_read_deadline() or ReadDeadline.start()
    deadline.remaining()
    manifest = Manifest.parse(raw)
    starts = raw.get('starts')
    receipts = raw.get('fingerprints')
    tail_receipt = raw.get('tail_fingerprint')
    if (
        not isinstance(starts, list)
        or len(starts) != len(manifest.parts) + 1
        or any(type(start) not in (float, int) or not math.isfinite(start) for start in starts)
        or any(left >= right for left, right in zip(starts, starts[1:]))
        or not isinstance(receipts, list)
        or len(receipts) != len(manifest.parts)
        or any(not isinstance(value, str) or _DIGEST.fullmatch(value) is None for value in [*receipts, tail_receipt])
        or not isinstance(raw.get('decoded_sizes'), list)
        or sum(manifest.decoded_sizes) > MAX_DECODED_TRANSCRIPT_BYTES
        or len(segments) > (MAX_PARTS + 1) * _SEGMENTS_PER_PART
    ):
        return None
    secret = derive_key(uid)
    fingerprint_domain = ENCRYPTED_BODY_CODEC if manifest.uses_encrypted_codec() else level
    rebuilt = []
    for group, start, expected in zip(
        _by_starts(_storage_segments(segments), starts), starts, [*receipts, tail_receipt]
    ):
        evidence = (
            _protect_part(uid, group) if 0 < len(group) <= _SEGMENTS_PER_PART and group[0]['start'] == start else None
        )
        rebuilt.append(
            evidence[0]
            if evidence is not None and compare_digest(_fingerprint(secret, fingerprint_domain, evidence[1]), expected)
            else None
        )
    missing = [key for key, part in zip(manifest.parts, rebuilt) if part is None]
    blobs = manifest.load_parts(uid, missing, deadline=deadline)
    resolved = MultipartSegments(
        (
            part
            if part is not None
            else _decode_part(
                uid, manifest.conversation_id, manifest.body_codec, manifest.tail if key is None else blobs[key], size
            )[0]
        )
        for part, key, size in zip(rebuilt, [*manifest.parts, None], manifest.decoded_sizes, strict=True)
    )
    deadline.remaining()
    return resolved


class PreparedMultipartWrite(TypedDict):
    manifest: dict[str, Any]
    writes: dict[str, str | bytes]


def prepare_write(uid, row, prior, encoded, *, prepared=False) -> PreparedMultipartWrite | None:
    """Plan all part mutations before opening a Firestore transaction."""
    from utils.encryption import derive_key

    old = prior.get(PRIOR_FIELD, prior.get('transcript_segments'))
    if not prepared and not should_partition(row, prior, encoded):
        return None

    segments = row['transcript_segments'] if prepared else _storage_segments(row.get('transcript_segments'))
    level = row.get('data_protection_level') or 'standard'
    if level not in {'standard', 'enhanced'}:
        raise InvalidMultipartTranscript('unsupported multipart transcript protection')

    old_parts = {}
    old_starts = []
    previous = Manifest.parse(old) if is_multipart(old) else None
    if previous is not None:
        if previous.conversation_id != row['id']:
            raise InvalidMultipartTranscript('multipart transcript conversation changed')
        fingerprints = old.get('fingerprints')
        if (
            previous.uses_encrypted_codec()
            and isinstance(fingerprints, list)
            and all(isinstance(item, str) for item in fingerprints)
        ):
            old_parts = dict(zip(fingerprints, zip(previous.parts, previous.decoded_sizes)))
        starts = old.get('starts')
        if (
            isinstance(starts, list)
            and len(starts) == len(previous.parts) + 1
            and all(isinstance(start, (float, int)) for start in starts)
            and starts == sorted(starts)
        ):
            old_starts = starts

    writes: dict[str, str | bytes] = {}
    fingerprints = []
    keys = []
    decoded_sizes = []
    secret = derive_key(uid)
    aad = _body_aad(uid, row['id'])

    expanded = conversation_headroom_enabled()

    def partition(batch):
        # A promotion already carries the protected sidecars. Never reveal, strip or re-protect them.
        evidence = (batch, batch) if prepared else _protect_part(uid, batch)
        if evidence is not None:
            protected, verified = evidence
            serialized = json.dumps(protected).encode()
            decoded_size = len(serialized)
            if decoded_size <= MAX_DECODED_PART_BYTES:
                blob = _seal_part(secret, aad, serialized)
                if len(blob) <= MAX_PART_BYTES or (expanded and len(batch) == 1 and len(blob) <= MAX_ATOMIC_BYTES):
                    yield _fingerprint(secret, ENCRYPTED_BODY_CODEC, verified), blob, batch[0]['start'], decoded_size
                    return
        if len(batch) == 1:
            raise InvalidMultipartTranscript(
                'an atomic transcript segment or its speaker evidence exceeds its part budget'
            )
        middle = len(batch) // 2
        yield from partition(batch[:middle])
        yield from partition(batch[middle:])

    # Preserve the boundaries of independently encoded older parts.
    groups = _by_starts(segments, old_starts)
    parts = [
        item
        for group in groups
        for offset in range(0, len(group), _SEGMENTS_PER_PART)
        for item in partition(group[offset : offset + _SEGMENTS_PER_PART])
    ]
    # Keep a large atomic turn intact in a child. An authenticated empty tail
    # leaves room for Notes and claims without inventing a second logical turn.
    if parts and expanded and (prepared or len(parts[-1][1]) > MAX_PART_BYTES or (len(parts) == 1 and not previous)):
        parts.append((_fingerprint(secret, ENCRYPTED_BODY_CODEC, []), _seal_part(secret, aad, b'[]'), parts[-1][2], 2))
    if len(parts) == 1 and previous is not None:
        # A correction may shrink the transcript. Prior immutable parts stay
        # under this card for its eventual fenced erasure.
        return None
    if not 2 <= len(parts) <= MAX_PARTS + 1:
        raise InvalidMultipartTranscript('multipart transcript exceeds its routing budget')
    fingerprint, tail, tail_start, tail_size = parts.pop()
    if previous is not None and previous.uses_encrypted_codec() and old.get('tail_fingerprint') == fingerprint:
        tail = _blob(old.get('tail'))
        tail_size = previous.decoded_sizes[-1]
    for logical_hash, blob, _, size in parts:
        if logical_hash in old_parts:
            key, size = old_parts[logical_hash]
        else:
            key = part_id(blob)
            writes[key] = blob
        keys.append(key)
        fingerprints.append(logical_hash)
        decoded_sizes.append(size)
    decoded_sizes.append(tail_size)
    if sum(decoded_sizes) > MAX_DECODED_TRANSCRIPT_BYTES:
        raise InvalidMultipartTranscript('multipart transcript exceeds its decoded budget')
    manifest = {
        'format': FORMAT,
        'body_codec': ENCRYPTED_BODY_CODEC,
        'conversation_id': row['id'],
        'parts': keys,
        'tail': tail,
        'fingerprints': fingerprints,
        'starts': [*(start for _, _, start, _ in parts), tail_start],
        'decoded_sizes': decoded_sizes,
        'tail_fingerprint': fingerprint,
    }
    Manifest.parse(manifest)
    return {'manifest': manifest, 'writes': writes}
