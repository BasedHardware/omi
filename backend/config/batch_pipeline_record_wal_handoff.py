"""Readers-first admission switch and conservative durable storage budgets."""

import os

from config.policy.batch import cohort_bucket

_OFF = {'false', '0', 'off', 'no'}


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


def device_save_selected(uid: str) -> bool:
    """Keep a verified copy of an upload refused only for a changed device id (SCA-9435).

    ``ops_kill``: ``RECORD_WAL_DEVICE_SAVE_PERCENT`` is a stable percent of accounts, 100 when unset. Zero or a
    malformed value saves nothing new; saved copies stay erasable. The phone is refused and keeps its copy either way.
    """
    try:
        percent = float(os.getenv('RECORD_WAL_DEVICE_SAVE_PERCENT', '100'))
    except ValueError:
        return False
    return 0 < percent <= 100 and cohort_bucket(uid, 'record-wal-device-save', bits=64) < percent


def pending_limits():
    """Zero closes admission; malformed limits fail closed before any object write."""
    return {
        'owner_bytes': max(0, int(os.getenv('RECORD_WAL_PENDING_OWNER_BYTES', '268435456'))),
        'owner_files': max(0, int(os.getenv('RECORD_WAL_PENDING_OWNER_FILES', '200'))),
        'global_bytes': max(0, int(os.getenv('RECORD_WAL_PENDING_GLOBAL_BYTES', '4294967296'))),
        'global_files': max(0, int(os.getenv('RECORD_WAL_PENDING_GLOBAL_FILES', '10000'))),
    }
