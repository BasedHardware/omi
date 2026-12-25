"""Continuation admission through the existing live lifecycle and content fences."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from database import listen_continuations
from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations import lifecycle
from utils.conversations.process_conversation import retrieve_in_progress_conversation
from utils.observability.fallback import record_fallback


def resolve_live_continuation(
    uid: str,
    origin_id: str,
    *,
    source: str,
    device_id: str | None,
    now: datetime,
    timeout: int,
    proposed: dict[str, str] | None = None,
    firestore_client: Any = None,
    language: str | None = None,
    allow_server_batch: bool = True,
) -> dict[str, str] | None:
    result, retired = listen_continuations.resolve_live_continuation(
        uid,
        origin_id,
        source=source,
        device_id=device_id,
        now=now,
        timeout=timeout,
        proposed=proposed,
        firestore_client=firestore_client,
        language=language,
        allow_server_batch=allow_server_batch,
    )
    if retired:
        # Only empty generations are removed; transcript/photo content and its
        # revision fences stay owned by normal finalization.
        lifecycle.delete_empty_recording_conversation(uid, retired['conversation_id'], retired['recording_session_id'])
    if proposed and result is None:
        record_fallback(
            component='other',
            from_mode='recording_continuation',
            to_mode='new_generation',
            reason='config_incomplete',
            outcome='degraded',
        )
    return result


def conversation_to_resume(uid: str) -> Optional[dict[str, Any]]:
    """The recording a socket without its own id may continue.

    If we cannot tell whether the user deleted it, the speech starts a new conversation: one card too many
    is better than speech that disappears with a deleted one.
    """
    try:
        return retrieve_in_progress_conversation(uid)
    except ConversationMarkersUnavailable:
        record_fallback(
            component='other',
            from_mode='recording_continuation',
            to_mode='new_generation',
            reason='unavailable',
            outcome='degraded',
        )
        return None
