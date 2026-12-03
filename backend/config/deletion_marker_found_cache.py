"""Kill switch: deletion_marker_cache also keeps found statuses (SCA-3508 live addendum, L2).

When on (the default), ``get_user_deletion_wipe_status`` caches a found marker status (allow
or deny) exactly like an absent one: the same 30 s cap, the same writer-generation fence that
every marker writer already holds, and a CAS publish that a write during the read cancels.
``fresh=True`` reads never use the cache. A Redis error reads Firestore.

Set ``DELETION_MARKER_FOUND_CACHE=false`` in ``backend/deploy/runtime_env`` and the
listen/pusher chart values to cache only absent markers again. Read per call.
"""

from config.refactor_modes import default_on

KILL_SWITCH_ENV = 'DELETION_MARKER_FOUND_CACHE'


def found_status_cache_enabled() -> bool:
    # Shared kill-switch parser: an unknown value stays on and is logged once.
    return default_on(KILL_SWITCH_ENV)
