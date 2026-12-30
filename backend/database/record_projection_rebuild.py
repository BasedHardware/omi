"""Content-free playback repair debt; no seal, producer-token or object authority."""

import hashlib
import json
from datetime import datetime, timezone

from google.cloud import firestore
from prometheus_client import Counter
from google.api_core.exceptions import FailedPrecondition, NotFound

from config.sync_playback_audio_files import pack_spans_enabled
from models.playback_spans import matches_projection, pack_audio_file
from database.go_conversation_purge import GO_SESSION_BINDING
from database._client import get_firestore_client, run_transactional
from utils.firestore_document_size import estimate_firestore_document_bytes, estimate_firestore_value_bytes
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, assert_batch_write_allowed

PLAYBACK_LIST_SAVES = Counter(
    'omi_playback_list_saves_total',
    'Attempts to save rebuilt playback lists',
    ['caller', 'outcome'],
)
PACK_MISMATCH = Counter(
    'omi_playback_span_roundtrip_failures_total',
    'Projection writes refused because packed audio did not decode exactly',
)
COLLECTION = 'record_projection_rebuild_jobs'
KIND = 'record_projection_rebuild_due'
MAX_MARKERS_PER_BATCH = 256
# The transcript shares this row's 1 MiB, and text comes first: a list may not grow past either size.
MAX_AUDIO_LIST_BYTES = 128 * 1024
MAX_ROW_BYTES = 900 * 1024


def marker_id(uid, cid):
    for value in (uid, cid):
        if not isinstance(value, str) or not value or '/' in value or len(value.encode()) > 256:
            raise ValueError('bounded projection owner required')
    return hashlib.sha256(json.dumps([uid, cid], separators=(',', ':')).encode()).hexdigest()


def marker_ref(client, uid, cid):
    return client.collection(COLLECTION).document(marker_id(uid, cid))


def retire_terminal(doc, uid, cid, *, client, timeout):
    """Retire the observed marker only while its conversation is terminal."""
    owner = client.collection('users').document(uid).collection('conversations').document(cid)

    @firestore.transactional
    def commit(tx):
        row = owner.get(transaction=tx, field_paths=['deleted', 'discarded'], timeout=timeout, retry=None)
        data = row.to_dict() or {}
        if row.exists and not (data.get('deleted') or data.get('discarded')):
            return False
        observed = doc.reference.get(transaction=tx, field_paths=['kind'], timeout=timeout, retry=None)
        if not observed.exists or observed.update_time != doc.update_time:
            raise FailedPrecondition('projection marker changed')
        tx.delete(doc.reference)
        return True

    return run_transactional(client, commit, attempts=1, initial_transaction=client.transaction(max_attempts=1))


def mark_due(uid, cid, *, firestore_client=None, transaction=None):
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = marker_ref(client, uid, cid)
    data = {'kind': KIND, 'owner_id': uid, 'conversation_id': cid}
    if transaction is not None:
        # Refresh even an existing marker. A consumer may still hold the previous update_time.
        transaction.set(ref, {**data, 'requested_at': firestore.SERVER_TIMESTAMP})
    else:
        ref.set({**data, 'requested_at': datetime.now(timezone.utc)}, timeout=5, retry=None)


def pending(uid, cid, *, firestore_client=None):
    client = firestore_client if firestore_client is not None else get_firestore_client()
    return client.collection(COLLECTION).document(marker_id(uid, cid)).get(field_paths=['kind']).exists


def pending_version(uid, cid, *, firestore_client=None):
    """One bounded point read for demand repair and version-conditional retirement."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = (
        client.collection(COLLECTION).document(marker_id(uid, cid)).get(field_paths=['kind'], timeout=1, retry=None)
    )
    return snapshot.update_time if snapshot.exists else None


def preflight_projection(uid, cid, *, firestore_client=None):
    """Consent/privacy authority before demand discovery; commit still rechecks."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshots = {}
    try:
        assert_batch_write_allowed(client, None, uid, conversation_ids=(cid,), snapshots=snapshots)
    except BatchPrivacyBlocked:
        return False
    row = snapshots.get('conversations', {}).get(cid)
    return bool(
        row
        and not row.get('deleted')
        and not row.get('discarded')
        and row.get('private_cloud_sync_enabled') is not False
        and snapshots.get('user', {}).get('private_cloud_sync_enabled', True)
    )


