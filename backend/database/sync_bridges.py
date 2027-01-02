"""Revision-fenced completion receipts for retained sync bridge tombstones."""

from contextlib import contextmanager
from uuid import uuid4

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional
from database.firestore_index_registry import SYNC_BRIDGE_PENDING_WAITERS_QUERY
from utils.sync.assignment_errors import SyncAudioWriterUnavailable


def pending_bridge_waiter_ids(uid, target_id, *, limit, firestore_client=None):
    """Conversation ids holding a ``sync_bridge_pending`` marker for ``target_id``."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = SYNC_BRIDGE_PENDING_WAITERS_QUERY.build(
        client.collection('users').document(uid).collection('conversations'),
        {'target_id': target_id},
        field_filter_factory=firestore.FieldFilter,
    ).limit(limit)
    return [snapshot.id for snapshot in query.stream()]


def mark_sync_bridge_cleaned(uid, source_id, revision, audio_target, *, firestore_client=None):
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(source_id)

    @firestore.transactional
    def mark(transaction):
        row = ref.get(transaction=transaction).to_dict()
        if not row or not row.get('deleted') or not row.get('sync_merged_into'):
            return False
        if row.get('sync_content_revision') != revision:
            return False
        transaction.update(ref, {'sync_bridge_cleaned_revision': revision, 'sync_bridge_audio_target': audio_target})
        return True

    # The body re-reads and refuses a moved revision, so it meets the
    # ``transient=True`` idempotency contract. The default path only restarts an
    # expired transaction id; a contended commit exhausts the SDK's same-id
    # replay and surfaces as a bare ValueError, failing finalize after intake
    # already persisted. A fresh transaction with bounded backoff re-reads and
    # converges instead.
    return run_transactional(client, mark, transient=True)


AUDIO_WRITERS = 'sync_audio_writers'
UPLOAD_REVISION = 'sync_audio_upload_revision'


@contextmanager
def audio_writer(uid, cid, *, bridge=False, firestore_client=None):
    """Fence the whole upload, even when the live row becomes a donor mid-write.

    Never recreate a vanished row or expire an uncertain GCS call. Distinct
    fields let concurrent uploads settle only their own token. Both updates
    invalidate an earlier Firestore update-time observation.
    """
    key = f'{AUDIO_WRITERS}.w{uuid4().hex}'
    # A replay writes to the survivor itself. Only independent chunk arrivals
    # advance its upload revision. Every mutation advances a donor's update time.
    patch: dict[str, object] = {key: True}
    if not bridge:
        patch[UPLOAD_REVISION] = firestore.Increment(1)
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        ref = client.collection('users').document(uid).collection('conversations').document(cid)
        ref.update(patch)
    except Exception as error:
        # Never upsert a missing target or write untracked audio. Let intake
        # resolve the current destination again before acknowledging the segment.
        raise SyncAudioWriterUnavailable('sync audio registration failed') from error

    def settle():
        try:
            ref.update({key: firestore.DELETE_FIELD})
        except Exception as error:
            raise SyncAudioWriterUnavailable('sync audio settlement failed') from error

    try:
        yield
    except Exception:
        # The bridge retains its original and publishes only on success. Replaying
        # a partial copy is safe. An uncertain chunk upload must stay fenced.
        if bridge:
            settle()
        raise
    settle()
