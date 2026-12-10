"""Source-frame maps and per-interval WAV materialization for decoded capture audio.

Class (b) helpers moved verbatim out of ``utils/sync/wal_audio_coverage.py`` (plan C C11, Wave A2):
batch capture coverage builds its frame maps here, and sync capture coverage materializes kept
intervals here. ``wal_audio_coverage`` re-imports them for its residual legacy appliers.
"""

from __future__ import annotations

import logging
import os
import uuid
import wave
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, Optional, TypeGuard
from utils.capture_evidence import decoded_frame_map
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync.audio_coverage import MAX_DECODED_FRAMES, MAX_OUTPUT_INTERVALS
from utils.sync.files import get_timestamp_from_path
from utils.sync.capture_clock import is_early_capture_time

logger = logging.getLogger(__name__)


def _is_int(value: object) -> bool:
    return type(value) is int


def _valid_capture_root(root: object) -> bool:
    if not isinstance(root, str):
        return False
    try:
        uuid.UUID(root)
    except (ValueError, AttributeError):
        return False
    return True


def remove_generated(paths: set) -> None:
    for path in paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            logger.warning('wal audio coverage: failed to remove generated path after error')


_remove_generated = remove_generated


def _claim_valid(claim: Any) -> TypeGuard[dict]:
    raw: Any = claim
    if not isinstance(raw, Mapping):
        return False
    if not _valid_capture_root(raw.get('capture_root')):
        return False
    epoch: Any = raw.get('clock_epoch')
    start: Any = raw.get('source_frame_start')
    count: Any = raw.get('frame_count')
    rate: Any = raw.get('rate_hz')
    if not all(_is_int(v) for v in (epoch, start, count, rate)):
        return False
    if epoch < 0 or start < 0 or count <= 0 or rate <= 0:
        return False
    return raw.get('codec') in ('pcm16', 'opus') and raw.get('channel') == 'mono'


def frame_sample_offsets(frame_samples: Sequence[int]) -> Optional[list[int]]:
    """Cumulative decoded-sample offsets for each source frame, [0, ..., total]."""
    try:
        frame_count = len(frame_samples)
    except TypeError:
        return None
    if not frame_count or frame_count > MAX_DECODED_FRAMES:
        return None
    samples = list(frame_samples)
    if any(not _is_int(n) or n <= 0 for n in samples):
        return None
    offsets = [0]
    for count in samples:
        offsets.append(offsets[-1] + count)
    return offsets


def _format_timestamp(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), 'f')


def _result(status: str, wav_paths: list[str], frame_maps: dict, generated: set) -> dict:
    return {
        'status': status,
        'wav_paths': wav_paths,
        'frame_maps': frame_maps,
        'generated_paths': generated,
    }


