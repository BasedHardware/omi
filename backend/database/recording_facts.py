"""Immutable recording checkpoints. The producer owns the Firestore transaction."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.refactor_modes import default_on
from database._client import get_firestore_client, run_transactional
from database.legal_holds import assert_legal_hold_inactive_transaction


def enabled() -> bool:
    # Release installs migration 028 and TTL before enabling producers.
    return default_on('GO_RECORDING_SHADOW')


def emit(transaction, conversation_ref, state: str, *, origin_id: str = '') -> None:
    """Never copy conversation data, keys, audio, transcript text or remote errors."""
    if not enabled():
        return
    user = conversation_ref.parent.parent
    ref = user.collection('recording_facts').document(uuid4().hex)
    transaction.create(
        ref,
        {
            'conversation_id': conversation_ref.id,
            'origin_id': origin_id,
            'state': state,
            'engine': 'python',
            'expires_at': datetime.now(timezone.utc) + timedelta(days=7),
        },
    )


def summary(transaction, conversation_ref, stages) -> None:
    if 'done' in stages:
        emit(transaction, conversation_ref, 'visible')
    elif 'noise' in stages:
        emit(transaction, conversation_ref, 'silent')


def landed(transaction, conversation_ref, notes_outputs, native_silent_finish) -> None:
    if notes_outputs or native_silent_finish:
        emit(transaction, conversation_ref, 'words_saved' if notes_outputs else 'silent')


def project(transaction, conversation_ref, row) -> None:
    if not enabled() or row.get('deleted') or row.get('discarded'):
        return
    if row.get('transcript_segments') or row.get('transcript_parts_present'):
        ready = row.get('status') == 'completed' and (row.get('structured') or {}).get('overview')
        emit(transaction, conversation_ref, 'visible' if ready else 'words_saved')


def delete_for_conversation(uid: str, conversation_id: str, *, firestore_client=None) -> None:
    """Also run after rollback. A failed page leaves a retryable deletion."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    owner = client.collection('users').document(uid)
    ledger = owner.collection('pipeline_ledger').document(conversation_id)
    facts = owner.collection('recording_facts')
    query = facts.where(filter=FieldFilter('conversation_id', '==', conversation_id)).select([]).limit(100)

    @firestore.transactional
    def remove_page(transaction):
        # A replay can arrive after an account hold, outside the original delete gate.
        assert_legal_hold_inactive_transaction(transaction, client, uid=uid)
        page = list(query.stream(transaction=transaction))
        for snapshot in page:
            transaction.delete(snapshot.reference)
        if len(page) < 100:
            transaction.delete(ledger)
            return True
        return False

    while not run_transactional(client, remove_page):
        continue
