"""Provider-boundary and tenant-isolation checks for partition routing."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from threading import Event
from uuid import uuid4

import pytest
from pinecone.db_data.dataclasses import FetchResponse, Vector
from pinecone.db_data.index import Index
from pinecone.exceptions import PineconeApiException

from database import pinecone_partition_index as adapter
from database import pinecone_partition_state as state
from database.legal_holds import DestructiveOperationInProgress
from database.pinecone_provider_errors import BARRIER_ID
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreSnapshot,
    StrictFirestoreTransaction,
)


class RecordingIndex:
    def __init__(self):
        self.calls = []
        self.fetch_records = {}
        self.fetch_by_namespace = {}
        self.matches = []
        self.failure = None
        self.lsn = 17
        self.before_write = None
        self.indexed_lsn = 17

    def query(self, **kwargs):
        self.calls.append(('query', (), deepcopy(kwargs)))
        if self.failure:
            raise self.failure
        return {'matches': self.matches, 'usage': {'read_units': 1}}

    def fetch(self, **kwargs):
        self.calls.append(('fetch', (), deepcopy(kwargs)))
        available = self.fetch_by_namespace.get(kwargs['namespace'], self.fetch_records)
        records = {k: v for k, v in available.items() if k in kwargs['ids']}
        return FetchResponse(namespace=kwargs['namespace'], vectors=records, usage={'read_units': 1})

    def _query(self, **kwargs):
        return self.query(**kwargs), 200, {'x-pinecone-max-indexed-lsn': str(self.indexed_lsn)}

    def list(self, **kwargs):
        self.calls.append(('list', (), deepcopy(kwargs)))
        return iter([['owner-a-record']])

    def describe_index_stats(self):
        return {'dimension': 2}

    def _write(self, method, args, kwargs):
        self.calls.append((method, args, deepcopy(kwargs)))
        if self.before_write:
            self.before_write()
        if self.failure:
            raise self.failure
        body = {'upserted_count': len(kwargs.get('vectors', []))} if method == 'upsert' else {}
        if kwargs.get('_return_http_data_only') is False:
            return body, 200, {'X-Pinecone-Request-Lsn': str(self.lsn)}
        return body

    def upsert(self, **kwargs):
        return self._write('upsert', (), kwargs)

    def update(self, *args, **kwargs):
        return self._write('update', args, kwargs)

    def delete(self, **kwargs):
        return self._write('delete', (), kwargs)


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setattr(state, '_mutations', state.MutationRegistry(grace_seconds=0))
    monkeypatch.setenv('PINECONE_PARTITIONS_ENABLED', 'true')
    db = StrictFirestore()

    def delete(transaction, ref):
        transaction._assert_reference_belongs(ref)
        transaction.has_written = True
        transaction._database.rows.pop(ref.path, None)

    monkeypatch.setattr(StrictFirestoreTransaction, 'delete', delete)
    for name in (
        '_begin_mutation',
        '_finish_mutation',
        '_mark_mutation_uncertain',
        '_outstanding_mutations_allow_account_purge',
        '_begin_migration',
        '_cancel_migration',
        '_cutover',
    ):
        monkeypatch.setattr(state, name, getattr(state, name).to_wrap)
    index = RecordingIndex()
    key = state.PartitionKey('test-index', 'ns1', 'owner-a')
    scoped = adapter.owner_index(index, key.uid, index_name=key.index_name, firestore_client=db)
    return scoped, index, key, db


def partition(key, db):
    route = state.begin_migration(key, uuid4().hex, firestore_client=db)
    state.cutover(
        key,
        route.migration_token,
        route.revision,
        {
            'passed': True,
            'freshness_verified': True,
            'key_id': key.document_id,
            'migration_token': route.migration_token,
            'revision': route.revision,
            'source_namespace': route.source_namespace,
            'target_namespace': route.target_namespace,
            'receipt_id': uuid4().hex,
            'source_indexed_lsn': max(100, route.latest_write_lsn),
            'source_barrier_lsn': max(100, route.latest_write_lsn),
            'target_write_lsn': 7,
            'target_indexed_lsn': 7,
        },
        firestore_client=db,
    )


def record(uid='owner-a', id='owner-a-record'):
    return {'id': id, 'values': [0.5, 0.5], 'metadata': {'uid': uid, 'memory_id': 'record'}}


def test_account_purge_queries_are_metered_for_both_copies(harness, monkeypatch):
    scoped, raw, key, _ = harness
    calls = []
    monkeypatch.setattr(
        adapter.pinecone_query_metrics, 'record_query', lambda *args, **kwargs: calls.append((args, kwargs))
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert [(args[:3], kwargs) for args, kwargs in calls] == [
        ((key.family, key.family, 'account_purge_verify'), {'succeeded': True, 'error': None}),
        ((key.family, key.partition_namespace, 'account_purge_verify'), {'succeeded': True, 'error': None}),
    ]
    assert all(args[3]['usage'] == {'read_units': 1} for args, _ in calls)
    raw.failure = RuntimeError('provider unavailable')
    with pytest.raises(RuntimeError, match='provider unavailable'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert calls[-1] == (
        (key.family, key.family, 'account_purge_verify', None),
        {'succeeded': False, 'error': raw.failure},
    )


def test_reads_switch_primary_without_cache_and_preserve_complete_filter(harness):
    scoped, raw, key, db = harness
    where = {'$and': [{'uid': {'$eq': key.uid}}, {'created_at': {'$gte': 100}}, {'private': {'$ne': True}}]}
    original = deepcopy(where)
    scoped.query(namespace=key.family, vector=[1.0, 0.0], filter=where, top_k=3)
    partition(key, db)
    for _ in range(3):
        scoped.query(namespace=key.family, vector=[1.0, 0.0], filter=where, top_k=3)
    assert [call[2]['namespace'] for call in raw.calls] == [key.family] + [key.partition_namespace] * 3
    assert all(call[2]['filter'] == original for call in raw.calls)
    assert where == original


@pytest.mark.parametrize('filter', [None, {}, {'uid': 'other'}, {'$or': [{'uid': 'owner-a'}, {'public': True}]}])
def test_unscoped_or_cross_owner_query_is_rejected_before_provider(harness, filter):
    scoped, raw, _, _ = harness
    with pytest.raises(ValueError, match='owner'):
        scoped.query(namespace='ns1', vector=[1.0, 0.0], filter=filter, top_k=3)
    assert raw.calls == []


def test_colliding_buckets_retain_distinct_owner_constraints(harness):
    scoped, raw, key, db = harness
    collision = next(
        candidate
        for n in range(10000)
        if (candidate := state.PartitionKey(key.index_name, key.family, f'other-{n}')).partition_namespace
        == key.partition_namespace
    )
    partition(key, db)
    partition(collision, db)
    other = adapter.owner_index(raw, collision.uid, index_name=key.index_name, firestore_client=db)
    scoped.query(namespace=key.family, vector=[1.0, 0.0], filter={'uid': key.uid}, top_k=1)
    other.query(namespace=key.family, vector=[1.0, 0.0], filter={'uid': collision.uid}, top_k=1)
    assert raw.calls[0][2]['namespace'] == raw.calls[1][2]['namespace']
    assert [call[2]['filter'] for call in raw.calls] == [{'uid': key.uid}, {'uid': collision.uid}]


def test_empty_result_and_provider_error_never_fall_back_to_legacy(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    assert scoped.query(namespace=key.family, vector=[1.0, 0.0], filter={'uid': key.uid}, top_k=3)['matches'] == []
    raw.failure = TimeoutError('provider timeout')
    with pytest.raises(TimeoutError):
        scoped.query(namespace=key.family, vector=[1.0, 0.0], filter={'uid': key.uid}, top_k=3)
    assert len(raw.calls) == 2
    assert all(call[2]['namespace'] == key.partition_namespace for call in raw.calls)


def test_successful_upsert_has_durable_admission_and_unwraps_sdk_headers(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    raw.before_write = lambda: assert_pending(key, db)
    response = scoped.upsert(namespace=key.family, vectors=[record()])
    assert response == {'upserted_count': 1}
    assert raw.calls[0][2]['namespace'] == key.partition_namespace
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == 0
    assert route.latest_write_lsn == 17


def assert_pending(key, db):
    assert state.get_route(key, firestore_client=db).pending_count == 1


def test_unknown_provider_outcome_permanently_blocks_migration(harness):
    scoped, raw, key, db = harness
    raw.failure = TimeoutError('provider may have accepted this request')
    with pytest.raises(TimeoutError):
        scoped.upsert(namespace=key.family, vectors=[record()])
    for _ in range(3):
        route = state.get_route(key, firestore_client=db)
        assert route.pending_count == 0
        assert route.uncertain_count == 1
        with pytest.raises(state.PartitionBusy):
            state.begin_migration(key, uuid4().hex, firestore_client=db)
    raw.failure = None
    scoped.upsert(namespace=key.family, vectors=[record()])
    assert state.get_route(key, firestore_client=db).uncertain_count == 1


@pytest.mark.parametrize('interruption', [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize('operation', ['upsert', 'delete', 'purge'])
def test_process_interruption_preserves_unknown_provider_outcome(harness, interruption, operation):
    scoped, raw, key, db = harness
    raw.failure = interruption()
    with pytest.raises(interruption):
        if operation == 'upsert':
            scoped.upsert(namespace=key.family, vectors=[record()])
        elif operation == 'delete':
            scoped.delete(namespace=key.family, ids=['owner-a-record'])
        else:
            scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == 0
    assert route.uncertain_count == 1
    with pytest.raises(state.PartitionBusy):
        state.begin_migration(key, uuid4().hex, firestore_client=db)


def test_shutdown_settles_running_ticket_without_claiming_provider_ack(harness):
    scoped, raw, key, db = harness
    entered, release = Event(), Event()

    def wait_for_shutdown():
        entered.set()
        assert release.wait(5)

    raw.before_write = wait_for_shutdown
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(scoped.upsert, namespace=key.family, vectors=[record()])
        try:
            assert entered.wait(5)
            assert state.drain_mutations() == 1
            assert state.drain_mutations() == 0
            route = state.get_route(key, firestore_client=db)
            assert route.pending_count == 0
            assert route.uncertain_count == 1
            assert route.latest_write_lsn == 0
            with pytest.raises(state.PartitionBusy):
                state.begin_migration(key, uuid4().hex, firestore_client=db)
        finally:
            release.set()
        result.result(timeout=5)
    # A late provider ack must not erase the uncertainty recorded at shutdown.
    assert state.get_route(key, firestore_client=db).uncertain_count == 1


def test_provider_ack_inside_shutdown_grace_settles_normally(harness, monkeypatch):
    scoped, raw, key, db = harness
    registry = state.MutationRegistry(grace_seconds=1)
    monkeypatch.setattr(state, '_mutations', registry)
    entered, release, draining = Event(), Event(), Event()
    wait = registry._lock.wait

    def wait_for_provider():
        entered.set()
        assert release.wait(5)

    def entered_grace(timeout):
        draining.set()
        return wait(timeout)

    raw.before_write = wait_for_provider
    monkeypatch.setattr(registry._lock, 'wait', entered_grace)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = pool.submit(scoped.upsert, namespace=key.family, vectors=[record()])
        try:
            assert entered.wait(2)
            drain = pool.submit(state.drain_mutations)
            assert draining.wait(2)
        finally:
            release.set()
        result.result(timeout=2)
        assert drain.result(timeout=2) == 0
    route = state.get_route(key, firestore_client=db)
    assert (route.pending_count, route.uncertain_count, route.latest_write_lsn) == (0, 0, raw.lsn)
    assert len([call for call in raw.calls if call[0] == 'upsert']) == 1


def test_provider_ack_followed_by_failed_finish_does_not_orphan_ticket(harness, monkeypatch):
    scoped, raw, key, db = harness

    def fail_finish(*args):
        raise RuntimeError('Firestore finish unavailable')

    monkeypatch.setattr(state, '_finish_mutation', fail_finish)
    with pytest.raises(RuntimeError, match='finish unavailable'):
        scoped.upsert(namespace=key.family, vectors=[record()])
    assert len([call for call in raw.calls if call[0] == 'upsert']) == 1
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == 0
    assert route.uncertain_count == 1
    assert state.drain_mutations() == 0


def test_upsert_cannot_route_record_for_other_owner(harness):
    scoped, raw, _, _ = harness
    with pytest.raises(ValueError, match='owner'):
        scoped.upsert(namespace='ns1', vectors=[record(uid='other')])
    assert raw.calls == []


def test_fetch_accepts_real_sdk_dataclass_and_rejects_cross_owner_record(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    raw.fetch_records['owner-a-record'] = Vector(**record())
    result = scoped.fetch(namespace=key.family, ids=['owner-a-record'])
    assert isinstance(result, FetchResponse)
    assert result.vectors['owner-a-record'].metadata['uid'] == key.uid
    raw.fetch_records['other-record'] = Vector(**record(uid='other', id='other-record'))
    with pytest.raises(ValueError, match='owner'):
        scoped.fetch(namespace=key.family, ids=['other-record'])


def test_update_uses_sdk_fetch_response_and_cannot_change_owner(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    raw.fetch_records['owner-a-record'] = Vector(**record())
    scoped.update('owner-a-record', namespace=key.family, set_metadata={'category': 'work'})
    assert raw.calls[-1][0] == 'update'
    assert raw.calls[-1][2]['namespace'] == key.partition_namespace
    count = len(raw.calls)
    with pytest.raises(ValueError, match='ownership'):
        scoped.update('owner-a-record', namespace=key.family, set_metadata={'uid': 'other'})
    assert len(raw.calls) == count


def test_delete_by_id_checks_existing_owner_before_mutating(harness):
    scoped, raw, key, db = harness
    raw.fetch_records['other-record'] = Vector(**record(uid='other', id='other-record'))
    with pytest.raises(ValueError, match='owner'):
        scoped.delete(namespace=key.family, ids=['other-record'])
    assert not any(method == 'delete' for method, _, _ in raw.calls)
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0


def test_explicit_delete_removes_primary_and_retained_copy(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    raw.fetch_records['owner-a-record'] = Vector(**record())
    scoped.delete(namespace=key.family, ids=['owner-a-record'])
    writes = [call for call in raw.calls if call[0] == 'delete']
    assert [call[2]['namespace'] for call in writes] == [key.partition_namespace, key.family]
    assert all(call[2]['ids'] == ['owner-a-record'] for call in writes)
    assert state.get_route(key, firestore_client=db).pending_count == 0


def test_retained_copy_delete_failure_keeps_mutation_uncertain(harness):
    scoped, raw, key, db = harness
    partition(key, db)

    def fail_second_write():
        if len([call for call in raw.calls if call[0] == 'delete']) == 2:
            raise TimeoutError('retained copy outcome unknown')

    raw.before_write = fail_second_write
    with pytest.raises(TimeoutError):
        scoped.delete(namespace=key.family, filter={'uid': key.uid})
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == 0
    assert route.uncertain_count == 1
    with pytest.raises(state.PartitionBusy):
        state.begin_rollback(key, uuid4().hex, firestore_client=db)


def test_account_purge_constrains_both_namespaces_to_owner(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    deletes = [call for call in raw.calls if call[0] == 'delete']
    assert [call[2]['namespace'] for call in deletes] == [key.family, key.partition_namespace]
    assert all(call[2]['filter'] == {'uid': key.uid} for call in deletes)
    barriers = [call for call in raw.calls if call[0] == 'upsert']
    assert len(barriers) == 2
    assert all(call[2]['vectors'][0]['id'] == BARRIER_ID for call in barriers)
    assert all('uid' not in call[2]['vectors'][0]['metadata'] for call in barriers)
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    reads = [call for call in raw.calls if call[0] == 'query']
    assert [call[2]['namespace'] for call in reads] == [key.family, key.partition_namespace]
    assert all(call[2]['filter'] == {'uid': key.uid} for call in reads)


def test_account_purge_cannot_pass_while_migration_or_mutation_pending(harness):
    scoped, raw, key, db = harness
    state.begin_migration(key, uuid4().hex, firestore_client=db)
    with pytest.raises(state.PartitionBusy):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert not raw.calls


def test_account_purge_does_not_hide_remaining_vectors(harness, monkeypatch):
    scoped, raw, key, _ = harness
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    raw.matches = [{'id': 'retained-record'}]
    monkeypatch.setattr(adapter.time, 'sleep', lambda seconds: None)
    with pytest.raises(state.PartitionBusy):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert len([call for call in raw.calls if call[0] == 'query']) == 6


@pytest.mark.parametrize('kwargs', [{'delete_all': True}, {'filter': {'uid': 'other'}}, {}])
def test_bucket_wide_or_unscoped_delete_is_rejected(harness, kwargs):
    scoped, raw, _, _ = harness
    with pytest.raises(ValueError):
        scoped.delete(namespace='ns1', **kwargs)
    assert raw.calls == []


def test_list_requires_owner_prefix_and_uses_selected_namespace(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    assert list(scoped.list(namespace=key.family, prefix=key.uid + '-')) == [['owner-a-record']]
    assert raw.calls[-1][2]['namespace'] == key.partition_namespace
    with pytest.raises(ValueError):
        scoped.list(namespace=key.family, prefix='other-')


@pytest.mark.parametrize('flag', [None, 'false', '0'])
def test_environment_flag_cannot_bypass_committed_partition_route(harness, monkeypatch, flag):
    scoped, raw, key, db = harness
    partition(key, db)
    if flag is None:
        monkeypatch.delenv('PINECONE_PARTITIONS_ENABLED')
    else:
        monkeypatch.setenv('PINECONE_PARTITIONS_ENABLED', flag)
    scoped.query(namespace=key.family, filter={'uid': key.uid}, vector=[1.0, 0.0], top_k=5)
    scoped.upsert(namespace=key.family, vectors=[record()])
    assert all(call[2]['namespace'] == key.partition_namespace for call in raw.calls)
    assert raw.calls[-1][2]['_return_http_data_only'] is False


@pytest.mark.parametrize(
    'kwargs',
    [
        dict(async_req=True),
        dict(async_threadpool_executor=True),
        dict(batch_size=50),
        dict(_return_http_data_only=True),
    ],
)
def test_non_synchronous_mutation_options_rejected_before_admission(harness, kwargs):
    scoped, raw, key, db = harness
    with pytest.raises(ValueError, match='synchronous'):
        scoped.upsert(namespace=key.family, vectors=[record()], **kwargs)
    assert raw.calls == []
    assert state.get_route(key, firestore_client=db).revision == 0


def test_index_identity_is_required_even_with_old_flag_off(monkeypatch):
    monkeypatch.delenv('PINECONE_INDEX_NAME', raising=False)
    monkeypatch.setenv('PINECONE_PARTITIONS_ENABLED', 'false')
    with pytest.raises(ValueError, match='index identity'):
        adapter.owner_index(RecordingIndex(), 'owner-a')


def test_delete_rejects_cross_owner_id_in_retained_copy_before_any_write(harness):
    scoped, raw, key, db = harness
    partition(key, db)
    raw.fetch_by_namespace[key.partition_namespace] = {}
    raw.fetch_by_namespace[key.family] = {'collision': Vector(**record(uid='other', id='collision'))}
    with pytest.raises(ValueError, match='owner'):
        scoped.delete(namespace=key.family, ids=['collision'])
    assert not any(call[0] == 'delete' for call in raw.calls)
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0


def test_empty_purge_query_cannot_pass_before_delete_lsn_is_indexed(harness, monkeypatch):
    scoped, raw, key, _ = harness
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    raw.indexed_lsn = raw.lsn - 1
    monkeypatch.setattr(adapter.time, 'sleep', lambda value: None)
    with pytest.raises(state.PartitionBusy):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    raw.indexed_lsn = raw.lsn
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_purge_verification_requires_its_own_deletion_receipt(harness):
    scoped, raw, key, _ = harness
    with pytest.raises(state.PartitionStateError, match='receipts'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert raw.calls == []


def test_account_purge_cancels_quiet_migration_before_deleting_both_copies(harness):
    scoped, raw, key, db = harness
    state.begin_migration(key, 'run', firestore_client=db)
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    route = state.get_route(key, firestore_client=db)
    assert route.mode == 'legacy'
    assert route.migration_token is None
    assert {call[2]['namespace'] for call in raw.calls} == {key.family, key.partition_namespace}
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def provider_error(status=404, body=None):
    error = PineconeApiException(status=status, reason='provider error')
    error.body = json.dumps({'code': 5, 'message': 'Namespace not found'}) if body is None else body
    return error


def test_exact_missing_namespace_delete_is_successful_known_noop(harness):
    scoped, raw, key, db = harness
    raw.failure = provider_error()
    assert scoped.delete(namespace=key.family, filter={'uid': key.uid}) == {}
    assert len([call for call in raw.calls if call[0] == 'delete']) == 2
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0


@pytest.mark.parametrize(
    'status,body',
    [
        (403, '{"code":5,"message":"Namespace not found"}'),
        (500, '{"code":5,"message":"Namespace not found"}'),
        (404, '{"code":7,"message":"Namespace not found"}'),
        (404, '{"code":5,"message":"Index not found"}'),
        (404, 'Namespace not found'),
    ],
)
def test_other_provider_errors_are_not_silently_successful_deletes(harness, status, body):
    scoped, raw, key, db = harness
    raw.failure = provider_error(status, body)
    with pytest.raises(PineconeApiException):
        scoped.delete(namespace=key.family, filter={'uid': key.uid})
    assert state.get_route(key, firestore_client=db).uncertain_count == 1


def test_namespace_absence_is_not_successful_upsert(harness):
    scoped, raw, key, db = harness
    raw.failure = provider_error()
    with pytest.raises(PineconeApiException):
        scoped.upsert(namespace=key.family, vectors=[record()])
    assert state.get_route(key, firestore_client=db).uncertain_count == 1


def test_purge_real_barrier_advances_after_noop_delete_lsn_stays_unindexed(harness):
    scoped, raw, key, _ = harness
    raw.indexed_lsn = 0
    receipts = []

    def provider_indexing():
        method, _, payload = raw.calls[-1]
        raw.lsn += 1
        if method == 'upsert':
            assert payload['vectors'][0]['id'] == BARRIER_ID
            assert 'uid' not in payload['vectors'][0]['metadata']
            raw.indexed_lsn = raw.lsn
        receipts.append((method, payload['namespace'], raw.lsn))

    raw.before_write = provider_indexing
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert [method for method, _, _ in receipts] == ['delete', 'delete', 'upsert', 'upsert']
    assert scoped._deletion_lsns[key.family] == {
        namespace: lsn for method, namespace, lsn in receipts if method == 'upsert'
    }
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_internal_barrier_failure_does_not_poison_acknowledged_customer_deletion(harness):
    scoped, raw, key, db = harness

    def fail_internal_barrier():
        if raw.calls[-1][0] == 'upsert':
            raise TimeoutError('internal-only barrier acknowledgement lost')

    raw.before_write = fail_internal_barrier
    with pytest.raises(TimeoutError):
        scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0
    with pytest.raises(state.PartitionStateError, match='receipts'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_failed_repeat_purge_cannot_reuse_old_freshness_receipt(harness):
    scoped, raw, key, db = harness
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})

    def fail_internal_barrier():
        if raw.calls[-1][0] == 'upsert':
            raise TimeoutError('new barrier acknowledgement lost')

    raw.before_write = fail_internal_barrier
    with pytest.raises(TimeoutError):
        scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with pytest.raises(state.PartitionStateError, match='receipts'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert state.get_route(key, firestore_client=db).uncertain_count == 0


def test_purge_attempts_known_erasures_despite_uncertainty_but_never_claims_done(harness):
    scoped, raw, key, db = harness
    ticket = state.begin_mutation(key, full_owner=True, firestore_client=db)
    state.mark_mutation_uncertain(key, ticket, firestore_client=db)
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert len([call for call in raw.calls if call[0] == 'delete']) == 2
    assert state.get_route(key, firestore_client=db).uncertain_count == 1
    with pytest.raises(state.PartitionBusy):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


class UrlLimitedIndex(RecordingIndex):
    """Pinecone's gateway rejects an oversized fetch query string (prod: 1,000 ids -> 413)."""

    def fetch(self, **kwargs):
        if sum(len('&ids=') + len(vector_id) for vector_id in kwargs['ids']) > 60_000:
            raise PineconeApiException(status=413, reason='Request Entity Too Large')
        return super().fetch(**kwargs)


