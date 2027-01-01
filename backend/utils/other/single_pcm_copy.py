"""One stored PCM copy for a window whose original Listen has already committed.

Listen names the spans its committed originals cover in the payload of an
ordinary heartbeat frame, which every older Pusher ignores. Pusher then writes a
covered window straight to its final ``chunks/`` object instead of a custody
pack, a manifest and a second upload of the same samples. The confirmation only
permits skipping the pack: the chunk itself must commit before the window is
released. docs/runbooks/audio-durable-outbox.md owns the contract.
"""

import hashlib
import json
import logging
import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Iterable, Mapping, Optional

from google.api_core.exceptions import PreconditionFailed
from google.cloud.exceptions import NotFound
from prometheus_client import Counter

from database import conversation_tombstones, conversations as conversations_db, live_privacy_lease
from database.audio_timeline import span_blob_metadata
from config.audio_custody import single_pcm_copy
from utils import encryption
from utils.observability.fallback import record_fallback
from utils.observability.reasons import ReasonFamily, reason_label
from utils.other import audio_packs, storage
from utils.other.audio_chunk_replay import AudioChunkContentConflict
from utils.pusher_storage_budget import RetainedPcmWindow

logger = logging.getLogger(__name__)

# Listen closes an original after 60 s of audio, so a finished window can wait one
# whole pack plus its commit. A conversation switch closes the original at once.
CONFIRM_SECONDS = 75.0
SWITCH_CONFIRM_SECONDS = 10.0
SPAN_TOLERANCE_SECONDS = 0.002
MAX_SPANS = 256
MAX_CONVERSATIONS = 8


class SinglePcmOutcome(StrEnum):
    """How a finished window was stored. WAITING is never counted."""

    UNKNOWN = 'unknown'
    WAITING = 'waiting'
    SINGLE_COPY = 'single_copy'
    UNCONFIRMED_TIMEOUT = 'unconfirmed_timeout'
    UNCONFIRMED_BOUNDARY = 'unconfirmed_boundary'
    UNCONFIRMED_CAPACITY = 'unconfirmed_capacity'
    WRITE_FAILED = 'write_failed'
    OWNER_GONE = 'owner_gone'  # Deleted or merged away; the pack path keeps or refuses it as before.


WAITING = SinglePcmOutcome.WAITING
SINGLE_COPY = SinglePcmOutcome.SINGLE_COPY
UNCONFIRMED_TIMEOUT = SinglePcmOutcome.UNCONFIRMED_TIMEOUT
UNCONFIRMED_BOUNDARY = SinglePcmOutcome.UNCONFIRMED_BOUNDARY
UNCONFIRMED_CAPACITY = SinglePcmOutcome.UNCONFIRMED_CAPACITY
WRITE_FAILED = SinglePcmOutcome.WRITE_FAILED
OWNER_GONE = SinglePcmOutcome.OWNER_GONE
SINGLE_PCM_WINDOWS = Counter(
    'omi_pusher_single_pcm_windows_total',
    'Committed PCM windows of sessions with original confirmations, by storage outcome',
    ['outcome'],
)
for _outcome in (
    SINGLE_COPY,
    UNCONFIRMED_TIMEOUT,
    UNCONFIRMED_BOUNDARY,
    UNCONFIRMED_CAPACITY,
    WRITE_FAILED,
    OWNER_GONE,
):
    SINGLE_PCM_WINDOWS.labels(outcome=reason_label(ReasonFamily.PUSHER_PCM, _outcome, SinglePcmOutcome))
# Outcomes that degrade an eligible window; a boundary or a missing owner is ordinary.
FALLBACK_REASONS: dict[str, str] = {
    UNCONFIRMED_TIMEOUT: 'timeout',
    UNCONFIRMED_CAPACITY: 'capacity_full',
    WRITE_FAILED: 'other',
}


@dataclass(frozen=True)
class StoredPcmChunk:
    """A window that already is its playback object; the drain only refreshes metadata."""

    conversation_id: str
    start: float
    samples: int
    sample_rate: int
    paths: tuple[str, ...]