def mark_many(uid, conversation_ids, *, firestore_client=None):
    """One bounded cleanup RPC, rather than one timeout per socket obligation."""
    owners = set(conversation_ids)
    if not 0 < len(owners) <= MAX_MARKERS_PER_BATCH:
        raise ValueError('bounded projection marker batch required')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    batch = client.batch()
    requested_at = datetime.now(timezone.utc)
    for cid in owners:
        ref = client.collection(COLLECTION).document(marker_id(uid, cid))
        batch.set(ref, {'kind': KIND, 'owner_id': uid, 'conversation_id': cid, 'requested_at': requested_at})
    results = batch.commit(timeout=1, retry=None)
    # WriteResult order matches this batch's write order. Retire only that exact
    # committed version; another producer/repair request must survive.
    return {cid: result.update_time for cid, result in zip(owners, results)}


def retire_observed(uid, cid, *, observed_update_time, firestore_client=None):
    """Delete acknowledged metadata debt only if no writer replaced its version."""
    if observed_update_time is None:
        raise ValueError('observed projection marker version required')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection(COLLECTION).document(marker_id(uid, cid))
    try:
        ref.delete(option=client.write_option(last_update_time=observed_update_time), timeout=1, retry=None)
    except (FailedPrecondition, NotFound):
        return False
    return True


def retire_stale(uid, cid, *, observed_update_time, raw_invalid=False, allow_legacy=False, firestore_client=None):
    """Retire observed empty or invalid-raw debt with a transactionally clear producer map.

    Legacy callers may allow an absent map for an old, inactive marker. Reading
    both documents makes a producer mint or marker replacement before commit
    conflict with deletion. This never clears or interprets producer tokens.
    """
    if observed_update_time is None:
        raise ValueError('observed projection marker version required')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    marker = client.collection(COLLECTION).document(marker_id(uid, cid))
    owner = client.collection('users').document(uid).collection('conversations').document(cid)

    @firestore.transactional
    def commit(tx):
        observed = marker.get(transaction=tx)
        if not observed.exists or observed.update_time != observed_update_time:
            return 'changed'
        snapshot = owner.get(transaction=tx)
        row = snapshot.to_dict() or {}
        sessions = row.get('record_upload_sessions')
        empty = isinstance(sessions, dict) and not sessions
        legacy = (
            allow_legacy
            and 'record_upload_sessions' not in row
            and row.get('status') not in {'in_progress', 'processing'}
            and not row.get('audio_files')
        )
        if not snapshot.exists or not (empty or legacy):
            return 'producer_fenced'
        tx.delete(marker)
        return 'retired_raw_invalid' if raw_invalid else 'retired_no_objects'

    return run_transactional(client, commit, transient=True)


def go_only(conversation_id, row) -> bool:
    """Whether Go created the row and nothing was merged or assigned into it.

    Go names a row it creates after its session, and no Python path creates one under such a name: a live recording's
    is a UUID and sync and merges make their own. Python and Go assignments and every merge store ``sync_merged_from``,
    an assignment that merged nothing an empty one.
    """
    return row.get(GO_SESSION_BINDING) == conversation_id and row.get('sync_merged_from') is None


def verified_packing(files):
    """Return the exact compact list, or refuse the write on any discrepancy."""
    packed = [pack_audio_file(file) for file in files]
    if not all(matches_projection(file, candidate) for file, candidate in zip(files, packed, strict=True)):
        PACK_MISMATCH.inc()
        return None
    return packed


def playback_too_large(row, patch):
    for field, value in patch.items():
        size = estimate_firestore_value_bytes(value)
        if size > estimate_firestore_value_bytes(row.get(field) or []) and (
            size > MAX_AUDIO_LIST_BYTES or estimate_firestore_document_bytes({**row, **patch}, None) > MAX_ROW_BYTES
        ):
            return True
    return False


def pack_for_save(row, files):
    """Keep packed lists packed, even when the replacement fits without packing."""
    packed = any(isinstance(f.get('chunk_spans'), str) for f in row.get('audio_files') or [])
    if packed or (pack_spans_enabled() and playback_too_large(row, {'audio_files': files})):
        return verified_packing(files)
    return files


class IndexUnavailable(RuntimeError):
    def __init__(self, outcome: str):
        super().__init__(outcome)
        self.outcome = outcome


def is_index_card(row) -> bool:
    return bool(row) and (row.get('recording_pieces') is not None or row.get('v3_derived') is True)


def source_publication_held(row) -> bool:
    return bool(
        row
        and (
            row.get('deleted_spans')
            or row.get('v3_audio_purge_pending')
            or row.get('v3_audio_erased')
            or row.get('deleted')
            or row.get('discarded')
            or row.get('is_locked')
        )
    )


