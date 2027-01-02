"""Private-cloud audio backing for partial merge survivors (#4769).

When merge dedupe drops some lines but keeps others, full-WAV upload would
reintroduce duplicate private-cloud audio for the dropped ranges. Slice PCM to
each survivor's chunk-relative [start, end] so newly-appended lines keep
``segment present ⇒ chunk present`` without re-uploading already-represented audio.
"""

from __future__ import annotations

import io
import logging
from typing import Any, Optional, Callable

from prometheus_client import Counter

from config.refactor_modes import partial_playback_conflict_skip_enabled
from utils.sync.assignment_errors import SyncAudioWriterUnavailable

logger = logging.getLogger(__name__)

_PCM16_16K_BYTES_PER_SEC = 16000 * 2

PARTIAL_CHUNK_CONFLICTS = Counter(
    'omi_batch_pipeline_playback_chunk_conflicts_total',
    'Partial playback chunks around a conflict: conflict kept the stored bytes, stored_after was still written, '
    'skipped was given up because of it',
    ['outcome'],
)
for _outcome in ('conflict', 'stored_after', 'skipped'):
    PARTIAL_CHUNK_CONFLICTS.labels(_outcome).inc(0)


def retry_owed(retry_on: Optional[Callable[[BaseException], bool]], error: BaseException) -> bool:
    """Whether a strict caller retries this store failure: the error, the infrastructure error it wraps
    (``__cause__``), or the last attempt an exhausted SDK retry carries (``RetryError.cause``). Callers that
    later decide whether to keep retrying must use this same test."""
    if retry_on is None:
        return False
    links = (error, error.__cause__, getattr(error, 'cause', None))
    return any(isinstance(link, BaseException) and retry_on(link) for link in links)


class StoreRetryable(ConnectionError):
    """A store failure retryable only through its cause chain, re-raised as a transient type so the
    projection walk's head rule, the async bound and phase logs all classify it as retryable."""


def _raise_retryable(retry_on: Callable[[BaseException], bool], error: BaseException) -> None:
    if retry_on(error):
        raise error
    raise StoreRetryable(type(error).__name__) from error


def _strict(retry_on: Optional[Callable[[BaseException], bool]]) -> dict[str, Any]:
    """A strict caller's uploads never overwrite a differing chunk and surface verification-read failures."""
    return {'strict': True} if retry_on is not None else {}


def pcm16_16k_slice(pcm: bytes, start_s: float, end_s: float) -> bytes:
    """Return a sample-aligned PCM16 mono 16 kHz slice for [start_s, end_s)."""
    start_b = max(0, int(float(start_s) * _PCM16_16K_BYTES_PER_SEC))
    end_b = max(start_b, int(float(end_s) * _PCM16_16K_BYTES_PER_SEC))
    start_b -= start_b % 2
    end_b -= end_b % 2
    end_b = min(end_b, len(pcm))
    return pcm[start_b:end_b]


def _wav_bytes_to_pcm16_16k(audio_bytes: Optional[bytes]) -> Optional[bytes]:
    if not audio_bytes:
        return None
    from pydub import AudioSegment

    seg = AudioSegment.from_wav(io.BytesIO(audio_bytes))
    seg = seg.set_frame_rate(16000).set_channels(1).set_sample_width(2)
    return seg.raw_data


