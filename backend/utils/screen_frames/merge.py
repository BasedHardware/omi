"""What happens to a conversation's meeting pictures when a merge drops or hides it.

The merged note shows them: they move to it. It does not: they are deleted. The bytes and docs are
in place under the survivor before anything of the donor's goes, so an interrupted move loses nothing
and running it again finishes it.

Every attempt copies to names of its own and records them for cleanup first; the commit that names a copy
takes it off that list. So no worker can delete a file another one needs, and no copy is ever unrecorded.
A delete storage refuses is recorded too and never stops a merge.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import Any, Dict, List, Optional
from uuid import uuid4

from google.api_core.exceptions import NotFound, PreconditionFailed

import database.conversations as conversations_db
import database.screen_frames as screen_frames_db
import database.users as users_db
import utils.other.storage as storage
from database.go_conversation_purge import merge_end
from database.legal_holds import assert_account_deletion_permitted, destructive_operation_gate
from models.screen_frame import ScreenFrameEgressPurpose
from utils.observability.fallback import record_fallback
from utils.screen_frames import store as screen_frame_store
from utils.screen_frames.enforcement import _apply_cap_and_roles  # type: ignore[reportPrivateUsage]
from utils.screen_frames.environment import own_frames
from utils.screen_frames.policy import SCREEN_FRAME_PURPOSES

logger = logging.getLogger(__name__)

MAX_FRAMES = SCREEN_FRAME_PURPOSES[ScreenFrameEgressPurpose.MEETING_NOTE_V1].max_persisted


def delete_screen_frames(uid: str, conversation_id: str) -> None:
    """Delete a conversation's pictures under the account gate, which refuses while a legal hold is active.
    A file storage refuses to delete is recorded for the drain, so it never keeps the conversation."""
    if screen_frames_db.get_conversation_screen_frames(uid, conversation_id):
        with destructive_operation_gate(uid):
            screen_frame_store.delete_conversation_screen_frames(uid, conversation_id, defer_refused=True)


def settle_merged_screen_frames(
    uid: str, donor_id: str, survivor_id: Optional[str], *, donor_kept: bool = False
) -> None:
    """Move the donor's pictures to the conversation that now holds its words, or delete them.

    ``donor_kept``: the donor stays as a hidden redirect that is purged with its survivor, so its pictures can
    stay with it. Whatever stops them (a legal hold, no live survivor, a host that may not write the bucket) is
    counted and never fails the merge. Otherwise the donor's row goes next, so a failure raises, and the row
    and its pictures stay for the retry.
    """
    try:
        _settle(uid, donor_id, survivor_id, donor_kept)
    except Exception as error:
        if not donor_kept:
            raise
        logger.warning('event=merge_screen_frames outcome=left uid=%s error_type=%s', uid, type(error).__name__)
        record_fallback(
            component='conversation_notes',
            from_mode='screen_frames_moved',
            to_mode='screen_frames_left_with_donor',
            reason='other',
            outcome='degraded',
            log=logger,
        )


def _settle(uid: str, donor_id: str, survivor_id: Optional[str], donor_kept: bool) -> None:
    frames = screen_frames_db.get_conversation_screen_frames(uid, donor_id)
    if not frames:
        return
    assert_account_deletion_permitted(uid)
    survivor_id = _live_end(uid, survivor_id or donor_id)
    evicted = _move(uid, donor_id, survivor_id, frames) if survivor_id and survivor_id != donor_id else None
    if evicted is None and donor_kept:
        return
    if donor_kept:
        # A bridge runs beside live capture and must not take the exclusive gate, so it checks the hold again.
        assert_account_deletion_permitted(uid)
    with nullcontext() if donor_kept else destructive_operation_gate(uid):
        for frame_id in evicted or ():
            screen_frame_store.delete_screen_frame(uid, str(survivor_id), frame_id, defer_refused=True)
        _assert_moved_files_exist(uid, donor_id)
        screen_frame_store.delete_conversation_screen_frames(uid, donor_id, defer_refused=True)


def _live_end(uid: str, conversation_id: str) -> Optional[str]:
    def read(cid: str) -> Dict[str, Any]:
        fields = ['deleted', 'sync_merged_into']
        row = conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=fields)
        # A live row can lack both, and must not read as a missing one: its pictures would be deleted, not moved.
        return {} if row is None else {'deleted': False, **row}

    return merge_end(conversation_id, read(conversation_id), read)


def _move(uid: str, donor_id: str, survivor_id: str, frames: List[Dict[str, Any]]) -> Optional[List[str]]:
    """The survivor's own pictures now over the cap, once the donor's are not needed: moved, left out, or not
    shown by the note. None: the survivor or the donor is gone, nothing moved."""
    shown = users_db.get_meeting_note_screenshots_enabled(uid)
    bucket = storage.configured_screen_frames_bucket()
    if shown and not bucket:
        raise RuntimeError('this host has no screen-frame bucket, so it cannot move merged pictures')
    # Another environment's frames never move; the delete that follows records their cleanup.
    arriving = [frame['id'] for frame in own_frames(frames, bucket) if not frame.get('moved_to')]
    if not shown or not bucket or not arriving:
        return []
    attempt = {frame_id: str(uuid4()) for frame_id in arriving}
    # A failure from here on leaves its copies to the drain: the commit may have gone through unanswered.
    evicted = screen_frames_db.move_conversation_screen_frames(
        uid,
        survivor_id,
        donor_id=donor_id,
        copies={fid: cid for fid, cid in attempt.items() if _copy_files(uid, donor_id, survivor_id, fid, cid)},
        bucket=bucket,
        choose=lambda present, new: _apply_cap_and_roles(present, new, MAX_FRAMES),
    )
    for copy_id in attempt.values():
        # Still recorded: the commit did not take it.
        if record := screen_frames_db.get_screen_frame_cleanup(bucket, copy_id):
            screen_frame_store.finish_screen_frame_cleanup(record, bucket)
    return evicted


def _copy_files(uid: str, donor_id: str, survivor_id: str, frame_id: str, copy_id: str) -> bool:
    """Copy one picture the writer already approved, without opening it. False when its files are gone."""
    bucket_name = str(storage.configured_screen_frames_bucket())
    client = storage._get_storage_client()  # type: ignore[reportPrivateUsage]
    bucket = client.bucket(bucket_name)
    sources = storage.screen_frame_object_paths(uid, donor_id, frame_id)
    targets = storage.screen_frame_object_paths(uid, survivor_id, copy_id)
    with storage.owner_storage_write_gate(uid, bucket):
        screen_frames_db.record_screen_frame_cleanup(bucket_name, uid, survivor_id, copy_id, targets, copying=True)
        for source, target in zip(sources, targets):
            try:
                bucket.copy_blob(bucket.blob(source), bucket, target, if_generation_match=0)
            except PreconditionFailed:
                pass  # the client repeated a copy whose answer was lost
            except NotFound:
                return False
    return True


def _assert_moved_files_exist(uid: str, donor_id: str) -> None:
    """Refuse to delete a source while the note names its copy and the copy is not in the bucket."""
    client = storage._get_storage_client()  # type: ignore[reportPrivateUsage]
    for frame in screen_frames_db.get_conversation_screen_frames(uid, donor_id):
        if not frame.get('moved_to'):
            continue
        bucket = client.bucket(screen_frames_db.frame_storage_bucket(frame))
        paths = storage.screen_frame_object_paths(uid, frame['moved_to'], frame['moved_as'])
        if all(bucket.blob(path).exists() for path in paths):
            continue
        if screen_frames_db.get_conversation_screen_frame_doc(uid, frame['moved_to'], frame['moved_as']) is not None:
            raise RuntimeError('a moved screen frame has no file, so its source stays')
