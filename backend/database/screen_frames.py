"""Firestore CRUD for the `screen_frames` conversation subcollection.

This is a conversation subcollection exactly like `photos` in
database/conversations.py: same transactional-write-checks-parent-exists
shape, same batch-delete-before-parent-delete requirement (Firestore does
not cascade subcollection deletes), same @prepare_for_read / @prepare_for_write
/ @set_data_protection_level decorator stack. The difference is that a
screen frame's bytes live in GCS, not inline base64 here — the composite
functions that also touch GCS live in utils/screen_frames/store.py, not in
this module, matching how delete_conversation_audio_files (GCS) is called
alongside conversations_db.delete_conversation (Firestore-only) rather
than folded into it.

It lives in its own module, split out of database/conversations.py, purely
because that file is already over the repo's product-file line-count
ratchet (.github/scripts/check_product_file_line_count_ratchet.py,
THRESHOLD 1500) and may not grow further without a declared exception. This
block was one cohesive, self-contained addition — the natural thing to
extract rather than excuse.
"""

import copy
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from google.cloud import firestore
from prometheus_client import Counter

from utils import encryption
from ._client import db, get_firestore_client
from database import transcript_multipart
from .conversation_merge_policy import source_has_merge_receipt
from .conversations import conversations_collection, is_soft_deleted, prepare_conversation_for_read
from .firestore_retry import FIRESTORE_NO_RETRY
from .helpers import set_data_protection_level, prepare_for_write, prepare_for_read
from .legal_holds import LEGAL_HOLDS_COLLECTION, _assert_hold_inactive  # type: ignore[reportPrivateUsage]

logger = logging.getLogger(__name__)

screen_frames_subcollection = 'screen_frames'
_ENCRYPTED_TEXT_FIELDS = ('caption', 'screen_summary')


class ScreenFrameMovePending(RuntimeError):
    """A merge could not move its pictures right now. They stay with their source, and the move is still owed."""


def _takes_frames(conversation: Optional[Mapping[str, Any]]) -> bool:
    """A manual merge gives every source its receipt, then settles its pictures and deletes it. One that arrived
    in between would be lost with the row."""
    return bool(conversation) and not is_soft_deleted(conversation) and not source_has_merge_receipt(conversation)


def _prepare_screen_frame_for_write(data: Dict[str, Any], uid: str, level: str) -> Dict[str, Any]:
    data = copy.deepcopy(data)
    data['data_protection_level'] = level
    if level == 'enhanced':
        # screen_summary and visible_participant_names are the notes evidence the
        # judge read off the pixels; they get the caption's protection.
        for field in _ENCRYPTED_TEXT_FIELDS:
            if isinstance(data.get(field), str):
                data[field] = encryption.encrypt(data[field], uid)
        if isinstance(data.get('visible_participant_names'), list):
            data['visible_participant_names'] = [
                encryption.encrypt(name, uid) if isinstance(name, str) else name
                for name in data['visible_participant_names']
            ]
    return data


def _decrypt_tolerant(value: Any, uid: str) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return encryption.decrypt(value, uid)
    except Exception:
        # Already decrypted, or never encrypted — same tolerance as _prepare_photo_for_read.
        return value


def _prepare_screen_frame_for_read(frame_data: Dict[str, Any], uid: str) -> Dict[str, Any]:
    # Typed to `prepare_for_read`'s actual contract — it maps over documents that already exist,
    # so it never hands this None. `_prepare_photo_for_read` declares Optional on both sides and
    # is not flagged only because the typecheck runs over changed files; copying that here would
    # be copying a latent mismatch. The falsy guard stays for an empty document, but it returns
    # the same shape it was given rather than None, which is what the caller is annotated for.
    if not frame_data:
        return frame_data
    data = copy.deepcopy(frame_data)
    level = data.get('data_protection_level')
    if level == 'enhanced':
        for field in _ENCRYPTED_TEXT_FIELDS:
            if field in data:
                data[field] = _decrypt_tolerant(data[field], uid)
        if isinstance(data.get('visible_participant_names'), list):
            data['visible_participant_names'] = [
                _decrypt_tolerant(name, uid) for name in data['visible_participant_names']
            ]
    return data