def _merge(spans: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + SPAN_TOLERANCE_SECONDS:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def confirmation_payload(
    conversation_id: str, frames: Iterable[Mapping[str, Any]], sample_rate: int
) -> Optional[bytes]:
    """Spans of one committed original, or None when there is nothing worth confirming."""
    spans = _merge((f['start'], f['start'] + f['samples'] / sample_rate) for f in frames if f['samples'] > 0)
    if not conversation_id or not 0 < len(spans) <= MAX_SPANS:
        return None
    return json.dumps({'conversation_id': conversation_id, 'original_spans': spans}).encode()


class ConfirmedOriginals:
    """Bounded per-socket record of the spans Listen has confirmed."""

    def __init__(self) -> None:
        self._spans: OrderedDict[str, list[tuple[float, float]]] = OrderedDict()

    def add(self, payload: bytes) -> None:
        """An unusable confirmation proves nothing and never ends the socket."""
        if not payload:
            return
        try:
            message = json.loads(payload)
            conversation_id = message['conversation_id']
            spans = [(float(start), float(end)) for start, end in message['original_spans']]
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return
        if not isinstance(conversation_id, str) or not conversation_id or len(spans) > MAX_SPANS:
            return
        if not all(math.isfinite(start) and math.isfinite(end) and start < end for start, end in spans):
            return
        # Forgetting an old span only sends its window down the pack path.
        self._spans[conversation_id] = _merge([*self._spans.get(conversation_id, []), *spans])[-MAX_SPANS:]
        self._spans.move_to_end(conversation_id)
        while len(self._spans) > MAX_CONVERSATIONS:
            self._spans.popitem(last=False)

    def covers(self, conversation_id: Optional[str], frames: Iterable[Mapping[str, Any]], sample_rate: int) -> bool:
        """Every sample of every frame lies inside a committed original."""
        spans = self._spans.get(conversation_id or '')
        if not spans:
            return False
        return all(
            any(
                start - SPAN_TOLERANCE_SECONDS <= frame['start']
                and frame['start'] + frame['samples'] / sample_rate <= end + SPAN_TOLERANCE_SECONDS
                for start, end in spans
            )
            for frame in frames
        )


def originals_for(uid: str, original_confirmations: Optional[int]) -> Optional[ConfirmedOriginals]:
    """Only a listener that promised confirmations is ever waited for."""
    return ConfirmedOriginals() if original_confirmations == 1 and single_pcm_copy(uid) else None


def storage_outcome(
    originals: Optional[ConfirmedOriginals],
    window: RetainedPcmWindow,
    sample_rate: int,
    *,
    tail: bool,
    wait: bool,
    pressure: bool,
) -> Optional[str]:
    """How to store this window now; WAITING leaves it retained, None is a session without the feature."""
    if originals is None or not window.conversation_id:
        return None
    if not tail and originals.covers(window.conversation_id, window.frames, sample_rate):
        return SINGLE_COPY
    if tail or not wait:
        return UNCONFIRMED_BOUNDARY
    if pressure:
        return UNCONFIRMED_CAPACITY
    return UNCONFIRMED_TIMEOUT if time.monotonic() >= window.confirm_by else WAITING


def record_window(outcome: Optional[str]) -> None:
    """Count one committed window."""
    if outcome is None:
        return
    SINGLE_PCM_WINDOWS.labels(outcome=reason_label(ReasonFamily.PUSHER_PCM, outcome, SinglePcmOutcome)).inc()
    if outcome in FALLBACK_REASONS:
        record_fallback(
            component='pusher',
            from_mode='single_pcm_copy',
            to_mode='pcm_pack',
            reason=FALLBACK_REASONS[outcome],
            outcome='recovered',
            log=logger,
        )


def failed_outcome(error: Exception) -> str:
    """The chunk is create-only under a content-checked name, so even an unknown
    outcome is harmless: the caller stores the same bytes as a pack."""
    outcome = OWNER_GONE if isinstance(error, audio_packs.CaptureDeleted) else WRITE_FAILED
    logger.warning('event=single_pcm_copy outcome=%s exception_type=%s', outcome, type(error).__name__)
    return outcome


def _require_live_conversation(uid: str, conversation_id: str) -> None:
    owner = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=['deleted'])
    if owner is None or owner.get('deleted'):
        raise audio_packs.CaptureDeleted('audio chunk refused by missing conversation')


