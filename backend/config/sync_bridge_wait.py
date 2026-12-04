"""Rollout switches for pending live-bridge waits (SCA-6640).

Both ship on by default. ``SYNC_BRIDGE_ABANDON_STUCK_TARGET_ENABLED=false``
restores the previous wait: a donor whose target stayed live past the bridge's
hide window keeps polling instead of finalizing standalone.
``SYNC_BRIDGE_WAKE_ON_TARGET_FINISH_ENABLED=false`` stops a finished target
from pushing its waiters' enrichment rows to the front.
"""

import os

# No capture write (update_time, finished_at, created_at) this long means no
# live session is heartbeating the target. Kept equal to the bridge's own hide
# window (bridge_pending.MAX_WAIT_SECONDS): abandon only runs past that
# deadline anyway.
STUCK_TARGET_ACTIVITY_SECONDS = 600


def _enabled(name: str) -> bool:
    return os.getenv(name, 'true').strip().lower() in {'1', 'true', 'yes', 'on'}


def abandon_stuck_target_enabled() -> bool:
    return _enabled('SYNC_BRIDGE_ABANDON_STUCK_TARGET_ENABLED')


def wake_on_target_finish_enabled() -> bool:
    return _enabled('SYNC_BRIDGE_WAKE_ON_TARGET_FINISH_ENABLED')