@prepare_for_read(decrypt_func=_prepare_screen_frame_for_read)
def get_conversation_screen_frames(uid: str, conversation_id: str, *, transaction: Any = None) -> List[Dict[str, Any]]:
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    frames_ref = conversation_ref.collection(screen_frames_subcollection)
    frames = frames_ref.stream() if transaction is None else frames_ref.stream(transaction=transaction)
    return [doc.to_dict() for doc in frames]


@set_data_protection_level(data_arg_name='frames')
@prepare_for_write(data_arg_name='frames', prepare_func=_prepare_screen_frame_for_write, preserve_result=True)
def store_conversation_screen_frames(
    uid: str,
    conversation_id: str,
    frames: List[Dict[str, Any]],
    *,
    firestore_client: Any = None,
) -> bool:
    """Upsert (merge) one or more screen_frame records.

    Used both for a brand-new write from the writer boundary and for an
    enforcement pass rewriting the role/rank of already-persisted survivors —
    merge=True means either use is a no-op on fields not present in the
    passed dict. Transactional and checks the parent conversation still
    exists, exactly like store_conversation_photos.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    frames_ref = conversation_ref.collection(screen_frames_subcollection)
    transaction = client.transaction()

    @firestore.transactional
    def _store(transaction) -> bool:
        conversation_snapshot = conversation_ref.get(transaction=transaction)
        raw = conversation_snapshot.to_dict() if getattr(conversation_snapshot, 'exists', False) else None
        if not _takes_frames(raw):
            return False
        for frame in frames:
            frame_id = frame['id']
            frame_ref = frames_ref.document(frame_id)
            transaction.set(frame_ref, frame, merge=True)
        transaction.update(conversation_ref, {'has_content': True})
        return True

    return _store(transaction)


def left_with_donor(frame: Mapping[str, Any]) -> bool:
    """A merge had no free place for this picture, so it stays with the hidden conversation it is in."""
    return bool(frame.get('moved_to')) and not frame.get('moved_as')


def is_shown(frame: Mapping[str, Any]) -> bool:
    """False for a picture a merge by hand had no free place for. It is part of the conversation, so whatever
    deletes the conversation or all its pictures deletes it, but nothing shows it and it takes no place."""
    return not frame.get('not_shown')


def move_conversation_screen_frames(
    uid: str,
    survivor_id: str,
    *,
    donor_id: str,
    copies: Mapping[str, str],
    bucket: str,
    donor_kept: bool,
    choose: Callable[[List[Dict[str, Any]], List[Dict[str, Any]]], Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]],
) -> bool:
    """Commit a merge's frame move. ``copies``: the donor's frame ids and the new ids their files are copied to.

    ``choose(present, arriving)`` returns the survivor's new set, which keeps all of ``present``, and the arriving
    frames that are left out of it. Both sides are read in the same transaction as the writes, so two donors at
    once keep the cap, two workers on one donor move a frame once, and a frame its owner deleted meanwhile does
    not come back. Every decided frame is marked on the donor, so no retry puts one that was left out where the
    owner has since removed another. ``donor_kept``: a frame left out stays with the donor (``left_with_donor``).
    Otherwise the donor's row goes next, so it moves too, ``not_shown``, as does one an earlier merge left out.
    A copy leaves the cleanup list in the commit that names it; one whose record ran out fails the move, because
    a drain may be deleting it.
    False, writing nothing, when either conversation is gone, was deleted, or has itself been merged away: the
    caller looks up where it went.
    """
    user_ref = db.collection('users').document(uid)
    survivor_ref = _conversation_ref(uid, survivor_id)
    donor_ref = _conversation_ref(uid, donor_id)
    survivor_frames = survivor_ref.collection(screen_frames_subcollection)
    donor_frames = donor_ref.collection(screen_frames_subcollection)

    @firestore.transactional
    def _move(transaction) -> bool:
        survivor = survivor_ref.get(transaction=transaction).to_dict()
        donor = donor_ref.get(transaction=transaction).to_dict()
        if survivor is None or not _takes_frames(survivor) or not donor:
            return False
        for conversation_id in (survivor_id, donor_id):
            tombstone = user_ref.collection('deleted_conversations').document(conversation_id)
            if tombstone.get(transaction=transaction).exists:
                return False
        _assert_hold_inactive(db.collection(LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=transaction))
        arriving: Dict[str, Dict[str, Any]] = {}
        left_out_before: Dict[str, Dict[str, Any]] = {}
        for frame_id, copy_id in copies.items():
            # Raw rows: an encrypted caption is keyed by the owner, so it moves as it is.
            row = donor_frames.document(frame_id).get(transaction=transaction).to_dict()
            if not row or row.get('moved_as') or (donor_kept and row.get('moved_to')):
                continue
            record = _cleanup_ref(bucket, copy_id).get(transaction=transaction).to_dict()
            if not record or record['created_at'] + _COPY_COMMIT_WITHIN < datetime.now(timezone.utc):
                raise ScreenFrameMovePending('the copied screen frames waited too long to be committed')
            frame = {**{name: row[name] for name in row if name not in ('moved_to', 'moved_as')}, 'id': copy_id}
            if left_with_donor(row) or not is_shown(row):
                left_out_before[copy_id] = frame
            else:
                arriving[copy_id] = frame
        stored = get_conversation_screen_frames(uid, survivor_id, transaction=transaction)
        present = own_frames(stored, bucket)
        donor_id_of = {copy_id: frame_id for frame_id, copy_id in copies.items()}
        if not donor_kept:
            # A repeated picture reuses the survivor's files. The donor receipt makes the same file check
            # and retry rules apply as for a fresh copy. Prefer visible, then newer, among donor duplicates.
            by_digest = {
                f['canonical_sha256']: f['id']
                for f in stored
                if frame_storage_bucket(f) == bucket and f.get('canonical_sha256')
            }
            newest = sorted(arriving.values(), key=lambda f: f['captured_at'], reverse=True)
            for frame in [*newest, *left_out_before.values()]:
                digest = frame.get('canonical_sha256')
                if not digest:
                    continue
                existing_id = by_digest.setdefault(digest, frame['id'])
                if existing_id != frame['id']:
                    transaction.update(
                        donor_frames.document(donor_id_of[frame['id']]),
                        {'moved_to': survivor_id, 'moved_as': existing_id},
                    )
                    arriving.pop(frame['id'], None)
                    left_out_before.pop(frame['id'], None)
        kept, left_out = choose(present, list(arriving.values()))
        moving = [frame for frame in kept if frame['id'] in arriving]
        left_out = [*left_out, *left_out_before.values()]
        if donor_kept:
            for frame in left_out:
                transaction.update(
                    donor_frames.document(donor_id_of[frame['id']]), {'moved_to': survivor_id, 'moved_as': None}
                )
        else:
            moving += [{**frame, 'not_shown': True, 'role': 'strip'} for frame in left_out]
        if not moving:
            return True
        for frame in moving:
            transaction.set(survivor_frames.document(frame['id']), frame)
            transaction.update(
                donor_frames.document(donor_id_of[frame['id']]), {'moved_to': survivor_id, 'moved_as': frame['id']}
            )
            transaction.delete(_cleanup_ref(bucket, frame['id']))
        for frame in kept:
            if frame['id'] not in arriving:
                transaction.update(
                    survivor_frames.document(frame['id']), {'role': frame['role'], 'rank': frame['rank']}
                )
        stays_private = not get_conversation_screenshot_sharing_enabled(donor) or (
            _is_private(donor) and not _is_private(survivor)
        )
        transaction.set(
            survivor_ref,
            {
                'has_content': True,
                **_state_payload(bucket, 'revision', firestore.Increment(1)),
                **({'screenshot_sharing_enabled': False} if stays_private else {}),
            },
            merge=True,
        )
        return True

    return _move(db.transaction())


def _is_private(conversation: Mapping[str, Any]) -> bool:
    return (conversation.get('visibility') or 'private') == 'private'


def delete_conversation_screen_frame_doc(uid: str, conversation_id: str, frame_id: str) -> bool:
    """Delete a single screen_frame Firestore document. GCS-agnostic — see
    utils.screen_frames.store.delete_screen_frame for the composite delete
    that also removes the GCS objects and cached signed URLs.
    """
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    frame_ref = conversation_ref.collection(screen_frames_subcollection).document(frame_id)
    snapshot = frame_ref.get()
    if not getattr(snapshot, 'exists', False):
        return False
    frame_ref.delete()
    return True


def delete_conversation_screen_frame_docs(uid: str, conversation_id: str) -> int:
    """Delete every screen_frame Firestore document for a conversation.

    IMPORTANT: Firestore does NOT cascade delete subcollections when you
    delete a parent document — this must run before the parent conversation
    doc is deleted, same contract as delete_conversation_photos.
    GCS-agnostic — see utils.screen_frames.store.delete_conversation_screen_frames.
    """
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    frames_ref = conversation_ref.collection(screen_frames_subcollection)

    frames = frames_ref.stream()
    deleted_count = 0
    batch = db.batch()
    batch_count = 0

    for frame_doc in frames:
        batch.delete(frame_doc.reference)
        batch_count += 1
        deleted_count += 1
        if batch_count >= 500:
            batch.commit()
            batch = db.batch()
            batch_count = 0

    if batch_count > 0:
        batch.commit()

    return deleted_count


# ---------------------------------------------------------------------------
# Per-environment frame state.
#
# Every frame doc records the bucket its bytes live in (`storage_bucket`), and
# the conversation-level markers (revision, the adjudication stamp, the
# selection fingerprint) are kept per bucket, so a host whose bucket differs
# can never hide, sign, or skip another bucket's frames. The bucket follows the
# customer data plane, not the compute project: the dev backends serve
# production Firestore, so they use the production bucket too and share its
# markers with the production hosts. Docs and markers written before the
# split carry no bucket; only dev ever had egress, so they belong to
# LEGACY_SCREEN_FRAMES_BUCKET and keep their original top-level fields as that
# bucket's state. Production-customer frames that dev wrote to that bucket
# are moved by scripts/migrate_screen_frames_to_data_plane_bucket.py.
# ---------------------------------------------------------------------------

LEGACY_SCREEN_FRAMES_BUCKET = 'based-hardware-dev-screen-frames'
_ENV_STATE_FIELD = 'screen_frames_env_state'
_LEGACY_STATE_FIELDS = {
    'revision': 'screen_frames_revision',
    'adjudicated_at': 'screen_frames_adjudicated_at',
    'selection_fingerprint': 'screen_frames_selection_fingerprint',
}


def frame_storage_bucket(frame: Dict[str, Any]) -> str:
    """The bucket holding a frame doc's bytes; legacy docs belong to dev."""
    bucket = frame.get('storage_bucket')
    return bucket if isinstance(bucket, str) and bucket else LEGACY_SCREEN_FRAMES_BUCKET


