from utils.observability.sync_phases import sync_phase
from datetime import datetime, timezone
import logging
import os
import re
import shutil
import struct
import wave
from typing import Any, List, Optional

from fastapi import HTTPException, UploadFile

from models.conversation_enums import ConversationSource
from utils.log_sanitizer import sanitize
from utils.other.owned_paths import is_sync_path_segment, owned_scratch_path
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.capture_clock import capture_time_rejection
from utils.sync import playback as sync_playback
from utils.sync.input_limits import BackfillStoragePressure, raise_sync_storage_pressure, sync_pcm_format
from utils.sync.opus_decode_diagnostics import log_opus_decode_failure

try:
    from opuslib import Decoder
except Exception as e:
    Decoder = None
    _opus_import_error: Optional[BaseException] = e
else:
    _opus_import_error = None

logger = logging.getLogger(__name__)

MAX_SYNC_FRAME_BYTES = 65536


def get_opus_decoder_class() -> Any:
    if Decoder is None:
        raise RuntimeError(
            'Opus sync decoding requires opuslib and the native libopus library. '
            'Install the OS-level Opus package before processing .opus sync files.'
        ) from _opus_import_error
    return Decoder


_get_opus_decoder_class = get_opus_decoder_class


def _opus_raw_frame_writes_enabled() -> bool:
    # Kill switch (synceff, 2026-11-04): '0' restores per-frame writeframes(). The WAV bytes
    # are identical either way; only the per-frame header rewrites (about 55% of decode CPU) differ.
    return os.getenv('SYNC_OPUS_RAW_FRAME_WRITES', '1').strip() != '0'


