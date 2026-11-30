"""Recovery policy pinned by Listen admission for the lifetime of the session.

Components can carry an explicit owner pin across delayed construction and task
boundaries. Shared callers without a Listen pin use the legacy recovery path.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from config.policy.listen import current_listen_policy

current_recovery_enabled: ContextVar['bool | None'] = ContextVar('listen_recovery_enabled', default=None)


def recovery_enabled() -> bool:
    pinned = current_recovery_enabled.get()
    if pinned is not None:
        return pinned
    policy = current_listen_policy.get()
    return policy is not None and policy.failover_recovery_enabled


def session_recovery_enabled(owner: Any) -> bool:
    """Use the first explicit owner, receiver, or host pin before task context."""
    for holder in (owner, getattr(owner, 'receiver', None), getattr(owner, 'host', None)):
        value = getattr(holder, 'recovery_enabled', None)
        if type(value) is bool:
            return value
    return recovery_enabled()
