"""Kill switch: deletion_marker_cache also keeps found statuses (SCA-3508 live addendum, L2).

When on, ``get_user_deletion_wipe_status`` caches a found marker status (allow
or deny) exactly like an absent one: the same 30 s cap, the same writer-generation fence that
every marker writer already holds, and a CAS publish that a write during the read cancels.
``fresh=True`` reads never use the cache. A Redis error reads Firestore.

Ships disabled: ``backend/deploy/runtime_env`` (every service and job that enables
``deletion_marker_cache``) and the listen/pusher chart values set ``DELETION_MARKER_FOUND_CACHE=false``,
which caches only absent markers, as before. Turning it on needs its own activation readback plan
on SCA-3508 (goal owner, 2026-12-03). The parser stays a kill switch, so an unset value is on;
declare the value wherever the cache runs. Read per call.
"""

from config.refactor_modes import default_on

KILL_SWITCH_ENV = 'DELETION_MARKER_FOUND_CACHE'


def found_status_cache_enabled() -> bool:
    # Shared kill-switch parser: an unknown value stays on and is logged once.
    return default_on(KILL_SWITCH_ENV)
