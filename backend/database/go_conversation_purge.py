"""Commit Go purge notices with deletion and retry them independently of Python purge jobs."""

import hashlib
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from config.go_batch import workerd_url

GO_SESSION_BINDING = 'sync_batch_session_id'
MAX_MERGE_HOPS = 16
# Identity, policy and the merge job's own markers. Never words, titles or times.
REDIRECT_FIELDS = (
    'uid',
    'data_protection_level',
    'is_locked',
    GO_SESSION_BINDING,
    'sync_batch_session_revision',
    'merge_job_id',
    'transcript_corrections_moved_to',
)


def arm(writer, client, uid, conversation_id, row):
    if not row.get(GO_SESSION_BINDING):
        return
    _arm(writer, client, uid, conversation_id, 'go_notice_due_at')


def fresh_sources(tx, tombstones, recordings, card_id, cascade):
    # A new card may retain a link to an earlier independent deletion.
    # Leave those sources on their existing path. All reads precede writes.
    return {
        rid
        for rid, recording in recordings.items()
        if cascade
        and recording.get('recording')
        and not recording.get('deleted')
        and not recording.get('v3_audio_erased')
        and recording.get('claims')
        and all(c['conversation_id'] == card_id for c in recording['claims'])
        and not tombstones.document(rid).get(transaction=tx).exists
    }


def release_fields(recording, card_id, remaining, cascade):
    # A stale link does not own the source. Persist a real last release
    # even if processing must complete before the purge.
    if recording.get('v3_backfill_run') or len(remaining) == len(recording.get('claims') or []):
        return {}
    if cascade and not remaining:
        return {'v3_go_source_release': card_id}
    if 'v3_go_source_release' in recording:
        return {'v3_go_source_release': firestore.DELETE_FIELD}
    return {}


def source_closure_matches(row, intent):
    # A new card can still point to an older, separately deleted source.
    # Only create a new closure or retry the very same marked release.
    if not intent.exists:
        return not row.get('deleted') and not row.get('v3_audio_erased')
    marker = intent.to_dict() or {}
    return marker.get('v3_source_notice') is True and marker.get('v3_source_card') == row['v3_go_source_release']


def close_recording(writer, client, uid, rid, row, tombstones, exists, now):
    # The inferred Go purge reads the marker before acting on a deleted row.
    source = row.get('v3_go_source_release')
    if not exists:
        intent = {'conversation_id': rid, 'deleted_at': now, 'created_at': row.get('created_at')}
        if source:
            intent.update({'v3_source_notice': True, 'v3_source_card': source})
        writer.set(tombstones.document(rid), intent)
    if source:
        arm_source(writer, client, uid, rid)
    else:
        arm(writer, client, uid, rid, row)


def arm_source(writer, client, uid, recording_id):
    # Old dispatchers must never send a recording as an ordinary conversation.
    _arm(writer, client, uid, recording_id, 'go_source_due_at')


def _arm(writer, client, uid, conversation_id, due):
    from database.conversation_batch_purge_jobs import COLLECTION

    # Older dispatchers query due_at/post_window_due_at. Coalescers query uid.
    # This distinct row has none of those fields, so they cannot complete it.
    kind = 'go-conversation-notice' if due == 'go_notice_due_at' else 'go-source-notice'
    key = hashlib.sha256(f'{kind}\x00{uid}\x00{conversation_id}'.encode()).hexdigest()
    writer.set(
        client.collection(COLLECTION).document(key),
        {'go_owner': uid, 'conversation_id': conversation_id, due: firestore.SERVER_TIMESTAMP},
    )


def _tombstoned(transaction, user_ref, conversation_id):
    return user_ref.collection('deleted_conversations').document(conversation_id).get(transaction=transaction).exists


def _living_survivor(transaction, user_ref, conversation_id):
    """The live row that now holds a merge target's words, or None once it is deleted."""
    for _ in range(MAX_MERGE_HOPS):
        if _tombstoned(transaction, user_ref, conversation_id):
            return None
        ref = user_ref.collection('conversations').document(conversation_id)
        snapshot = ref.get(field_paths=['deleted', 'sync_merged_into'], transaction=transaction)
        row = snapshot.to_dict() or {}
        if snapshot.exists and not row.get('deleted'):
            return ref
        conversation_id = row.get('sync_merged_into')
        if not conversation_id:
            return None
    return None


def delete_document(client, conversation_ref, uid, conversation_id, merged_into=None):
    """Read the binding and remove the conversation in the same commit as the notice.

    A merge is not a deletion. While the merged row lives, a Go-bound source keeps a redirect with
    no content instead of owing a purge, and the merged row lists it so that deleting the merged
    row also purges the source.
    """
    from database._client import run_transactional

    fields = [GO_SESSION_BINDING] if merged_into is None else [*REDIRECT_FIELDS, 'sync_content_revision']

    @firestore.transactional
    def commit(transaction):
        row = conversation_ref.get(field_paths=fields, transaction=transaction).to_dict() or {}
        survivor = None
        if merged_into and row.get(GO_SESSION_BINDING):
            user_ref = client.collection('users').document(uid)
            # The owner can delete a source while its merge runs. That deletion wins.
            if not _tombstoned(transaction, user_ref, conversation_id):
                survivor = _living_survivor(transaction, user_ref, merged_into)
        if survivor is not None:
            # The shape of the redirects that automatic merges keep, so their readers follow it.
            redirect = {field: row[field] for field in REDIRECT_FIELDS if row.get(field) is not None}
            redirect.update(
                {
                    'id': conversation_id,
                    'deleted': True,
                    'discarded': True,
                    'sync_merged_into': survivor.id,
                    'sync_content_revision': (row.get('sync_content_revision') or 0) + 1,
                }
            )
            transaction.set(conversation_ref, redirect)
            transaction.update(survivor, {'sync_merged_from': firestore.ArrayUnion([conversation_id])})
            return
        arm(transaction, client, uid, conversation_id, row)
        transaction.delete(conversation_ref)

    run_transactional(client, commit, transient=True)


def reconcile(limit: int = 4, *, sources: bool = False) -> int:
    """Only a 204 completes the notice; SQL coalesces duplicate deliveries."""
    if not workerd_url():
        return 0

    from database._client import get_firestore_client
    from database.batch_go_privacy import push_conversation_deletion
    from database.conversation_batch_purge_jobs import COLLECTION
    from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted

    client = get_firestore_client()
    now = datetime.now(timezone.utc)
    field = 'go_source_due_at' if sources else 'go_notice_due_at'
    due = (
        client.collection(COLLECTION).where(filter=firestore.FieldFilter(field, '<=', now)).order_by(field).limit(limit)
    )
    completed = 0
    for snapshot in list(due.stream(timeout=3, retry=None)):
        row = snapshot.to_dict()
        uid = row['go_owner']
        acknowledged = False
        wait = timedelta(minutes=5)
        try:
            assert_account_deletion_permitted(uid)
            if sources:
                acknowledged = push_conversation_deletion(uid, row['conversation_id'], required=True, v3_source=True)
            else:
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
                snapshot.reference.update({field: now + wait}, option=version, timeout=3, retry=None)
        except (FailedPrecondition, NotFound):
            continue
    return completed
