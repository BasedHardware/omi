"""Commit Go purge notices with deletion and retry them independently of Python purge jobs."""

import hashlib
import time
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from config.go_batch import go_refuses_id, workerd_url

GO_SESSION_BINDING = 'sync_batch_session_id'
MAX_MERGE_HOPS = 16
MAX_REMOVED_PARTS = 5_000  # Far above the live and retired parts of one conversation.
# Ids of listed sources whose pointers broke off when a delete or a manual merge met them. On the conversation that
# has the words, and on its deletion mark, which outlives it.
UNRESOLVED_SOURCES = 'unresolved_source_ids'
# On a source's deletion mark: which erasure it goes with, so that a repeat finds it after the rows between are gone.
ERASED_WITH = 'erased_with'
# Beside it: its pointers broke off, and no living conversation listed it at the time.
UNLISTED = 'erased_unlisted'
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
    """The row's flag for a copy of it. A missing one stays missing: older Go uploads have none until their audio is saved."""
    flag = row.get('private_cloud_sync_enabled')
    return {} if flag is None else {'private_cloud_sync_enabled': bool(flag)}


def made_by_go(row) -> bool:
    """Go names a conversation it creates after its session. It can also join one that a live recording made."""
    session = row.get(GO_SESSION_BINDING)
    return bool(session) and row.get('id', session) == session


def merged_cloud_sync(rows) -> bool:
    """Whether the row that rows are merged into has cloud sync. It permits playback and voice learning.

    Go admits an upload only while its owner's sync is on or never set. The rows it created before Dec 25, 2026 lack
    the flag and count as on. With a source that is off, the flag of a conversation Go made doesn't count: the merge
    keeps the stricter setting.
    """
    flags = [(row.get('private_cloud_sync_enabled'), row) for row in rows]
    if any(flag is False for flag, _ in flags):
        return any(flag and not made_by_go(row) for flag, row in flags)
    return any(flag or (flag is None and row.get(GO_SESSION_BINDING)) for flag, row in flags)


def confirmed(marker: dict) -> bool:
    # A merged source can inherit the choice for voice samples even without a merge stamp.
    return marker.get('deleted_by_person') is True and not (
        marker.get('kept_by_merge') or marker.get('sync_merged_into')
    )


def _notice(client, uid, conversation_id):
    from database.conversation_batch_purge_jobs import COLLECTION

    key = hashlib.sha256(f'go-conversation-notice\x00{uid}\x00{conversation_id}'.encode()).hexdigest()
    return client.collection(COLLECTION).document(key)


def _waiting(uid, conversation_id, marker, default_time):
    when = marker.get('deleted_at')
    since = when if isinstance(when, datetime) else default_time
    fields = {'go_owner': uid, 'conversation_id': conversation_id, 'go_waiting_since': since}
    # Observation only. Old marks cannot distinguish a tap from an inherited voice-sample choice.
    if marker and 'deleted_by_person' not in marker:
        fields['go_legacy_waiting_since'] = since
    return fields


def prepare_notice(transaction, client, uid, conversation_id, row, *, marker, owner_deleted=False):
    """Read before any writes. An unconfirmed cleanup must not demote an outstanding confirmation."""
    if not (row.get(GO_SESSION_BINDING) or owner_deleted and workerd_url()) or go_refuses_id(conversation_id):
        return None
    ref = _notice(client, uid, conversation_id)
    if confirmed(marker or {}):
        return ref, {
            'go_owner': uid,
            'conversation_id': conversation_id,
            'deleted_by_person': True,
            'go_notice_due_at': firestore.SERVER_TIMESTAMP,
        }
    prior = ref.get(transaction=transaction)
    if prior.exists:
        outstanding = prior.to_dict() or {}
        if outstanding.get('deleted_by_person') is True or 'go_waiting_since' in outstanding:
            return None
    return ref, _waiting(uid, conversation_id, marker or {}, firestore.SERVER_TIMESTAMP)


def arm(transaction, notice):
    if notice is not None:
        transaction.set(*notice)


def defer_unconfirmed(client, uid, conversation_id, marker):
    """A slow scan must not recreate a notice after a tap was delivered or the account was erased."""
    if confirmed(marker):
        return False
    if not workerd_url() or go_refuses_id(conversation_id):
        return True

    from database._client import run_transactional

    @firestore.transactional
    def defer(transaction):
        tombstone = (
            client.collection('users').document(uid).collection('deleted_conversations').document(conversation_id)
        )
        latest = tombstone.get(transaction=transaction)
        current = latest.to_dict() or {}
        if not latest.exists or confirmed(current):
            return
        ref = _notice(client, uid, conversation_id)
        if not ref.get(transaction=transaction).exists:
            transaction.create(ref, _waiting(uid, conversation_id, current, firestore.SERVER_TIMESTAMP))

    run_transactional(client, defer, transient=True)
    return True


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
    return follow_merge(conversation_id, row, read, stop=stop)[0]


def follow_merge(conversation_id, row, read, *, stop=None):
    """``merge_end``, and why the redirects break off: 'no_row', 'no_pointer', 'dead_end' or 'loop'."""
    seen = set()
    while conversation_id != stop:
        if row and not row.get('deleted'):
            return conversation_id, None
        seen.add(conversation_id)
        conversation_id = row.get('sync_merged_into')
        if not isinstance(conversation_id, str) or not conversation_id or '/' in conversation_id:
            return None, 'dead_end' if len(seen) > 1 else 'no_pointer' if row else 'no_row'
        if conversation_id in seen:
            return None, 'loop'
        if len(seen) > MAX_MERGE_HOPS:
            from database.conversation_tombstones import MergeDepthExceeded

            raise MergeDepthExceeded('merge chain exceeds the read limit')
        row = {} if conversation_id == stop else read(conversation_id)
    return stop, None