# Frames a host filtered out because their bytes live in another bucket. Low
# cardinality: `reason` is `legacy_unstamped` (no `storage_bucket`, mapped to
# LEGACY_SCREEN_FRAMES_BUCKET) or `foreign_bucket` (stamped with a different
# bucket). A non-zero rate on a data plane means notes and the screenshot UI
# are missing frames that the bucket migration has not moved yet.
SCREEN_FRAMES_FOREIGN_BUCKET_DROPPED_TOTAL = Counter(
    'screen_frames_foreign_bucket_dropped_total',
    'Screen-frame docs skipped because their bytes live in a bucket other than this host\'s',
    ['reason'],
)


def own_frames(frames: Iterable[Dict[str, Any]], bucket: Optional[str]) -> List[Dict[str, Any]]:
    """The shown frames whose recorded bucket is ``bucket``; none when no bucket is configured.

    Every skipped frame is counted and logged (bucket names only, no frame
    content), so a reader that silently loses frames to another bucket shows up.
    """
    if not bucket:
        return []
    kept: List[Dict[str, Any]] = []
    dropped: Dict[str, int] = {}
    unstamped = 0
    for frame in filter(is_shown, frames):
        frame_bucket = frame_storage_bucket(frame)
        if frame_bucket == bucket:
            kept.append(frame)
            continue
        dropped[frame_bucket] = dropped.get(frame_bucket, 0) + 1
        if not _has_stamped_bucket(frame):
            unstamped += 1
    if dropped:
        total = sum(dropped.values())
        if unstamped:
            SCREEN_FRAMES_FOREIGN_BUCKET_DROPPED_TOTAL.labels(reason='legacy_unstamped').inc(unstamped)
        if total - unstamped:
            SCREEN_FRAMES_FOREIGN_BUCKET_DROPPED_TOTAL.labels(reason='foreign_bucket').inc(total - unstamped)
        logger.warning(
            "screen_frame foreign-bucket frames skipped host_bucket=%s kept=%d dropped=%d unstamped=%d by_bucket=%s",
            bucket,
            len(kept),
            total,
            unstamped,
            ','.join(f'{name}:{count}' for name, count in sorted(dropped.items())),
        )
    return kept