def test_account_wipe_sized_delete_fetches_owner_check_in_url_bounded_batches(harness):
    _, _, key, db = harness
    raw = UrlLimitedIndex()
    uid = 'U' * 28  # production UID length
    scoped = adapter.owner_index(raw, uid, index_name=key.index_name, firestore_client=db)
    ids = [f'{uid}-{uuid4()}' for _ in range(1000)]  # vector_db's account-wipe chunk size
    scoped.delete(namespace='ns1', ids=ids)
    fetches = [call[2]['ids'] for call in raw.calls if call[0] == 'fetch']
    assert len(fetches) > 2
    assert all(sum(len('&ids=') + len(i) for i in batch) <= adapter._FETCH_QUERY_BUDGET_BYTES for batch in fetches)
    assert sorted(i for batch in fetches for i in batch) == sorted(ids * 2)  # both copies checked
    assert [call[2]['ids'] for call in raw.calls if call[0] == 'delete'] == [ids, ids]
    route = state.get_route(state.PartitionKey(key.index_name, 'ns1', uid), firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0


def test_account_purge_completes_after_its_own_delete_outcome_was_lost(harness):
    scoped, raw, key, db = harness
    raw.failure = ConnectionError('connection reset before the delete acknowledgement')
    with pytest.raises(ConnectionError):
        scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert state.get_route(key, firestore_client=db).uncertain_count == 1
    raw.failure = None
    for _ in range(2):  # the wipe retry, then an idempotent repeat
        scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    # The lost delete still blocks migration until an operator reconciles it.
    assert state.get_route(key, firestore_client=db).uncertain_count == 1
    with pytest.raises(state.PartitionBusy):
        state.begin_migration(key, uuid4().hex, firestore_client=db)


@pytest.mark.parametrize('method', ['upsert', 'update'])
def test_account_purge_still_waits_for_an_uncertain_write(harness, method):
    scoped, raw, key, db = harness
    raw.fetch_records['owner-a-record'] = Vector(**record())
    raw.failure = TimeoutError('provider may still apply this write')
    with pytest.raises(TimeoutError):
        if method == 'upsert':
            scoped.upsert(namespace=key.family, vectors=[record()])
        else:
            scoped.update('owner-a-record', namespace=key.family, set_metadata={'category': 'work'})
    raw.failure = None
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


DELETION_REQUESTED_AT = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)


