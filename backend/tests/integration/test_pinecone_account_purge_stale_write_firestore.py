"""Account purge past an unresolved vector write, on real loopback Firestore timestamps.

The unit suite scripts the journal row's server times. These cases read the ones the
emulator stamps, through the real transaction, with a recording provider double.
"""

from datetime import datetime, timedelta, timezone
import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import pinecone_partition_index as adapter
from database import pinecone_partition_state as state
from tests.unit.test_pinecone_partition_index import RecordingIndex, record

pytestmark = pytest.mark.integration


@pytest.fixture
def purge(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    monkeypatch.setattr(state, '_mutations', state.MutationRegistry(grace_seconds=0))
    monkeypatch.setenv('PINECONE_PARTITIONS_ENABLED', 'true')
    client = firestore.Client(project='demo-pinecone-account-purge', credentials=AnonymousCredentials())
    uid = f'owner-{uuid.uuid4().hex}'
    key = state.PartitionKey('test-index', 'ns1', uid)
    raw = RecordingIndex()
    scoped = adapter.owner_index(raw, uid, index_name=key.index_name, firestore_client=client)
    raw.failure = TimeoutError('provider may still apply this write')
    with pytest.raises(TimeoutError):
        scoped.upsert(namespace=key.family, vectors=[record(uid=uid, id=f'{uid}-record')])
    raw.failure = None
    assert state.get_route(key, firestore_client=client).uncertain_count == 1
    return scoped, raw, key, client


def _request_deletion(client, key, requested_at):
    client.collection('account_deletions').document(key.uid).set(
        {'wipe_status': 'running', 'wipe_intent_at': requested_at}
    )


def _purge(scoped, key):
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_purge_waits_for_a_recent_write_then_finishes_once_it_is_stale(purge, monkeypatch):
    scoped, _, key, client = purge
    _request_deletion(client, key, datetime.now(timezone.utc) + timedelta(minutes=1))
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        _purge(scoped, key)
    monkeypatch.setattr(state, 'ACCOUNT_PURGE_STALE_WRITE_AFTER', timedelta(0))
    _purge(scoped, key)
    assert state.get_route(key, firestore_client=client).uncertain_count == 1
    # Remove the deletion marker so begin_migration tests the unsettled write, not the deletion guard.
    client.collection('account_deletions').document(key.uid).delete()
    with pytest.raises(state.PartitionBusy, match='unfinished provider mutations'):
        state.begin_migration(key, uuid.uuid4().hex, firestore_client=client)


def test_purge_refuses_a_write_admitted_after_the_request(purge, monkeypatch, caplog):
    scoped, _, key, client = purge
    monkeypatch.setattr(state, 'ACCOUNT_PURGE_STALE_WRITE_AFTER', timedelta(0))
    _request_deletion(client, key, datetime.now(timezone.utc) - timedelta(days=1))
    with caplog.at_level('ERROR', logger=state.logger.name):
        with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
            _purge(scoped, key)
    assert 'outcome=uncertain_write_after_deletion_request' in caplog.text
    assert key.uid not in caplog.text


def test_purge_finds_a_stale_write_that_landed_after_its_delete(purge, monkeypatch):
    scoped, raw, key, client = purge
    monkeypatch.setattr(state, 'ACCOUNT_PURGE_STALE_WRITE_AFTER', timedelta(0))
    monkeypatch.setattr(adapter.time, 'sleep', lambda seconds: None)
    _request_deletion(client, key, datetime.now(timezone.utc) + timedelta(minutes=1))
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    raw.matches = [{'id': f'{key.uid}-record'}]
    with pytest.raises(state.PartitionBusy, match='not yet visible'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
