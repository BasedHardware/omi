"""Recording-session transactions survive retired and contended Firestore transactions.

Loopback emulator only. Faults are injected at the SDK's own read and Commit
boundaries; contention between threads is real emulator contention.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

from google.api_core.exceptions import Aborted, InvalidArgument
import pytest

pytestmark = pytest.mark.integration

_EXPIRED = 'The referenced transaction has expired or is no longer valid.'


@pytest.fixture
def world():
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('explicit loopback Firestore emulator required')
    assert host.startswith(('127.0.0.1:', 'localhost:')), 'no cloud fallback'
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore
    from database import recording_sessions

    client = firestore.Client(project='demo-recording-txn', credentials=AnonymousCredentials())
    uid = 'rst-' + uuid4().hex
    return recording_sessions, client, uid


def _stored(client, uid, session_id='rec'):
    return client.document(f'users/{uid}/recording_sessions/{session_id}').get().to_dict()


def _inject(monkeypatch, method, error, *, always=False):
    """Raise at an SDK transaction boundary (first call, or every call); returns the calls seen."""
    from google.cloud.firestore_v1.document import DocumentReference
    from google.cloud.firestore_v1.transaction import Transaction

    owner = Transaction if method == '_commit' else DocumentReference
    original = getattr(owner, method)
    calls = []

    def flaky(self, *args, **kwargs):
        if method == 'get' and kwargs.get('transaction') is None:
            return original(self, *args, **kwargs)
        calls.append(1)
        if always or len(calls) == 1:
            raise error
        return original(self, *args, **kwargs)

    monkeypatch.setattr(owner, method, flaky)
    return calls


@pytest.mark.parametrize(
    'method,error',
    [
        ('_commit', InvalidArgument(_EXPIRED)),
        ('_commit', Aborted('cross-transaction contention')),
        ('get', Aborted('cross-transaction contention')),
        ('get', Aborted(_EXPIRED)),
    ],
    ids=['expired-commit', 'aborted-commit', 'aborted-read', 'expired-read'],
)
def test_create_renew_and_event_recover_with_single_effect(world, monkeypatch, method, error):
    db, client, uid = world

    with monkeypatch.context() as patch:
        calls = _inject(patch, method, error)
        binding = db.create_or_get_recording_session(uid, 'rec', 'conversation', firestore_client=client)
    assert len(calls) > 1
    assert binding['conversation_id'] == 'conversation'
    assert binding['mapping_conflict'] is False

    stale = datetime(2000, 1, 1, tzinfo=timezone.utc)
    client.document(f'users/{uid}/recording_sessions/rec').update({'lease_expires_at': stale})
    with monkeypatch.context() as patch:
        _inject(patch, method, error)
        assert db.renew_recording_session_lease(uid, 'rec', 'conversation', firestore_client=client) is True
    assert _stored(client, uid)['lease_expires_at'] > datetime.now(timezone.utc)

    with monkeypatch.context() as patch:
        _inject(patch, method, error)
        event = db.record_lifecycle_event(uid, 'rec', 'conversation', 'processing', firestore_client=client)
    assert event['accepted'] is True
    assert event['lifecycle_sequence'] == 1
    assert _stored(client, uid)['lifecycle_sequence'] == 1


def test_retried_renewal_grants_the_full_lease_from_the_retry(world, monkeypatch):
    db, client, uid = world
    db.create_or_get_recording_session(uid, 'rec', 'conversation', firestore_client=client)
    retried_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
    clock = iter([retried_at - timedelta(seconds=270), retried_at])
    monkeypatch.setattr(db, '_now', lambda: next(clock))
    _inject(monkeypatch, '_commit', InvalidArgument(_EXPIRED))

    assert db.renew_recording_session_lease(uid, 'rec', 'conversation', firestore_client=client) is True
    assert _stored(client, uid)['lease_expires_at'] == retried_at + db.RECORDING_SESSION_LEASE_DURATION


def test_fence_mismatch_refuses_without_retry(world, monkeypatch):
    db, client, uid = world
    db.create_or_get_recording_session(uid, 'rec', 'conversation', firestore_client=client)
    before = _stored(client, uid)

    from google.cloud.firestore_v1.document import DocumentReference

    reads = []
    original = DocumentReference.get

    def counted(self, *args, **kwargs):
        reads.append(1)
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(DocumentReference, 'get', counted)
        assert db.renew_recording_session_lease(uid, 'rec', 'other', firestore_client=client) is False
    assert len(reads) == 1
    assert _stored(client, uid) == before


def test_persistent_contention_is_bounded(world, monkeypatch):
    from database.firestore_transaction_retry import FirestoreContentionExhausted

    db, client, uid = world
    db.create_or_get_recording_session(uid, 'rec', 'conversation', firestore_client=client)
    calls = _inject(monkeypatch, '_commit', Aborted('cross-transaction contention'), always=True)

    with pytest.raises(FirestoreContentionExhausted):
        db.renew_recording_session_lease(uid, 'rec', 'conversation', firestore_client=client)
    assert len(calls) == 5


def test_real_contention_advances_the_phase_once(world):
    db, client, uid = world
    db.create_or_get_recording_session(uid, 'rec', 'conversation', firestore_client=client)

    def complete(_):
        return db.record_lifecycle_event(uid, 'rec', 'conversation', 'completed', firestore_client=client)

    with ThreadPoolExecutor(max_workers=8) as pool:
        events = list(pool.map(complete, range(8)))

    assert {(event['accepted'], event['lifecycle_sequence']) for event in events} == {(True, 1)}
    assert _stored(client, uid)['lifecycle_sequence'] == 1


def test_a_reconnect_does_not_go_back_to_a_recording_the_user_deleted(world, monkeypatch):
    db, client, uid = world
    from database import listen_continuations
    from utils.conversations import lifecycle

    now = datetime.now(timezone.utc)
    user = client.document(f'users/{uid}')
    user.collection('conversations').document('conversation').set(
        {'status': 'in_progress', 'source': 'omi', 'client_device_id': 'phone', 'finished_at': now}
    )
    resolve = lambda **kwargs: listen_continuations.resolve_live_continuation(
        uid, 'rec', source='omi', device_id='phone', now=now, timeout=120, firestore_client=client, **kwargs
    )
    reopen = lambda: lifecycle.open_live_recording_session(uid, 'rec', 'conversation', firestore_client=client)
    reopen()
    pointer = {'conversation_id': 'conversation', 'recording_session_id': 'rec'}
    assert resolve(proposed=pointer) == (pointer, None)
    assert not reopen()['conversation_snapshot'].get('deleted')

    # The delete got as far as its marker: the row still says it is being recorded.
    user.collection('deleted_conversations').document('conversation').set({'id': 'conversation'})
    assert reopen()['conversation_snapshot']['deleted'] is True
    assert resolve() == (None, None)
    assert 'deleted' not in user.collection('conversations').document('conversation').get().to_dict()
