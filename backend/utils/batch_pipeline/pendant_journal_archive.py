"""Bounded immutable Opus packs and generation-pinned readback for the v1 journal.

Callers own the persistent intent and authority fence. A returned object is only
storage evidence. No function in this module emits a release receipt.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import struct
import time
from typing import Protocol

from google.api_core.exceptions import NotFound, PreconditionFailed

from utils.batch_pipeline.pendant_journal_wire import MAX_BODY, Extent, Source, manifest, valid_hex_id, verify
from utils.encryption import decrypt_audio_file, encrypt_audio_chunk

_KEY = re.compile('[0-9a-f]{64}')
_MARKER = b'omi.pendant.erased.v1'
_HEADER = b'omi.pendant.pack\x00\x01'


@dataclass(frozen=True)
class Intent:
    owner_key: str
    attempt: str

    def __post_init__(self):
        if not all(valid_hex_id(key) for key in (self.owner_key, self.attempt)):
            raise ValueError('invalid custody write intent')

    @property
    def path(self):
        return f'pendant-journal-v1/{self.owner_key}/{self.attempt}'


@dataclass(frozen=True)
class Original:
    intent: Intent
    bucket: str
    generation: int
    sha256: str

    def __post_init__(self):
        if not self.bucket or type(self.generation) is not int or self.generation <= 0:
            raise ValueError('invalid original generation')
        if not _KEY.fullmatch(self.sha256):
            raise ValueError('invalid original checksum')


def pack(source: Source, leaves: tuple[tuple[Extent, bytes], ...]) -> bytes:
    commitment = manifest(source, tuple(e for e, _ in leaves))
    size = len(_HEADER) + 32 + sum(4 + len(raw) for _, raw in leaves)
    if size > MAX_BODY:
        raise ValueError('journal pack too large')
    buf = bytearray(_HEADER + bytes.fromhex(commitment))
    for extent, raw in leaves:
        verify(source, extent, raw)
        buf.extend(struct.pack('>I', len(raw)))
        buf.extend(raw)
    return bytes(buf)


def unpack(source: Source, extents: tuple[Extent, ...], data: bytes) -> tuple[bytes, ...]:
    head = _HEADER + bytes.fromhex(manifest(source, extents))
    if len(data) > MAX_BODY or not data.startswith(head):
        raise ValueError('invalid pack identity')
    leaves = []
    pos = len(head)
    for extent in extents:
        if pos + 4 > len(data):
            raise ValueError('truncated pack')
        size = struct.unpack_from('>I', data, pos)[0]
        pos += 4
        raw = data[pos : pos + size]
        if len(raw) != size:
            raise ValueError('truncated leaf in pack')
        verify(source, extent, raw)
        leaves.append(raw)
        pos += size
    if pos != len(data):
        raise ValueError('unexpected bytes after last leaf')
    return tuple(leaves)


def _read(bucket, uid: str, original: Original) -> bytes:
    if original.bucket != bucket.name:
        raise ValueError('journal bucket mismatch')
    blob = bucket.blob(original.intent.path, generation=original.generation)
    # Never download an unbounded object on an ambiguous retry.
    blob.reload(if_generation_match=original.generation, retry=None, timeout=10)
    if blob.size is None or not 32 < blob.size <= MAX_BODY + 32:
        raise ValueError('invalid encrypted journal pack size')
    raw = blob.download_as_bytes(if_generation_match=original.generation, retry=None, timeout=10)
    if len(raw) != blob.size or int.from_bytes(raw[:4], 'big') != len(raw) - 4:
        raise ValueError('invalid encryption envelope')
    data = decrypt_audio_file(raw, uid)
    if hashlib.sha256(data).hexdigest() != original.sha256:
        raise ValueError('archived original differs')
    return data


def read_pack(bucket, uid: str, original: Original, source: Source, extents: tuple[Extent, ...]):
    return unpack(source, extents, _read(bucket, uid, original))


def store_pack(bucket, uid: str, intent: Intent, source: Source, leaves: tuple[tuple[Extent, bytes], ...]) -> Original:
    body = pack(source, leaves)
    digest = hashlib.sha256(body).hexdigest()
    blob = bucket.blob(intent.path)
    try:
        # Strict small-body bound keeps this on a single multipart conditional upload.
        blob.upload_from_string(encrypt_audio_chunk(body, uid), if_generation_match=0, retry=None, timeout=15)
    except PreconditionFailed:
        blob.reload(retry=None, timeout=10)
        prior = Original(intent, bucket.name, int(blob.generation or 0), digest)
        _read(bucket, uid, prior)  # a marker, missing generation or conflicting body cannot yield a receipt
        return prior
    return Original(intent, bucket.name, int(blob.generation or 0), digest)


def close_abandoned_upload(bucket, intent: Intent):
    """Prevent a late create without overwriting an original that won the race."""
    blob = bucket.blob(intent.path)
    try:
        blob.upload_from_string(_MARKER, if_generation_match=0, retry=None, timeout=10)
        kind = 'empty_sealed'
    except PreconditionFailed:
        blob.reload(retry=None, timeout=10)
        kind = 'retained_object'
        if (
            blob.size == len(_MARKER)
            and blob.download_as_bytes(if_generation_match=blob.generation, retry=None, timeout=10) == _MARKER
        ):
            kind = 'empty_sealed'
    generation = int(blob.generation or 0)
    if generation <= 0:
        raise ValueError('unconfirmed abandoned upload generation')
    return {'bucket': bucket.name, 'generation': generation, 'kind': kind}


class ObjectLocator(Protocol):
    @property
    def path(self) -> str: ...


class ErasureDeadlineReached(TimeoutError):
    """The caller's deadline passed before the next call was sent. Nothing is left in flight."""


