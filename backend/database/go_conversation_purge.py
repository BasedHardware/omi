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


def stored_cloud_sync(row) -> dict:
    """The row's flag for a copy of it. A missing one stays missing: a Go upload has none until its audio is saved."""
    flag = row.get('private_cloud_sync_enabled')
    return {} if flag is None else {'private_cloud_sync_enabled': bool(flag)}


def merged_cloud_sync(rows) -> bool:
    """Whether the row that rows are merged into has cloud sync. It permits playback and voice learning.

    Go admits an upload only while its owner's sync is on or never set, and leaves the flag off the row it creates.
    Such a row counts as on, unless a source says it was recorded with sync off.
    """
    flags = [row.get('private_cloud_sync_enabled') for row in rows]
    unset = any(flag is None and row.get(GO_SESSION_BINDING) for flag, row in zip(flags, rows))
    return any(flags) or (unset and False not in flags)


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


def go_bound(uid, conversation_id, *, firestore_client=None) -> bool:
    """True while Go holds audio for this row or has published its words."""
    from database._client import get_firestore_client

    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    return bool((ref.get(field_paths=[GO_SESSION_BINDING]).to_dict() or {}).get(GO_SESSION_BINDING))


def merge_end(conversation_id, row, read, *, stop=None):
    """Where a merged row's redirects lead: ``stop``, the first live conversation, or None if they break off.

    ``read`` returns a conversation's row, or an empty one when it has none.
    """
    seen = set()
    while conversation_id != stop:
        if row and not row.get('deleted'):
            return conversation_id
        seen.add(conversation_id)
        conversation_id = row.get('sync_merged_into')
        if (
            not isinstance(conversation_id, str)
            or not conversation_id
            or '/' in conversation_id
            or conversation_id in seen
            or len(seen) > MAX_MERGE_HOPS
        ):
            return None
        row = {} if conversation_id == stop else read(conversation_id)
    return stop


REDIRECT_RULE_FIELDS = (GO_SESSION_BINDING, 'v3_derived')


def keeps_redirect(row) -> bool:
    """Whether a merged row leaves a redirect, so that late words and old links find the conversation it went into.

    ``row`` is None for a missing one. A v3 card leaves none: its words belong to its recording, whose claims move
    to the merged card.
    """
    return row is not None and bool(row.get(GO_SESSION_BINDING) or not row.get('v3_derived'))


def _tombstoned(transaction, user_ref, conversation_id):
    return user_ref.collection('deleted_conversations').document(conversation_id).get(transaction=transaction).exists


# What a person set on a merged row, which the merge would otherwise drop with it.
CARRIED_FIELDS = ('user_title', 'user_overview', 'starred', 'folder_id', 'folder_user_set')


def _carried_edits(row, survivor) -> dict:
    """The patch that keeps a merged row's edits on ``survivor``. An edit of the merged conversation itself wins.

    Rows are merged oldest first, so the first title and folder stay. Every typed summary stays, after the new one.
    """

    def typed(owner, field):
        value = owner.get(field)
        return value.strip() if isinstance(value, str) else ''

    patch = {}
    if typed(row, 'user_title') and not typed(survivor, 'user_title'):
        patch |= {'user_title': row['user_title'], 'structured.title': row['user_title']}
    if typed(row, 'user_overview'):
        current = typed(survivor, 'user_overview') or typed(survivor.get('structured') or {}, 'overview')
        overview = '\n\n'.join(filter(None, [current, row['user_overview']]))
        # As for an edit in place: sections describe a generated summary only.
        patch |= {
            'user_overview': overview,
            'structured.overview': overview,
            'structured.sections': firestore.DELETE_FIELD,
        }
    if row.get('starred') and not survivor.get('starred'):
        patch['starred'] = True
    if row.get('folder_user_set') and row.get('folder_id') and not survivor.get('folder_user_set'):
        patch |= {'folder_id': row['folder_id'], 'folder_user_set': True}
    return patch