def _has_stamped_bucket(frame: Dict[str, Any]) -> bool:
    bucket = frame.get('storage_bucket')
    return isinstance(bucket, str) and bool(bucket)


# Durable record of screen-frame bytes that must go and are not gone yet: another environment's bucket (dev and
# prod lack access to each other's), a delete storage refused, or a merge's copy that no doc names yet. A host of
# the environment that owns the bucket drains the records.
_CLEANUP_COLLECTION = 'screen_frame_cleanup'
CLEANUP_RETRY_AFTER = timedelta(hours=1)
# Well inside CLEANUP_RETRY_AFTER, so a copy a drain may delete can no longer be committed.
_COPY_COMMIT_WITHIN = timedelta(minutes=30)
# Records read per drain; those not due yet are skipped, so a few refused deletes do not hide the rest.
_CLEANUP_PAGE = 100


def _copying(bucket: str) -> str:
    # A host that runs older code drains every record under the plain name at once, even a copy in progress.
    return f'{bucket}#copying'


def _cleanup_ref(bucket: str, frame_id: str) -> Any:
    return db.collection(_CLEANUP_COLLECTION).document(f'{_state_key(bucket)}__{frame_id}')


def record_screen_frame_cleanup(
    bucket: str, uid: str, conversation_id: str, frame_id: str, object_paths: List[str], *, copying: bool = False
) -> None:
    """``copying``: written before a merge's copy, which has CLEANUP_RETRY_AFTER to finish before a drain takes it."""
    now = datetime.now(timezone.utc)
    _cleanup_ref(bucket, frame_id).set(
        {
            'bucket': _copying(bucket) if copying else bucket,
            'uid': uid,
            'conversation_id': conversation_id,
            'frame_id': frame_id,
            'object_paths': list(object_paths),
            'created_at': now,
            'retry_at': now + CLEANUP_RETRY_AFTER if copying else now,
        }
    )


