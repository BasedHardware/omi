"""Revision-fenced completion receipts for retained sync bridge tombstones."""

from google.cloud import firestore

from database._client import get_firestore_client, run_transactional
from utils.sync.bridge_pending import FIELD as BRIDGE_PENDING_FIELD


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


def abandon_sync_bridge_pending(uid, source_id, target_id, *, firestore_client=None):
    """Drop a pending live-bridge intent whose target is terminally stuck.

    Fenced to the exact pending intent: a row that was meanwhile re-bridged at a
    different target, or that had its marker consumed, refuses the clear and the
    caller defers again instead of abandoning a newer wait (SCA-6640).
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(source_id)

    @firestore.transactional
    def abandon(transaction):
        pending = (ref.get(transaction=transaction).to_dict() or {}).get(BRIDGE_PENDING_FIELD)
        if not isinstance(pending, dict) or pending.get('target_id') != target_id:
            return False
        transaction.update(ref, {BRIDGE_PENDING_FIELD: firestore.DELETE_FIELD})
        return True

    return run_transactional(client, abandon, transient=True)