def _leave_uncertain_write(scoped, raw, key, method='upsert'):
    raw.fetch_records['owner-a-record'] = Vector(**record())
    raw.failure = TimeoutError('provider may still apply this write')
    with pytest.raises(TimeoutError):
        if method == 'upsert':
            scoped.upsert(namespace=key.family, vectors=[record()])
        else:
            scoped.update('owner-a-record', namespace=key.family, set_metadata={'category': 'work'})
    raw.failure = None


def _request_deletion(
    monkeypatch,
    db,
    key,
    *,
    admitted_at,
    read_at,
    requested_at=DELETION_REQUESTED_AT,
    wipe_status='running',
):
    """Give journal rows the server times a real snapshot carries, then place the deletion marker."""
    original_init = StrictFirestoreSnapshot.__init__

    def init_with_server_times(snapshot, data):
        original_init(snapshot, data)
        snapshot.create_time, snapshot.read_time = admitted_at, read_at

    monkeypatch.setattr(StrictFirestoreSnapshot, '__init__', init_with_server_times)
    marker = {}
    if wipe_status is not None:
        marker['wipe_status'] = wipe_status
    if requested_at is not None:
        marker['wipe_intent_at'] = requested_at
    db.rows[db.collection('account_deletions').document(key.uid).path] = marker