def get_screen_frame_cleanup(bucket: str, frame_id: str) -> Optional[Dict[str, Any]]:
    ref = _cleanup_ref(bucket, frame_id)
    record = ref.get().to_dict()
    return {**record, 'id': ref.id} if record else None


def list_screen_frame_cleanups(bucket: str, limit: int) -> List[Dict[str, Any]]:
    """Up to ``limit`` records whose bytes may be deleted now."""
    query = db.collection(_CLEANUP_COLLECTION).where('bucket', 'in', [bucket, _copying(bucket)]).limit(_CLEANUP_PAGE)
    now = datetime.now(timezone.utc)
    records = [{**(doc.to_dict() or {}), 'id': doc.id} for doc in query.stream()]
    return [record for record in records if (record.get('retry_at') or now) <= now][:limit]


def postpone_screen_frame_cleanup(doc_id: str) -> None:
    retry_at = datetime.now(timezone.utc) + CLEANUP_RETRY_AFTER
    db.collection(_CLEANUP_COLLECTION).document(doc_id).update({'retry_at': retry_at})


def delete_screen_frame_cleanup(doc_id: str) -> None:
    db.collection(_CLEANUP_COLLECTION).document(doc_id).delete()


def _state_key(bucket: str) -> str:
    return re.sub(r'[^A-Za-z0-9_]', '_', bucket)


