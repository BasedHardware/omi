from __future__ import annotations

import io
import logging
import wave
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse, RedirectResponse
from pydub import AudioSegment

from config.repeat_work import playback_on_demand
from models.playback_spans import InvalidPackedSpans, unpack_audio_file
from config.playback_index import read_mode
from config.pusher_record import close_fast_path_enabled
from utils.sync.playback_index_demand import derive_on_open
from utils.other.gcs_read_reuse import ReadMemo
from utils.other.playback_identity import resolve_sources, validate_sources
from database import conversations as conversations_db
from utils.cloud_tasks import is_audio_merge_dispatch_enabled
from utils.executors import postprocess_executor, storage_executor, submit_with_context
from utils.other.storage import (
    _PRECACHE_FILE_SEM,  # type: ignore[reportPrivateUsage]  # internal semaphore, intentional cross-module use
    compute_audio_files_fingerprint,
    download_audio_chunks_and_merge,
    download_legacy_merged_wav,
    download_playback_artifact,
    enqueue_conversation_artifact_build,
    enqueue_conversation_audio_merge,
    get_conversation_playback_signed_url,
    get_conversation_playback_unavailable_fingerprint,
    get_merged_audio_signed_url,
    get_or_create_merged_audio,
    get_playback_artifact_signed_url,
    get_playback_failure_retry_epoch,
    is_playback_unavailable,
    list_audio_chunks,
)

logger = logging.getLogger(__name__)

AUDIO_SAMPLE_RATE = 16000
AUDIO_URLS_POLL_AFTER_MS = 3000
PCM_FIXED_LENGTH_LIMIT = 32 * 1024 * 1024
PCM_STREAM_CHUNK_SIZE = 256 * 1024


def _has_recording_pieces(conversation: dict[str, Any] | None) -> bool:
    # v3 rows carry a recording_pieces list (even empty); ordinary rows written through the
    # Conversation model carry recording_pieces: None and stay on the legacy path.
    return bool(conversation) and conversation.get('recording_pieces') is not None


def conversation_merge_fingerprint(conversation: dict[str, Any], *, demand: bool) -> str:
    if conversation.get('_v3_playback_fingerprint'):
        return conversation['_v3_playback_fingerprint']
    if demand:
        return compute_audio_files_fingerprint(
            conversation['audio_files'],
            origin=conversation.get('started_at') or conversation.get('created_at'),
            source_identity=True,
        )
    return compute_audio_files_fingerprint(conversation['audio_files'])


def pcm_to_wav(pcm_data: bytes, sample_rate: int = 16000, channels: int = 1, sample_width: int = 2) -> bytes:
    """Convert raw PCM data to WAV format."""
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, 'wb') as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm_data)
    return wav_buffer.getvalue()


def parse_range_header(range_header: str, file_size: int) -> tuple[int, int] | None:
    """
    Parse HTTP Range header and return (start, end) tuple.
    Returns None if the range is invalid.

    Example: "bytes=0-1023" -> (0, 1023)
    """
    if not range_header:
        return None

    try:
        # Parse "bytes=start-end" format
        if not range_header.startswith("bytes="):
            return None

        range_spec = range_header[6:]
        parts = range_spec.split("-")

        if len(parts) != 2:
            return None

        start_str, end_str = parts

        # Handle "bytes=start-" (from start to end of file)
        if start_str and not end_str:
            start = int(start_str)
            end = file_size - 1
        # Handle "bytes=-suffix" (last N bytes)
        elif not start_str and end_str:
            suffix_length = int(end_str)
            start = max(0, file_size - suffix_length)
            end = file_size - 1
        # Handle "bytes=start-end"
        else:
            start = int(start_str)
            end = int(end_str)

        # RFC 7233: start must be valid, end can exceed file size and gets clamped
        if start < 0 or start >= file_size or start > end:
            return None
        end = min(end, file_size - 1)
        return (start, end)
    except (ValueError, IndexError):
        return None