def test_account_purge_requires_matching_pending_journal_entry(harness):
    scoped, _, key, db = harness
    ticket = state.begin_mutation(key, affected_ids=['owner-a-record'], operation_kind='delete', firestore_client=db)
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    operation = (
        db.collection(state.COLLECTION).document(key.document_id).collection('operations').document(ticket.token)
    )
    db.rows[operation.path]['revision'] += 1
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    db.rows.pop(operation.path)
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


@pytest.mark.parametrize(
    ('kind', 'admission_hours', 'read_hours', 'allowed'),
    [
        ('delete', -48, 1, True),
        ('upsert', -48, 1, True),
        ('update', -48, 1, True),
        ('upsert', -1, 1, False),
        ('update', 1, 48, False),
        ('copy_upsert', -48, 1, False),
    ],
)
def test_account_purge_checks_pending_admissions(harness, monkeypatch, kind, admission_hours, read_hours, allowed):
    scoped, raw, key, db = harness
    state.begin_mutation(key, affected_ids=['owner-a-record'], operation_kind=kind, firestore_client=db)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT + timedelta(hours=admission_hours),
        read_at=DELETION_REQUESTED_AT + timedelta(hours=read_hours),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    if allowed:
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
        assert len([call for call in raw.calls if call[0] == 'query']) == 2
    else:
        with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert_pending(key, db)
    db.rows.pop(db.collection('account_deletions').document(key.uid).path)
    with pytest.raises(state.PartitionBusy, match='unfinished provider mutations'):
        state.begin_migration(key, uuid4().hex, firestore_client=db)