def _state_payload(bucket: str, field: str, value: Any) -> Dict[str, Any]:
    if bucket == LEGACY_SCREEN_FRAMES_BUCKET:
        return {_LEGACY_STATE_FIELDS[field]: value}
    return {_ENV_STATE_FIELD: {_state_key(bucket): {field: value}}}


def _rpc_bounds(rpc_timeout: Optional[float]) -> Dict[str, Any]:
    # A caller with a deadline gets one attempt within it: no library retry past the bound.
    return {'timeout': rpc_timeout, 'retry': FIRESTORE_NO_RETRY} if rpc_timeout is not None else {}


def _read_state(conversation_ref: Any, bucket: str, field: str, rpc_timeout: Optional[float] = None) -> Any:
    bounds = _rpc_bounds(rpc_timeout)
    if bucket == LEGACY_SCREEN_FRAMES_BUCKET:
        snapshot = conversation_ref.get(field_paths=[_LEGACY_STATE_FIELDS[field]], **bounds)
        return (snapshot.to_dict() or {}).get(_LEGACY_STATE_FIELDS[field])
    snapshot = conversation_ref.get(field_paths=[_ENV_STATE_FIELD], **bounds)
    state = (snapshot.to_dict() or {}).get(_ENV_STATE_FIELD)
    scoped = state.get(_state_key(bucket)) if isinstance(state, dict) else None
    return scoped.get(field) if isinstance(scoped, dict) else None


def _conversation_ref(uid: str, conversation_id: str) -> Any:
    return db.collection('users').document(uid).collection(conversations_collection).document(conversation_id)


def _merge_state_if_live(conversation_ref: Any, payload: Dict[str, Any]) -> bool:
    """Merge screen-frame state onto a live conversation only.

    A merge-set on a deleted conversation would recreate it as a stub holding
    nothing but this marker, so the parent is read in the same transaction,
    exactly like store_conversation_screen_frames.
    """

    @firestore.transactional
    def _merge(transaction) -> bool:
        snapshot = conversation_ref.get(transaction=transaction)
        raw = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not raw or is_soft_deleted(raw):
            return False
        transaction.set(conversation_ref, payload, merge=True)
        return True

    return _merge(db.transaction())


def get_conversation_screen_frame_doc(uid: str, conversation_id: str, frame_id: str) -> Dict[str, Any] | None:
    """One frame doc's raw fields (no decryption) — enough to check its bucket."""
    snapshot = _conversation_ref(uid, conversation_id).collection(screen_frames_subcollection).document(frame_id).get()
    if not getattr(snapshot, 'exists', False):
        return None
    return snapshot.to_dict() or {}


def bump_conversation_screen_frames_revision(uid: str, conversation_id: str, *, bucket: str) -> int:
    """Atomically increment and return this bucket's ConversationScreenFrameSet
    revision counter. Called once per enforcement pass (contract §7) — never per read.
    A deleted or missing conversation is left alone and reads 0.
    """
    conversation_ref = _conversation_ref(uid, conversation_id)
    if not _merge_state_if_live(conversation_ref, _state_payload(bucket, 'revision', firestore.Increment(1))):
        return 0
    return int(_read_state(conversation_ref, bucket, 'revision') or 0)


def get_conversation_screen_frames_revision(uid: str, conversation_id: str, *, bucket: str) -> int:
    return int(_read_state(_conversation_ref(uid, conversation_id), bucket, 'revision') or 0)


def mark_conversation_screen_frames_adjudicated(
    uid: str, conversation_id: str, *, selection_fingerprint: str, bucket: str
) -> Optional[datetime]:
    """Record that an adjudication pass ran for this conversation, whatever it decided.

    Distinct from the revision counter on purpose. `screen_frames_revision` only moves when a
    frame was actually approved and persisted, so it cannot tell "never attempted" apart from
    "attempted, and every candidate was rejected" — both read 0.

    That difference matters more than a counter usually would. The candidates rejected on such a
    pass are exactly the sensitive ones: the credentials, the DM window, the inbox. Without this
    marker the client re-selects and re-uploads those same frames every time the note is reopened,
    which turns the privacy gate into a repeating egress of the material it exists to refuse.

    Scoped to `bucket`: a dev pass must not make a prod client skip adjudication.
    Returns None, writing nothing, when the conversation is deleted or missing.
    """
    stamp = datetime.now(timezone.utc)
    payload = _state_payload(bucket, 'adjudicated_at', stamp)
    fingerprint_payload = _state_payload(bucket, 'selection_fingerprint', selection_fingerprint)
    if _ENV_STATE_FIELD in payload:
        payload[_ENV_STATE_FIELD][_state_key(bucket)].update(fingerprint_payload[_ENV_STATE_FIELD][_state_key(bucket)])
    else:
        payload.update(fingerprint_payload)
    if not _merge_state_if_live(_conversation_ref(uid, conversation_id), payload):
        return None
    return stamp


