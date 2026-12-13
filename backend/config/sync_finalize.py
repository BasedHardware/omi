"""Default-on stale-target recovery; explicit off restores strict bridge failures."""

import os

from config.refactor_switches import default_on as rollout_default_on


def sync_finalize_target_recovery_enabled() -> bool:
    raw = os.getenv('SYNC_FINALIZE_TARGET_RECOVERY_ENABLED', '').strip().lower()
    return rollout_default_on(
        'SYNC_FINALIZE_TARGET_RECOVERY_ENABLED', not raw or raw in {'1', 'true', 'on', 'yes', 'enabled'}
    )


CUSTODY_KEEPS_SOURCE_ENV = 'SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_ENABLED'


def sync_bridge_custody_keeps_source_enabled() -> bool:
    """Default on; false restores re-raising a v3 custody refusal from the pending live bridge."""
    raw = os.getenv(CUSTODY_KEEPS_SOURCE_ENV, '').strip().lower()
    return not raw or raw in {'1', 'true', 'on', 'yes', 'enabled'}
