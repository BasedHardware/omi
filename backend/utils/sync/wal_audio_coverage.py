# LIFECYCLE: one-time
# DELETE-AFTER: https://github.com/BasedHardware/omi/issues/25578
# RETIRING: legacy sync is dark in production (rollout_cohorts/_ramp legacy_sync=dark);
# the batch pipeline serves every sync upload. Do not add behaviour or route work here.
# Deletion is tracked in SCA-2965; tests/unit/test_sync_legacy_import_ratchet.py freezes it.
"""Apply source-frame coverage plans to decoded WAL WAV files.

Splits kept source-frame intervals into per-interval WAV derivatives inside a
unique subdirectory of the original file, never concatenating covered gaps.
Every derivative filename keeps the original phone-clock start plus its sample
offset so downstream VAD/STT naming and timestamps stay anchored, and every
derivative carries a rebased source_frame_map claim. Also owns the bounded
lineage-envelope lookup and per-batch orchestration for the consumer.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

from config.sync_audio_coverage import sync_wal_audio_coverage_active_for
from utils.executors import submit_with_context
from utils.observability.fallback import record_fallback
from utils.capture.frame_maps import (
    remove_generated as _remove_generated,
    apply_wal_audio_coverage,
    build_sync_source_frame_maps,
    frame_sample_offsets,
)
from utils.sync import recording_lineage
from utils.sync.wal_audio_coverage_metrics import bounded_reason, record_coverage_outcome
from utils.sync.audio_coverage import MAX_ENVELOPES, plan_unreceived_frames, validated_live_ranges
from utils.sync.files import get_timestamp_from_path, get_wav_duration
from utils.sync.lineage_diagnostics import classify_generation_row
from utils.sync.recording_session_target import clean_text, source_value

logger = logging.getLogger(__name__)

COVERAGE_DISCOVERY_SECONDS = 3600


def _live_coverage_envelopes(
    uid: str,
    origin_id: str,
    *,
    started_before: datetime,
    finished_after: datetime,
    source: Any,
    client_device_id: Optional[str],
    is_locked: bool,
    firestore_client: Any = None,
) -> tuple[Optional[list[dict]], str]:
    """Validated live envelopes for one capture origin, or an abstention token.

    Same bounded indexed lineage lookup as segment binding; only provenance-
    compatible rows can donate their stored live capture_evidence snapshot.
    """
    rows, truncated_before, degraded = recording_lineage.load_lineage(
        uid,
        clean_text(origin_id),
        started_before,
        firestore_client,
        finished_after,
        include_capture_evidence=True,
    )
    if degraded:
        return None, 'degraded'
    if truncated_before is not None:
        return None, 'truncated'
    wanted_source = source_value(source)
    device_id = clean_text(client_device_id)
    envelopes: list[dict] = []
    for row in rows:
        if (
            classify_generation_row(
                row,
                origin_id=clean_text(origin_id),
                source=wanted_source,
                client_device_id=device_id,
                is_locked=is_locked,
            )
            is not None
        ):
            continue
        evidence = row.get('capture_evidence')
        if isinstance(evidence, Mapping) and evidence:
            envelopes.append(dict(evidence))
    if len(envelopes) > MAX_ENVELOPES:
        return None, 'overflow'
    return envelopes, 'eligible'


def apply_batch_wal_audio_coverage(
    uid: str,
    origin_id: str,
    *,
    source: Any,
    client_device_id: Optional[str],
    is_locked: bool,
    wav_paths: Sequence[str],
    source_frame_maps: Mapping,
    decoded_frames: Mapping,
    firestore_client: Any = None,
) -> dict:
    """Trim positively live-received frames from every mapped WAV in the batch.

    Blocking: performs the bounded lineage read and filesystem work; call via an
    executor. Returns a dict whose 'status' is 'applied' or 'abstained'; on
    'applied' the caller replaces wav_paths/source_frame_maps with the returned
    ones and cleans up 'retired_paths'. Any evidence failure abstains the whole
    batch and returns the originals untouched.
    """
    stats = {
        'kept_seconds': 0.0,
        'dropped_seconds': 0.0,
        'context_seconds': 0.0,
        'file_count': 0,
        'suppressed_count': 0,
    }
    started_values = []
    end_values = []
    for path in wav_paths:
        try:
            began = float(get_timestamp_from_path(path))
        except (ValueError, TypeError):
            return {'status': 'abstained', 'reason': 'unparseable', 'stats': stats}
        started_values.append(began)
        end_values.append(began + get_wav_duration(path))
    envelopes, eligibility = _live_coverage_envelopes(
        uid,
        origin_id,
        started_before=datetime.fromtimestamp(max(end_values) + COVERAGE_DISCOVERY_SECONDS, tz=timezone.utc),
        finished_after=datetime.fromtimestamp(min(started_values) - COVERAGE_DISCOVERY_SECONDS, tz=timezone.utc),
        source=source,
        client_device_id=client_device_id,
        is_locked=is_locked,
        firestore_client=firestore_client,
    )
    if envelopes is None:
        return {'status': 'abstained', 'reason': eligibility, 'stats': stats}

    planned: list[tuple[str, Any, Any, Any]] = []
    for path in wav_paths:
        mapping = source_frame_maps.get(path)
        if not isinstance(mapping, Mapping):
            planned.append((path, None, None, None))
            continue
        claim = mapping['claim']
        frame_samples = decoded_frames.get(path, [])
        try:
            wal_start_seconds: Any = float(get_timestamp_from_path(path))
        except (ValueError, TypeError):
            wal_start_seconds = None
        ranges = validated_live_ranges(
            claim, envelopes, wal_start_seconds=wal_start_seconds, frame_samples=frame_samples
        )
        if ranges is None:
            return {'status': 'abstained', 'reason': 'evidence', 'stats': stats}
        keep = plan_unreceived_frames(
            frame_samples,
            ranges,
            frame_start=claim['source_frame_start'],
            sample_rate=claim['rate_hz'],
        )
        if keep is None:
            planned.append((path, mapping, None, None))
            continue
        keep_uncovered = plan_unreceived_frames(
            frame_samples,
            ranges,
            frame_start=claim['source_frame_start'],
            sample_rate=claim['rate_hz'],
            context_seconds=0,
        )
        planned.append((path, mapping, frame_samples, (keep, keep_uncovered)))

    new_wav_paths: list[str] = []
    new_frame_maps: dict = {}
    retired_paths: list[str] = []
    generated_paths: set = set()
    for path, mapping, frame_samples, plan in planned:
        if plan is None:
            new_wav_paths.append(path)
            if isinstance(mapping, Mapping):
                new_frame_maps[path] = mapping
            continue
        keep, keep_uncovered = plan
        claim = mapping['claim']
        result = apply_wal_audio_coverage(path, claim, frame_samples, keep, frame_map=mapping)
        if result is None:
            _remove_generated(generated_paths)
            return {'status': 'abstained', 'reason': 'geometry', 'stats': stats}
        stats['file_count'] += 1
        offsets = frame_sample_offsets(frame_samples)
        if offsets is None:
            _remove_generated(generated_paths)
            return {'status': 'abstained', 'reason': 'geometry', 'stats': stats}
        domain_start = claim['source_frame_start']
        total_seconds = offsets[-1] / claim['rate_hz']
        kept_samples = sum(offsets[end - domain_start] - offsets[start - domain_start] for start, end in keep)
        uncovered_samples = (
            sum(offsets[end - domain_start] - offsets[start - domain_start] for start, end in keep_uncovered)
            if keep_uncovered is not None
            else kept_samples
        )
        stats['kept_seconds'] += kept_samples / claim['rate_hz']
        stats['dropped_seconds'] += total_seconds - kept_samples / claim['rate_hz']
        stats['context_seconds'] += (kept_samples - uncovered_samples) / claim['rate_hz']
        if result['status'] == 'suppressed':
            retired_paths.append(path)
            stats['suppressed_count'] += 1
            continue
        if result['status'] == 'unchanged':
            new_wav_paths.append(path)
            new_frame_maps[path] = mapping
            continue
        retired_paths.append(path)
        generated_paths |= result['generated_paths']
        new_wav_paths.extend(result['wav_paths'])
        new_frame_maps.update(result['frame_maps'])
    return {
        'status': 'applied',
        'reason': 'none',
        'stats': stats,
        'wav_paths': new_wav_paths,
        'source_frame_maps': new_frame_maps,
        'retired_paths': retired_paths,
        'generated_paths': generated_paths,
        'suppressed_all': stats['suppressed_count'] > 0 and not new_wav_paths,
    }


def _submit_orphan_cleanup(storage_executor: Any, cleanup_files: Any, coverage: Any) -> None:
    if not isinstance(coverage, Mapping):
        return
    generated = coverage.get('generated_paths')
    if not generated:
        return
    try:
        submit_with_context(storage_executor, cleanup_files, list(generated))
    except Exception:
        logger.warning('wal audio coverage: orphan cleanup submit failed')


async def apply_sync_wal_audio_coverage(
    uid: str,
    source: Any,
    should_lock: bool,
    client_device_id: Optional[str],
    recording_session_id: Optional[str],
    capture_evidence_claims: Optional[Mapping[str, dict]],
    wav_paths: list,
    decoded_frames: Mapping,
    *,
    run_blocking: Any,
    db_executor: Any,
    storage_executor: Any,
    cleanup_files: Any,
) -> tuple[list, dict, bool]:
    """Trim positively live-received WAL frames before VAD/STT.

    Returns ``(wav_paths, source_frame_maps, suppressed_all)``. Without upload
    signal or either gate the inputs come back untouched with no lookup and no
    coverage log; a missing stored snapshot still costs the bounded lineage
    lookup before retaining everything. Any coverage failure retains the
    original audio and reports the shared fallback once.
    """
    source_frame_maps = build_sync_source_frame_maps(capture_evidence_claims, wav_paths, decoded_frames)
    if not (
        (
            source_frame_maps
            and sync_wal_audio_coverage_active_for(uid)
            and capture_evidence_claims
            and recording_session_id
        )
    ):
        return wav_paths, source_frame_maps, False

    cancelled = threading.Event()
    finished: dict = {}

    def worker() -> dict:
        result = apply_batch_wal_audio_coverage(
            uid,
            recording_session_id,
            source=source,
            client_device_id=client_device_id,
            is_locked=bool(should_lock),
            wav_paths=wav_paths,
            source_frame_maps=source_frame_maps,
            decoded_frames=decoded_frames,
        )
        finished['coverage'] = result
        if cancelled.is_set():
            _submit_orphan_cleanup(storage_executor, cleanup_files, result)
        return result

    try:
        coverage = await run_blocking(db_executor, worker)
    except asyncio.CancelledError:
        cancelled.set()
        _submit_orphan_cleanup(storage_executor, cleanup_files, finished.get('coverage'))
        raise
    except Exception:
        try:
            record_coverage_outcome('abstained', 'error')
            logger.info('event=sync_wal_audio_coverage outcome=abstained reason=error method=source_frame')
        except Exception:
            pass
        record_fallback(
            component='other',
            from_mode='sync_lineage',
            to_mode='temporal',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return wav_paths, source_frame_maps, False
    try:
        stats = coverage['stats']
        reason = bounded_reason(coverage.get('reason'))
        record_coverage_outcome(coverage['status'], reason)
        logger.info(
            'event=sync_wal_audio_coverage outcome=%s reason=%s method=source_frame kept_seconds=%.3f dropped_seconds=%.3f context_seconds=%.3f file_count=%d suppressed=%d',
            coverage['status'],
            reason,
            stats['kept_seconds'],
            stats['dropped_seconds'],
            stats['context_seconds'],
            stats['file_count'],
            stats['suppressed_count'],
        )
    except Exception:
        pass
    if coverage['status'] != 'applied':
        return wav_paths, source_frame_maps, False
    return coverage['wav_paths'], coverage['source_frame_maps'], coverage['suppressed_all']
