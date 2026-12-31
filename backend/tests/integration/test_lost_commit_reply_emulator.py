"""A Firestore commit that lands and loses its reply, against the real emulator.

The client resends the commit by itself. Firestore answers the second one with ABORTED (a
transaction) or ALREADY_EXISTS (a create), so our transaction body runs again and meets its own
write. A claim that reads its own lease as someone else's leaves the work locked with no holder.

    ../backend-go/scripts/with-firestore.sh .venv/bin/python -m pytest -q \
        tests/integration/test_lost_commit_reply_emulator.py
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse
import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import chat, conversation_finalization_jobs, conversations_v3_leases, outbox_cas, stripe_event_ledger
from database.messaging import MessagingStore, key
from tests.support.lost_reply import lose_reply
from utils.enrichment import row_cas


@pytest.fixture
def db():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'127.0.0.1', 'localhost', '::1'}:
        pytest.fail('This proof requires a loopback Firestore emulator')
    client = firestore.Client(project=f'demo-lost-reply-{uuid.uuid4().hex[:8]}', credentials=AnonymousCredentials())
    yield client
    client.close()


def lose_commit(db):
    return lose_reply(db._firestore_api, 'commit', error=None)


@pytest.mark.parametrize('acquire', ['acquire', 'acquire_observed'])
def test_a_writer_lease_belongs_to_the_caller_that_took_it(db, acquire):
    take = getattr(conversations_v3_leases, acquire)

    def token():
        answer = take('u', 'summary-c', firestore_client=db)
        return answer[0] if isinstance(answer, tuple) else answer

    with lose_commit(db) as lost:
        held = token()
    assert lost and held
    assert token() is None, 'a second writer took a held lease'
    conversations_v3_leases.release('u', 'summary-c', held, firestore_client=db)
    assert token()


def test_a_paid_event_is_handled_by_the_worker_that_claimed_it(db):
    event = {'id': 'evt_1', 'type': 'customer.subscription.updated', 'created': 1, 'data': {'object': {'id': 'sub_1'}}}
    with lose_commit(db) as lost:
        claim = stripe_event_ledger.claim_event(event, 'worker-1', client=db)
    assert lost and claim.outcome == 'claimed'
    assert stripe_event_ledger.claim_event(event, 'worker-2', client=db).outcome == 'busy'


def test_a_finalization_worker_keeps_its_lease_and_counts_once(db):
    ref = db.collection('conversation_finalization_jobs').document('job-1')
    ref.set({'uid': 'u', 'conversation_id': 'c', 'status': 'queued', 'dispatch_generation': 1})

    def claim():
        return conversation_finalization_jobs.claim_finalization_job(
            'job-1', 1, count_worker_claim=True, firestore_client=db
        )

    with lose_commit(db) as lost:
        first = claim()
    assert lost and (first['status'], first['lease_epoch'], first['attempt_count']) == ('claimed', 1, 0)
    row = ref.get().to_dict()
    assert (row['lease_epoch'], row['worker_claim_count']) == (1, 1)
    assert claim()['status'] == 'leased'


def test_an_outbox_row_reports_the_write_that_landed(db):
    ref = db.collection('synthetic_outbox').document('row')
    db.collection('users').document('u').set({'name': 'synthetic'})

    def claim(token):
        def operation(row):
            row = row or {'lease': None}
            if row['lease']:
                return row, 'busy'
            return {**row, 'uid': 'u', 'lease': token}, token

        return operation

    with lose_commit(db) as lost:
        assert outbox_cas.mutate(ref, claim('mine')) == 'mine'
    assert lost
    assert outbox_cas.mutate(ref, claim('other')) == 'busy'
    ref.update({'lease': None})
    with lose_commit(db):
        assert outbox_cas.mutate(ref, claim('mine')) == 'mine'
    with lose_commit(db):
        assert row_cas.compare_and_swap(db, 'row', claim('mine')) == 'mine'
    assert row_cas.compare_and_swap(db, 'row', claim('other')) == 'busy'


def test_a_chat_message_is_stored_once_and_reports_success(db, monkeypatch):
    monkeypatch.setattr(chat, 'db', db)
    message = {'id': 'm1', 'text': 'Synthetic question', 'sender': 'human', 'memories': []}
    with lose_commit(db) as lost:
        stored = chat.add_message.__wrapped__.__wrapped__('u', dict(message))
    with lose_commit(db):
        chat.add_message.__wrapped__.__wrapped__('u', {**message, 'id': 'm2'}, document_id='m2')
    assert lost and stored['text'] == message['text']
    rows = [row.to_dict()['id'] for row in db.collection('users').document('u').collection('messages').stream()]
    assert sorted(rows) == ['m1', 'm2']


def test_a_channel_turn_and_a_channel_link_survive(db):
    store = MessagingStore(firestore_client=db)
    with lose_commit(db) as lost:
        token = store.acquire('u', 'channel:synthetic')
    assert lost and token
    assert store.acquire('u', 'channel:synthetic') is None

    now = datetime.now(timezone.utc)
    db.collection('users').document('u').set({'name': 'synthetic'})
    proof = db.collection('channel_link_proofs').document(key('proof'))
    proof.set({'uid': 'u', 'channel': 'telegram', 'provider': 'p', 'expires_at': now + timedelta(minutes=5)})
    message = SimpleNamespace(channel='telegram', provider='p', external_user_id='person', display_name='Synthetic')
    with lose_commit(db) as lost:
        link = store.consume('proof', message, now=now)
    assert lost and link['uid'] == 'u' and link['active']
    with pytest.raises(PermissionError, match='expired'):
        store.consume('proof', message, now=now)
