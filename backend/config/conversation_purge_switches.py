"""Conversation batch-purge switches (SCA-3897, SCA-7987) and delayed-pass limits. No IO at import.

The ``ops_kill`` switches are on unless explicitly off and read once per purge run.
"""

import os

# One OR page over owner_key/owner_id replaces the owner_key artifacts page plus the owner_id parked page.
ARTIFACT_UNION_SCAN = 'CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED'
# A transient deletion of another kind holding the account gate is a busy hand-off, not an HTTP 500 retry.
GATE_PEER_BUSY = 'CONVERSATION_PURGE_GATE_PEER_BUSY_ENABLED'
REVIEW_HISTORY = 'CONVERSATION_REVIEW_HISTORY_CLEANUP_ENABLED'
_OFF = frozenset({'false', '0', 'off', 'no'})


def _on(name: str) -> bool:
    return os.getenv(name, 'true').strip().lower() not in _OFF


def review_history_enabled() -> bool:
    return _on(REVIEW_HISTORY)


def artifact_union_scan_enabled() -> bool:
    return _on(ARTIFACT_UNION_SCAN)


def gate_peer_busy_enabled() -> bool:
    return _on(GATE_PEER_BUSY)


# The delayed second pass (database/delayed_purge_queue.py). Read once per reconciler pass; 0 in either stops new
# delayed runs only, never a user's delete. Defaults are the slow setting; 12 and 6 are the full one.
DELAYED_MAX_RUNNING = 'CONVERSATION_DELAYED_ERASURE_MAX_RUNNING'
DELAYED_STARTS_PER_PASS = 'CONVERSATION_DELAYED_ERASURE_STARTS_PER_PASS'
# The erasure queue delivers 20 tasks at once. User deletes keep at least 4 of those places.
DELAYED_CEILING = 16


def _count(name: str, default: int) -> int:
    try:
        return min(DELAYED_CEILING, max(0, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def delayed_max_running() -> int:
    return _count(DELAYED_MAX_RUNNING, 4)


def delayed_starts_per_pass() -> int:
    return _count(DELAYED_STARTS_PER_PASS, 2)
