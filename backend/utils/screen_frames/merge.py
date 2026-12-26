"""What happens to a conversation's meeting pictures when a merge drops or hides it.

They move to the conversation that now holds its words, also when the account has pictures in notes switched
off: that only hides them. The bytes and docs are in place there before anything of the donor's goes, so an
interrupted move loses nothing and running it again finishes it.

A merge deletes no picture for the cap. The survivor keeps all of its own, and the newest of the donor's fill the
places that are free. The rest stay with a donor that is kept as a hidden row. A merge by hand deletes the donor's
row, so there they move as well, marked ``not_shown``: nothing shows or counts them, and they go with the survivor.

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
from utils.screen_frames.environment import frame_storage_bucket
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
    OSError,  # the storage client's lost connections and timeouts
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

    A picture leaves the donor only once it is at a living conversation, or when the owner's deletion record
    exists. Otherwise this raises, and the donor and its pictures stay for the retry.

    ``donor_kept``: the donor stays as a hidden redirect that is purged with its survivor, so its pictures can
    stay with it. Those that do not fit and those in another environment's bucket do. What will not pass (a legal
    hold, a host that may not write the bucket) is counted and never fails the merge. What will pass raises
    ``ScreenFrameMovePending``: a bridge goes on and leaves this donor owed.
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
        living_id, deleted_by_owner = _living_end(uid, donor_id, survivor_id)
        if deleted_by_owner:
            # The owner deleted the final card. Even a retained donor can still hold overflow pictures.
            bucket = storage.configured_screen_frames_bucket()
            settled = {f['id'] for f in frames if not donor_kept or frame_storage_bucket(f) == bucket}
            if not settled:
                return
            with destructive_operation_gate(uid):
                screen_frame_store.delete_conversation_screen_frames(uid, donor_id, defer_refused=True, only=settled)
            continue
        if donor_kept:
            frames = [frame for frame in frames if not _stays_with_a_kept_donor(frame)]
            if not frames or living_id in (None, donor_id):
                return
        if living_id in (None, donor_id):
            raise RuntimeError('no living conversation holds the merged words, so the pictures stay')
        assert_account_deletion_permitted(uid)
        if not _move(uid, donor_id, str(living_id), frames, donor_kept):
            continue
        if donor_kept:
            # A bridge runs beside live capture and must not take the exclusive gate, so it checks the hold again.
            assert_account_deletion_permitted(uid)
        with nullcontext() if donor_kept else destructive_operation_gate(uid):
            decided = _assert_moved_files_exist(uid, donor_id)
            stay = {frame['id'] for frame in decided if donor_kept and _stays_with_a_kept_donor(frame)}
            settled = {frame['id'] for frame in frames} - stay
            screen_frame_store.delete_conversation_screen_frames(uid, donor_id, defer_refused=True, only=settled)
    raise ScreenFrameMovePending('the merged conversations keep changing')


def _stays_with_a_kept_donor(frame: Dict[str, Any]) -> bool:
    if screen_frames_db.left_with_donor(frame) or not screen_frames_db.is_shown(frame):
        return True
    bucket = storage.configured_screen_frames_bucket()
    return bool(bucket) and frame_storage_bucket(frame) != bucket


def _living_end(uid: str, donor_id: str, survivor_id: Optional[str] = None) -> Tuple[Optional[str], bool]:
    """Follow same-owner IDs. Only a terminal owner deletion authorizes removing the original pictures."""
    deleted_by_owner = False

    def read(cid: str) -> Dict[str, Any]:
        nonlocal deleted_by_owner
        record = conversation_tombstones.deletion_record(uid, cid)
        if record is not None:
            # A malformed successor stops traversal without proving the owner deleted anything.
            deleted_by_owner = 'sync_merged_into' not in record
            return {**record, 'deleted': True}
        if cid == donor_id and survivor_id and survivor_id != donor_id:
            # The worker knows the intended destination until a durable marker supersedes it.
            return {'deleted': True, 'sync_merged_into': survivor_id}
        fields = ['deleted', 'sync_merged_into', 'transcript_corrections_moved_to']
        row = conversations_db.get_conversation_raw_snapshot(uid, cid, field_paths=fields)
        if row is None:
            return {'deleted': True, 'sync_merged_into': conversation_merge_jobs.merged_into(uid, cid)}
        # A manual merge's receipt: its target has the words, and this row goes next.
        if receipt := row.get('transcript_corrections_moved_to'):
            return {'deleted': True, 'sync_merged_into': receipt}
        # A live row can lack every field asked for, and must not read as a missing one.
        return {'deleted': False, **row}

    return merge_end(donor_id, read(donor_id), read), deleted_by_owner


def _move(uid: str, donor_id: str, survivor_id: str, frames: List[Dict[str, Any]], donor_kept: bool) -> bool:
    """Whether every one of ``frames`` is settled: at the survivor, or marked to stay with the donor. False: either
    conversation changed meanwhile and nothing moved."""
    bucket = storage.configured_screen_frames_bucket()
    if not bucket:
        raise RuntimeError('this host has no screen-frame bucket, so it cannot move merged pictures')
    # Another environment's frames never move. The delete of a donor whose row goes records their cleanup.
    arriving = [f['id'] for f in frames if frame_storage_bucket(f) == bucket and not f.get('moved_as')]
    if not arriving:
        return True
    attempt = {frame_id: str(uuid4()) for frame_id in arriving}
    # A failure from here on leaves its copies to the drain: the commit may have gone through unanswered.
    moved = screen_frames_db.move_conversation_screen_frames(
        uid,
        survivor_id,
        donor_id=donor_id,
        copies={fid: cid for fid, cid in attempt.items() if _copy_files(uid, donor_id, survivor_id, fid, cid)},
        bucket=bucket,
        donor_kept=donor_kept,
        choose=_fill_free_places,
    )
    # Still on the list: the copies the commit did not take.
    for frame_id in attempt.values():
        if record := screen_frames_db.get_screen_frame_cleanup(bucket, frame_id):
            screen_frame_store.finish_screen_frame_cleanup(record, bucket)
    return moved


def _fill_free_places(
    present: List[Dict[str, Any]], arriving: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """All of ``present`` and the newest arriving pictures that fit, with their roles; and what is left out. A
    picture whose bytes the survivor already has takes no place."""
    stored = {frame.get('canonical_sha256') for frame in present} - {None}
    newest_first = sorted(arriving, key=lambda frame: frame['captured_at'], reverse=True)
    fresh = [frame for frame in newest_first if frame.get('canonical_sha256') not in stored]
    taken = fresh[: max(0, MAX_FRAMES - len(present))]
    taken_ids = {frame['id'] for frame in taken}
    kept, _none = _apply_cap_and_roles(present, taken, max_persisted=len(present) + len(taken))
    return kept, [frame for frame in arriving if frame['id'] not in taken_ids]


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


def _assert_moved_files_exist(uid: str, donor_id: str) -> List[Dict[str, Any]]:
    """Refuse to delete a source while the note names its copy and the copy is not in the bucket. Returns what the
    donor holds now."""
    client = storage._get_storage_client()  # type: ignore[reportPrivateUsage]
    frames = screen_frames_db.get_conversation_screen_frames(uid, donor_id)
    for frame in frames:
        if not frame.get('moved_as'):
            continue
        bucket = client.bucket(screen_frames_db.frame_storage_bucket(frame))
        paths = storage.screen_frame_object_paths(uid, frame['moved_to'], frame['moved_as'])
        if all(bucket.blob(path).exists() for path in paths):
            continue
        if screen_frames_db.get_conversation_screen_frame_doc(uid, frame['moved_to'], frame['moved_as']) is not None:
            raise RuntimeError('a moved screen frame has no file, so its source stays')
    return frames
