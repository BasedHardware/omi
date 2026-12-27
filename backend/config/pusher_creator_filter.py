"""Kill switch for the pusher app-creator fan-out cut (SCA-3508 live addendum, L2).

When on (the default), realtime callers ask ``get_available_apps(uid, enabled_only=True)``,
which keeps only the user's enabled apps before it checks each app creator's deletion status.
Before this, every transcript frame checked every public-app creator. The returned list is the
same as filtering the full list on ``app.enabled``.

Set ``PUSHER_CREATOR_FILTER_FIRST=false`` in ``backend/deploy/runtime_env`` and the listen/pusher
chart values to restore the previous order. Read per call, so a new revision takes effect
without code changes.
"""

from config.refactor_modes import default_on

KILL_SWITCH_ENV = 'PUSHER_CREATOR_FILTER_FIRST'


def creator_filter_first_enabled() -> bool:
    # Shared kill-switch parser: an unknown value stays on and is logged once.
    return default_on(KILL_SWITCH_ENV)