def moved_by_its_mark(mark):
    """The redirect of a source whose row a merge removed. Its mark names the conversation that took the words."""
    target = (mark.to_dict() or {}).get('sync_merged_into')
    return {'deleted': True, 'sync_merged_into': target} if target else {}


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


def delete_document(
    client, conversation_ref, uid, conversation_id, merged_into=None, *, erase_later=False, merge_claim=None
):
    """Read the binding and remove the conversation in the same commit as the notice.

    A merge is not a deletion. While the merged row lives, a Go-bound source keeps a redirect with
    no content instead of owing a purge, and the merged row lists it so that deleting the merged
    row also purges the source.

    ``erase_later`` is for a removal that no delete by the owner covers: a merged source, or the target of a merge
    that was rolled back. The same commit then owes the later erasures of its audio, once however often it repeats.
    """
    from database import conversation_tombstones, transcript_multipart
    from database._client import run_transactional
    from database.session_audio_purge_jobs import covered_by_delete, schedule, split_sources

    fields = [GO_SESSION_BINDING]
    if merged_into is not None:
        fields = [*REDIRECT_FIELDS, 'sync_content_revision', 'sync_merged_into', 'sync_merged_from']

    @firestore.transactional
    def commit(transaction):
        # A guarded merge also needs the writer tokens and revision from this same snapshot.
        snapshot = conversation_ref.get(
            field_paths=None if merge_claim is not None else fields, transaction=transaction
        )
        row = snapshot.to_dict() or {}
        parts = []
        if merge_claim is not None:
            merge_claim.check(client, transaction, uid, conversation_id, row)
            # The parts are the row's own words. A refused claim must leave them, so they go in this commit.
            parts = transcript_multipart.parts_for_removal(
                transaction, conversation_ref.parent, [(conversation_id, row)], limit=MAX_REMOVED_PARTS
            )
        survivor = None
        if merged_into and row.get(GO_SESSION_BINDING):
            user_ref = client.collection('users').document(uid)
            # The owner can delete a source while its merge runs. That deletion wins.
            if not _tombstoned(transaction, user_ref, conversation_id):
                survivor = _living_survivor(transaction, user_ref, merged_into)
        # A repeat finds the row gone, or already redirected to this survivor.
        repeated = not snapshot.exists or (survivor is not None and row.get('sync_merged_into') == survivor.id)
        notice = None
        if not survivor and row.get(GO_SESSION_BINDING):
            marker = conversation_tombstones.deletion_of(client, uid, conversation_id, transaction=transaction)
            notice = prepare_notice(transaction, client, uid, conversation_id, row, marker=marker)
        later = None
        if erase_later and not repeated:
            # The same list as a delete of this row by its owner, which shares the obligation's id.
            covered = covered_by_delete(transaction, client, uid, conversation_id)
            # ``review_overlay_merge.transfer`` wrote the others on the merged row when it moved the words.
            sources, _ = split_sources(transaction, client, uid, conversation_id, row)
            later = sources, covered
        arm(transaction, notice)
        if later is not None:
            sources, covered = later
            schedule(transaction, client, uid, sources, conversation_id, covered)
        for part in parts:
            transaction.delete(part)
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
        transaction.delete(conversation_ref)

    run_transactional(client, commit, transient=True)


def reconcile(limit: int = 40, budget_seconds: float = 20) -> int:
    """Only a 204 completes the notice; SQL coalesces duplicate deliveries.

    A pass stops at its budget, so slow answers from workerd cannot hold up the erasures that share the loop.
    """
    if not workerd_url():
        return 0

    from database import conversation_tombstones
    from database._client import get_firestore_client
    from database.batch_go_privacy import push_conversation_deletion
    from database.conversation_batch_purge_jobs import COLLECTION
    from database.legal_holds import (
        LegalHoldActive,
        LegalHoldAuthorityUnavailable,
        assert_account_deletion_permitted,
    )

    client = get_firestore_client()
    now = datetime.now(timezone.utc)
    due = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('go_notice_due_at', '<=', now))
        .order_by('go_notice_due_at')
        .limit(limit)
    )
    completed = 0
    started = time.monotonic()
    for snapshot in list(due.stream(timeout=3, retry=None)):
        if time.monotonic() - started >= budget_seconds:
            break
        row = snapshot.to_dict()
        uid = row['go_owner']
        version = client.write_option(last_update_time=snapshot.update_time)
        if row.get('deleted_by_person') is not True:
            marker = conversation_tombstones.deletion_of(client, uid, row['conversation_id']) or {}
            if not confirmed(marker):
                try:
                    fields = _waiting(uid, row['conversation_id'], marker, snapshot.create_time)
                    fields['go_notice_due_at'] = firestore.DELETE_FIELD
                    snapshot.reference.update(fields, option=version, timeout=3, retry=None)
                except (FailedPrecondition, NotFound):
                    pass
                continue
        acknowledged = False
        wait = timedelta(minutes=5)
        try:
            assert_account_deletion_permitted(uid)
            acknowledged = push_conversation_deletion(uid, row['conversation_id'], required=True)
        except LegalHoldActive:
            wait = timedelta(hours=1)
        except LegalHoldAuthorityUnavailable:
            pass  # Unknown is not permitted. The row waits like an unanswered one, and the others still go.

        # A rearm that commits while this RPC is in flight is still owed.
        try:
            if acknowledged:
                snapshot.reference.delete(option=version, timeout=3, retry=None)
                completed += 1
            else:
                snapshot.reference.update({'go_notice_due_at': now + wait}, option=version, timeout=3, retry=None)
        except (FailedPrecondition, NotFound):
            continue
    return completed