def decode_opus_file_to_wav(
    opus_file_path: str,
    wav_file_path: str,
    sample_rate: int = 16000,
    channels: int = 1,
    frame_size: int = 160,
    decoded_frame_samples: Optional[list[int]] = None,
) -> bool:
    """Decode an Opus file with length-prefixed frames to WAV format.

    Writes directly to WAV file to avoid accumulating all PCM data in memory.
    """
    if not os.path.exists(opus_file_path):
        logger.warning(f"File not found: {sanitize(opus_file_path)}")
        return False

    decoder = _get_opus_decoder_class()(sample_rate, channels)
    frame_count = 0
    first_frame: Optional[bytes] = None
    corrupt_stream = False
    raw_frame_writes = _opus_raw_frame_writes_enabled()

    try:
        with open(opus_file_path, 'rb') as f, wave.open(wav_file_path, 'wb') as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            # writeframes() re-patches the RIFF header after every 10 ms frame (seek, write,
            # seek back); writeframesraw() leaves that to close(), which writes the same header.
            write_frame = wav_file.writeframesraw if raw_frame_writes else wav_file.writeframes

            while True:
                length_bytes = f.read(4)
                if not length_bytes:
                    break
                if len(length_bytes) < 4:
                    logger.warning('Opus decode: truncated length prefix')
                    corrupt_stream = True
                    break

                frame_length = struct.unpack('<I', length_bytes)[0]
                if frame_length == 0 or frame_length > MAX_SYNC_FRAME_BYTES:
                    logger.warning('Opus decode: invalid frame length')
                    corrupt_stream = True
                    break
                opus_data = f.read(frame_length)
                if len(opus_data) < frame_length:
                    logger.warning('Opus decode: truncated frame')
                    corrupt_stream = True
                    break
                if first_frame is None:
                    first_frame = opus_data
                try:
                    pcm_frame = decoder.decode(opus_data, frame_size=frame_size)
                    write_frame(pcm_frame)
                    if decoded_frame_samples is not None:
                        decoded_frame_samples.append(len(pcm_frame) // (2 * channels))
                    frame_count += 1
                except Exception as e:
                    # A full volume is capacity pressure, never a corrupt frame:
                    # keeping the decoded prefix would complete a truncated recording.
                    raise_sync_storage_pressure(e)
                    logger.warning('Opus decode: frame failed exception_type=%s', type(e).__name__)
                    log_opus_decode_failure(
                        logger,
                        error=e,
                        filename=os.path.basename(opus_file_path),
                        frame_index=frame_count,
                        frame=opus_data,
                        first_frame=first_frame,
                        decoded_frames=frame_count,
                    )
                    corrupt_stream = True
                    break

        if frame_count > 0:
            if corrupt_stream:
                logger.warning(
                    'Opus decode: keeping %d frames decoded before the stream became unreadable', frame_count
                )
            logger.debug(f"Decoded audio saved to {sanitize(wav_file_path)}")
            return True

        logger.info("No PCM data was decoded.")
        if os.path.exists(wav_file_path):
            os.remove(wav_file_path)
        return False
    except Exception as e:
        # Capacity pressure must leave as itself (never as a corrupt-stream
        # False) so the worker defers instead of consuming the staged audio.
        pressure = e if isinstance(e, BackfillStoragePressure) else None
        if pressure is None:
            try:
                raise_sync_storage_pressure(e)
            except BackfillStoragePressure as mapped:
                pressure = mapped
        logger.error(f"Error during decode: {e}")
        if os.path.exists(wav_file_path):
            os.remove(wav_file_path)
        if pressure is not None:
            raise pressure
        return False


def get_timestamp_from_path(path: str) -> int | float:
    # Internal WAL/VAD clock read, not an admission check: a segment name is
    # the admitted source capture time plus a speech offset, so it can sit
    # past the future-skew window. Staging boundaries own the window check.
    return parse_sync_filename_timestamp(path, enforce_window=False)


def retrieve_file_paths(files: List[UploadFile], uid: str) -> List[str]:
    if not is_sync_path_segment(uid):
        raise HTTPException(status_code=400, detail='Invalid sync directory')
    directory = os.path.join('syncing', uid)
    if os.path.islink(directory):
        raise HTTPException(status_code=400, detail='Invalid sync directory')
    os.makedirs(directory, exist_ok=True)
    paths: List[str] = []
    for file in files:
        filename = file.filename
        if not filename:
            raise HTTPException(status_code=400, detail='Uploaded file is missing a filename')
        if not is_sync_path_segment(filename):
            raise HTTPException(
                status_code=400, detail=f"Invalid file format {filename}, path separators are not allowed"
            )
        if not filename.endswith('.bin'):
            raise HTTPException(status_code=400, detail=f"Invalid file format {filename}")
        if '_' not in filename:
            raise HTTPException(status_code=400, detail=f"Invalid file format {filename}, missing timestamp")
        try:
            timestamp = get_timestamp_from_path(filename)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid file format {filename}, invalid timestamp")
        # The internal clock read above is window-free (derived names); this
        # staging boundary owns the capture-time admission window. V1 (and the
        # chat/desktop transcribe seams sharing it) keep the pre-skew-admission
        # contract — any future time is rejected — because their pipelines run
        # at capture-time offset 0, so an admitted future stamp would store and
        # compare ahead of the server clock. V2 staging owns skew admission.
        if (
            capture_time_rejection(
                datetime.fromtimestamp(timestamp, tz=timezone.utc), future_skew_seconds=0, allow_early_clamp=False
            )
            is not None
        ):
            raise HTTPException(status_code=400, detail=f"Invalid file format {filename}, invalid timestamp")

        path = os.path.join(directory, filename)
        if os.path.islink(path):
            raise HTTPException(status_code=400, detail='Invalid sync file')
        try:
            with open(path, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)
            paths.append(path)
        except Exception as e:
            if os.path.exists(path):
                os.remove(path)
            logger.error(f"Failed to write file {filename}: {type(e).__name__}")
            raise HTTPException(status_code=500, detail=f"Failed to write file {filename}") from e
    return paths


def get_wav_duration(wav_path: str) -> float:
    """Get WAV file duration without loading entire file into memory."""
    try:
        with wave.open(wav_path, 'rb') as wav_file:
            frames = wav_file.getnframes()
            rate = wav_file.getframerate()
            return frames / float(rate)
    except Exception as e:
        logger.error(f"Error reading WAV duration: {e}")
        return 0.0


def decode_pcm_file_to_wav(
    pcm_file_path: str,
    wav_file_path: str,
    sample_rate: int = 16000,
    channels: int = 1,
    sample_width: int = 2,
    decoded_frame_samples: Optional[list[int]] = None,
) -> bool:
    """Decode a length-prefixed PCM .bin file to WAV.

    The file format is: [4-byte uint32 frame_length][frame_bytes] repeated.
    Each frame contains raw PCM samples (no encoding).
    sample_width: 2 for pcm16, 1 for pcm8.
    """
    try:
        pcm_data = bytearray()
        corrupt_stream = False
        with open(pcm_file_path, 'rb') as f:
            while True:
                length_bytes = f.read(4)
                if not length_bytes:
                    break
                if len(length_bytes) < 4:
                    corrupt_stream = True
                    break
                frame_length = struct.unpack('<I', length_bytes)[0]
                if frame_length == 0 or frame_length > MAX_SYNC_FRAME_BYTES:
                    logger.warning('PCM decode: invalid frame length')
                    corrupt_stream = True
                    break
                frame_data = f.read(frame_length)
                if len(frame_data) < frame_length:
                    corrupt_stream = True
                    break
                if frame_length % (sample_width * channels) != 0:
                    logger.warning('PCM decode: misaligned frame length')
                    corrupt_stream = True
                    break
                pcm_data.extend(frame_data)
                if decoded_frame_samples is not None:
                    decoded_frame_samples.append(frame_length // (sample_width * channels))

        if not pcm_data:
            logger.info('PCM decode: stream is empty or malformed')
            if os.path.exists(wav_file_path):
                os.remove(wav_file_path)
            return False

        if corrupt_stream:
            logger.warning('PCM decode: keeping %d bytes decoded before the stream became unreadable', len(pcm_data))

        wav_data = sync_playback.pcm_to_wav(
            bytes(pcm_data), sample_rate=sample_rate, channels=channels, sample_width=sample_width
        )
        with open(wav_file_path, 'wb') as f:
            f.write(wav_data)
        pcm_data.clear()
        return True
    except Exception as e:
        raise_sync_storage_pressure(e)
        logger.error('PCM decode failed exception_type=%s', type(e).__name__)
        if os.path.exists(wav_file_path):
            os.remove(wav_file_path)
        return False


def _is_pcm_codec(filename: str) -> bool:
    """Check if the filename indicates a PCM codec (pcm8 or pcm16)."""
    return '_pcm16_' in filename or '_pcm8_' in filename


def observed_upload_names(files: list[UploadFile]) -> list[str]:
    from utils.batch_pipeline import pendant_journal_shadow

    names = [file.filename or '' for file in files]
    if pendant_journal_shadow.enabled():
        for file, name in zip(files, names):
            if detect_source_from_filenames([name]).value == 'omi':
                pendant_journal_shadow.legacy('upload', getattr(file, 'size', None))
    return names


def detect_source_from_filenames(filenames: List[Optional[str]]) -> ConversationSource:
    """Detect the conversation source for a /v2/sync-local-files batch from uploaded filenames.

    Keeps the original first-match-wins loop semantics: the first filename that carries a known
    marker sets the source and stops the scan. limitless is checked before phone so a limitless
    file never loses to phone. 'omibatchphone' also covers the 'omibatchphoneauto' offline
    auto-switch variant; 'phonemic' covers the phone-mic WAL fallback uploads. Defaults to omi.
    """
    for filename in filenames:
        if not filename:
            continue
        name = filename.lower()
        if 'limitless' in name:
            return ConversationSource.limitless
        if 'omibatchphone' in name or 'phonemic' in name:
            return ConversationSource.phone
    return ConversationSource.omi


def sync_wav_path(path: str) -> str:
    # Preserve the staging directory and any earlier .bin in the recording name.
    return os.path.splitext(path)[0] + '.wav'


@sync_phase('decode_vad')
def decode_files_to_wav(
    files_path: List[str],
    decoded_frames: Optional[dict[str, list[int]]] = None,
    *,
    allowed_roots: Optional[tuple[str, ...]] = None,
) -> List[str]:
    """Decode each uploaded sync file, isolating unreadable files from their batch.

    A batch shares one sync job, so failing the whole batch on a single bad file
    discards every sibling recording and leaves the client retrying the same
    doomed set forever. Unreadable files are dropped individually; the request
    only fails when nothing in the batch decoded.
    """
    wav_files: List[str] = []
    unreadable: List[str] = []
    for path in files_path:
        # Chat stages under syncing/ and batch workers use private temporary directories.
        try:
            owned_scratch_path(path, extra_roots=allowed_roots or ())
        except ValueError as error:
            raise HTTPException(status_code=400, detail='Invalid sync file') from error
        wav_path = sync_wav_path(path)
        if not path.endswith('.bin') or os.path.islink(path) or os.path.islink(wav_path):
            raise HTTPException(status_code=400, detail='Invalid sync file')
        frame_samples: Optional[list[int]] = [] if decoded_frames is not None else None
        filename = os.path.basename(path)
        frame_size = 160
        match = re.search(r'_fs(\d+)', filename)
        if match:
            try:
                frame_size = int(match.group(1))
                logger.debug(f"Found frame size {frame_size} in filename: {filename}")
            except ValueError:
                logger.error(f"Invalid frame size format in filename: {filename}, using default {frame_size}")

        if _is_pcm_codec(filename):
            pcm_format = sync_pcm_format(filename)
            assert pcm_format is not None
            sample_rate, sample_width = pcm_format
            success = decode_pcm_file_to_wav(
                path,
                wav_path,
                sample_rate=sample_rate,
                sample_width=sample_width,
                decoded_frame_samples=frame_samples,
            )
        else:
            success = decode_opus_file_to_wav(
                path,
                wav_path,
                frame_size=frame_size,
                decoded_frame_samples=frame_samples,
            )

        if success and decoded_frames is not None and frame_samples is not None:
            decoded_frames[wav_path] = frame_samples

        if os.path.exists(path):
            os.remove(path)

        if success and get_wav_duration(wav_path) == 0:
            success = False

        if not success:
            unreadable.append(filename)
            if os.path.exists(wav_path):
                os.remove(wav_path)
            continue

        # Short, successfully decoded audio is not proof of silence. Preserve it
        # for the authoritative VAD stage instead of silently acknowledging it.
        wav_files.append(wav_path)

    if unreadable:
        logger.warning('Sync decode dropped %d of %d unreadable files', len(unreadable), len(files_path))

    if not wav_files:
        raise HTTPException(status_code=400, detail='Audio decode failed')

    return wav_files
