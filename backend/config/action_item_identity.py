"""Kill switches for refresh preservation, enrichment revision-race retry and the task export and creation age guards.

Replacing a conversation's action items always keeps matching task identity.
A planner error falls back to fresh ids. The remaining switches are default-on:
unset or blank means on, and ``false``/``off``/``0`` or any unrecognized value
means off, so a mistyped kill switch can never leave the feature running.

Pure module: stdlib only, the flags are read at the call boundary, never at import.
"""

from __future__ import annotations

import os

from config.refactor_switches import default_on as rollout_default_on

_ON_VALUES = frozenset({'1', 'true', 'on', 'yes', 'enabled'})


def _default_on(name: str) -> bool:
    """Unset or blank is on; only an explicit on-token keeps it on when set."""
    raw = os.getenv(name, '').strip().lower()
    return rollout_default_on(name, not raw or raw in _ON_VALUES)


ACTION_ITEM_REFRESH_PRESERVE_ENV = 'ACTION_ITEM_REFRESH_PRESERVE_ENABLED'


def action_item_refresh_preserve_enabled() -> bool:
    """Preserve tasks on automatic refresh only; unset/blank on, unknown off."""
    return _default_on(ACTION_ITEM_REFRESH_PRESERVE_ENV)


ENRICHMENT_REVISION_RACE_RETRY_ENV = 'ENRICHMENT_REVISION_RACE_RETRY_ENABLED'


AUTO_EXPORT_AGE_GUARD_ENV = 'ACTION_ITEM_AUTO_EXPORT_AGE_GUARD_ENABLED'


def auto_export_age_guard_enabled() -> bool:
    """Automatic task export skips conversations that ended over 3 days ago; unset/blank on."""
    return _default_on(AUTO_EXPORT_AGE_GUARD_ENV)


CREATION_AGE_GUARD_ENV = 'ACTION_ITEM_CREATION_AGE_GUARD_ENABLED'


def creation_age_guard_enabled() -> bool:
    """Automatic processing creates no tasks for a conversation that ended over 3 days ago; unset/blank on."""
    return _default_on(CREATION_AGE_GUARD_ENV)


def enrichment_revision_race_retry_enabled() -> bool:
    """An enrichment run that loses the action-item revision race retries instead of failing; unset/blank on."""
    return _default_on(ENRICHMENT_REVISION_RACE_RETRY_ENV)
