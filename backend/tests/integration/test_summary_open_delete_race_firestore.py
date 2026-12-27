"""The save of a summary checks the recordings behind the card in its own Firestore transaction."""

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from database import conversations_v3_processing as writers
from database.conversations_v3_fence import ProcessingPersistenceFenced
from utils.conversations import media_disclosure

AT = datetime(2026, 11, 19, tzinfo=timezone.utc)
NOTES = {'title': 'synthetic', 'overview': 'synthetic notes'}


def _claim(cid, start, end):
    return dict(conversation_id=cid, start=AT + timedelta(seconds=start), end=AT + timedelta(seconds=end))


@pytest.fixture
def account():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('requires a loopback Firestore emulator')
    client = firestore.Client(project='demo-summary-delete-race', credentials=AnonymousCredentials())
    uid = 'synthetic-' + uuid4().hex
    rows = store.user_conversations(client, uid)
    rows.document('card').set(
        dict(
            id='card',
            created_at=AT,
            started_at=AT,
            finished_at=AT + timedelta(seconds=10),
            status='completed',
            v3_derived=True,
            v3_recording_ids=['source'],
            transcript_segments=[
                dict(id=str(at), start=at, end=at + 2, is_user=True, text='synthetic', speaker='SPEAKER_0')
                for at in (0, 3, 7)
            ],
        )
    )
    rows.document('source').set(dict(id='source', recording=True, claims=[_claim('card', 0, 10)]))
    return client, uid, rows


def _save(client, uid, rows, before=lambda: None):
    """``before`` runs inside the transaction, after its checks of the card and before the check of the sources."""
    token = leases.acquire(uid, 'summary-card', firestore_client=client)
    snapshot = rows.document('card').get()
    row = store.decode_row(uid, snapshot)
    calls = []

    def verify(reader, transaction):
        calls.append(transaction)
        if len(calls) == 1:
            before()
        media_disclosure.refuse_reduced_card(uid, row, client=reader, transaction=transaction)

    try:
        writers.store_summary(
            uid, 'card', token, snapshot.update_time, NOTES, row['finished_at'], verify=verify, firestore_client=client
        )
    finally:
        leases.release(uid, 'summary-card', token, firestore_client=client)


def test_a_card_shown_in_full_is_saved(account):
    client, uid, rows = account
    _save(client, uid, rows)
    assert store.decode_row(uid, rows.document('card').get())['structured']['overview'] == NOTES['overview']


@pytest.mark.parametrize('how', ['cut', 'marked'])
def test_a_piece_deleted_after_the_card_was_checked_stops_the_save(account, how):
    client, uid, rows = account

    def delete():
        if how == 'cut':
            change = dict(claims=[_claim('card', 0, 3), _claim('card', 6, 10)], deleted_spans=[_claim('gone', 3, 6)])
        else:
            change = dict(claims=[_claim('card', 0, 10), _claim('gone', 3, 6)])
            client.collection('users').document(uid).collection('deleted_conversations').document('gone').set(
                {'id': 'gone'}
            )
        rows.document('source').update(change)

    before = rows.document('card').get()
    with pytest.raises(ProcessingPersistenceFenced):
        _save(client, uid, rows, before=delete)
    after = rows.document('card').get()
    assert after.to_dict() == before.to_dict() and after.update_time == before.update_time