@pytest.mark.parametrize('method', ['upsert', 'update'])
def test_account_purge_finishes_past_a_stale_write_admitted_before_the_request(harness, monkeypatch, method):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key, method)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(days=2),
        read_at=DELETION_REQUESTED_AT + timedelta(days=7),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    # Nothing was settled: clear the deletion marker so begin_migration hits the unsettled-write guard.
    assert state.get_route(key, firestore_client=db).uncertain_count == 1
    db.rows.pop(db.collection('account_deletions').document(key.uid).path, None)
    with pytest.raises(state.PartitionBusy, match='unfinished provider mutations'):
        state.begin_migration(key, uuid4().hex, firestore_client=db)


def test_account_purge_finds_a_stale_write_that_lands_after_its_delete(harness, monkeypatch):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(days=2),
        read_at=DELETION_REQUESTED_AT + timedelta(days=7),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    raw.matches = [{'id': 'owner-a-record'}]  # the old request landed between the delete and the check
    monkeypatch.setattr(adapter.time, 'sleep', lambda seconds: None)
    with pytest.raises(state.PartitionBusy, match='not yet visible'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    raw.matches = []
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})  # the wipe retry
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_account_purge_waits_while_an_uncertain_write_may_still_be_in_flight(harness, monkeypatch):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(hours=1),
        read_at=DELETION_REQUESTED_AT + timedelta(hours=22, minutes=59),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_account_purge_refuses_an_uncertain_write_admitted_after_the_request(harness, monkeypatch, caplog):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT + timedelta(minutes=5),
        read_at=DELETION_REQUESTED_AT + timedelta(days=30),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with caplog.at_level('ERROR', logger=state.logger.name):
        with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert 'outcome=uncertain_write_after_deletion_request' in caplog.text
    assert key.uid not in caplog.text


