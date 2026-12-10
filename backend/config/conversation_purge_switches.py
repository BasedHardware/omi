"""Conversation batch-purge kill switches (SCA-3897, SCA-7987). No IO at import.

Both are ``ops_kill`` switches: on unless explicitly off, read once per purge run.
"""

import os

# One OR page over owner_key/owner_id replaces the owner_key artifacts page plus the owner_id parked page.
ARTIFACT_UNION_SCAN = 'CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED'
# A transient deletion of another kind holding the account gate is a busy hand-off, not an HTTP 500 retry.
GATE_PEER_BUSY = 'CONVERSATION_PURGE_GATE_PEER_BUSY_ENABLED'
_OFF = frozenset({'false', '0', 'off', 'no'})


def _on(name: str) -> bool:
    return os.getenv(name, 'true').strip().lower() not in _OFF


def artifact_union_scan_enabled() -> bool:
    return _on(ARTIFACT_UNION_SCAN)


def gate_peer_busy_enabled() -> bool:
    return _on(GATE_PEER_BUSY)
