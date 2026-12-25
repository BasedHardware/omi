"""Which to-do apps Omi keeps in step with after it created a task there, and the one switch for it."""

from config.refactor_modes import default_off

# Apps with a change feed Omi reads. Apple Reminders is synced by the phone.
SYNCED_TASK_APPS = frozenset({'todoist', 'google_tasks'})
_SWITCH_ENV = 'TASK_INTEGRATIONS_PULL_ENABLED'


def task_app_sync_enabled() -> bool:
    """Off: no provider read, no write and no extra field; a task is only ever created there, as before."""
    return default_off(_SWITCH_ENV)
