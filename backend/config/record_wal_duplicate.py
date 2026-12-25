"""Dark by default; Release qualifies the retained source fence independently."""

import hashlib
import os

from config.batch_pipeline_record_wal_handoff import handoff_enabled
from config.refactor_modes import default_on
from config.record_wal_sample import ATTEMPT_SECONDS, SLOT_SECONDS

# The one bucket whose retained-source fence was verified: a comparison only, never a storage target.
ARCHIVE_BUCKET = 'omi-private-cloud-sync'
MAX_JOBS = 4
SOURCE_FIELD = 'wal_duplicate_source_v1'
RECEIPT_FIELD = 'wal_duplicate_settlement_v1'
# Shadow-only: 4 h of 30 s slots keeps the 480-proof cap; the sampler's slots are separate.
SHADOW_SLOT_SECONDS = 30
SHADOW_WINDOW_SECONDS = 14_400
# The 1-in-1000 content filter was sized for 180 s slots; scale it so each slot sees as many candidates.
DESIGN_CONTENT_MODULUS = 1000
SHADOW_CONTENT_MODULUS = round(DESIGN_CONTENT_MODULUS * SHADOW_SLOT_SECONDS / SLOT_SECONDS)


def positions_enabled():
    return default_on('RECORD_WAL_SOURCE_POSITIONS_ENABLED')


def mode(uid: str, now: float, *, positioned=False) -> tuple[str, int | None]:
    if os.getenv('K_SERVICE') != 'backend-sync':
        return 'off', None
    fenced = os.getenv('RECORD_WAL_DUPLICATE_SOURCE_FENCE_VERIFIED') == 'true'
    # Admits the read-only shadow only; settlement below still requires the fence.
    shadow_pre_fence = os.getenv('RECORD_WAL_DUPLICATE_SHADOW_PRE_FENCE') == 'true'
    if not (fenced or shadow_pre_fence) or (not positioned and handoff_enabled()):
        return 'off', None
    try:
        start = int(os.getenv('RECORD_WAL_DUPLICATE_SHADOW_EPOCH', '0'))
        # Unset is 0 for every claim: the Release fence qualifies, an explicit cohort enables.
        percent = int(os.getenv('RECORD_WAL_DUPLICATE_PERCENT', '0'))
    except ValueError:
        return 'off', None
    if start < 0 or start % SHADOW_SLOT_SECONDS:
        return 'off', None
    # A scheduled shadow excludes settlement until its full window expires.
    # An expired epoch no longer overrides an explicitly enabled cohort.
    if start and now < start + SHADOW_WINDOW_SECONDS:
        if percent or not start <= now < start + SHADOW_WINDOW_SECONDS - ATTEMPT_SECONDS:
            return 'off', None
        return 'shadow', int(now) // SHADOW_SLOT_SECONDS
    if not fenced or percent not in {1, 10, 50, 100}:
        return 'off', None
    bucket = int.from_bytes(hashlib.sha256(uid.encode()).digest()[:8], 'big') % 100
    return ('settle', None) if bucket < percent else ('off', None)


# These persisted fields remain authoritative when admission is disabled.
ORIGINAL_FIELD = 'record_wal_original_v1'
ORIGINAL_IDS_FIELD = 'record_wal_original_ids_v1'
PROJECTED_ORIGINAL_IDS_FIELD = 'record_wal_projected_original_ids_v1'
# Copies kept for a phone whose device id changed (SCA-9435). Never listed for playback. Their own count, so that
# only merges and erasure see them: finishing, retry and repair paths treat the conversation as before.
DEVICE_ORIGINAL_FIELD = 'record_wal_device_original_v1'
DEVICE_ORIGINAL_IDS_FIELD = 'record_wal_device_original_ids_v1'
# Keep the conversation document bounded. Never evict a previously accepted original.
MAX_ORIGINALS = 128
SETTLED_FIELD = 'wal_duplicate_settled_v1'
MERGE_PLAN_FIELD = 'wal_duplicate_merge_plan_v1'
MERGE_TARGET_FIELD = 'wal_duplicate_merge_target_v1'
RETAINED_DONORS_FIELD = 'wal_duplicate_retained_donors_v1'


# Record-WAL custody a user erasure invalidates. The merge plan is
# job-scoped today; clearing it here keeps a stray row copy from outliving erasure.
AUDIO_PURGE_CUSTODY_FIELDS = (
    ORIGINAL_FIELD,
    ORIGINAL_IDS_FIELD,
    PROJECTED_ORIGINAL_IDS_FIELD,
    DEVICE_ORIGINAL_FIELD,
    DEVICE_ORIGINAL_IDS_FIELD,
    SETTLED_FIELD,
    RETAINED_DONORS_FIELD,
    MERGE_TARGET_FIELD,
    MERGE_PLAN_FIELD,
)


def has_separate_original(row) -> bool:
    # Both the recording and the visible playback card are bound to the receipt.
    return bool(row and (row.get(ORIGINAL_FIELD) or row.get(PROJECTED_ORIGINAL_IDS_FIELD)))


def has_device_original(row) -> bool:
    return bool(row and row.get(DEVICE_ORIGINAL_FIELD))


def holds_original(row) -> bool:
    """Audio archived under this conversation's own id. Merging it away would strand that audio from erasure."""
    return has_separate_original(row) or has_device_original(row)


def has_retained_custody(row) -> bool:
    """Unsupported lineage writers must defer even when settlement is disabled."""
    return has_separate_original(row) or has_duplicate_custody(row)


def has_duplicate_custody(row) -> bool:
    return bool(row and (row.get(SETTLED_FIELD) or row.get(RETAINED_DONORS_FIELD) or row.get(MERGE_TARGET_FIELD)))