def precache_audio_file(
    uid: str,
    conversation_id: str,
    audio_file: dict[str, Any],
    fill_gaps: bool = True,
    caller: str = 'precache_endpoint',
) -> None:
    """Pre-cache a single audio file."""
    try:
        audio_file_id = audio_file.get('id')
        timestamps = audio_file.get('chunk_timestamps')
        if not audio_file_id or not timestamps:
            return

        get_or_create_merged_audio(
            uid=uid,
            conversation_id=conversation_id,
            audio_file_id=audio_file_id,
            timestamps=timestamps,
            pcm_to_wav_func=pcm_to_wav,
            fill_gaps=fill_gaps,
            sample_rate=AUDIO_SAMPLE_RATE,
            caller=caller,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error pre-caching audio file {audio_file.get('id')}: {e}")


def _run_parallel_precache(
    uid: str, conversation_id: str, audio_files: list[dict[str, Any]], caller: str, error_label: str
) -> None:
    futures: list[Any] = []
    for af in audio_files:
        _PRECACHE_FILE_SEM.acquire()
        try:
            f = submit_with_context(storage_executor, precache_audio_file, uid, conversation_id, af, caller=caller)
            f.add_done_callback(lambda _: _PRECACHE_FILE_SEM.release())
            futures.append(f)
        except Exception:
            _PRECACHE_FILE_SEM.release()
            raise
    for future in futures:
        try:
            future.result()
        except Exception as e:
            logger.error(f"Error in parallel {error_label}: {e}")


def _unpack_files(files: list[dict[str, Any]]) -> Iterator[dict[str, Any] | None]:
    for file in files:
        try:
            yield unpack_audio_file(file)
        except InvalidPackedSpans:
            yield None


def precache_audio_files(
    uid: str, conversation_id: str, audio_files: list[dict[str, Any]], *, playback_epoch: str | None = None
) -> dict[str, Any]:
    playable = [file for file in _unpack_files(audio_files) if file is not None]
    if audio_files and not playable:
        return {'status': 'unavailable', 'message': 'sound unavailable'}
    audio_files = playable
    if read_mode() != 'off':
        snapshot = conversations_db.get_conversation_raw_snapshot(
            uid, conversation_id, field_paths=['audio_files', 'recording_pieces', 'deleted']
        ) or {'audio_files': audio_files}
        derive_on_open(uid, conversation_id, snapshot, 'precache')
        audio_files = snapshot.get('audio_files') or audio_files
    if any(af.get('recording_id') for af in audio_files):
        from utils.conversations.v3.audio import resolve
        from database import conversations as conversations_db

        owner = conversations_db.get_conversation(uid, conversation_id)
        if not owner or owner.get('deleted') or owner.get('is_locked'):
            raise HTTPException(404, 'Conversation not found')
        count = 0
        for alias in audio_files:
            try:
                rid, original, recording = resolve(uid, owner, alias)
            except InvalidPackedSpans:
                continue
            count += 1
            precache_audio_files(
                uid,
                rid,
                [original],
                **(
                    {'playback_epoch': recording['playback_eager_epoch']}
                    if recording.get('playback_eager_epoch')
                    else {}
                ),
            )
        if not count:
            return {'status': 'unavailable', 'message': 'sound unavailable'}
        return {'status': 'started', 'audio_file_count': count}
    if not audio_files:
        return {"status": "no_audio", "message": "No audio files in conversation"}

    if is_audio_merge_dispatch_enabled():
        enqueue_conversation_audio_merge(
            uid,
            conversation_id,
            audio_files,
            caller='precache_endpoint',
            **({'playback_epoch': playback_epoch} if playback_epoch else {}),
        )
        return {"status": "started", "audio_file_count": len(audio_files)}

    # Start background parallel pre-caching with bounded concurrency (#7387)
    def _precache_all_parallel():
        logger.info(f"Pre-caching all {len(audio_files)} audio files for conversation {conversation_id} (parallel)")
        _run_parallel_precache(uid, conversation_id, audio_files, caller='precache_endpoint', error_label='precache')
        logger.info(f"Completed pre-cache for conversation {conversation_id}")

    submit_with_context(postprocess_executor, _precache_all_parallel)

    return {"status": "started", "audio_file_count": len(audio_files)}


def _conversation_audio_urls_entry(
    uid: str, conversation_id: str, audio_files: list[dict[str, Any]], conversation: dict[str, Any] | None
) -> dict[str, Any]:
    """Conversation-level artifact entry for /urls.

    Cached only when the doc stamp's fingerprint matches the current audio_files
    AND the blob is servable; a mismatch (late chunks) or an expired blob (30-day
    lifecycle) falls through to pending + re-enqueue under a fingerprint-named
    task, making staleness self-healing.
    """
    v3 = _has_recording_pieces(conversation)
    if v3:
        fingerprint = conversation_merge_fingerprint(conversation or {}, demand=True)
    elif playback_on_demand():
        fingerprint = compute_audio_files_fingerprint(
            audio_files, origin=(conversation or {}).get('started_at') or (conversation or {}).get('created_at')
        )
    else:
        fingerprint = compute_audio_files_fingerprint(audio_files)
    stamp = (conversation or {}).get('conversation_audio') or {}
    cached_fingerprint = fingerprint
    immutable = v3 or playback_on_demand()
    stamped = stamp.get('audio_files_fingerprint')
    if not immutable and isinstance(stamped, str) and len(stamped) == 64:
        source_fingerprint = compute_audio_files_fingerprint(
            audio_files,
            origin=(conversation or {}).get('started_at') or (conversation or {}).get('created_at'),
            source_identity=True,
        )
        if stamped == source_fingerprint:
            cached_fingerprint, immutable = source_fingerprint, True
    artifact_fingerprint = (conversation or {}).get('conversation_audio_artifact_fingerprint')
    current_artifact = (
        fingerprint
        if v3
        else (
            compute_audio_files_fingerprint(
                audio_files,
                origin=(conversation or {}).get('started_at') or (conversation or {}).get('created_at'),
                source_identity=True,
            )
            if artifact_fingerprint
            else None
        )
    )
    if stamped == cached_fingerprint and artifact_fingerprint == current_artifact:
        signed_url = get_conversation_playback_signed_url(
            uid,
            conversation_id,
            **(
                {
                    'fingerprint': (conversation or {}).get('conversation_audio_artifact_fingerprint')
                    or cached_fingerprint
                }
                if immutable or (conversation or {}).get('conversation_audio_artifact_fingerprint')
                else {}
            ),
        )
        if signed_url:
            return {
                "status": "cached",
                "signed_url": signed_url,
                "content_type": "audio/mpeg",
                "duration": stamp.get('duration'),
                "captured_duration": stamp.get('captured_duration'),
                "spans": stamp.get('spans', []),
            }
    retry_epoch = None
    if get_conversation_playback_unavailable_fingerprint(uid, conversation_id) == fingerprint:
        retry_epoch = get_playback_failure_retry_epoch(uid, conversation_id, fingerprint=fingerprint)
        if retry_epoch is None:
            return {"status": "unavailable", "signed_url": None, "spans": []}
    epoch = (conversation or {}).get('playback_eager_epoch') or (stamped if immutable else None)
    enqueue_conversation_artifact_build(
        uid,
        conversation_id,
        fingerprint,
        caller='sync_urls',
        **({'playback_epoch': epoch} if epoch else {}),
        **({'recovery_epoch': retry_epoch} if retry_epoch else {}),
    )
    return {"status": "pending", "signed_url": None, "spans": []}


def _get_audio_urls_via_artifacts(
    uid: str,
    conversation_id: str,
    audio_files: list[dict[str, Any]],
    conversation: dict[str, Any] | None = None,
    *,
    combined: bool = True,
) -> dict[str, Any]:
    """Artifact-backed /urls: a pure metadata read that never merges in-request.

    Cached = a playback MP3 artifact (or legacy unexpired WAV cache) exists.
    Everything else is reported pending and enqueued as an audio-merge task
    (named-task deduped); the app polls until cached.
    """
    result: list[dict[str, Any]] = []
    to_enqueue: list[dict[str, Any]] = []
    for af in audio_files:
        audio_file_id = af.get('id')
        if not audio_file_id:
            continue

        signed_url = get_playback_artifact_signed_url(uid, conversation_id, audio_file_id)
        content_type = 'audio/mpeg' if signed_url else None
        if not signed_url:
            signed_url = get_merged_audio_signed_url(uid, conversation_id, audio_file_id)
            content_type = 'audio/wav' if signed_url else None

        if signed_url:
            result.append(
                {
                    "id": audio_file_id,
                    "status": "cached",
                    "signed_url": signed_url,
                    "content_type": content_type,
                    "duration": af.get('duration', 0),
                }
            )
        elif is_playback_unavailable(uid, conversation_id, audio_file_id):
            retry_epoch = get_playback_failure_retry_epoch(uid, conversation_id, audio_file_id)
            result.append(
                {
                    "id": audio_file_id,
                    "status": "pending" if retry_epoch else "unavailable",
                    "signed_url": None,
                    "duration": af.get('duration', 0),
                }
            )
            if retry_epoch:
                to_enqueue.append({**af, '_playback_retry_epoch': retry_epoch})
        else:
            result.append(
                {
                    "id": audio_file_id,
                    "status": "pending",
                    "signed_url": None,
                    "duration": af.get('duration', 0),
                }
            )
            to_enqueue.append(af)

    if to_enqueue:
        epoch = (conversation or {}).get('playback_eager_epoch')
        enqueue_conversation_audio_merge(
            uid,
            conversation_id,
            to_enqueue,
            caller='sync_urls',
            **({'playback_epoch': epoch} if epoch else {}),
        )

    conversation_audio = (
        _conversation_audio_urls_entry(uid, conversation_id, audio_files, conversation)
        if combined
        else {'status': 'unavailable'}
    )

    return {
        "audio_files": result,
        "conversation_audio": conversation_audio,
        "poll_after_ms": (
            AUDIO_URLS_POLL_AFTER_MS if (to_enqueue or conversation_audio.get('status') == 'pending') else None
        ),
    }


def _get_audio_urls_inline(uid: str, conversation_id: str, audio_files: list[dict[str, Any]]) -> dict[str, Any]:
    result: list[dict[str, Any]] = []
    uncached_files: list[dict[str, Any]] = []
    first_uncached_handled = False

    for af in audio_files:
        audio_file_id = af.get('id')
        if not audio_file_id:
            continue

        signed_url = get_merged_audio_signed_url(uid, conversation_id, audio_file_id)

        if signed_url:
            result.append(
                {
                    "id": audio_file_id,
                    "status": "cached",
                    "signed_url": signed_url,
                    "duration": af.get('duration', 0),
                }
            )
        else:
            # First uncached file: cache synchronously for immediate playback
            if not first_uncached_handled:
                first_uncached_handled = True
                precache_audio_file(uid, conversation_id, af, caller='sync_urls_first')
                # Get signed URL after caching
                signed_url = get_merged_audio_signed_url(uid, conversation_id, audio_file_id)
                if signed_url:
                    result.append(
                        {
                            "id": audio_file_id,
                            "status": "cached",
                            "signed_url": signed_url,
                            "duration": af.get('duration', 0),
                        }
                    )
                else:
                    # Cache failed, return pending
                    result.append(
                        {
                            "id": audio_file_id,
                            "status": "pending",
                            "signed_url": None,
                            "duration": af.get('duration', 0),
                        }
                    )
            else:
                result.append(
                    {
                        "id": audio_file_id,
                        "status": "pending",
                        "signed_url": None,
                        "duration": af.get('duration', 0),
                    }
                )
                uncached_files.append(af)

    # Cache remaining files in background
    if uncached_files:

        def _cache_uncached_parallel():
            _run_parallel_precache(uid, conversation_id, uncached_files, caller='sync_urls_bg', error_label='cache')

        submit_with_context(postprocess_executor, _cache_uncached_parallel)

    return {"audio_files": result}


def get_audio_signed_urls(
    uid: str,
    conversation_id: str,
    audio_files: list[dict[str, Any]],
    conversation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if conversation is not None:
        derive_on_open(uid, conversation_id, conversation, 'urls')
        audio_files = conversation.get('audio_files') or audio_files
    if _has_recording_pieces(conversation) or any(af.get('recording_id') for af in audio_files):
        from utils.conversations.v3.audio import playback_snapshot
        from database import conversations as conversations_db

        owner = conversation or conversations_db.get_conversation(uid, conversation_id)
        if not owner or owner.get('deleted'):
            raise HTTPException(404, 'Conversation not found')
        owner = playback_snapshot(uid, owner)
        parts = owner['_v3_playback_parts']
        if any(part.get('damaged') for part in parts) or (
            not parts and any(f is None for f in _unpack_files(owner.get('audio_files') or []))
        ):
            # Only the window-trimmed artifact is safe on a card. Never sign the covering source file.
            usable = {(p['recording_id'], p['source']['id']) for p in parts if p.get('intervals')}
            entry = (
                _conversation_audio_urls_entry(uid, conversation_id, owner['audio_files'], owner)
                if usable
                else {'status': 'unavailable'}
            )
            result = []
            for af in owner.get('audio_files') or []:
                key = (af.get('recording_id') or conversation_id, af.get('recording_file_id') or af['id'])
                if key in usable and entry['status'] == 'cached':
                    continue  # The client plays the trimmed artifact once, using its own timeline.
                item = entry if key in usable else {}
                result.append(
                    {
                        'id': af['id'],
                        'status': item.get('status', 'unavailable'),
                        'signed_url': None,
                        'duration': af.get('duration', 0),
                    }
                )
            return {
                'audio_files': result,
                'conversation_audio': entry,
                'poll_after_ms': AUDIO_URLS_POLL_AFTER_MS if entry.get('status') == 'pending' else None,
            }
        entry = _conversation_audio_urls_entry(uid, conversation_id, owner.get('audio_files') or [], owner)
        return {
            'audio_files': (
                [
                    {'id': af['id'], 'status': entry['status'], 'signed_url': None, 'duration': af.get('duration', 0)}
                    for af in owner.get('audio_files') or []
                ]
                if entry['status'] != 'cached'
                else []
            ),
            'conversation_audio': entry,
            'poll_after_ms': AUDIO_URLS_POLL_AFTER_MS if entry['status'] == 'pending' else None,
        }
    if not audio_files:
        if read_mode() != 'off' and conversation:
            derive_on_open(uid, conversation_id, conversation, 'urls')
            audio_files = conversation.get('audio_files') or []
            if not audio_files:
                return {'audio_files': [], 'poll_after_ms': 5000}
        elif (
            close_fast_path_enabled()
            and conversation
            and conversation.get('record_lane_owner') in {'batch_live_v1', 'batch_sync_v1'}
        ):
            from concurrent.futures import TimeoutError
            from utils.sync.playback_metadata import refresh_on_open

            try:
                repaired = refresh_on_open(uid, conversation_id)
            except TimeoutError as pending:
                from utils.observability.fallback import record_fallback

                record_fallback(
                    component='audio_merge',
                    from_mode='playback_metadata',
                    to_mode='pending',
                    reason=getattr(pending, 'reason', 'timeout'),
                    outcome='degraded',
                )
                return {'audio_files': [], 'poll_after_ms': 5000}
            conversation = {**conversation, **repaired}
            audio_files = repaired.get('audio_files') or []
        if not audio_files:
            return {"audio_files": []}

    expanded = list(_unpack_files(audio_files))
    playable = [f for f in expanded if f is not None]
    damaged = len(playable) != len(audio_files)
    if not playable:
        result = {'audio_files': []}
    elif is_audio_merge_dispatch_enabled():
        result = _get_audio_urls_via_artifacts(uid, conversation_id, playable, conversation, combined=not damaged)
    else:
        result = _get_audio_urls_inline(uid, conversation_id, playable)
    if damaged:
        # Reinsert placeholders at their original positions, including for duplicate IDs.
        entries = iter(result['audio_files'])
        ordered = [
            (
                next(entries)
                if logical is not None
                else {'id': file['id'], 'status': 'unavailable', 'duration': file.get('duration', 0)}
            )
            for file, logical in zip(audio_files, expanded, strict=True)
            if file.get('id')
        ]
        result = {**result, 'audio_files': ordered, 'conversation_audio': {'status': 'unavailable'}}
    return result


def _get_artifact_download_payload(
    uid: str, conversation_id: str, audio_file_id: str, audio_file: dict[str, Any], *, playback_epoch: str | None = None
) -> tuple[bytes, str, str] | None:
    # Artifact-backed mode: serve only prebuilt audio, never merge in-request. On
    # miss, enqueue the merge task and tell the client to poll /urls.
    audio_data = download_playback_artifact(uid, conversation_id, audio_file_id)
    if audio_data is not None:
        return audio_data, "audio/mpeg", "mp3"

    # Direct blob download: get_or_create_merged_audio would fall through to a
    # full inline merge for cached blobs missing expires_at metadata, violating
    # the no-merge guarantee.
    legacy_data = None
    if get_merged_audio_signed_url(uid, conversation_id, audio_file_id):
        legacy_data = download_legacy_merged_wav(uid, conversation_id, audio_file_id)
    if legacy_data is not None:
        return legacy_data, "audio/wav", "wav"

    if is_playback_unavailable(uid, conversation_id, audio_file_id):
        retry_epoch = get_playback_failure_retry_epoch(uid, conversation_id, audio_file_id)
        if retry_epoch is None:
            raise HTTPException(status_code=404, detail="Audio is unavailable")
        audio_file = {**audio_file, '_playback_retry_epoch': retry_epoch}
    enqueue_conversation_audio_merge(
        uid,
        conversation_id,
        [audio_file],
        caller='sync_download',
        **({'playback_epoch': playback_epoch} if playback_epoch else {}),
    )
    return None


def _get_inline_download_payload(
    uid: str, conversation_id: str, audio_file_id: str, audio_file: dict[str, Any], format: str
) -> tuple[bytes, str, str]:
    if format == "wav":
        audio_data, _ = get_or_create_merged_audio(
            uid=uid,
            conversation_id=conversation_id,
            audio_file_id=audio_file_id,
            timestamps=audio_file['chunk_timestamps'],
            pcm_to_wav_func=pcm_to_wav,
            fill_gaps=True,
            sample_rate=AUDIO_SAMPLE_RATE,
            caller='sync_download',
        )
        return audio_data, "audio/wav", "wav"

    audio_data = download_audio_chunks_and_merge(
        uid, conversation_id, audio_file['chunk_timestamps'], fill_gaps=True, sample_rate=AUDIO_SAMPLE_RATE
    )
    return audio_data, "application/octet-stream", "pcm"


async def _iter_pcm_chunks(audio_data: bytes, start: int, stop: int) -> AsyncIterator[bytes]:
    for offset in range(start, stop, PCM_STREAM_CHUNK_SIZE):
        yield audio_data[offset : min(offset + PCM_STREAM_CHUNK_SIZE, stop)]


def _stream_audio_response(
    audio_data: bytes,
    content_type: str,
    extension: str,
    conversation_id: str,
    audio_file_id: str,
    range_header: str | None,
) -> Response:
    # Create descriptive filename
    filename = f"conversation_{conversation_id}_audio_{audio_file_id}.{extension}"
    file_size = len(audio_data)

    headers = {
        "Content-Disposition": f"attachment; filename={filename}",
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
    }

    start, stop = 0, file_size
    status_code = 200
    if range_header:
        # Parse the range request
        range_tuple = parse_range_header(range_header, file_size)

        if range_tuple is None:
            return Response(
                status_code=416,
                headers={
                    "Content-Range": f"bytes */{file_size}",
                    **headers,
                },
            )

        start, end = range_tuple
        stop = end + 1
        status_code = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    content_length = stop - start
    if extension == "pcm" and content_length > PCM_FIXED_LENGTH_LIMIT:
        # Without Content-Length, Uvicorn uses chunked HTTP/1 framing, which
        # bypasses Cloud Run's fixed-length response limit.
        body = _iter_pcm_chunks(audio_data, start, stop)
    else:
        headers["Content-Length"] = str(content_length)
        body = io.BytesIO(audio_data[start:stop])
    return StreamingResponse(
        body,
        status_code=status_code,
        media_type=content_type,
        headers=headers,
    )


def original_audio_response(pcm: bytes, request: Request, audio_format: str) -> Response:
    wav = audio_format == 'wav'
    return _stream_audio_response(
        pcm_to_wav(pcm) if wav else pcm,
        'audio/wav' if wav else 'application/octet-stream',
        audio_format,
        'phone',
        'original',
        request.headers.get('range'),
    )


SIGNED_AUDIO_HOST = 'storage.googleapis.com'


def download_audio_file_response(
    uid: str,
    conversation_id: str,
    audio_file_id: str,
    audio_file: dict[str, Any],
    request: Request,
    format: str,
    *,
    playback_epoch: str | None = None,
) -> Response:
    try:
        audio_file = unpack_audio_file(audio_file)
    except InvalidPackedSpans:
        return JSONResponse(
            status_code=202, content={'status': 'unavailable', 'poll_after_ms': AUDIO_URLS_POLL_AFTER_MS}
        )
    if audio_file.get('recording_id'):
        from database import conversations as conversations_db

        owner = conversations_db.get_conversation(uid, conversation_id)
        if not owner or owner.get('deleted') or owner.get('is_locked'):
            raise HTTPException(404, 'Conversation not found')
        response = get_audio_signed_urls(uid, conversation_id, owner.get('audio_files') or [], owner)
        entry = response['conversation_audio']
        if entry['status'] == 'unavailable':
            entry = next((part for part in response['audio_files'] if part['id'] == audio_file_id), entry)
        if url := entry.get('signed_url'):
            # Redirect only to a Cloud Storage signed URL, never to a location from anywhere else.
            parts = urlsplit(url)
            if parts.scheme != 'https' or parts.hostname != SIGNED_AUDIO_HOST:
                raise HTTPException(502, 'Audio location unavailable')
            return RedirectResponse(url, status_code=307)
        return JSONResponse(
            status_code=202, content={'status': entry['status'], 'poll_after_ms': AUDIO_URLS_POLL_AFTER_MS}
        )
    try:
        if not audio_file.get('chunk_timestamps'):
            raise HTTPException(status_code=500, detail="Audio file has no chunk timestamps")

        if format == "wav" and is_audio_merge_dispatch_enabled():
            payload = _get_artifact_download_payload(
                uid,
                conversation_id,
                audio_file_id,
                audio_file,
                **({'playback_epoch': playback_epoch} if playback_epoch else {}),
            )
            if payload is None:
                return JSONResponse(
                    status_code=202,
                    content={"status": "pending", "poll_after_ms": AUDIO_URLS_POLL_AFTER_MS},
                )
            audio_data, content_type, extension = payload
        else:
            audio_data, content_type, extension = _get_inline_download_payload(
                uid, conversation_id, audio_file_id, audio_file, format
            )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Audio chunks not found in storage")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error downloading audio file: {e}")
        raise HTTPException(status_code=500, detail="Failed to download audio file")

    return _stream_audio_response(
        audio_data, content_type, extension, conversation_id, audio_file_id, request.headers.get("Range")
    )


def _merge_playback_sources(
    uid: str,
    conversation_id: str,
    timestamps: list[float],
    selected: list[dict[str, Any]] | None,
    *,
    raw_memo: ReadMemo | None = None,
) -> bytes:
    if selected is None:
        return download_audio_chunks_and_merge(
            uid, conversation_id, timestamps, fill_gaps=True, sample_rate=AUDIO_SAMPLE_RATE, raw_memo=raw_memo
        )
    return download_audio_chunks_and_merge(
        uid,
        conversation_id,
        [chunk['timestamp'] for chunk in selected],
        fill_gaps=True,
        sample_rate=AUDIO_SAMPLE_RATE,
        listed_chunks=selected,
        strict_sources=True,
        raw_memo=raw_memo,
    )


def build_playback_artifact(
    uid: str, conversation_id: str, timestamps: list[float], *, source_fingerprint: str | None = None
) -> bytes:
    """Merge chunks (download -> decrypt -> decode -> gap-fill) and encode MP3 ~48kbps mono."""
    source = [{'chunk_timestamps': timestamps, 'source_fingerprint': source_fingerprint}]
    selected = None
    raw_memo = ReadMemo()
    if source_fingerprint:
        selected = resolve_sources(
            source[0],
            list_audio_chunks(uid, conversation_id, source_identity=True, raw_memo=raw_memo, playback_sources=source),
        )
    pcm_data = _merge_playback_sources(uid, conversation_id, timestamps, selected, raw_memo=raw_memo)
    if source_fingerprint:
        validate_sources(source, list_audio_chunks(uid, conversation_id, source_identity=True, strict_refresh=True))
    if not pcm_data:
        return b''
    segment = AudioSegment(data=pcm_data, sample_width=2, frame_rate=AUDIO_SAMPLE_RATE, channels=1)
    del pcm_data
    buf = io.BytesIO()
    segment.export(buf, format='mp3', bitrate='48k')  # type: ignore[reportUnknownMemberType]  # pydub untyped
    return buf.getvalue()


# PCM16 mono at AUDIO_SAMPLE_RATE: 2 bytes per sample.
_PCM_BYTES_PER_SECOND = AUDIO_SAMPLE_RATE * 2


def build_conversation_playback_artifact(
    uid: str, conversation_id: str, audio_files: list[dict], started_at_ts: float, *, strict_sources: bool = False
) -> tuple[bytes, list[dict]]:
    """One dense CBR MP3 for the whole conversation + spans manifest.

    Captured audio only: intra-part gaps (<90s) stay silence-filled exactly as
    the per-part artifacts do (fill_gaps=True per part); the >90s inter-part
    gaps are collapsed by concatenation. Each part becomes one span with
    wall_offset relative to started_at_ts (TranscriptSegment.start basis).

    Audio-timeline v2 parts are one contiguous run by construction — grouping
    splits at any real gap or overlap larger than 1 ms, or 1 s in a long list
    (``join_near_groups``), which the merge fills or trims — so one span per part
    stays truthful; wall_offset and len keep the same projected chunk wall key
    the released clients' strict seek already uses.

    Parts whose chunks are all gone are skipped; raises FileNotFoundError only
    if nothing is buildable. Parts are processed sequentially to bound memory.
    """
    parts = sorted(
        [af for af in audio_files if af.get('id') and af.get('chunk_timestamps')],
        key=lambda af: (min(af['chunk_timestamps']), str(af['id'])),
    )
    verified = (strict_sources or playback_on_demand()) and any(af.get('source_fingerprint') for af in parts)
    resolved: list[list[dict[str, Any]] | None] = [None] * len(parts)
    raw_memo = ReadMemo()
    if verified:
        listing = list_audio_chunks(
            uid, conversation_id, source_identity=True, raw_memo=raw_memo, playback_sources=parts
        )
        resolved = [resolve_sources(af, listing) if af.get('source_fingerprint') else None for af in parts]
    pcm_buf = bytearray()
    spans: list[dict] = []
    for af, selected in zip(parts, resolved):
        timestamps = sorted(af['chunk_timestamps'])
        try:
            pcm = _merge_playback_sources(uid, conversation_id, timestamps, selected, raw_memo=raw_memo)
        except FileNotFoundError:
            if strict_sources or playback_on_demand():
                raise
            logger.warning(f'conversation_artifact: part {af["id"]} has no chunks, skipping conv={conversation_id}')
            continue
        if not pcm:
            continue
        # Chunk keys stay on the raw capture clock; a part whose chunks
        # persisted their skew-normalized playback start carries the wall
        # basis the conversation's server-clock started_at actually compares
        # against (a +N s skewed capture yields wall_offset ~0, not ~N).
        playback_start = af.get('playback_start')
        wall_basis = (
            float(playback_start)
            if isinstance(playback_start, (int, float)) and not isinstance(playback_start, bool)
            else timestamps[0]
        )
        spans.append(
            {
                'file_id': af['id'],
                'wall_offset': round(wall_basis - started_at_ts, 3),
                'artifact_offset': round(len(pcm_buf) / _PCM_BYTES_PER_SECOND, 3),
                'len': round(len(pcm) / _PCM_BYTES_PER_SECOND, 3),
            }
        )
        pcm_buf.extend(pcm)
        del pcm
    if verified:
        validate_sources(parts, list_audio_chunks(uid, conversation_id, source_identity=True, strict_refresh=True))
    if not pcm_buf:
        raise FileNotFoundError(f'No chunks found for conversation {conversation_id}')
    segment = AudioSegment(data=bytes(pcm_buf), sample_width=2, frame_rate=AUDIO_SAMPLE_RATE, channels=1)
    del pcm_buf
    buf = io.BytesIO()
    segment.export(buf, format='mp3', bitrate='48k')  # type: ignore[reportUnknownMemberType]  # pydub untyped
    del segment
    return buf.getvalue(), spans
