"""Revision-fenced completion receipts for retained sync bridge tombstones."""

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_firestore_client, run_transactional
from database.firestore_index_registry import SYNC_BRIDGE_PENDING_WAITERS_QUERY


def pending_bridge_waiter_ids(uid, target_id, *, limit, firestore_client=None):
    """Conversation ids holding a ``sync_bridge_pending`` marker for ``target_id``."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = SYNC_BRIDGE_PENDING_WAITERS_QUERY.build(
        client.collection('users').document(uid).collection('conversations'),
        {'target_id': target_id},
        field_filter_factory=FieldFilter,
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