def _living_survivor(transaction, user_ref, conversation_id):
    """The live row that now holds a merge target's words, as (reference, row), or (None, {}) once it is deleted."""
    for _ in range(MAX_MERGE_HOPS):
        if _tombstoned(transaction, user_ref, conversation_id):
            return None, {}
        ref = user_ref.collection('conversations').document(conversation_id)
        snapshot = ref.get(
            field_paths=['deleted', 'sync_merged_into', *CARRIED_FIELDS, 'structured'], transaction=transaction
        )
        row = snapshot.to_dict() or {}
        if snapshot.exists and not row.get('deleted'):
            return ref, row
        conversation_id = row.get('sync_merged_into')
        if not conversation_id:
            return None, {}
    return None, {}


def delete_document(client, conversation_ref, uid, conversation_id, merged_into=None, *, erase_later=False):
    """Read the binding and remove the conversation in the same commit as the notice.

    A merge is not a deletion. While the merged row lives, a source keeps a redirect with no content
    (``keeps_redirect``) instead of owing a purge, and the merged row lists it so that deleting the
    merged row also deletes the source. The merged row also takes over what a person set on the source, in
    this commit, so that no edit can come too late. Returns that row's ID, its folder and the patch, if any.

    ``erase_later`` is for a removal that no delete by the owner covers: a merged source, or the target of a merge
    that was rolled back. The same commit then owes the later erasures of its audio, once however often it repeats.
    """
    from database._client import run_transactional
    from database.conversation_tombstones import COLLECTION as TOMBSTONES, tombstone_fields
    from database.session_audio_purge_jobs import covered_by_delete, schedule

    fields = [GO_SESSION_BINDING]
    if merged_into is not None:
        fields = [
            *REDIRECT_FIELDS,
            *CARRIED_FIELDS,
            'v3_derived',
            'sync_content_revision',
            'sync_merged_into',
            'sync_merged_from',
            'created_at',
            'started_at',
            'external_data',
        ]

    @firestore.transactional
    def commit(transaction):
        snapshot = conversation_ref.get(field_paths=fields, transaction=transaction)
        row = snapshot.to_dict() or {}
        survivor, target, deleted_with_target = None, {}, False
        if merged_into and snapshot.exists:
            user_ref = client.collection('users').document(uid)
            # The owner can delete a source while its merge runs. That deletion wins.
            if not _tombstoned(transaction, user_ref, conversation_id):
                survivor, target = _living_survivor(transaction, user_ref, merged_into)
                deleted_with_target = survivor is None and _tombstoned(transaction, user_ref, merged_into)
        # A repeat finds the row gone, or already redirected to this survivor.
        repeated = not snapshot.exists or (survivor is not None and row.get('sync_merged_into') == survivor.id)
        if erase_later and not repeated:
            # The same list as a delete of this row by its owner, which shares the obligation's id.
            covered = covered_by_delete(transaction, client, uid, conversation_id)
            schedule(transaction, client, uid, row.get('sync_merged_from') or [], conversation_id, covered)
        carried = {} if survivor is None else _carried_edits(row, target)
        moved = (survivor.id, target.get('folder_id'), carried) if survivor is not None and carried else None
        if survivor is not None and keeps_redirect(row):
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
            transaction.update(survivor, {'sync_merged_from': firestore.ArrayUnion([conversation_id]), **carried})
            return moved
        if carried:
            transaction.update(survivor, carried)
        arm(transaction, client, uid, conversation_id, row)
        if deleted_with_target:
            # Its owner deleted the merged conversation, and these words with it, before it listed this source.
            # Without a mark, late audio would start a new conversation.
            marks = client.collection('users').document(uid).collection(TOMBSTONES)
            transaction.set(marks.document(conversation_id), tombstone_fields(conversation_id, row))
        transaction.delete(conversation_ref)
        return moved

    return run_transactional(client, commit, transient=True)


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
