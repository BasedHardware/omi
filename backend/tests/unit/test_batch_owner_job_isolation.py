"""Account wipes isolate bad pairs without bypassing the queue or completing the owner."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_purge as purge, legal_holds, rpc_deadline
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction
from tests.unit.test_batch_owner_job_groups import FENCE, JOBS, KEY, NS, QUEUE, RESULTS, UID, snapshots, store
from tests.unit.test_batch_owner_job_groups import local  # noqa: F401 - autouse queue fixture


@pytest.fixture
def finished(monkeypatch):
    calls = Mock()

    def page(db, namespace, table, key, *, after=None, existence_only=False, transaction=None):
        name = f'{namespace}_{table}'
        ids = sorted(
            segment
            for (collection, segment), row in db.rows.items()
            if collection == name and row.get('owner_key') == key and (after is None or segment > after.id)
        )
        return [db.collection(name).document(s).get() for s in ids[: 1 if existence_only else 40]]

    monkeypatch.setattr(purge.queries, 'owner_documents', page)
    monkeypatch.setattr(purge.queries, 'artifacts_by_owner_id', lambda *a, **kw: [])
    monkeypatch.setattr(purge, 'begin_privacy_purge', lambda *a, **kw: (1, None))
    monkeypatch.setattr(purge, '_purge_owner_fairness', calls.fairness)
    monkeypatch.setattr(purge, 'purge_jobstore_owner', calls.jobstore)
    monkeypatch.setattr(purge, 'finish_privacy_purge', calls.finish)
    monkeypatch.setattr(purge, 'PURGE_COMPLETED', calls.completed)
    return calls


def wipe(db, delete_uri=None, namespaces=(NS,)):
    return purge.purge_batch_owner(
        UID,
        firestore_client=db,
        namespaces=namespaces,
        delete_uri=delete_uri or Mock(),
        check_budget=lambda: None,
    )


@pytest.mark.parametrize('table', [JOBS, RESULTS])
@pytest.mark.parametrize('field', ['missing_key', 'owner_key', 'owner_id', 'segment_id'])
def test_bad_pair_is_untouched_including_result_pass(finished, caplog, table, field):
    db = store(2)
    # A detached job can have a bad owner without becoming a foreign FIFO edge.
    db.rows[QUEUE]['tail'] = '0'
    db.rows[JOBS, '0'].update(next='', uri='safe')
    db.rows[JOBS, '1'].update(state='leased', audio_uri='protected-audio')
    db.rows[RESULTS, '1']['uri'] = 'protected-result'
    if field == 'missing_key':
        del db.rows[table, '1']['owner_key']
    else:
        db.rows[table, '1'][field] = 'foreign'
    pair = {(name, '1'): deepcopy(db.rows[name, '1']) for name in (JOBS, RESULTS)}
    delete = Mock()

    with pytest.raises(RuntimeError, match='owner purge incomplete'):
        wipe(db, delete)

    assert all(db.rows[path] == data for path, data in pair.items())
    assert (JOBS, '0') not in db.rows and (RESULTS, '0') not in db.rows
    delete.assert_called_once_with(UID, 'safe')
    assert db.rows[FENCE]['purging'] and db.rows[FENCE]['blocked']
    assert db.rows['account_deletions', UID]['wipe_status'] == 'running'
    assert not finished.mock_calls
    errors = [r.getMessage() for r in caplog.records if r.name == purge.logger.name and r.levelname == 'ERROR']
    assert errors == ['delete_account step=batch_jobs failed=1']


def test_surviving_fifo_and_safe_rows_across_pages_and_namespaces(finished, caplog):
    db = store(45)
    db.rows[RESULTS, '1']['owner_id'] = 'foreign'
    db.rows[RESULTS, '43']['segment_id'] = 'foreign'
    db.rows[RESULTS, 'orphan'] = {'owner_key': KEY, 'uri': 'safe-orphan'}
    db.rows[RESULTS, 'bad-orphan'] = {'owner_key': KEY, 'owner_id': 'foreign', 'uri': 'protected'}
    other = purge.NAMESPACES[1]
    db.rows[other + '_results', '1'] = {'owner_key': KEY, 'uri': 'safe-other'}
    deleted = []

    with pytest.raises(RuntimeError, match='owner purge incomplete'):
        wipe(db, lambda uid, uri: deleted.append(uri), purge.NAMESPACES)

    assert deleted == ['safe-orphan', 'safe-other']
    assert {s for t, s in db.rows if t == JOBS} == {'1', '43'}
    assert {s for t, s in db.rows if t == RESULTS} == {'1', '43', 'bad-orphan'}
    assert db.rows[QUEUE] == {'head': '1', 'tail': '43', 'deficit': 4}
    assert db.rows[JOBS, '1']['next'] == '43' and db.rows[JOBS, '43']['next'] == ''
    assert 'delete_account step=batch_jobs failed=3' in caplog.messages
    assert not finished.mock_calls


@pytest.mark.parametrize('table', [JOBS, RESULTS])
@pytest.mark.parametrize('persistent', [False, True])
def test_object_drift_rereads_only_affected_group_once(finished, table, persistent):
    db = store(22)
    # With document-id ordering, 0 is in the first group and 9 is in the last.
    db.rows[JOBS, '0']['uri'] = 'earlier'
    db.rows[table, '9']['uri'] = 'original'
    deleted = []

    def replace(uid, uri):
        deleted.append(uri)
        if uri == 'original':
            db.rows[table, '9']['uri'] = 'replacement'
        elif uri == 'replacement' and persistent:
            db.rows[table, '9']['uri'] = 'latest'

    if persistent:
        with pytest.raises(RuntimeError, match='owner purge incomplete'):
            wipe(db, replace)
        assert not finished.mock_calls
        assert {s for t, s in db.rows if t in (JOBS, RESULTS)} == {'9'}
        assert db.rows[table, '9']['uri'] == 'latest'
        assert db.rows[QUEUE]['head'] == db.rows[QUEUE]['tail'] == '9'
    else:
        assert wipe(db, replace) == 22
        finished.finish.assert_called_once()
        assert not any(t in (JOBS, RESULTS) for t, _ in db.rows)
    assert deleted == ['earlier', 'original', 'replacement']


def test_transactional_mismatch_preserves_replacement_and_drains_peers(finished):
    db = store(3)
    db.rows[JOBS, '1']['uri'] = 'original'

    def race(uid, uri):
        assert uri == 'original'
        db.rows[RESULTS, '1'].update(owner_id='foreign', uri='replacement')

    with pytest.raises(RuntimeError, match='owner purge incomplete'):
        wipe(db, race)
    assert not db.transactions[0].has_written
    assert db.rows[RESULTS, '1']['uri'] == 'replacement'
    assert db.rows[QUEUE]['head'] == db.rows[QUEUE]['tail'] == '1'
    assert not finished.mock_calls


@pytest.mark.parametrize('failure', ['hold', 'fence', 'storage', 'authority'])
def test_unrelated_failures_abort_immediately(finished, failure):
    db = store(21)
    db.rows[JOBS, '0']['uri'] = 'original'

    def stop(uid, uri):
        if failure == 'hold':
            db.rows['legal_holds', UID] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
        elif failure == 'fence':
            db.rows[FENCE]['generation'] += 1
        elif failure == 'authority':
            db.rows[NS + '_owners', KEY] = {'owner_id': 'foreign'}
        else:
            raise RuntimeError('owner purge object changed')  # Same text, unrelated source.

    with pytest.raises(legal_holds.LegalHoldActive if failure == 'hold' else RuntimeError) as exc:
        wipe(db, stop)
    assert 'incomplete' not in str(exc.value)
    assert sum(t == JOBS for t, _ in db.rows) == 21
    assert not any(tx.has_written for tx in db.transactions)
    assert not finished.mock_calls


def test_twenty_clean_jobs_use_one_transaction_with_bounded_read_and_commit(monkeypatch):
    db = store(20)
    batch_get, commit = Mock(), Mock()
    api = SimpleNamespace(batch_get_documents=batch_get, commit=commit)
    db._firestore_api = api
    read = db.get_all

    def get_all(*args, **kwargs):
        api.batch_get_documents()
        return read(*args, **kwargs)

    monkeypatch.setattr(db, 'get_all', get_all)
    monkeypatch.setattr(StrictFirestoreTransaction, '_commit', lambda tx: api.commit())
    purge._erase_owner_jobs(db, NS, UID, 1, snapshots(db, range(20)), None, None)

    assert len(db.transactions) == 1 and len(db.transactions[0].deletes) >= 40
    assert batch_get.call_count >= 2 and commit.call_count == 1
    for call in [*batch_get.call_args_list, commit.call_args]:
        assert call.kwargs['retry'] is None
        assert 0 < call.kwargs['timeout'] <= purge.OWNER_JOB_RPC_SECONDS
    assert rpc_deadline.current() is None


@pytest.mark.parametrize('in_transaction', [False, True])
def test_expired_outer_deadline_prevents_sending_group_reads(monkeypatch, in_transaction):
    db = store(1)
    batch_get = Mock()
    db._firestore_api = SimpleNamespace(batch_get_documents=batch_get)
    read = db.get_all
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(rpc_deadline, 'now', lambda: clock.now)

    def get_all(refs, transaction=None):
        if (transaction is not None) == in_transaction:
            clock.now += 1.0
            db._firestore_api.batch_get_documents()
        return read(refs, transaction=transaction)

    monkeypatch.setattr(db, 'get_all', get_all)
    with rpc_deadline.rpc_deadline(clock.now + 1.0):
        with pytest.raises(rpc_deadline.RpcDeadlineExceeded):
            purge._erase_owner_jobs(db, NS, UID, 1, snapshots(db, [0]), None, None)
    batch_get.assert_not_called()
    assert not any(tx.has_written for tx in db.transactions)
    assert (JOBS, '0') in db.rows and (RESULTS, '0') in db.rows
