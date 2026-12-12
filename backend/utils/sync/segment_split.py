"""VAD segment split and temporary-file cleanup for synced audio.

Class (b) helpers moved verbatim out of the deleted ``utils/sync/pipeline.py`` (plan C C11). The
``/v2/sync-local-files`` front door, cap-hold audio replay and the pipeline lab's sync lane use them.
They import ``utils.stt.vad``, so they do not belong in the model-free ``vad_segments.py``.
"""

# pyright: reportPrivateUsage=false, reportUnusedFunction=false, reportUnusedVariable=false, reportUnusedImport=false, reportUnnecessaryComparison=false, reportAssignmentType=false, reportIndexIssue=false, reportArgumentType=false

from __future__ import annotations

from utils.observability.sync_phases import sync_phase
from utils.sync.vad_segments import MAX_VAD_SEGMENT_SECONDS
import contextlib
import logging
import os
import threading
from typing import Iterable
from pydub import AudioSegment
from utils.stt.vad import vad_is_empty
from utils.sync.clock_run import segment_name_prefix
from utils.sync.files import get_timestamp_from_path
from utils.sync.input_limits import raise_sync_storage_pressure
from utils.sync.telemetry import bounded_exception_type as _bounded_exception_type

logger = logging.getLogger(__name__)


def _merge_and_cap_vad_segments(voice_segments: list) -> list:
    from utils.sync.vad_segments import merge_and_cap_vad_segments

    return merge_and_cap_vad_segments(voice_segments, MAX_VAD_SEGMENT_SECONDS)


@sync_phase('decode_vad')
def retrieve_vad_segments(
    path: str,
    segmented_paths: set,
    errors: list = None,
    source_frame_map: dict | None = None,
    segment_source_maps: dict | None = None,
    segment_source_lock: threading.Lock | None = None,
    keep_short: bool = False,
    early_segment_times: dict[str, float] | None = None,
):
    try:
        start_timestamp = get_timestamp_from_path(path)
        voice_segments = vad_is_empty(path, return_segments=True, cache=True)
    except Exception as e:
        error_code = 'sync_vad_failed'
        logger.error(
            'event=sync_vad outcome=upstream_error exception_type=%s',
            _bounded_exception_type(e),
        )
        if errors is not None:
            errors.append(error_code)
        raise  # Re-raise to ensure thread failure is visible

    segments = _merge_and_cap_vad_segments(voice_segments)
    logger.debug('event=sync_vad outcome=success segment_count=%d', len(segments))

    aseg = AudioSegment.from_wav(path)
    path_dir = '/'.join(path.split('/')[:-1])
    # An estimated-clock run follows the audio into every derived segment.
    clock_prefix = segment_name_prefix(path)

    try:
        for i, segment in enumerate(segments):
            if (
                segment['end'] - segment['start'] < 1
                and not keep_short
                and not (source_frame_map or {}).get('coverage_trimmed')
            ):
                continue
            segment_timestamp = start_timestamp + segment['start']
            # Two distinct source files can independently compute the same absolute
            # timestamp (capture_start + vad_offset). Reserve the path under the lock
            # before export so a concurrent worker never silently overwrites it.
            with segment_source_lock or contextlib.nullcontext():
                segment_path = f'{path_dir}/{clock_prefix}{segment_timestamp}.wav'
                dup = 0
                while segment_path in segmented_paths:
                    dup += 1
                    segment_path = f'{path_dir}/dup{dup}_{clock_prefix}{segment_timestamp}.wav'
                segmented_paths.add(segment_path)
                if early_segment_times is not None:
                    early_segment_times[segment_path] = (source_frame_map or {}).get(
                        'capture_clock_at', start_timestamp
                    )
            segment_aseg = aseg[segment['start'] * 1000 : segment['end'] * 1000]
            try:
                segment_aseg.export(segment_path, format='wav')
            except OSError as error:
                raise_sync_storage_pressure(error)
                raise
            if segment_source_maps is not None:
                # Pydub's millisecond slice starts at this original WAV sample.
                # The derivative STT clock resets to zero; retain its bridge.
                with segment_source_lock or contextlib.nullcontext():
                    if segment_path in segment_source_maps:
                        segment_source_maps[segment_path] = None
                    elif source_frame_map is not None:
                        first = (
                            int(aseg.frame_count(ms=segment['start'] * 1000))
                            if source_frame_map.get('live_source_slice')
                            else int(segment['start'] * aseg.frame_rate)
                        )
                        segment_source_maps[segment_path] = (source_frame_map, first)
                    else:
                        segment_source_maps[segment_path] = None
            # Explicitly delete segment to free memory immediately
            del segment_aseg
    finally:
        # Explicitly delete main audio to free memory
        del aseg


def _cleanup_files(file_paths: Iterable[str]):
    """Helper to clean up temporary files."""
    for path in file_paths:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except Exception as e:
            logger.error('event=sync_cleanup outcome=failed exception_type=%s', type(e).__name__)


def cleanup_recovered_sync_files(paths: list[str]) -> None:
    """Coverage replay borrows the ordinary sync cleanup boundary."""
    _cleanup_files(paths)
