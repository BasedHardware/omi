"""Readers-first admission switch and conservative durable storage budgets."""

import os

from config import reliability_experiments
from config.batch_pipeline_refused_speech import go_account_selected
from config.refactor_modes import default_on

_OFF = {'false', '0', 'off', 'no'}


def park_after_seal_enabled() -> bool:
    """Disable new park detachments without disabling receipt readers."""
    return os.getenv('RECORD_WAL_PARK_AFTER_SEAL_ENABLED', 'true').strip().lower() not in _OFF


def handoff_enabled():
    """Admission of exact originals. ``ops_kill``: on unless false/0/off/no (SCA-5807).

    Off keeps phone custody (the strict 503) for new uploads; accepted receipts,
    status readers and erasure stay live.
    """
    return os.getenv('RECORD_WAL_HANDOFF_ENABLED', 'true').strip().lower() not in _OFF


def settle_enabled():
    """Phase 2 settlement of held originals the record already heard. ``ops_kill``.

    Off holds every admitted original exactly as phase 1 did; nothing already
    settled changes.
    """
    return os.getenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true').strip().lower() not in _OFF


def live_receipt_overlap_enabled() -> bool:
    return os.getenv('BATCH_IOS_LIVE_RECEIPT_OVERLAP_ENABLED', '').strip().lower() in {'1', 'true', 'on', 'yes'}


def device_shadow_enabled() -> bool:
    """Count what the server already holds of uploads refused only for a changed device id (SCA-9435). ``ops_kill``.

    Read-only: the 409 and the phone's copy stay either way.
    """
    return os.getenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'true').strip().lower() not in _OFF


def part_shadow_percent() -> float:
    """Percent of refused late uploads that ``recording_part_shadow`` measures. Unset is 1; 0 or not a percentage is off."""
    try:
        percent = float(os.getenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', '1'))
    except ValueError:
        return 0.0
    return percent if 0 < percent <= 100 else 0.0


def pending_limits():
    """Zero closes admission; malformed limits fail closed before any object write."""
    return {
        'owner_bytes': max(0, int(os.getenv('RECORD_WAL_PENDING_OWNER_BYTES', '268435456'))),
        'owner_files': max(0, int(os.getenv('RECORD_WAL_PENDING_OWNER_FILES', '200'))),
        'global_bytes': max(0, int(os.getenv('RECORD_WAL_PENDING_GLOBAL_BYTES', '4294967296'))),
        'global_files': max(0, int(os.getenv('RECORD_WAL_PENDING_GLOBAL_FILES', '10000'))),
    }


def late_session_may_act(uid: str) -> bool:
    """Whether the full upload route may do more than refuse this account's late ``session_mismatch`` uploads.

    ``early_session_conflict`` answers those uploads 409 before their files are staged, unless this is True. Any change
    that accepts, saves or measures them must return True here for its accounts, in the same PR. Examples: #29719
    (``RECORD_WAL_ROLLOVER_IDENTITY_ENABLED`` inside ``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT``, and
    ``RECORD_WAL_CLOSED_SETTLE_ENABLED``), or a device save widened to uploads whose device id still matches.
    Parts custody also needs the staged WAL outside the refused-speech sample. Check off the event loop
    because the first check of an account may miss its rollout rule.
    """
    return (
        default_on('SYNC_PART_CUSTODY')
        or go_account_selected(uid)
        or reliability_experiments.enabled(reliability_experiments.LATE_ROLLOVER_UPLOAD_FLAG_KEY, uid)
    )
