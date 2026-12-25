"""What happens to a conversation's meeting pictures when a merge drops or hides it.

The merged note shows them: they move to it. It does not: they are deleted. The bytes and docs are
in place under the survivor before anything of the donor's goes, so an interrupted move loses nothing
and running it again finishes it.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import Any, Dict, List, Optional

from google.api_core.exceptions import NotFound, PreconditionFailed

import database.conversations as conversations_db
import database.screen_frames as screen_frames_db
import database.users as users_db
import utils.other.storage as storage
from database.go_conversation_purge import merge_end
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted, destructive_operation_gate
from models.screen_frame import ScreenFrameEgressPurpose
from utils.screen_frames import store as screen_frame_store
from utils.screen_frames.enforcement import _apply_cap_and_roles  # type: ignore[reportPrivateUsage]
from utils.screen_frames.environment import own_frames
from utils.screen_frames.policy import SCREEN_FRAME_PURPOSES

logger = logging.getLogger(__name__)

MAX_FRAMES = SCREEN_FRAME_PURPOSES[ScreenFrameEgressPurpose.MEETING_NOTE_V1].max_persisted


def delete_screen_frames(uid: str, conversation_id: str) -> None:
    """Delete a conversation's pictures under the account gate, which refuses while a legal hold is active."""
    if screen_frames_db.get_conversation_screen_frames(uid, conversation_id):
        with destructive_operation_gate(uid):
            screen_frame_store.delete_conversation_screen_frames(uid, conversation_id)


def settle_merged_screen_frames(
    uid: str, donor_id: str, survivor_id: Optional[str], *, donor_kept: bool = False
) -> None:
    """Move the donor's pictures to the conversation that now holds its words, or delete them.

    ``donor_kept``: the donor stays as a hidden redirect that is purged with its survivor, so pictures that
    cannot be settled now (a legal hold, no live survivor) stay with it. That cleanup must not take the
    exclusive account gate, so it checks the hold again right before it deletes. Otherwise the donor's row
    goes next, and a hold raises so that the row and its pictures stay.
    """
    frames = screen_frames_db.get_conversation_screen_frames(uid, donor_id)
    if not frames:
        return
    try:
        assert_account_deletion_permitted(uid)
        survivor_id = _live_end(uid, survivor_id or donor_id)
        evicted = _move(uid, donor_id, survivor_id, frames) if survivor_id and survivor_id != donor_id else None
        if evicted is None and donor_kept:
            return
        if donor_kept:
            assert_account_deletion_permitted(uid)
        with nullcontext() if donor_kept else destructive_operation_gate(uid):
            for frame_id in evicted or ():
                screen_frame_store.delete_screen_frame(uid, str(survivor_id), frame_id)
            screen_frame_store.delete_conversation_screen_frames(uid, donor_id)
    except LegalHoldActive:
        if not donor_kept:
            raise
        logger.info('event=merge_screen_frames outcome=held uid=%s', uid)


def _live_end(uid: str, conversation_id: str) -> Optional[str]:
    def read(cid: str) -> Dict[str, Any]:
        fields = ['deleted', 'sync_merged_into']
        return conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=fields) or {}

    return merge_end(conversation_id, read(conversation_id), read)


def _move(uid: str, donor_id: str, survivor_id: str, frames: List[Dict[str, Any]]) -> Optional[List[str]]:
    """The survivor's own pictures now over the cap, once the donor's are not needed: moved, over the cap
    themselves, or not shown by the note. None: the survivor or the donor is gone, nothing moved."""
    bucket = storage.configured_screen_frames_bucket()
    if not bucket:
        raise RuntimeError('this host has no screen-frame bucket, so it cannot settle merged pictures')
    if not users_db.get_meeting_note_screenshots_enabled(uid):
        return []
    # Another environment's frames never move; the delete that follows records their cleanup.
    arriving = {f['id']: f for f in own_frames(frames, bucket) if not f.get('moved_to')}
    present = own_frames(screen_frames_db.get_conversation_screen_frames(uid, survivor_id), bucket)
    kept, evicted = _apply_cap_and_roles(present, list(arriving.values()), MAX_FRAMES)
    if arriving:
        moving = [frame['id'] for frame in kept if frame['id'] in arriving]
        lost = {fid for fid in moving if not _copy_files(uid, donor_id, survivor_id, fid)}
        if lost:
            kept, _ = _apply_cap_and_roles([frame for frame in kept if frame['id'] not in lost], [], MAX_FRAMES)
        stored = screen_frames_db.move_conversation_screen_frames(
            uid, survivor_id, kept, donor_id=donor_id, donor_frame_ids=list(arriving), bucket=bucket
        )
        # Also what an interrupted attempt copied and this one did not keep.
        for frame_id in arriving.keys() - ({frame['id'] for frame in kept} if stored else set()):
            storage.delete_screen_frame_blobs(uid, survivor_id, frame_id)
        if not stored:
            return None
    return [frame['id'] for frame in evicted if frame['id'] not in arriving]


def _copy_files(uid: str, donor_id: str, survivor_id: str, frame_id: str) -> bool:
    """Copy one picture the writer already approved, without opening it. False when its files are gone.

    Create-only, so a retry keeps what an interrupted attempt already copied.
    """
    client = storage._get_storage_client()  # type: ignore[reportPrivateUsage]
    bucket = client.bucket(storage.configured_screen_frames_bucket())
    paths = (storage.screen_frame_object_paths(uid, cid, frame_id) for cid in (donor_id, survivor_id))
    with storage.owner_storage_write_gate(uid, bucket):
        for source, target in zip(*paths):
            try:
                bucket.copy_blob(bucket.blob(source), bucket, target, if_generation_match=0)
            except PreconditionFailed:
                continue
            except NotFound:
                return False
    return True