def _erase_if_deleted(uid: str, conversation_id: str, blob: Any) -> None:
    """A purge can list the prefix during the upload; erase exactly the generation written after it."""
    if not conversation_tombstones.is_deleted(uid, conversation_id):
        return
    if not blob.generation:
        blob.reload(timeout=10, retry=None)
    if not blob.generation:
        raise ValueError('deleted chunk cleanup requires its immutable generation')
    try:
        blob.delete(if_generation_match=int(blob.generation), timeout=10, retry=None)
    except NotFound:
        pass  # The concurrent purge already removed this generation.
    raise audio_packs.CaptureDeleted('audio chunk deleted during upload')


def _stored_pcm(blob: Any, uid: str, encrypted: bool) -> bytes:
    blob.reload(timeout=10, retry=None)
    data = blob.download_as_bytes(if_generation_match=int(blob.generation), timeout=10, retry=None)
    return encryption.decrypt_audio_file(data, uid) if encrypted else data


def commit_pcm_chunk(
    uid: str,
    pcm: bytes,
    conversation_id: str,
    start: float,
    sample_rate: int,
    protection_level: str,
) -> StoredPcmChunk:
    """Commit one window as its final, create-only playback object.

    Returns only when private storage holds every sample. Any doubt raises, and
    the caller stores the same bytes through the custody pack instead. The object
    always goes to the private bucket: it is no longer derived from a pack there.
    """
    if not pcm or len(pcm) % 2:
        raise ValueError('audio chunk is not sample-aligned')
    _require_live_conversation(uid, conversation_id)
    bucket = storage.get_private_cloud_sync_bucket()
    samples = len(pcm) // 2
    span = {'start': start, 'samples': samples, 'sample_rate': sample_rate}
    verified, paths = storage.reconcile_audio_chunk_prefix(
        uid, conversation_id, start, pcm, sample_rate, require_spans=True
    )
    # Only a chunk can stand in for a chunk: this window will have no pack of its own.
    if verified >= len(pcm) and all(path.startswith('chunks/') for path in paths):
        return StoredPcmChunk(conversation_id, start, samples, sample_rate, tuple(paths))
    if verified:
        raise ValueError('audio chunk is only partly committed')

    encrypted = protection_level == 'enhanced'
    path = f'chunks/{uid}/{conversation_id}/{start:.3f}.batch.{"enc" if encrypted else "bin"}'
    for name in storage.chunk_bucket_names(storage.private_cloud_sync_bucket)[1:]:
        if storage.chunk_source_bucket(name).blob(path).exists():
            raise AudioChunkContentConflict('audio chunk name is taken in another bucket')
    blob = bucket.blob(path)
    blob.metadata = {
        'record_sample_rate': str(sample_rate),
        **span_blob_metadata(span),
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
    }
    payload = encryption.encrypt_audio_chunk(pcm, uid) if encrypted else pcm
    with storage.owner_storage_write_gate(uid, bucket):
        # Before the write only: a live operation's socket lease may answer.
        with live_privacy_lease.before_write():
            deleted = conversation_tombstones.is_deleted(uid, conversation_id)
        if deleted:
            raise audio_packs.CaptureDeleted('audio chunk refused by conversation deletion intent')
        try:
            blob.upload_from_string(
                payload,
                content_type='application/octet-stream',
                if_generation_match=0,
                checksum='crc32c',
                timeout=10,
                retry=None,
            )
        except PreconditionFailed:
            if _stored_pcm(blob, uid, encrypted) != pcm:
                raise AudioChunkContentConflict('audio chunk content conflict') from None
        _erase_if_deleted(uid, conversation_id, blob)
    return StoredPcmChunk(conversation_id, start, samples, sample_rate, (path,))
