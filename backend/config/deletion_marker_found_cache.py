"""Kill switch: deletion_marker_cache also keeps found statuses (SCA-3508 live addendum, L2).

When on, ``get_user_deletion_wipe_status`` caches a found marker status (allow
or deny) exactly like an absent one: the same 30 s cap, the same writer-generation fence that
every marker writer already holds, and a CAS publish that a write during the read cancels.
``fresh=True`` reads never use the cache. A Redis error reads Firestore.

Ships disabled wherever ``deletion_marker_cache`` is enabled. Production Pusher leaves the key unset
and configures its process default off. Other processes with the cache enabled declare
``DELETION_MARKER_FOUND_CACHE=false`` because their unset default is on. Turning it on needs
its own activation readback plan on SCA-3508. Read per call.
"""

import os

from config.refactor_modes import default_on

KILL_SWITCH_ENV = 'DELETION_MARKER_FOUND_CACHE'
_enabled_when_unset = True


def configure_pusher_default() -> None:
    global _enabled_when_unset
    _enabled_when_unset = False


def found_status_cache_enabled() -> bool:
    if not _enabled_when_unset and not os.getenv(KILL_SWITCH_ENV, '').strip():
        return False
    # Shared kill-switch parser: an unknown value stays on and is logged once.
    return default_on(KILL_SWITCH_ENV)
