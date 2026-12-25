"""What happens to a conversation's meeting pictures when a merge drops or hides it.

They move to the conversation that now holds its words, also when the account has pictures in notes switched
off: that only hides them. The bytes and docs are in place there before anything of the donor's goes, so an
interrupted move loses nothing and running it again finishes it.

Every attempt copies to names of its own and records them for cleanup first; the commit that names a copy
takes it off that list. So no worker can delete a file another one needs, and no copy is ever unrecorded.
A delete storage refuses is recorded too and never stops a merge.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from google.api_core.exceptions import (
    Aborted,
    NotFound,
    PreconditionFailed,
    RetryError,
    ServerError,
    TooManyRequests,
)
from requests.exceptions import ConnectionError as StorageConnectionError, Timeout as StorageTimeout

import database.conversation_merge_jobs as conversation_merge_jobs
import database.conversation_tombstones as conversation_tombstones
import database.conversations as conversations_db
import database.screen_frames as screen_frames_db
import utils.other.storage as storage
from database.go_conversation_purge import merge_end
from database.legal_holds import (
    DestructiveOperationInProgress,
    LegalHoldAuthorityUnavailable,
    assert_account_deletion_permitted,
    destructive_operation_gate,
)
from database.screen_frames import ScreenFrameMovePending
from models.screen_frame import ScreenFrameEgressPurpose
from utils.observability.fallback import record_fallback
from utils.screen_frames import store as screen_frame_store
from utils.screen_frames.enforcement import _apply_cap_and_roles  # type: ignore[reportPrivateUsage]
from utils.screen_frames.environment import own_frames
from utils.screen_frames.policy import SCREEN_FRAME_PURPOSES

logger = logging.getLogger(__name__)

MAX_FRAMES = SCREEN_FRAME_PURPOSES[ScreenFrameEgressPurpose.MEETING_NOTE_V1].max_persisted
_MAX_ROUNDS = 4
# What a later try gets past. Anything else (a hold, a missing right, no bucket) would only fail again.
_PASSING = (
    ScreenFrameMovePending,
    DestructiveOperationInProgress,
    LegalHoldAuthorityUnavailable,
    Aborted,
    RetryError,
    ServerError,
    TooManyRequests,
    StorageConnectionError,
    StorageTimeout,
)


def delete_screen_frames(uid: str, conversation_id: str) -> None:
    """Delete a conversation's pictures under the account gate, which refuses while a legal hold is active.
    A file storage refuses to delete is recorded for the drain, so it never keeps the conversation."""
    if screen_frames_db.get_conversation_screen_frames(uid, conversation_id):
        with destructive_operation_gate(uid):
            screen_frame_store.delete_conversation_screen_frames(uid, conversation_id, defer_refused=True)


def settle_merged_screen_frames(
    uid: str, donor_id: str, survivor_id: Optional[str], *, donor_kept: bool = False
) -> None:
    """Move the donor's pictures to the living conversation that now holds its words.

    A picture leaves the donor only once it is at a living conversation (or the cap left it out there), or when
    the owner's deletion record exists. Otherwise this raises, and the donor and its pictures stay for the retry.

    ``donor_kept``: the donor stays as a hidden redirect that is purged with its survivor, so its pictures can
    stay with it. What will not pass (a legal hold, a host that may not write the bucket) is counted and never
    fails the merge. What will pass raises ``ScreenFrameMovePending``: a bridge goes on and leaves this donor owed.
    """
    try:
        _settle(uid, donor_id, survivor_id, donor_kept)
    except Exception as error:
        if not donor_kept:
            raise
        if isinstance(error, _PASSING):
            raise ScreenFrameMovePending(f'merged screen frames wait: {type(error).__name__}') from error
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
    # Each round settles what the donor has now. Another one runs when the survivor was itself merged away
    # meanwhile, or when a picture reached the donor meanwhile.
    for _ in range(_MAX_ROUNDS):
        frames = screen_frames_db.get_conversation_screen_frames(uid, donor_id)
        if not frames:
            return
        assert_account_deletion_permitted(uid)
        living_id, deleted_by_owner = _living_end(uid, survivor_id or donor_id)
        deleted_by_owner = deleted_by_owner or _deleted_by_owner(uid, donor_id)
        if donor_kept and (deleted_by_owner or living_id in (None, donor_id)):
            return
        if not deleted_by_owner:
            if living_id in (None, donor_id):
                raise RuntimeError('no living conversation holds the merged words, so the pictures stay')
            if not _move(uid, donor_id, str(living_id), frames):
                continue
        if donor_kept:
            # A bridge runs beside live capture and must not take the exclusive gate, so it checks the hold again.
            assert_account_deletion_permitted(uid)
        with nullcontext() if donor_kept else destructive_operation_gate(uid):
            _assert_moved_files_exist(uid, donor_id)
            settled = {frame['id'] for frame in frames}
            screen_frame_store.delete_conversation_screen_frames(uid, donor_id, defer_refused=True, only=settled)
    raise ScreenFrameMovePending('the merged conversations keep changing')


def _deleted_by_owner(uid: str, conversation_id: str) -> bool:
    record = conversation_tombstones.deletion_record(uid, conversation_id)
    return record is not None and not record.get('merged_into')


def _living_end(uid: str, conversation_id: str) -> Tuple[Optional[str], bool]:
    """The live conversation that now holds these words, or None, and whether the owner deleted them on the way."""
    deleted_by_owner = False

    def read(cid: str) -> Dict[str, Any]:
        nonlocal deleted_by_owner
        record = conversation_tombstones.deletion_record(uid, cid)
        if record is not None:
            deleted_by_owner = not record.get('merged_into')
            return {'deleted': True, 'sync_merged_into': record.get('merged_into')}
        fields = ['deleted', 'sync_merged_into', 'transcript_corrections_moved_to']
        row = conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=fields)
        if row is None:
            return {'deleted': True, 'sync_merged_into': conversation_merge_jobs.merged_into(uid, cid)}
        # A manual merge's receipt: its target has the words, and this row goes next.
        if receipt := row.get('transcript_corrections_moved_to'):
            return {'deleted': True, 'sync_merged_into': receipt}
        # A live row can lack every field asked for, and must not read as a missing one.
        return {'deleted': False, **row}

    return merge_end(conversation_id, read(conversation_id), read), deleted_by_owner


def _move(uid: str, donor_id: str, survivor_id: str, frames: List[Dict[str, Any]]) -> bool:
    """Whether every one of ``frames`` is settled: at the survivor, or left out of it. False: either conversation
    changed meanwhile and nothing moved."""
    bucket = storage.configured_screen_frames_bucket()
    if not bucket:
        raise RuntimeError('this host has no screen-frame bucket, so it cannot move merged pictures')
    # Another environment's frames never move; the delete that follows records their cleanup.
    arriving = [frame['id'] for frame in own_frames(frames, bucket) if not frame.get('moved_to')]
    if not arriving:
        return True
    attempt = {frame_id: str(uuid4()) for frame_id in arriving}
    # A failure from here on leaves its copies to the drain: the commit may have gone through unanswered.
    evicted = screen_frames_db.move_conversation_screen_frames(
        uid,
        survivor_id,
        donor_id=donor_id,
        copies={fid: cid for fid, cid in attempt.items() if _copy_files(uid, donor_id, survivor_id, fid, cid)},
        bucket=bucket,
        choose=lambda present, new: _apply_cap_and_roles(present, new, MAX_FRAMES),
        object_paths=lambda frame_id: storage.screen_frame_object_paths(uid, survivor_id, frame_id),
    )
    # On the list: copies the commit did not take, and the survivor's own pictures it left out.
    for frame_id in [*attempt.values(), *(evicted or ())]:
        if record := screen_frames_db.get_screen_frame_cleanup(bucket, frame_id):
            screen_frame_store.finish_screen_frame_cleanup(record, bucket)
    return evicted is not None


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
        if not frame.get('moved_as'):
            continue
        bucket = client.bucket(screen_frames_db.frame_storage_bucket(frame))
        paths = storage.screen_frame_object_paths(uid, frame['moved_to'], frame['moved_as'])
        if all(bucket.blob(path).exists() for path in paths):
            continue
        if screen_frames_db.get_conversation_screen_frame_doc(uid, frame['moved_to'], frame['moved_as']) is not None:
            raise RuntimeError('a moved screen frame has no file, so its source stays')
