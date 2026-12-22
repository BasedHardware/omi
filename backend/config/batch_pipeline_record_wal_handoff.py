"""Readers-first admission switch and conservative durable storage budgets."""

import os

from config.policy.batch import cohort_bucket

_OFF = {'false', '0', 'off', 'no'}
# Percent of all uids that may settle a late upload without a signed grant (SCA-9435). Raising it
# releases more phone copies and costs more, so it takes a reviewed change, not a runtime value.
CLOSED_SETTLE_PERCENT = 1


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


def rollover_identity_enabled() -> bool:
    """Accept a late upload by the target's server-stored recording origin (SCA-9435). ``ops_kill``.

    Runs only inside the ``SYNC_RECORD_COVERAGE_RECOVERY_PERCENT`` cohort. Off
    restores the binding-only session check.
    """
    return os.getenv('RECORD_WAL_ROLLOVER_IDENTITY_ENABLED', 'true').strip().lower() not in _OFF


def closed_settle_on() -> bool:
    """Kill switch for closed-record settlement and for its read-only shadow (SCA-9435). ``ops_kill``."""
    return os.getenv('RECORD_WAL_CLOSED_SETTLE_ENABLED', 'true').strip().lower() not in _OFF and settle_enabled()


def closed_settle_enabled(uid: str) -> bool:
    """Settle a covered late upload to a closed record without a signed grant (SCA-9435).

    Needs phase 2 settlement and the recovery cohort. ``CLOSED_SETTLE_PERCENT`` compares that
    cohort's own uid bucket, so its 1% is always inside the 5% and can never reach past it.
    """
    return closed_settle_on() and cohort_bucket(uid, 'sync-record-coverage-recovery') < CLOSED_SETTLE_PERCENT


def live_receipt_overlap_enabled() -> bool:
    return os.getenv('BATCH_IOS_LIVE_RECEIPT_OVERLAP_ENABLED', '').strip().lower() in {'1', 'true', 'on', 'yes'}


def pending_limits():
    """Zero closes admission; malformed limits fail closed before any object write."""
    return {
        'owner_bytes': max(0, int(os.getenv('RECORD_WAL_PENDING_OWNER_BYTES', '268435456'))),
        'owner_files': max(0, int(os.getenv('RECORD_WAL_PENDING_OWNER_FILES', '200'))),
        'global_bytes': max(0, int(os.getenv('RECORD_WAL_PENDING_GLOBAL_BYTES', '4294967296'))),
        'global_files': max(0, int(os.getenv('RECORD_WAL_PENDING_GLOBAL_FILES', '10000'))),
    }