def test_account_purge_waits_for_a_stale_write_without_a_dated_request(harness, monkeypatch):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(days=2),
        read_at=DELETION_REQUESTED_AT + timedelta(days=7),
        requested_at=None,
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


@pytest.mark.parametrize(
    ('admitted_at', 'read_at', 'requested_at'),
    [
        (
            DELETION_REQUESTED_AT.replace(tzinfo=None) - timedelta(days=2),
            DELETION_REQUESTED_AT + timedelta(days=7),
            DELETION_REQUESTED_AT,
        ),
        (
            DELETION_REQUESTED_AT - timedelta(days=2),
            DELETION_REQUESTED_AT.replace(tzinfo=None) + timedelta(days=7),
            DELETION_REQUESTED_AT,
        ),
        (
            None,
            DELETION_REQUESTED_AT + timedelta(days=7),
            DELETION_REQUESTED_AT,
        ),
        (
            DELETION_REQUESTED_AT - timedelta(days=2),
            None,
            DELETION_REQUESTED_AT,
        ),
        (
            DELETION_REQUESTED_AT - timedelta(days=2),
            DELETION_REQUESTED_AT + timedelta(days=7),
            DELETION_REQUESTED_AT.replace(tzinfo=None),
        ),
    ],
)
def test_account_purge_waits_when_timestamps_are_naive_or_missing(
    harness, monkeypatch, admitted_at, read_at, requested_at
):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=admitted_at,
        read_at=read_at,
        requested_at=requested_at,
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


