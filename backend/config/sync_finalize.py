"""Default-on stale-target recovery; explicit off restores strict bridge failures."""

import hashlib
import os

from config.refactor_switches import default_on as rollout_default_on


def sync_finalize_target_recovery_enabled() -> bool:
    raw = os.getenv('SYNC_FINALIZE_TARGET_RECOVERY_ENABLED', '').strip().lower()
    return rollout_default_on(
        'SYNC_FINALIZE_TARGET_RECOVERY_ENABLED', not raw or raw in {'1', 'true', 'on', 'yes', 'enabled'}
    )


CUSTODY_KEEPS_SOURCE_OWNERS_ENV = 'SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_OWNERS'


def sync_bridge_custody_keeps_source(uid: str) -> bool:
    """Owners whose pending live bridge keeps the source when v3 custody refuses the fold.

    Owner tags (sha256(uid)[:12]) or ``*``, read per call. Default empty: everyone keeps the
    re-raise until an owner is admitted, so old stuck receipts move only in pilot steps.
    """
    listed = {tag.strip().lower() for tag in os.getenv(CUSTODY_KEEPS_SOURCE_OWNERS_ENV, '').split(',')}
    listed.discard('')
    return bool(uid) and ('*' in listed or hashlib.sha256(str(uid).encode()).hexdigest()[:12] in listed)