def call_timeout(timeout, deadline):
    """One call's timeout within ``deadline`` (time.monotonic()); refuse to send once it has passed."""
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise ErasureDeadlineReached('erasure deadline reached before the next call')
    return min(timeout, left)


def fence_late_creation(bucket, intent: ObjectLocator, *, timeout=10, deadline=None):
    """Fence the exact locator before version enumeration. Never delete the live marker.

    A race returns PreconditionFailed to the durable erase owner. It retries this
    step before declaring any generation gone. No unconditional overwrite.
    """
    blob = bucket.blob(intent.path)
    try:
        blob.reload(retry=None, timeout=call_timeout(timeout, deadline))
        observed = int(blob.generation or 0)
        if observed <= 0:
            raise ValueError('missing erase generation')
        if blob.size == len(_MARKER):
            raw = blob.download_as_bytes(
                if_generation_match=observed, timeout=call_timeout(timeout, deadline), retry=None
            )
            if raw == _MARKER:
                return observed
    except NotFound:
        observed = 0
    blob.upload_from_string(_MARKER, if_generation_match=observed, retry=None, timeout=call_timeout(timeout, deadline))
    generation = int(blob.generation or 0)
    if generation <= 0:
        raise ValueError('missing marker generation')
    return generation


def _list_versions(bucket, path, *, limit, timeout, deadline):
    """Up to ``limit`` versions of ``path``, one page request at a time, each capped by ``deadline``.

    The SDK iterator fixes one timeout for every page it fetches; paging by token re-checks the
    deadline before each request instead.
    """
    found, token = [], None
    while len(found) < limit:
        page_kwargs = {'page_token': token} if token else {}
        listing = bucket.list_blobs(
            prefix=path,
            versions=True,
            max_results=limit - len(found),
            timeout=call_timeout(timeout, deadline),
            retry=None,
            **page_kwargs,
        )
        pages = getattr(listing, 'pages', None)
        if pages is None:  # local and fake buckets return the whole listing
            found.extend(listing)
            break
        found.extend(next(iter(pages), ()))
        token = getattr(listing, 'next_page_token', None)
        if not isinstance(token, str) or not token:
            break
    return found[:limit]


def erase_versions(bucket, intent: ObjectLocator, *, limit=16, timeout=10, deadline=None):
    """Erase obsolete versions after fencing late creation. Return False if another page is needed.

    Bucket soft-delete/versioning settings require separate operator qualification.
    Never infer a successful physical purge from this adapter on a soft-delete bucket.
    ``deadline`` (time.monotonic()) caps every call's timeout by the time left, stops before
    the next delete (returning False) and raises ErasureDeadlineReached before any other call
    once it has passed, so a caller bounds one remote unit's wall time. No call retries.
    """
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError('invalid erase page size')
    marker = fence_late_creation(bucket, intent, timeout=timeout, deadline=deadline)
    seen = 0
    for item in _list_versions(bucket, intent.path, limit=limit + 1, timeout=timeout, deadline=deadline):
        if item.name != intent.path:
            raise ValueError('unexpected object sharing the intent prefix')
        generation = int(item.generation or 0)
        if generation <= 0:
            raise ValueError('unversioned journal object')
        if generation != marker:
            if seen == limit or (deadline is not None and time.monotonic() >= deadline):
                return False
            seen += 1
            try:
                bucket.blob(intent.path, generation=generation).delete(
                    if_generation_match=generation, retry=None, timeout=call_timeout(timeout, deadline)
                )
            except NotFound:
                pass
    if seen:
        return False  # fresh bounded listing verifies the last page on retry
    live = bucket.blob(intent.path)
    live.reload(if_generation_match=marker, retry=None, timeout=call_timeout(timeout, deadline))
    return True