def index_owner(uid, cid, *, firestore_client=None):
    """Read the source row and privacy generation before listing objects."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshots = {}
    try:
        generation = assert_batch_write_allowed(client, None, uid, conversation_ids=(cid,), snapshots=snapshots)
    except BatchPrivacyBlocked as blocked:
        if blocked.reason in {
            BatchPrivacyReason.ACCOUNT_DELETED,
            BatchPrivacyReason.ACCOUNT_MISSING,
            BatchPrivacyReason.CONVERSATION_DELETED,
        }:
            raise IndexUnavailable('gone') from blocked
        raise IndexUnavailable('held') from blocked
    row = snapshots.get('conversations', {}).get(cid)
    if not row:
        raise IndexUnavailable('gone')
    if row.get('deleted') or row.get('discarded'):
        raise IndexUnavailable('gone')
    if (
        row.get('private_cloud_sync_enabled') is False
        or snapshots.get('user', {}).get('private_cloud_sync_enabled', True) is False
        or row.get('is_locked')
        or source_publication_held(row)
    ):
        raise IndexUnavailable('held')
    return row, generation


def apply_index(uid, cid, row, generation, files, *, firestore_client=None):
    """Commit a fill or verified growth after rechecking owner, role, consent and prior index."""
    expected = row.get('audio_files') or []

    def guard(tx, current, owner):
        if source_publication_held(current) or is_index_card(current):
            raise IndexUnavailable('held')
        if current.get('recording') != row.get('recording'):
            raise IndexUnavailable('held')
        if account_recording_policy_denies(owner):
            raise IndexUnavailable('held')

    try:
        applied = apply_projection(
            uid,
            cid,
            {'audio_files': files},
            expected_audio_files=expected,
            firestore_client=firestore_client,
            skip_unchanged=True,
            guard=guard,
            expected_generation=generation,
        )
    except IndexUnavailable:
        raise
    if applied is False:
        raise IndexUnavailable('gone')
    if applied == 'too_large':
        raise IndexUnavailable('held')
    current = get_firestore_client() if firestore_client is None else firestore_client
    snapshot = (
        current.collection('users')
        .document(uid)
        .collection('conversations')
        .document(cid)
        .get(field_paths=['audio_files'])
    )
    stored = (snapshot.to_dict() or {}).get('audio_files') or []
    if applied is None:
        # apply_projection returns None after a committed write while a live producer still holds the row.
        if stored and stored != expected:
            return stored
        raise IndexUnavailable('held')
    return stored or files


def apply_projection(
    uid,
    cid,
    payload,
    *,
    expected_audio_files,
    firestore_client=None,
    skip_unchanged=False,
    chunks_only=False,
    guard=None,
    expected_generation=None,
):
    """Deletion intent and projection CAS share the commit. ``too_large`` wrote nothing: the row keeps the list it
    has, and pieces past it stay stored but unlisted."""
    from database.conversations import AudioFilesChanged, audio_files_revision, retain_aliases

    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(cid)

    @firestore.transactional
    def commit(tx):
        snapshot = ref.get(transaction=tx)
        if not snapshot.exists:
            return False
        row = snapshot.to_dict() or {}
        if row.get('deleted') or row.get('discarded') or row.get('private_cloud_sync_enabled') is False:
            return False
        try:
            snapshots = {}
            generation = assert_batch_write_allowed(
                client,
                tx,
                uid,
                conversation_ids=(cid,),
                expected_generation=expected_generation,
                live=guard is not None,
                snapshots=snapshots,
            )
            if expected_generation is not None and generation != expected_generation:
                return None
            if guard is not None:
                guard(tx, row, snapshots['user'])
        except IndexUnavailable:
            return None
        except BatchPrivacyBlocked as blocked:
            if blocked.reason in {
                BatchPrivacyReason.ACCOUNT_DELETED,
                BatchPrivacyReason.ACCOUNT_MISSING,
                BatchPrivacyReason.CONVERSATION_DELETED,
            }:
                return False
            return None  # Migration, generation holds and unknown refusals retain debt without a write.
        # A merge can add raw sources without changing audio_files while the saver lists chunks.
        if chunks_only and (not go_only(cid, row) or row.get('status') == 'merging' or row.get('merge_job_id')):
            return None
        if audio_files_revision(row.get('audio_files') or []) != audio_files_revision(expected_audio_files):
            raise AudioFilesChanged('audio projection changed')
        current = row.get('audio_files') or []
        projected = retain_aliases(payload['audio_files'], current)
        projected = pack_for_save(row, projected)
        if projected is None:
            return None
        if playback_too_large(row, {'audio_files': projected}):
            return 'too_large'
        if skip_unchanged and projected == current:
            if row.get('record_upload_sessions'):
                return None
            # An existing recording marker may owe a wake after a previous
            # write committed and the worker stopped before marking v3 pending.
            return 'wake_pending' if row.get('recording') else 'unchanged'
        tx.update(ref, {'audio_files': projected})
        # A retained socket worker may still publish a later tail. Its existing
        # producer fence is read-only here: repair never clears or seals it.
        return None if row.get('record_upload_sessions') else True

    return run_transactional(client, commit, transient=True)