def apply_wal_audio_coverage(
    wav_path: str,
    claim: Mapping,
    frame_samples: Sequence[int],
    keep_intervals: Sequence[tuple[int, int]] | None,
    *,
    frame_map: Optional[Mapping] = None,
) -> Optional[dict]:
    """Materialize kept source-frame intervals of one decoded WAL file.

    keep_intervals is the exact output of plan_unreceived_frames: absolute
    source-frame half-open intervals over [claim.source_frame_start,
    source_frame_start + len(frame_samples)). Returns None on any malformed
    input or write failure so the caller keeps the original bytes, path, and
    map untouched. All paths written are reported in generated_paths; on
    failure they are removed before returning None.
    """
    if keep_intervals is None or not _claim_valid(claim):
        return None
    try:
        interval_count = len(keep_intervals)
    except TypeError:
        return None
    if interval_count > MAX_OUTPUT_INTERVALS:
        return None
    offsets = frame_sample_offsets(frame_samples)
    if offsets is None:
        return None
    if frame_map is not None and frame_map.get('offsets') != offsets:
        return None
    domain_start = claim['source_frame_start']
    domain_count = len(offsets) - 1
    domain_end = domain_start + domain_count
    if domain_count > claim['frame_count']:
        return None

    spans: list[tuple[int, int]] = []
    for interval in keep_intervals:
        try:
            start, end = interval
        except (TypeError, ValueError):
            return None
        if not _is_int(start) or not _is_int(end):
            return None
        if start < domain_start or end > domain_end or end <= start:
            return None
        spans.append((start, end))
    if spans != sorted(spans) or any(spans[i][1] > spans[i + 1][0] for i in range(len(spans) - 1)):
        return None

    try:
        with wave.open(wav_path, 'rb') as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            frame_rate = source.getframerate()
            total_frames = source.getnframes()
            params = (channels, sample_width, frame_rate)
    except Exception:
        return None
    if params != (1, 2, claim['rate_hz']) or total_frames != offsets[-1]:
        return None

    try:
        # This is an already decoded/admitted source. A later admission-switch
        # rollback cannot revoke its clock or its exact source-frame proof.
        base_timestamp = Decimal(str(parse_sync_filename_timestamp(wav_path, enforce_window=False)))
    except ValueError:
        return None

    if not spans:
        return _result('suppressed', [], {}, set())
    if len(spans) == 1 and spans[0] == (domain_start, domain_end):
        frame_maps = {wav_path: frame_map} if frame_map is not None else {}
        return _result('unchanged', [wav_path], frame_maps, set())

    directory = os.path.dirname(wav_path)
    stem = os.path.basename(wav_path).rsplit('.', 1)[0]
    coverage_dir = os.path.join(directory, f'{stem}.coverage', uuid.uuid4().hex)
    source_incomplete = bool(frame_map.get('incomplete')) if isinstance(frame_map, Mapping) else False
    generated: set = set()
    try:
        os.makedirs(coverage_dir, exist_ok=True)
        with wave.open(wav_path, 'rb') as source:
            wav_paths: list[str] = []
            frame_maps: dict = {}
            for start, end in spans:
                first = start - domain_start
                last = end - domain_start
                sample_start = offsets[first]
                sample_end = offsets[last]
                derivative_timestamp = _format_timestamp(base_timestamp + Decimal(sample_start) / frame_rate)
                derivative_path = os.path.join(coverage_dir, f'{stem}_{derivative_timestamp}.wav')
                generated.add(derivative_path)
                source.setpos(sample_start)
                payload = source.readframes(sample_end - sample_start)
                if len(payload) != (sample_end - sample_start) * 2:
                    raise ValueError('short wav read')
                with wave.open(derivative_path, 'wb') as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(frame_rate)
                    out.writeframes(payload)
                rebased = [0]
                running = 0
                for index in range(first, last):
                    running += offsets[index + 1] - offsets[index]
                    rebased.append(running)
                derivative_claim = dict(claim)
                derivative_claim['source_frame_start'] = start
                derivative_claim['frame_count'] = end - start
                frame_maps[derivative_path] = {
                    'claim': derivative_claim,
                    'offsets': rebased,
                    'incomplete': source_incomplete,
                    'coverage_trimmed': True,
                }
                clock_origin = (frame_map or {}).get('capture_clock_at', float(base_timestamp))
                if is_early_capture_time(clock_origin):
                    frame_maps[derivative_path]['capture_clock_at'] = clock_origin
                wav_paths.append(derivative_path)
    except Exception as e:
        _remove_generated(generated)
        try:
            os.removedirs(coverage_dir)
        except OSError:
            pass
        logger.warning('wal audio coverage: split failed exception_type=%s', type(e).__name__)
        return None
    return _result('split', wav_paths, frame_maps, generated)


def build_sync_source_frame_maps(
    capture_evidence_claims: Optional[Mapping[str, dict]],
    wav_paths: Sequence[str],
    decoded_frames: Mapping[str, list[int]],
) -> dict:
    """Anchor each decoded WAL WAV to original frame ordinals when S1 claims exist."""
    source_frame_maps: dict = {}
    if not ((isinstance(capture_evidence_claims, Mapping) and capture_evidence_claims)):
        return source_frame_maps
    for wav_path in wav_paths:
        claim = capture_evidence_claims.get(os.path.basename(wav_path).replace('.wav', '.bin'))
        if (
            not _claim_valid(claim)
            or (claim['codec'] == 'pcm16' and '_pcm16_' not in wav_path)
            or (claim['codec'] == 'opus' and '_opus_' not in wav_path)
        ):
            continue
        with wave.open(wav_path, 'rb') as decoded_wav:
            mapping = decoded_frame_map(
                claim,
                decoded_frames.get(wav_path, []),
                wav_rate_hz=decoded_wav.getframerate(),
                wav_channels=decoded_wav.getnchannels(),
            )
        if mapping is not None:
            try:
                clock_origin = get_timestamp_from_path(wav_path)
            except (IndexError, ValueError):
                clock_origin = None
            if clock_origin is not None and is_early_capture_time(clock_origin):
                mapping['capture_clock_at'] = clock_origin
            source_frame_maps[wav_path] = mapping
    return source_frame_maps