def get_conversation_screen_frames_adjudicated_at(
    uid: str, conversation_id: str, *, bucket: str, rpc_timeout: Optional[float] = None
):
    return _read_state(_conversation_ref(uid, conversation_id), bucket, 'adjudicated_at', rpc_timeout)


def get_conversation_screen_frames_marker(
    uid: str, conversation_id: str, *, bucket: str, rpc_timeout: Optional[float] = None
) -> tuple[Any, Any]:
    """This bucket's (adjudicated_at, selection_fingerprint), in one bounded read."""
    ref = _conversation_ref(uid, conversation_id)
    bounds = _rpc_bounds(rpc_timeout)
    if bucket == LEGACY_SCREEN_FRAMES_BUCKET:
        paths = [_LEGACY_STATE_FIELDS['adjudicated_at'], _LEGACY_STATE_FIELDS['selection_fingerprint']]
        data = ref.get(field_paths=paths, **bounds).to_dict() or {}
        return data.get(paths[0]), data.get(paths[1])
    state = (ref.get(field_paths=[_ENV_STATE_FIELD], **bounds).to_dict() or {}).get(_ENV_STATE_FIELD)
    scoped = state.get(_state_key(bucket)) if isinstance(state, dict) else None
    scoped = scoped if isinstance(scoped, dict) else {}
    return scoped.get('adjudicated_at'), scoped.get('selection_fingerprint')


_CONTENT_WINDOW_FIELDS = [
    'started_at',
    'finished_at',
    'transcript_segments',
    'transcript_segments_compressed',
    'data_protection_level',
    'audio_timeline',
    'external_data',
]


def get_conversation_content_window_fields(
    uid: str,
    conversation_id: str,
    *,
    rpc_timeout: Optional[float] = None,
    deadline_monotonic: Optional[float] = None,
) -> Dict[str, Any] | None:
    """Only what the content window needs (decoded segments), in one bounded read."""
    local_deadline = (
        transcript_multipart.ReadDeadline.start(rpc_timeout)
        if rpc_timeout is not None
        else transcript_multipart.ReadDeadline.start()
    )
    if deadline_monotonic is not None:
        # Queue time consumes the caller's budget before this worker starts.
        local_deadline = transcript_multipart.ReadDeadline(min(local_deadline.expires_at, deadline_monotonic))
    with transcript_multipart.use_read_deadline(local_deadline) as deadline:
        snapshot = _conversation_ref(uid, conversation_id).get(
            field_paths=_CONTENT_WINDOW_FIELDS, **_rpc_bounds(deadline.remaining())
        )
        if not getattr(snapshot, 'exists', False):
            return None
        return prepare_conversation_for_read(snapshot.to_dict() or {}, uid)


def get_conversation_screen_frames_selection_fingerprint(uid: str, conversation_id: str, *, bucket: str):
    return _read_state(_conversation_ref(uid, conversation_id), bucket, 'selection_fingerprint')


def get_conversation_screenshot_sharing_enabled(conversation: Mapping[str, Any]) -> bool:
    """Default true for a conversation that predates this field (David's
    ruling 2026-08-20)."""
    value = conversation.get('screenshot_sharing_enabled')
    return True if value is None else bool(value)


def set_conversation_screenshot_sharing_enabled(uid: str, conversation_id: str, enabled: bool) -> None:
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    conversation_ref.update({'screenshot_sharing_enabled': enabled})