@pytest.mark.parametrize('wipe_status', ['cancelled', 'billing_failed', None, 123])
def test_account_purge_ignores_non_blocking_or_malformed_deletion_status(harness, monkeypatch, caplog, wipe_status):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(days=2),
        read_at=DELETION_REQUESTED_AT + timedelta(days=7),
        wipe_status=wipe_status,
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with caplog.at_level('ERROR', logger=state.logger.name):
        with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert 'outcome=uncertain_write_after_deletion_request' not in caplog.text


def test_account_purge_never_stops_waiting_for_an_uncertain_copy_write(harness, monkeypatch):
    scoped, raw, key, db = harness
    ticket = state.begin_mutation(
        key, affected_ids=['owner-a-record'], operation_kind='copy_upsert', firestore_client=db
    )
    state.mark_mutation_uncertain(key, ticket, firestore_client=db)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(days=2),
        read_at=DELETION_REQUESTED_AT + timedelta(days=7),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
        scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})


def test_account_purge_allows_exact_24h_boundary_and_refuses_equal_request_time(harness, monkeypatch, caplog):
    scoped, raw, key, db = harness
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT - timedelta(seconds=1),
        read_at=DELETION_REQUESTED_AT - timedelta(seconds=1) + state.ACCOUNT_PURGE_STALE_WRITE_AFTER,
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})

    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT,
        read_at=DELETION_REQUESTED_AT + timedelta(days=2),
    )
    with caplog.at_level('ERROR', logger=state.logger.name):
        with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert 'outcome=uncertain_write_after_deletion_request' in caplog.text


