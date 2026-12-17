"""Commit Go purge notices with deletion and retry them independently of Python purge jobs."""

import hashlib
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from config.go_batch import workerd_url
from database.pipeline_ledger import ledger_ref

GO_SESSION_BINDING = 'sync_batch_session_id'


def arm(writer, client, uid, conversation_id, row):
    if not row.get(GO_SESSION_BINDING):
        return
    from database.conversation_batch_purge_jobs import COLLECTION

    # Older dispatchers query due_at/post_window_due_at. Coalescers query uid.
    # This distinct row has none of those fields, so they cannot complete it.
    key = hashlib.sha256(f'go-conversation-notice\x00{uid}\x00{conversation_id}'.encode()).hexdigest()
    writer.set(
        client.collection(COLLECTION).document(key),
        {'go_owner': uid, 'conversation_id': conversation_id, 'go_notice_due_at': firestore.SERVER_TIMESTAMP},
    )


def delete_document(client, conversation_ref, uid, conversation_id):
    """Remove the conversation and its ledger row in the same commit as the notice."""
    from database._client import run_transactional

    @firestore.transactional
    def commit(transaction):
        row = conversation_ref.get(field_paths=[GO_SESSION_BINDING], transaction=transaction).to_dict() or {}
        arm(transaction, client, uid, conversation_id, row)
        transaction.delete(conversation_ref)
        # A retry can treat a tombstone plus missing parent as already erased.
        # Never leave the sibling ledger for a later RPC that may not run.
        transaction.delete(ledger_ref(client, uid, conversation_id))

    run_transactional(client, commit, transient=True)


def reconcile(limit: int = 4) -> int:
    """Only a 204 completes the notice; SQL coalesces duplicate deliveries."""
    if not workerd_url():
        return 0

    from database._client import get_firestore_client
    from database.batch_go_privacy import push_conversation_deletion
    from database.conversation_batch_purge_jobs import COLLECTION
    from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted

    client = get_firestore_client()
    now = datetime.now(timezone.utc)
    due = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('go_notice_due_at', '<=', now))
        .order_by('go_notice_due_at')
        .limit(limit)
    )
    completed = 0
    for snapshot in list(due.stream(timeout=3, retry=None)):
        row = snapshot.to_dict()
        uid = row['go_owner']
        acknowledged = False
        wait = timedelta(minutes=5)
        try:
            assert_account_deletion_permitted(uid)
            acknowledged = push_conversation_deletion(uid, row['conversation_id'], required=True)
        except LegalHoldActive:
            wait = timedelta(hours=1)

        # A rearm that commits while this RPC is in flight is still owed.
        version = client.write_option(last_update_time=snapshot.update_time)
        try:
            if acknowledged:
                snapshot.reference.delete(option=version, timeout=3, retry=None)
                completed += 1
            else:
                snapshot.reference.update({'go_notice_due_at': now + wait}, option=version, timeout=3, retry=None)
        except (FailedPrecondition, NotFound):
            continue
    return completed
