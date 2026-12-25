"""Composite (Firestore + GCS + cache) operations for screen frames.

The Firestore-only CRUD lives in database/screen_frames.py, mirroring the
photos subcollection exactly (contract §8). This module is the layer above
it that also touches GCS — the same split as delete_conversation_audio_files
(GCS, utils/other/storage.py) being called alongside
database.conversations.delete_conversation (Firestore-only) from the router,
rather than folding the GCS call into the DB layer.
"""

from __future__ import annotations

import logging
from typing import Any, Collection, Dict, List, Optional

import database.screen_frames as screen_frames_db
import utils.other.storage as storage
from database.legal_holds import assert_account_deletion_permitted
from utils.observability.fallback import record_fallback
from utils.screen_frames.environment import frame_storage_bucket

logger = logging.getLogger(__name__)


def persist_screen_frame_docs(uid: str, conversation_id: str, frame_docs: List[Dict[str, Any]]) -> bool:
    """Upsert already role/rank-assigned frame Firestore docs.

    Returns False if the parent conversation no longer exists (mirrors
    store_conversation_photos' check-parent-exists behavior) — callers must
    treat that as "nothing was persisted," including not counting the
    corresponding writer-side GCS objects as reachable content anymore.
    """
    if not frame_docs:
        return True
    return screen_frames_db.store_conversation_screen_frames(uid, conversation_id, frame_docs)


def delete_screen_frame(uid: str, conversation_id: str, frame_id: str, *, defer_refused: bool = False) -> bool:
    """Delete one frame's Firestore doc, both GCS objects, and cached signed
    URLs. Returns whether the Firestore doc existed. GCS/cache deletion runs
    unconditionally either way — contract §8: a delete that leaves bytes in
    the bucket is a bug, not a partial success.

    A frame another environment wrote (its doc records a different bucket) is
    not this environment's to delete: it is reported as absent and untouched.

    ``defer_refused``: a delete storage refuses is recorded for the drain instead of raised.
    """
    bucket = storage.configured_screen_frames_bucket()
    doc = screen_frames_db.get_conversation_screen_frame_doc(uid, conversation_id, frame_id)
    if doc is not None and frame_storage_bucket(doc) != bucket:
        return False
    if defer_refused:
        _delete_or_record(uid, conversation_id, frame_id, bucket, defer_refused=True)
        return screen_frames_db.delete_conversation_screen_frame_doc(uid, conversation_id, frame_id)
    existed = screen_frames_db.delete_conversation_screen_frame_doc(uid, conversation_id, frame_id)
    storage.delete_screen_frame_blobs(uid, conversation_id, frame_id)
    return existed


def _delete_or_record(
    uid: str, conversation_id: str, frame_id: str, frame_bucket: Optional[str], *, defer_refused: bool
) -> None:
    """Delete one picture's files. What another environment's bucket, or with ``defer_refused`` this one's,
    refuses is recorded for a later drain, before the caller removes the doc that names it."""
    try:
        if frame_bucket == storage.configured_screen_frames_bucket():
            storage.delete_screen_frame_blobs(uid, conversation_id, frame_id)
        else:
            storage.delete_screen_frame_blobs(uid, conversation_id, frame_id, bucket=frame_bucket)
    except Exception as error:  # noqa: BLE001 - recorded below for the owning environment
        if not frame_bucket or (frame_bucket == storage.configured_screen_frames_bucket() and not defer_refused):
            raise
        logger.warning(
            "screen_frame delete deferred uid=%s conversation_id=%s frame_id=%s error_type=%s",
            uid,
            conversation_id,
            frame_id,
            type(error).__name__,
        )
        # Durable before the docs go: once they are deleted nothing else knows these bytes exist.
        paths = storage.screen_frame_object_paths(uid, conversation_id, frame_id)
        screen_frames_db.record_screen_frame_cleanup(frame_bucket, uid, conversation_id, frame_id, paths)
        _count_undeleted()


def _count_undeleted() -> None:
    """One picture that should be gone is still stored: counted when recorded and on every retry that fails."""
    record_fallback(
        component='conversation_notes',
        from_mode='screen_frame_deleted',
        to_mode='screen_frame_cleanup_pending',
        reason='other',
        outcome='degraded',
        log=logger,
    )


def delete_conversation_screen_frames(
    uid: str, conversation_id: str, *, defer_refused: bool = False, only: Optional[Collection[str]] = None
) -> int:
    """Delete every screen frame for a conversation: Firestore docs + both GCS
    objects each + cached signed URLs each.

    This is the function wired into the conversation-delete path (contract
    §8). It must run before the parent conversation doc is deleted —
    Firestore does not cascade subcollection deletes.

    The conversation is going away, so every frame doc goes with it. Bytes in
    another environment's bucket are deleted best-effort from that bucket:
    this environment may lack access, and that must not block the delete.
    ``defer_refused`` treats this environment's own bucket the same way.
    ``only``: a merge deletes just the frames it has settled; one that arrived since stays.
    """
    frames = screen_frames_db.get_conversation_screen_frames(uid, conversation_id)
    for frame in frames:
        frame_id = frame.get('id')
        if not frame_id or (only is not None and frame_id not in only):
            continue
        _delete_or_record(uid, conversation_id, frame_id, frame_storage_bucket(frame), defer_refused=defer_refused)
    if only is not None:
        return sum(screen_frames_db.delete_conversation_screen_frame_doc(uid, conversation_id, fid) for fid in only)
    return screen_frames_db.delete_conversation_screen_frame_docs(uid, conversation_id)


MAX_CLEANUPS_PER_DRAIN = 5


def finish_screen_frame_cleanup(record: Dict[str, Any], bucket: str) -> bool:
    """Delete one record's bytes, then the record. On failure it stays, is tried again later and is counted."""
    try:
        assert_account_deletion_permitted(record['uid'])
        storage.delete_screen_frame_blobs(record['uid'], record['conversation_id'], record['frame_id'], bucket=bucket)
        screen_frames_db.delete_screen_frame_cleanup(record['id'])
        return True
    except Exception as error:  # noqa: BLE001 - the record stays for the next drain
        logger.warning("screen_frame cleanup failed id=%s error_type=%s", record.get('id'), type(error).__name__)
        _count_undeleted()
    try:
        screen_frames_db.postpone_screen_frame_cleanup(record['id'])
    except Exception as error:  # noqa: BLE001 - it is only due again sooner
        logger.warning("screen_frame cleanup not postponed error_type=%s", type(error).__name__)
    return False


def drain_screen_frame_cleanups(limit: int = MAX_CLEANUPS_PER_DRAIN) -> int:
    """Delete recorded bytes in THIS environment's bucket that are due.

    Bounded and best effort: called opportunistically from this environment's
    screen-frame routes (no scheduled job owns BUCKET_SCREEN_FRAMES). A record
    is removed only after its objects are gone.
    """
    bucket = storage.configured_screen_frames_bucket()
    if not bucket:
        return 0
    records = screen_frames_db.list_screen_frame_cleanups(bucket, limit)
    return sum(finish_screen_frame_cleanup(record, bucket) for record in records)