def test_account_purge_logs_post_request_write_even_alongside_copy_upsert(harness, monkeypatch, caplog):
    scoped, raw, key, db = harness
    ticket = state.begin_mutation(
        key, affected_ids=['owner-a-record'], operation_kind='copy_upsert', firestore_client=db
    )
    state.mark_mutation_uncertain(key, ticket, firestore_client=db)
    _leave_uncertain_write(scoped, raw, key)
    _request_deletion(
        monkeypatch,
        db,
        key,
        admitted_at=DELETION_REQUESTED_AT + timedelta(minutes=1),
        read_at=DELETION_REQUESTED_AT + timedelta(days=2),
    )
    scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    with caplog.at_level('ERROR', logger=state.logger.name):
        with pytest.raises(state.PartitionBusy, match='outstanding vector work'):
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
    assert 'outcome=uncertain_write_after_deletion_request' in caplog.text


@pytest.mark.parametrize('method', ['upsert', 'update'])
def test_embedding_delayed_writer_resuming_after_account_purge_cannot_resurrect_data(harness, method):
    scoped, raw, key, db = harness
    embedding_started, resume_writer = Event(), Event()

    def delayed_writer():
        # This is the early writer fence used before a slow embedding call.
        # It passes while the account still exists, then the request stalls.
        with adapter.external_write_fence(key.uid, firestore_client=db):
            pass
        embedding_started.set()
        assert resume_writer.wait(5)
        if method == 'upsert':
            return scoped.upsert(namespace=key.family, vectors=[record()])
        return scoped.update('owner-a-record', namespace=key.family, set_metadata={'category': 'work'})

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(delayed_writer)
        try:
            assert embedding_started.wait(5)
            marker = db.collection('account_deletions').document(key.uid)
            db.rows[marker.path] = {'wipe_status': 'pending'}
            scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
            db.rows[marker.path] = {'wipe_status': 'completed'}
            calls_before_resume = deepcopy(raw.calls)
        finally:
            resume_writer.set()
        with pytest.raises(DestructiveOperationInProgress):
            future.result(timeout=5)
    assert raw.calls == calls_before_resume
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0


@pytest.mark.parametrize('method', ['upsert', 'update'])
def test_admission_is_visible_to_purge_during_fresh_writer_fence(harness, monkeypatch, method):
    scoped, raw, key, db = harness
    original_fence = adapter.external_write_fence
    checked = []

    @contextmanager
    def inspect_admission(uid, *, firestore_client):
        assert uid == key.uid
        assert firestore_client is db
        assert state.get_route(key, firestore_client=db).pending_count == 1
        assert raw.calls == []
        with pytest.raises(state.PartitionBusy):
            scoped.verify_empty_all_copies(namespace=key.family, filter={'uid': key.uid})
        with original_fence(uid, firestore_client=db):
            checked.append(True)
            yield

    monkeypatch.setattr(adapter, 'external_write_fence', inspect_admission)

    def check_pending_before_provider():
        assert checked == [True]
        assert state.get_route(key, firestore_client=db).pending_count == 1

    raw.before_write = check_pending_before_provider
    if method == 'upsert':
        scoped.upsert(namespace=key.family, vectors=[record()])
    else:
        scoped.update('owner-a-record', namespace=key.family, set_metadata={'category': 'work'})
    assert checked == [True]
    assert state.get_route(key, firestore_client=db).pending_count == 0


@pytest.mark.parametrize('copying', [False, True])
def test_purge_stats_failure_never_leaves_admitted_or_uncertain_mutation(harness, monkeypatch, copying):
    scoped, raw, key, db = harness
    if copying:
        state.begin_migration(key, 'run', firestore_client=db)

    def fail_stats():
        assert state.get_route(key, firestore_client=db).pending_count == 0
        raise TimeoutError('stats read failed before any provider mutation')

    monkeypatch.setattr(raw, 'describe_index_stats', fail_stats)
    with pytest.raises(TimeoutError, match='stats read'):
        scoped.delete_all_copies(namespace=key.family, filter={'uid': key.uid})
    route = state.get_route(key, firestore_client=db)
    assert route.pending_count == route.uncertain_count == 0
    assert route.mode == 'legacy'
    assert raw.calls == []
    assert not any('operations' in path for path in db.rows)


def test_pinned_sdk_upsert_really_preserves_http_headers(monkeypatch):
    index = Index(api_key='test-api-key', host='https://not-a-real-pinecone-host.invalid')
    expected = ({'upserted_count': 1}, 200, {'x-pinecone-request-lsn': '29'})
    calls = []

    def upsert_vectors(request, **kwargs):
        calls.append(kwargs)
        return expected

    monkeypatch.setattr(index._vector_api, 'upsert_vectors', upsert_vectors)
    response = index.upsert(vectors=[record()], namespace='ns1', _return_http_data_only=False)
    assert response == expected
    assert calls[0]['_return_http_data_only'] is False
    assert adapter._body_and_lsn(response) == ({'upserted_count': 1}, 29)
    index.close()
