"""Point-addressed cleanup for frame evidence left by conversation deletion."""

from __future__ import annotations

from datetime import datetime, timezone

import database.frame_requests as frame_requests_db
from utils.retrieval.frame_request_storage import PERMANENT_STORAGE_PREFIX, delete_frame_request_pixels_for_user


def cleanup_deleted_frame_request_storage(uid: str, conversation_id: str, storage_id: str) -> str:
    """Delete one receipted object and acknowledge its exact custody records.

    The only Firestore reads are the two known receipt documents. In particular,
    this worker does not enumerate frame requests or invoke account deletion.
    """

    owner = uid.strip()
    conversation = conversation_id.strip()
    storage = storage_id.strip()
    if not owner or not conversation or not storage or any("/" in value for value in (owner, conversation, storage)):
        raise ValueError("invalid frame cleanup identity")

    orphan, deletion = frame_requests_db.get_frame_request_cleanup_receipts(owner, conversation, storage)
    if orphan is None and deletion is None:
        return "already_clean"
    if deletion is not None and (
        deletion.get("conversation_id") != conversation or deletion.get("storage_id") != storage
    ):
        raise ValueError("frame deletion receipt does not match task")
    if orphan is not None and orphan.get("conversation_id") not in (None, conversation):
        orphan = None
    if orphan is None and deletion is None:
        return "already_clean"
    if orphan is not None and orphan.get("cleanup_ready") is not True and deletion is None:
        return "not_ready"

    now = datetime.now(timezone.utc)
    due_at = (orphan or {}).get("cleanup_next_attempt_at") or (deletion or {}).get("cleanup_next_attempt_at")
    if isinstance(due_at, datetime):
        if due_at.tzinfo is None:
            due_at = due_at.replace(tzinfo=timezone.utc)
        if due_at > now:
            return "not_ready"

    # This delete is safe to repeat after a worker stops between storage and
    # Firestore acknowledgement; the storage helper treats a missing object as
    # already deleted.
    delete_frame_request_pixels_for_user(owner, [storage])

    request_id = (orphan or {}).get("request_id")
    if not isinstance(request_id, str) and storage.startswith(PERMANENT_STORAGE_PREFIX):
        request_id = f"frame-{storage.removeprefix(PERMANENT_STORAGE_PREFIX)}"
    if isinstance(request_id, str) and request_id:
        frame_requests_db.delete_frame_request_row(owner, request_id)

    if deletion is not None:
        frame_requests_db.acknowledge_conversation_frame_deletion(owner, conversation, storage)
    if orphan is not None:
        frame_requests_db.acknowledge_frame_storage_cleanup(owner, storage)
    return "done"


__all__ = ["cleanup_deleted_frame_request_storage"]
