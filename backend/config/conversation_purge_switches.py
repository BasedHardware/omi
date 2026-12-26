"""Conversation batch-purge switches (SCA-3897, SCA-7987). No IO at import.

The two booleans are ``ops_kill`` switches: on unless explicitly off, read once per purge run.
"""

from datetime import datetime, timezone
import os

# One OR page over owner_key/owner_id replaces the owner_key artifacts page plus the owner_id parked page.
ARTIFACT_UNION_SCAN = 'CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED'
# A transient deletion of another kind holding the account gate is a busy hand-off, not an HTTP 500 retry.
GATE_PEER_BUSY = 'CONVERSATION_PURGE_GATE_PEER_BUSY_ENABLED'
# Copies of held audio are erased only for conversations deleted at or after this ISO time. ``all`` ends the limit:
# erasing the copies that earlier deletions left behind is a separate decision. ``off``, an empty value and anything
# that is not a time stop the erasing. The default date lies after the rollout of the code that writes the reasons,
# because an older worker's deletion does not say who still needs the audio. An earlier date counts as the default.
HELD_COPIES_SINCE = 'HELD_COPY_DELETIONS_SINCE'
_HELD_COPIES_SINCE_DEFAULT = datetime(2026, 12, 30, tzinfo=timezone.utc)
HELD_COPIES_STOPPED = datetime.max.replace(tzinfo=timezone.utc)
_OFF = frozenset({'false', '0', 'off', 'no'})


def _on(name: str) -> bool:
    return os.getenv(name, 'true').strip().lower() not in _OFF


def artifact_union_scan_enabled() -> bool:
    return _on(ARTIFACT_UNION_SCAN)


def gate_peer_busy_enabled() -> bool:
    return _on(GATE_PEER_BUSY)


def held_copies_deleted_since() -> datetime | None:
    """None when every deletion counts. No other value erases more than the default, so a typo never does."""
    value = os.getenv(HELD_COPIES_SINCE)
    if value is None:
        return _HELD_COPIES_SINCE_DEFAULT
    value = value.strip()
    if value.lower() == 'all':
        return None
    try:
        since = datetime.fromisoformat(value)
    except ValueError:
        return HELD_COPIES_STOPPED
    return max(since if since.tzinfo else since.replace(tzinfo=timezone.utc), _HELD_COPIES_SINCE_DEFAULT)
