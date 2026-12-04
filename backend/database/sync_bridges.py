"""Revision-fenced completion receipts for retained sync bridge tombstones."""

from datetime import datetime, timezone

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_firestore_client, run_transactional
from database.conversation_revisions import firestore_revision_datetime
from database.firestore_index_registry import SYNC_BRIDGE_PENDING_WAITERS_QUERY


def pending_bridge_waiter_ids(uid, target_id, *, limit=8, firestore_client=None):
    """Conversation ids still holding a ``sync_bridge_pending`` marker for ``target_id``.

    A bounded page: a single live capture accrues few donors, and a caller that
    needs the full set can sweep. No transcript or summary fields are read.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = SYNC_BRIDGE_PENDING_WAITERS_QUERY.build(
        client.collection('users').document(uid).collection('conversations'),
        {'target_id': target_id},
        field_filter_factory=FieldFilter,
    ).limit(limit)
    return [snapshot.id for snapshot in query.stream()]


def _as_utc(value):
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def stuck_bridge_target(target, *, updated_at=None, cutoff):
    """Whether a live-bridge target is a dead session, not a finishing capture.

    Only ``in_progress`` qualifies: ``processing`` means finalization already
    owns the session and will fire the waiter wake, and a terminal status lets
    the merge proceed on the next delivery. The heartbeat is the most recent
    capture write — ``updated_at`` (the document's update_time, or the stored
    field), else ``finished_at``, else ``created_at`` — and a target with
    nothing newer than ``cutoff`` has no live capture behind it (SCA-6640).
    """
    if not isinstance(target, dict) or target.get('deleted') or target.get('status') != 'in_progress':
        return False
    heartbeat = (
        _as_utc(updated_at)
        or _as_utc(target.get('updated_at'))
        or _as_utc(target.get('finished_at'))
        or _as_utc(target.get('created_at'))
    )
    return heartbeat is None or heartbeat <= cutoff


def abandon_sync_bridge_pending(uid, source_id, expected_target_id, *, stale_cutoff, firestore_client=None):
    """Clear a pending live-bridge marker whose target stayed live past its wait.

    The transaction re-reads the marker and refuses when it changed — a
    concurrent merge or a newer bridge wins, and the caller keeps its bounded
    wait for the next delivery to re-evaluate. It also re-reads the target and
    refuses when it no longer satisfies the stuck-session precondition: a
    target that finished between the caller's read and this commit must not be
    cut off from a merge the waiter wake can still expedite (SCA-6640).
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    conversations = client.collection('users').document(uid).collection('conversations')
    ref = conversations.document(source_id)
    target_ref = conversations.document(expected_target_id)

    @firestore.transactional
    def abandon(transaction):
        row = ref.get(transaction=transaction).to_dict()
        pending = (row or {}).get('sync_bridge_pending')
        if not isinstance(pending, dict) or pending.get('target_id') != expected_target_id:
            return False
        target_snapshot = target_ref.get(transaction=transaction)
        if not stuck_bridge_target(
            target_snapshot.to_dict(),
            updated_at=firestore_revision_datetime(getattr(target_snapshot, 'update_time', None)),
            cutoff=stale_cutoff,
        ):
            return False
        transaction.update(ref, {'sync_bridge_pending': firestore.DELETE_FIELD})
        return True

    return run_transactional(client, abandon, transient=True)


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
