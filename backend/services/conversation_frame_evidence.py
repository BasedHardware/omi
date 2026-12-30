"""Conversation-lifetime frame evidence reads and deletion convergence."""

from __future__ import annotations
from utils.conversations.layer import read_live_product

from collections.abc import Callable

import database.conversations as conversations_db
import database.frame_requests as frame_requests_db
from database import merged_sources
from utils.retrieval.frame_request_storage import (
    delete_frame_request_pixels_for_user,
    download_frame_request_pixels,
)


def read_conversation_frame(
    uid: str,
    conversation_id: str,
    photo_id: str,
) -> tuple[bytes, str]:
    conversation = read_live_product(conversations_db.get_conversation, uid, conversation_id)
    if not conversation or conversations_db.is_soft_deleted(conversation):
        raise KeyError("conversation frame not found")
    photos = conversations_db.get_conversation_photos(uid, conversation_id) or []
    photo = next(
        (item for item in photos if item.get("id") == photo_id and item.get("storage_id")),
        None,
    )
    if not photo:
        raise KeyError("conversation frame not found")
    payload = download_frame_request_pixels(uid, str(photo["storage_id"]))
    return payload, str(photo.get("content_type") or "image/jpeg")


def delete_conversation_and_frame_evidence(
    uid: str,
    conversation_id: str,
    *,
    delete_conversation: Callable[[str, str], object] | None = None,
) -> None:
    """Outbox objects before metadata deletion, then converge best-effort.

    The default deleter is ``delete_conversation_with_sync_sources``. Resolve it
    lazily so this module stays off the merge/memory import graph: stubbed-import
    tests that load ``routers.conversations`` (and therefore this module) do not
    need a complete ``utils.memory.retraction_scope``.
    """

    from utils.other import lake_wipe, object_lake

    deleter = delete_conversation
    default_deleter = None
    if deleter is None:
        from utils.conversations.merge_conversations import delete_conversation_with_sync_sources

        default_deleter = delete_conversation_with_sync_sources
        deleter = default_deleter

    photo_storage_ids = [
        str(photo.get("storage_id"))
        for photo in (conversations_db.get_conversation_photos(uid, conversation_id) or [])
        if isinstance(photo, dict) and isinstance(photo.get("storage_id"), str) and photo.get("storage_id")
    ]
    request_storage_ids = frame_requests_db.list_all_frame_request_storage_ids(
        uid,
        conversation_id=conversation_id,
    )
    storage_ids = list(dict.fromkeys(photo_storage_ids + request_storage_ids))
    frame_requests_db.persist_conversation_frame_deletion_outbox(uid, conversation_id, storage_ids)
    from utils.cloud_tasks import enqueue_frame_request_cleanup, is_frame_request_cleanup_dispatch_configured

    cleanup_tasks_configured = is_frame_request_cleanup_dispatch_configured()
    if cleanup_tasks_configured:
        for storage_id in storage_ids:
            enqueue_frame_request_cleanup(uid, conversation_id, storage_id)
    # Deletion inventory must survive a previous attempt that removed the
    # pointer's blob but failed before metadata cleanup.
    try:
        conversation = conversations_db.get_conversation_raw_snapshot(uid, conversation_id) or {}
    except Exception:
        raise object_lake.LakeFetchError('Lake conversation inventory unavailable') from None
    # A listed source that has moved on to another conversation stays, with its row and its files.
    source_ids = merged_sources.claim(uid, conversation_id, merged_sources.named_by(conversation))
    lake_wipe.purge_conversation_lake_objects(uid, conversation_id, source_ids)
    # Drain frame objects while the conversation and request rows are still
    # present. A storage failure leaves both the outbox and a retryable delete
    # request instead of removing the only request-path consumer.
    for storage_id in storage_ids:
        try:
            delete_frame_request_pixels_for_user(uid, [storage_id])
            # When a durable task is queued, the receipt must outlive this
            # eager drain. A promotion copy may still finish after this delete
            # returns, recreating the permanent object; the worker owns the
            # final delete and acknowledgement after the task's delay.
            if not cleanup_tasks_configured:
                frame_requests_db.acknowledge_conversation_frame_deletion(uid, conversation_id, storage_id)
                frame_requests_db.acknowledge_frame_storage_cleanup(uid, storage_id)
        except Exception as error:
            raise object_lake.LakeFetchError("Frame evidence storage deletion is unavailable") from error
    if default_deleter is not None:
        default_deleter(uid, conversation_id, conversation_row=conversation, claimed_sources=source_ids)
    else:
        deleter(uid, conversation_id)
    frame_requests_db.delete_frame_requests_for_conversation(uid, conversation_id)


__all__ = ["delete_conversation_and_frame_evidence", "read_conversation_frame"]
