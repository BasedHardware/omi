"""As-captured audio archive phases.

LIVE and READ are the fleet as-captured dual-write (David's 2026-10-22 ruling):
on by default, flag-only, no percent cohort. COALESCE is permanently admitted
for every owner. The remaining phases stay staged dark rollouts behind their
flag plus a percent cohort.
"""

from config.refactor_modes import default_on as kill_switch_on
from config.refactor_switches import default_off as rollout_default_off, default_on as rollout_default_on

import os

from config.policy.batch import cohort_bucket

from config.rollout_cohorts import in_rollout_cohort
import logging

logger = logging.getLogger(__name__)


def _phase_enabled(phase: str) -> bool:
    # LIVE controls legacy admission after AUDIO_DURABLE_OUTBOX_ENABLED=false;
    # the default-on custody path deliberately uses its own sole kill switch.
    # LIVE and READ default on: the raw Opus archive must exist wherever the
    # kill switch is not explicitly disabled. A default-off fleet phase would
    # leave the as-captured ruling unimplemented on every service that has not
    # pinned the env.
    if phase == 'LIVE':
        return rollout_default_on(
            'AUDIO_ARCHIVE_LIVE_ENABLED', os.getenv('AUDIO_ARCHIVE_LIVE_ENABLED', 'true').lower() == 'true'
        )
    if phase == 'READ':
        return rollout_default_on(
            'AUDIO_ARCHIVE_READ_ENABLED', os.getenv('AUDIO_ARCHIVE_READ_ENABLED', 'true').lower() == 'true'
        )
    if phase == 'REGIONAL_CACHE':
        return rollout_default_off(
            'AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED',
            os.getenv('AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED', 'false').lower() == 'true',
        )
    if phase == 'COALESCE':
        return True
    return False


def _cohort_percent(phase: str) -> float | None:
    # REGIONAL_CACHE ramps against its own percent: COALESCE is
    # unconditional after graduation, so a shared knob would couple
    # unrelated phases and make the enable flag an instant 100% cutover
    # with no ramp.
    if phase == 'REGIONAL_CACHE':
        raw = os.getenv('AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT', '0')
    else:
        raw = os.getenv('AUDIO_ARCHIVE_PERCENT', '0')
    try:
        percent = float(raw)
    except ValueError:
        return None
    return percent if 0 <= percent <= 100 else None


def admitted(uid: str, phase: str) -> bool:
    if not _phase_enabled(phase) or not uid:
        return False
    if phase in ('LIVE', 'READ', 'COALESCE'):
        # Fleet phases admit directly; a percent cohort here would
        # silently keep LIVE dark wherever AUDIO_ARCHIVE_PERCENT is unset.
        return True
    percent = _cohort_percent(phase)
    if percent is None:
        return False
    bucket = cohort_bucket(uid, 'audio-archive', bits=64)
    return in_rollout_cohort(uid, 'audio-archive') or bucket < percent


def derived_audio_bucket() -> str:
    """Configured rendition storage resource, shared by writers and readers."""
    return os.getenv('BUCKET_AUDIO_DERIVED', '').strip()


def derived_chunk_bucket() -> str:
    """The derived bucket when encoded ``chunks/`` objects may live there, else ``''``.

    SCA-6215: no deployed writer routes chunk batches to the derived bucket
    (pusher serves AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT=0, and on 2026-12-18
    omi-audio-derived-uc1 held no ``chunks/`` object, live or noncurrent), yet
    every chunk inventory listed it and every exact chunk read probed it:
    3.8M empty LISTs and 2.3M missing-object GETs a day. Writers and readers
    share this one gate, so a chunk can only be routed where readers look.
    Rollback: AUDIO_DERIVED_CHUNKS_SKIP_ENABLED=false on every service restores
    the dual-bucket route for both sides.
    """
    if kill_switch_on('AUDIO_DERIVED_CHUNKS_SKIP_ENABLED'):
        return ''
    return derived_audio_bucket()


def regional_bucket(uid: str, legacy: str | None) -> str | None:
    if admitted(uid, 'REGIONAL_CACHE'):
        configured = derived_audio_bucket()
        if not configured:
            logger.warning('regional audio cache missing BUCKET_AUDIO_DERIVED; retaining legacy bucket')
            return legacy
        return configured
    return legacy


def _regional_chunks_percent() -> float:
    try:
        percent = float(os.getenv('AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT', '0'))
    except ValueError:
        return 0.0
    return percent if 0 <= percent <= 100 else 0.0


def regional_chunk_bucket(uid: str, legacy: str) -> str:
    """Bucket for new pusher PCM chunk batches.

    A second ramp behind the REGIONAL_CACHE enable with its own percent: live
    PCM chunks are a rendition of the canonical raw-live packs, which stay in
    the multi-region bucket. Chunk readers list and resolve both buckets.
    Percent only (no allowlist admission), so percent 0 is a complete rollback.
    """
    if not uid or not _phase_enabled('REGIONAL_CACHE'):
        return legacy
    configured = derived_chunk_bucket()
    if not configured:
        return legacy
    return configured if cohort_bucket(uid, 'audio-archive', bits=64) < _regional_chunks_percent() else legacy