def store_partial_merge_survivor_audio(
    *,
    uid: str,
    conversation_id: str,
    file_timestamp: float,
    audio_bytes: Optional[bytes],
    data_protection_level: Optional[str],
    survivors: list,
    playback_clock_offset: float = 0.0,
    retry_on: Optional[Callable[[BaseException], bool]] = None,
) -> None:
    """Upload one private-cloud chunk per survivor range. Writer failures always propagate for retry.

    Call only when some incoming lines were dropped and at least one survived.
    Survivors must still carry chunk-relative start/end and absolute timestamp
    (before conversation-relative rewrite). ``playback_clock_offset`` is the
    request-wide capture-skew offset; each survivor chunk persists its
    server-clock playback start beside its raw capture-clock key.
    """
    if not survivors or not audio_bytes:
        return
    try:
        from utils.other.storage import StoredChunkConflict, upload_audio_chunk

        pcm = _wav_bytes_to_pcm16_16k(audio_bytes)
        if not pcm:
            return
        conflicts = 0
        for index, segment in enumerate(survivors):
            slice_pcm = pcm16_16k_slice(pcm, float(segment['start']), float(segment['end']))
            if not slice_pcm:
                continue
            chunk_ts = float(segment.get('timestamp', float(file_timestamp) + float(segment['start'])))
            try:
                upload_audio_chunk(
                    slice_pcm,
                    uid,
                    conversation_id,
                    chunk_ts,
                    data_protection_level,
                    playback_start=chunk_ts - playback_clock_offset,
                    **_strict(retry_on),
                )
            except StoredChunkConflict:
                # The stored bytes stay. This says nothing about the recording's other chunks.
                PARTIAL_CHUNK_CONFLICTS.labels('conflict').inc()
                if not partial_playback_conflict_skip_enabled():
                    PARTIAL_CHUNK_CONFLICTS.labels('skipped').inc(len(survivors) - index - 1)
                    raise
                conflicts += 1
                continue
            if conflicts:
                PARTIAL_CHUNK_CONFLICTS.labels('stored_after').inc()
        if conflicts:
            logger.warning('event=partial_playback_conflict chunks=%d of=%d', conflicts, len(survivors))
        del pcm
    except SyncAudioWriterUnavailable:
        raise  # No acknowledgement while a survivor slice still needs its writer.
    except Exception as e:
        if retry_on is not None and retry_owed(retry_on, e):
            _raise_retryable(retry_on, e)
        logger.warning(
            f'sync: failed to store partial merge survivor audio for {conversation_id}@{file_timestamp}: {e}'
        )


def store_sync_audio_chunk(
    uid: str,
    conversation_id: str,
    timestamp: float,
    audio_bytes: Optional[bytes],
    data_protection_level: Optional[str],
    *,
    playback_start: Optional[float] = None,
    decode_audio: Callable[[Optional[bytes]], Optional[bytes]] | None = None,
    upload_audio: Callable[..., str] | None = None,
    retry_on: Optional[Callable[[BaseException], bool]] = None,
) -> None:
    """Legacy best-effort full chunk persistence with stable replay naming.

    ``retry_on`` (batch playback) re-raises the store failures it classifies as retryable and makes the
    upload strict. Writer failures also propagate to ordinary sync before acknowledgement.

    ``playback_start`` is the server-clock (skew-normalized) start persisted
    beside the chunk for playback wall math; the blob key keeps the raw
    capture-clock ``timestamp``.
    """
    try:
        if upload_audio is None:
            from utils.other.storage import upload_audio_chunk

            upload_audio = upload_audio_chunk
        pcm = (decode_audio or _wav_bytes_to_pcm16_16k)(audio_bytes)
        if not pcm:
            return
        upload_audio(
            pcm,
            uid,
            conversation_id,
            float(timestamp),
            data_protection_level,
            playback_start=playback_start,
            **_strict(retry_on),
        )
    except SyncAudioWriterUnavailable:
        raise
    except Exception as error:
        if retry_on is not None and retry_owed(retry_on, error):
            _raise_retryable(retry_on, error)
        logger.warning('sync: failed to store audio chunk for %s@%s: %s', conversation_id, timestamp, error)


def store_intake_audio(
    uid: str,
    timestamp: float,
    audio_bytes: Optional[bytes],
    data_protection_level: str,
    survivors: list,
    transcript_segment_count: int,
    private_cloud_sync_enabled: bool,
    conversation_id: str,
    *,
    playback_start: Optional[float] = None,
    playback_clock_offset: float = 0.0,
    store_full: Callable[..., None] | None = None,
    store_partial: Callable[..., None] | None = None,
    retry_on: Optional[Callable[[BaseException], bool]] = None,
) -> None:
    """One shared legacy/batch full-vs-partial retained-audio policy.

    The playback timing pair follows the retained audio: the full chunk gets
    the caller's normalized ``playback_start``; survivor slices normalize
    their own chunk timestamps against ``playback_clock_offset``.
    Both stores propagate writer failures even when the legacy caller omits ``retry_on``.
    """
    strict: dict[str, Any] = {'retry_on': retry_on} if retry_on is not None else {}
    if private_cloud_sync_enabled and survivors:
        if len(survivors) == transcript_segment_count:
            (store_full or store_sync_audio_chunk)(
                uid,
                conversation_id,
                timestamp,
                audio_bytes,
                data_protection_level,
                playback_start=playback_start,
                **strict,
            )
        else:
            (store_partial or store_partial_merge_survivor_audio)(
                uid=uid,
                conversation_id=conversation_id,
                file_timestamp=timestamp,
                audio_bytes=audio_bytes,
                data_protection_level=data_protection_level,
                survivors=survivors,
                playback_clock_offset=playback_clock_offset,
                **strict,
            )
