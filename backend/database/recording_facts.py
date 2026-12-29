"""Immutable recording checkpoints. The producer owns the Firestore transaction."""

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_firestore_client


def enabled() -> bool:
    # Release installs migration 028 and TTL before enabling producers.
    return os.getenv('GO_RECORDING_SHADOW') == 'true'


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
    facts = client.collection('users').document(uid).collection('recording_facts')
    query = facts.where(filter=FieldFilter('conversation_id', '==', conversation_id)).select([]).limit(100)
    while page := list(query.stream()):
        batch = client.batch()
        for snapshot in page:
            batch.delete(snapshot.reference)
        batch.commit()
        if len(page) < 100:
            break
