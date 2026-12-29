"""Projection debt uses real privacy/CAS transactions; never seal or content writes."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition, PermissionDenied
from google.rpc.error_details_pb2 import ErrorInfo

from database import record_projection_rebuild as jobs
from database.conversations import AudioFilesChanged
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils import record_projection_rebuild as consumer
from utils.batch_pipeline import record_projection_rebuild as repair
from utils.batch_pipeline.record_seal_budget import SweepBudget

ROW = ('users', 'u', 'conversations', 'c')


@pytest.fixture(autouse=True)
def v3_wakes(monkeypatch):
    wakes = []
    monkeypatch.setattr(consumer, '_wake_v3', lambda uid, cid: wakes.append((uid, cid)))
    return wakes


@pytest.fixture
def client():
    return StrictFirestore(
        {
            ('users', 'u'): {'private_cloud_sync_enabled': True},
            ROW: {
                'audio_files': [],
                'private_cloud_sync_enabled': True,
                'content': 'untouched',
                'record_upload_sessions': {},
                'record_audio_closed': False,
            },
        }
    )


def test_rebuild_only_updates_playback_metadata(client):
    before = deepcopy(client.rows[ROW])
    assert jobs.apply_projection(
        'u', 'c', {'audio_files': [{'id': 'new'}]}, expected_audio_files=[], firestore_client=client
    )
    assert client.rows[ROW] == {**before, 'audio_files': [{'id': 'new'}]}
    assert client.transactions[-1].updates == [(ROW, {'audio_files': [{'id': 'new'}]})]


@pytest.mark.parametrize(
    'fence', ['tombstone', 'deleted', 'redirect', 'discarded', 'missing', 'account', 'e2ee', 'sync']
)
def test_privacy_refusal_never_recreates_or_updates_conversation(client, fence):
    if fence == 'tombstone':
        client.rows[('users', 'u', 'deleted_conversations', 'c')] = {}
    elif fence == 'missing':
        client.rows.pop(ROW)
    elif fence == 'account':
        client.rows[('account_deletions', 'u')] = {'wipe_status': 'completed'}
    elif fence == 'e2ee':
        client.rows[('users', 'u')]['data_protection_level'] = 'e2ee'
    elif fence == 'sync':
        client.rows[ROW]['private_cloud_sync_enabled'] = False
    elif fence == 'redirect':
        client.rows[ROW].update(deleted=True, sync_merged_into='target')
        client.rows[('users', 'u', 'conversations', 'target')] = {}
    else:
        client.rows[ROW][fence] = True
    before = deepcopy(client.rows)
    assert jobs.apply_projection(
        'u', 'c', {'audio_files': [{'id': 'new'}]}, expected_audio_files=[], firestore_client=client
    ) is (None if fence == 'e2ee' else False)
    assert client.rows == before


def test_peer_projection_race_is_retained_for_retry(client):
    client.rows[ROW]['audio_files'] = [{'id': 'peer'}]
    with pytest.raises(AudioFilesChanged):
        jobs.apply_projection(
            'u', 'c', {'audio_files': [{'id': 'new'}]}, expected_audio_files=[], firestore_client=client
        )
    assert client.rows[ROW]['audio_files'] == [{'id': 'peer'}]


def consumer_client(monkeypatch, *, depth=1):
    client = MagicMock()
    client.collection.return_value.limit.return_value.count.return_value.get.return_value = [
        [SimpleNamespace(value=depth)]
    ]
    collection = client.collection.return_value
    ordered = collection.order_by.return_value
    ordered.order_by.return_value.end_at.return_value = ordered
    collection.document.return_value.get.return_value.to_dict.return_value = {}
    monkeypatch.setattr(jobs, 'retire_terminal', MagicMock(return_value=False))
    monkeypatch.setattr(consumer, 'has_retained_raw_conversation_objects', MagicMock(return_value=False))
    return client


@pytest.mark.parametrize('method', ['RunAggregationQuery', 'RunQuery'])
def test_consumer_logs_only_safe_rpc_fields_and_reraises(monkeypatch, caplog, method):
    client = consumer_client(monkeypatch)
    client._credentials = SimpleNamespace(service_account_email='projection@worker.iam.gserviceaccount.com')
    client._database_string = 'projects/customer/databases/projection'
    error = PermissionDenied(
        'private query payload',
        error_info=ErrorInfo(
            reason='IAM_PERMISSION_DENIED',
            domain='firestore.googleapis.com',
            metadata={
                'permission': 'datastore.entities.list',
                'policyName': 'organizations/123/policies/custom.firestoreAccess',
                'resource': 'projects/customer/databases/projection/documents/users/private-uid',
            },
        ),
    )
    collection = client.collection.return_value
    if method == 'RunAggregationQuery':
        collection.limit.return_value.count.return_value.get.side_effect = error
    else:
        # Firestore can raise when the stream is consumed.
        def failed_stream():
            yield SimpleNamespace(id='private-marker')
            raise error

        collection.order_by.return_value.limit.return_value.stream.return_value = failed_stream()

    with pytest.raises(PermissionDenied) as raised:
        consumer.run(budget=SweepBudget(60), firestore_client=client)
    assert raised.value is error
    records = [record for record in caplog.records if record.name == consumer.__name__]
    assert len(records) == 1 and records[0].exc_info is None
    assert json.loads(records[0].getMessage()) == {
        'event': 'record_projection_rebuild_rpc_failure',
        'caller_service_account_email': 'projection@worker.iam.gserviceaccount.com',
        'database': 'projects/customer/databases/projection',
        'rpc_method': method,
        'grpc_status_code': 'PERMISSION_DENIED',
        'reason': 'IAM_PERMISSION_DENIED',
        'domain': 'firestore.googleapis.com',
        'permission': 'datastore.entities.list',
        'policy': 'organizations/123/policies/custom.firestoreAccess',
    }


@pytest.mark.parametrize(
    'result', [True, False, None, 'too_large', OSError('private path'), ValueError('private path')]
)
def test_consumer_clears_only_observed_marker_and_preserves_request_time(monkeypatch, result, v3_wakes):
    client = consumer_client(monkeypatch)
    ref = MagicMock()
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=ref,
        update_time='observed',
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    rebuild = MagicMock(side_effect=result) if isinstance(result, Exception) else MagicMock(return_value=result)
    monkeypatch.setattr(consumer, 'rebuild', rebuild)
    report = consumer.run(budget=SweepBudget(60), firestore_client=client)
    assert client.collection.call_args.args == (jobs.COLLECTION,)
    client.collection.return_value.order_by.assert_called_once_with('requested_at')
    client.collection.return_value.order_by.return_value.limit.assert_called_once_with(consumer.MAX_PER_PASS)
    if result is True or result is False or result == 'too_large':
        ref.delete.assert_called_once()
        assert client.write_option.call_args.kwargs == {'last_update_time': 'observed'}
    else:
        ref.delete.assert_not_called()
    if isinstance(result, Exception):
        assert report['dispositions'] == {'error': 1}
    # Only a repaired row re-arms v3, so its conversation gains the pieces.
    assert v3_wakes == ([('u', 'c')] if result is True else [])
    ref.update.assert_not_called()
    assert 'private' not in str(report) and 'owner_id' not in str(report)


def test_a_failed_v3_wake_keeps_the_repair_marker(monkeypatch):
    client = consumer_client(monkeypatch)
    ref = MagicMock()
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=ref,
        update_time='observed',
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(consumer, 'rebuild', lambda *_: True)
    monkeypatch.setattr(consumer, '_wake_v3', MagicMock(side_effect=OSError('unavailable')))
    consumer.run(budget=SweepBudget(60), firestore_client=client)
    ref.delete.assert_not_called()


def test_consumer_never_deletes_concurrently_replaced_debt(monkeypatch):
    client = consumer_client(monkeypatch)
    ref = MagicMock()
    ref.delete.side_effect = FailedPrecondition('newer marker')
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=ref,
        update_time='old',
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(consumer, 'rebuild', lambda *_: True)
    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'changed': 1}
    ref.update.assert_not_called()


@pytest.mark.parametrize('age_days,disposition', [(1, 'raw_invalid'), (30, 'retired_raw_invalid')])
def test_invalid_raw_retires_only_old_observed_debt(monkeypatch, age_days, disposition, v3_wakes):
    client = consumer_client(monkeypatch)
    ref = MagicMock()
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=ref,
        update_time='observed',
        create_time=datetime.now(timezone.utc) - timedelta(days=age_days),
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(consumer, 'rebuild', MagicMock(side_effect=consumer.RawProjectionInvalid('overlap')))
    retire = MagicMock(return_value='retired_raw_invalid')
    monkeypatch.setattr(jobs, 'retire_stale', retire)
    report = consumer.run(budget=SweepBudget(60), firestore_client=client)
    assert report['outcome'] == 'ok'
    assert report['dispositions'] == {disposition: 1}
    if age_days == 30:
        retire.assert_called_once_with(
            'u', 'c', observed_update_time='observed', raw_invalid=True, allow_legacy=True, firestore_client=client
        )
    else:
        retire.assert_not_called()
    consumer.has_retained_raw_conversation_objects.assert_not_called()
    ref.update.assert_not_called()
    ref.delete.assert_not_called()
    assert v3_wakes == []


@pytest.mark.parametrize('mode', ['off', 'plan'])
def test_kill_switch_and_preview_never_rebuild_or_write(monkeypatch, mode):
    client = consumer_client(monkeypatch)
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=MagicMock(),
        update_time='old',
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    rebuild = MagicMock(side_effect=AssertionError('must not rebuild'))
    monkeypatch.setattr(consumer, 'rebuild', rebuild)
    if mode == 'off':
        monkeypatch.setenv('PUSHER_PROJECTION_DEBT_DURABLE_ENABLED', 'off')
    consumer.run(mode='plan' if mode == 'plan' else 'apply', budget=SweepBudget(60), firestore_client=client)
    rebuild.assert_not_called()
    doc.reference.delete.assert_not_called()
    doc.reference.update.assert_not_called()
    if mode == 'off':
        client.collection.assert_not_called()


@pytest.mark.parametrize('exists', [False, True])
def test_demand_observation_has_a_bounded_point_read_and_exact_version(exists):
    client = MagicMock()
    ref = client.collection.return_value.document.return_value
    ref.get.return_value = SimpleNamespace(exists=exists, update_time='observed-version')
    assert jobs.pending_version('u', 'c', firestore_client=client) == ('observed-version' if exists else None)
    ref.get.assert_called_once_with(field_paths=['kind'], timeout=1, retry=None)


def test_marker_is_content_free_and_coalesces_by_owner():
    client = MagicMock()
    jobs.mark_due('u', 'c', firestore_client=client)
    jobs.mark_due('u', 'c', firestore_client=client)
    assert [call.args for call in client.collection.return_value.document.call_args_list] == [
        (jobs.marker_id('u', 'c'),)
    ] * 2
    assert jobs.marker_id('u', 'c') != jobs.marker_id('u', 'other')
    assert client.collection.call_args.args == (jobs.COLLECTION,)
    assert set(client.collection.return_value.document.return_value.set.call_args.args[0]) == {
        'kind',
        'owner_id',
        'conversation_id',
        'requested_at',
    }


def test_job_budget_outcome_does_not_disable_seal_pass(monkeypatch):
    from config import record_seal_repair as config
    from utils.batch_pipeline.record_seal_budget import BudgetExhausted

    monkeypatch.setattr(config, 'require_runtime', lambda: None)
    monkeypatch.setattr(config, 'settings', lambda: (8, 270, 1500, 'apply'))
    monkeypatch.setattr(consumer, 'run', MagicMock(side_effect=BudgetExhausted()))
    assert consumer.run_job()['outcome'] == 'budget_exhausted'


def test_rebuild_updates_metadata_but_retains_marker_while_producer_is_pending(client):
    client.rows[ROW]['record_upload_sessions'] = {'live': True}
    assert (
        jobs.apply_projection(
            'u', 'c', {'audio_files': [{'id': 'tail'}]}, expected_audio_files=[], firestore_client=client
        )
        is None
    )
    assert client.rows[ROW]['audio_files'] == [{'id': 'tail'}]
    assert client.rows[ROW]['record_upload_sessions'] == {'live': True}
    assert client.rows[ROW]['record_audio_closed'] is False


def test_invalid_marker_is_left_untouched_without_rebuilding(monkeypatch):
    client = consumer_client(monkeypatch)
    doc = SimpleNamespace(
        id='wrong',
        reference=MagicMock(),
        update_time='old',
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    rebuild = MagicMock()
    monkeypatch.setattr(consumer, 'rebuild', rebuild)
    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'invalid': 1}
    doc.reference.update.assert_not_called()
    doc.reference.delete.assert_not_called()
    rebuild.assert_not_called()


@pytest.mark.parametrize('hold', ['migration', 'generation'])
def test_temporary_privacy_hold_retains_debt_until_it_clears(client, hold):
    from database.batch_pipeline_privacy import privacy_owner_key

    if hold == 'migration':
        client.rows[('users', 'u')]['migration_status'] = 'migrating'
    else:
        client.rows[('batch_pipeline_privacy', privacy_owner_key('u'))] = {'purging': True}
    before = deepcopy(client.rows)
    assert (
        jobs.apply_projection(
            'u', 'c', {'audio_files': [{'id': 'new'}]}, expected_audio_files=[], firestore_client=client
        )
        is None
    )
    assert client.rows == before
    if hold == 'migration':
        client.rows[('users', 'u')].pop('migration_status')
    else:
        client.rows.pop(('batch_pipeline_privacy', privacy_owner_key('u')))
    assert (
        jobs.apply_projection(
            'u', 'c', {'audio_files': [{'id': 'new'}]}, expected_audio_files=[], firestore_client=client
        )
        is True
    )


def test_deadline_preserves_marker_and_checkpoints_consumer(monkeypatch):
    from utils.batch_pipeline.record_seal_budget import BudgetExhausted

    client = consumer_client(monkeypatch)
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=MagicMock(),
        update_time='old',
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]

    def exhaust(*args):
        checkpoint = client.collection.return_value.document.return_value.set
        assert checkpoint.call_args.args[0]['after']['id'] == doc.id
        raise BudgetExhausted()

    monkeypatch.setattr(consumer, 'rebuild', exhaust)
    with pytest.raises(BudgetExhausted):
        consumer.run(budget=SweepBudget(60), firestore_client=client)
    doc.reference.update.assert_not_called()
    doc.reference.delete.assert_not_called()


@pytest.mark.parametrize('age_days,over_capacity,retired', [(0, False, False), (8, False, True), (0, True, False)])
def test_confirmed_empty_markers_retire_by_creation_age(monkeypatch, age_days, over_capacity, retired):
    client = consumer_client(monkeypatch)
    timestamp = datetime.now(timezone.utc) - timedelta(days=age_days)
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=MagicMock(),
        update_time='observed',
        create_time=timestamp,
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c', 'requested_at': timestamp},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(consumer, 'MAX_COLLECTION_MARKERS', 0 if over_capacity else 10000)
    monkeypatch.setattr(consumer, 'rebuild', lambda *_: 'no_objects')
    retire = MagicMock(return_value='retired_no_objects')
    monkeypatch.setattr(jobs, 'retire_stale', retire)
    report = consumer.run(budget=SweepBudget(60), firestore_client=client)
    doc.reference.delete.assert_not_called()
    assert bool(retire.call_count) is retired
    if retired:
        assert retire.call_args.kwargs == {
            'observed_update_time': 'observed',
            'raw_invalid': False,
            'allow_legacy': True,
            'firestore_client': client,
        }
    assert report['dispositions'] == {'retired_no_objects' if retired else 'deferred': 1}
    assert report['gauges']['marker_count'] == 1
    assert report['gauges']['oldest_age_seconds'] >= age_days * 86400
    assert report['gauges']['at_capacity'] is over_capacity


def test_collection_pressure_never_discards_privacy_hold_or_incomplete_discovery(monkeypatch):
    client = consumer_client(monkeypatch)
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        reference=MagicMock(),
        update_time='observed',
        create_time=datetime.now(timezone.utc) - timedelta(days=30),
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(consumer, 'MAX_COLLECTION_MARKERS', 0)
    monkeypatch.setattr(consumer, 'rebuild', lambda *_: None)
    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'deferred': 1}
    doc.reference.delete.assert_not_called()


def test_consumer_caps_work_independently_of_collection_scan(monkeypatch):
    client = consumer_client(monkeypatch, depth=3)
    docs = [
        SimpleNamespace(
            id=jobs.marker_id('u', str(i)),
            reference=MagicMock(),
            update_time='observed',
            to_dict=lambda i=i: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': str(i)},
        )
        for i in range(3)
    ]
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = docs
    monkeypatch.setattr(consumer, 'MAX_PER_PASS', 2)
    rebuild = MagicMock(return_value=True)
    monkeypatch.setattr(consumer, 'rebuild', rebuild)
    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'rebuilt': 2}
    assert rebuild.call_count == 2
    docs[-1].reference.update.assert_not_called()


def test_socket_cleanup_is_one_content_free_bounded_batch():
    client = MagicMock()
    jobs.mark_many('u', ['one', 'two', 'one'], firestore_client=client)
    batch = client.batch.return_value
    assert batch.set.call_count == 2
    for call in batch.set.call_args_list:
        assert set(call.args[1]) == {'kind', 'owner_id', 'conversation_id', 'requested_at'}
    batch.commit.assert_called_once_with(timeout=1, retry=None)
    with pytest.raises(ValueError):
        jobs.mark_many('u', [str(i) for i in range(jobs.MAX_MARKERS_PER_BATCH + 1)], firestore_client=client)
    assert batch.commit.call_count == 1


@pytest.fixture
def retirement_store(client, monkeypatch):
    marker = (jobs.COLLECTION, jobs.marker_id('u', 'c'))
    client.rows[marker] = {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'}
    get = StrictFirestoreDocument.get
    version = ['observed']

    def snapshot(ref, *args, **kwargs):
        result = get(ref, *args, **kwargs)
        if ref.path == marker:
            result.update_time = version[0]
        return result

    # Only supply immutable snapshot metadata. The fixture still enforces all
    # transactional reads-before-delete; real version fencing is emulator-tested.
    monkeypatch.setattr(StrictFirestoreDocument, 'get', snapshot)
    return client, marker, version


@pytest.mark.parametrize(
    'sessions', [{'live': True}, {'abandoned': {'abandoned_at': 0}}, None, True, [], 'missing', {}]
)
def test_empty_retirement_requires_explicit_clear_producer_map(retirement_store, sessions):
    client, marker, _ = retirement_store
    if sessions == 'missing':
        client.rows[ROW].pop('record_upload_sessions')
    else:
        client.rows[ROW]['record_upload_sessions'] = sessions
    before = deepcopy(client.rows)
    result = jobs.retire_stale('u', 'c', observed_update_time='observed', firestore_client=client)
    clear = isinstance(sessions, dict) and not sessions
    assert result == ('retired_no_objects' if clear else 'producer_fenced')
    assert client.rows == ({key: row for key, row in before.items() if key != marker} if clear else before)
    assert client.transactions[-1].updates == []
    assert client.transactions[-1].deletes == ([marker] if clear else [])


@pytest.mark.parametrize('race', ['replacement', 'missing_marker', 'missing_owner'])
def test_empty_retirement_refuses_changed_marker_or_unknown_owner(retirement_store, race):
    client, marker, version = retirement_store
    if race == 'replacement':
        version[0] = 'newer'
    elif race == 'missing_marker':
        client.rows.pop(marker)
    else:
        client.rows.pop(ROW)
    before = deepcopy(client.rows)
    assert jobs.retire_stale('u', 'c', observed_update_time='observed', firestore_client=client) == (
        'producer_fenced' if race == 'missing_owner' else 'changed'
    )
    assert client.rows == before
    assert not client.transactions[-1].deletes


@pytest.mark.parametrize('raw_invalid', [False, True])
@pytest.mark.parametrize('pressure', [False, True])
def test_old_marker_keeps_producer_minted_after_discovery(retirement_store, monkeypatch, pressure, raw_invalid):
    store, marker, _ = retirement_store
    client = consumer_client(monkeypatch)
    doc = SimpleNamespace(
        id=marker[-1],
        reference=MagicMock(),
        update_time='observed',
        create_time=datetime.now(timezone.utc) - timedelta(days=8),
        to_dict=lambda: store.rows[marker],
    )
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = [doc]
    monkeypatch.setattr(consumer, 'MAX_COLLECTION_MARKERS', 0 if pressure else 10000)

    def discover_then_mint(*args):
        store.rows[ROW]['record_upload_sessions'] = {'new_tail': True}
        if raw_invalid:
            raise consumer.RawProjectionInvalid('overlap')
        return 'no_objects'

    monkeypatch.setattr(consumer, 'rebuild', discover_then_mint)
    retire = jobs.retire_stale
    monkeypatch.setattr(
        jobs,
        'retire_stale',
        lambda uid, cid, **kw: retire(
            uid,
            cid,
            observed_update_time=kw['observed_update_time'],
            raw_invalid=kw['raw_invalid'],
            firestore_client=store,
        ),
    )
    report = consumer.run(budget=SweepBudget(60), firestore_client=client)
    assert report['dispositions'] == {'producer_fenced': 1}
    assert report['gauges']['pressure_blocked'] is pressure
    assert report['gauges']['pressure_fenced_count'] == (1 if pressure else 0)
    assert marker in store.rows and not store.transactions[-1].deletes
    doc.reference.delete.assert_not_called()
    doc.reference.update.assert_not_called()


@pytest.mark.parametrize('clear_one', [False, True])
def test_pressure_alerts_when_all_empty_candidates_are_fenced(monkeypatch, clear_one):
    client = consumer_client(monkeypatch, depth=3)
    docs = [
        SimpleNamespace(
            id=jobs.marker_id('u', str(i)),
            reference=MagicMock(),
            update_time='old',
            create_time=datetime.now(timezone.utc) - timedelta(days=8),
            to_dict=lambda i=i: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': str(i)},
        )
        for i in range(3)
    ]
    client.collection.return_value.order_by.return_value.limit.return_value.stream.return_value = docs
    monkeypatch.setattr(consumer, 'MAX_COLLECTION_MARKERS', 2)
    monkeypatch.setattr(consumer, 'rebuild', lambda *_: 'no_objects')
    monkeypatch.setattr(
        jobs,
        'retire_stale',
        MagicMock(
            side_effect=['producer_fenced', 'producer_fenced', 'retired_no_objects' if clear_one else 'producer_fenced']
        ),
    )
    report = consumer.run(budget=SweepBudget(60), firestore_client=client)
    assert report['outcome'] == 'capacity_exceeded'
    assert report['gauges']['pressure_blocked'] is (not clear_one)
    assert report['gauges']['pressure_fenced_count'] == (2 if clear_one else 3)
    assert consumer.PRESSURE_BLOCKED.collect()[0].samples[0].value == (0 if clear_one else 1)
    for doc in docs:
        doc.reference.delete.assert_not_called()  # Only the fenced transaction may retire empty debt.


def test_uploaded_batch_ack_maps_each_marker_to_its_committed_version():
    client = MagicMock()
    versions = iter(['first', 'second'])
    client.batch.return_value.commit.return_value = [SimpleNamespace(update_time=next(versions)) for _ in range(2)]
    observed = jobs.mark_many('u', ['a', 'b'], firestore_client=client)
    ordered_cids = [call.args[1]['conversation_id'] for call in client.batch.return_value.set.call_args_list]
    assert observed == dict(zip(ordered_cids, ['first', 'second']))
    client.batch.return_value.commit.assert_called_once_with(timeout=1, retry=None)


@pytest.mark.parametrize('replacement', [False, True])
def test_successful_close_retires_only_acknowledged_marker_version(replacement):
    client = MagicMock()
    ref = client.collection.return_value.document.return_value
    state = {'version': 'newer' if replacement else 'acknowledged', 'present': True}
    client.write_option.side_effect = lambda **kw: kw

    def conditional_delete(*, option, **kwargs):
        assert option == {'last_update_time': 'acknowledged'}
        if state['version'] != option['last_update_time']:
            raise FailedPrecondition('replacement must survive')
        state['present'] = False

    ref.delete.side_effect = conditional_delete
    assert jobs.retire_observed('u', 'c', observed_update_time='acknowledged', firestore_client=client) is (
        not replacement
    )
    assert state['present'] is replacement
    ref.get.assert_not_called()
    ref.update.assert_not_called()


@pytest.mark.parametrize(
    'fence',
    [
        'account',
        'missing',
        'tombstone',
        'deleted',
        'discarded',
        'e2ee',
        'migration',
        'sync',
        'owner_sync',
        'generation',
    ],
)
def test_demand_privacy_preflight_refuses_before_encoded_or_raw_discovery(client, monkeypatch, fence):
    from fastapi import HTTPException
    from database.batch_pipeline_privacy import privacy_owner_key
    from utils.other import storage
    from utils.sync import playback_metadata

    client.rows[ROW]['record_lane_owner'] = 'batch_live_v1'
    if fence == 'account':
        client.rows[('account_deletions', 'u')] = {'wipe_status': 'completed'}
    elif fence == 'missing':
        client.rows.pop(('users', 'u'))
    elif fence == 'tombstone':
        client.rows[('users', 'u', 'deleted_conversations', 'c')] = {}
    elif fence == 'e2ee':
        client.rows[('users', 'u')]['data_protection_level'] = 'e2ee'
    elif fence == 'migration':
        client.rows[('users', 'u')]['migration_status'] = 'migrating'
    elif fence == 'sync':
        client.rows[ROW]['private_cloud_sync_enabled'] = False
    elif fence == 'owner_sync':
        client.rows[('users', 'u')]['private_cloud_sync_enabled'] = False
    elif fence == 'generation':
        client.rows[('batch_pipeline_privacy', privacy_owner_key('u'))] = {'purging': True}
    else:
        client.rows[ROW][fence] = True
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(jobs, 'pending_version', lambda *args: 'version')
    encoded, raw = MagicMock(), MagicMock()
    monkeypatch.setattr(storage, 'list_audio_chunks', encoded)
    monkeypatch.setattr(storage, 'list_packs', raw)
    before = deepcopy(client.rows)
    with pytest.raises(HTTPException) as error:
        playback_metadata._refresh('u', 'c')
    assert error.value.status_code == 404
    encoded.assert_not_called()
    raw.assert_not_called()
    assert client.rows == before


def test_demand_preflight_and_transactional_recheck_are_independent(client):
    assert jobs.preflight_projection('u', 'c', firestore_client=client)
    client.rows[('users', 'u')]['data_protection_level'] = 'e2ee'
    assert (
        jobs.apply_projection(
            'u', 'c', {'audio_files': [{'id': 'new'}]}, expected_audio_files=[], firestore_client=client
        )
        is None
    )
    assert client.rows[ROW]['audio_files'] == []


def test_consumer_advances_past_deferred_marker_with_same_timestamp(monkeypatch):
    client = consumer_client(monkeypatch, depth=2)
    monkeypatch.setattr(consumer, 'MAX_PER_PASS', 1)
    requested = datetime.now(timezone.utc) - timedelta(days=1)
    first, second = [
        SimpleNamespace(
            id=jobs.marker_id('u', cid),
            reference=MagicMock(),
            update_time='observed',
            to_dict=lambda cid=cid: {
                'kind': jobs.KIND,
                'owner_id': 'u',
                'conversation_id': cid,
                'requested_at': requested,
            },
        )
        for cid in sorted(['one', 'two'], key=lambda cid: jobs.marker_id('u', cid))
    ]
    collection = client.collection.return_value
    cursor = collection.document.return_value
    state = {}
    cursor.set.side_effect = lambda value, **_: (state.clear(), state.update(value))
    cursor.get.return_value.to_dict.side_effect = state.copy
    ordered = collection.order_by.return_value
    ordered.limit.return_value.stream.return_value = [first]
    next_page = ordered.start_after.return_value.limit.return_value
    next_page.stream.side_effect = [[second], []]
    monkeypatch.setattr(consumer, 'rebuild', MagicMock(side_effect=[None, 'unchanged']))
    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'deferred': 1}
    cutoff = state['cutoff']
    assert state['after'] == {'requested_at': requested, 'id': first.id}

    assert consumer.run(budget=SweepBudget(60), firestore_client=client)['dispositions'] == {'unchanged': 1}
    ordered.start_after.assert_called_once_with([requested, collection.document.return_value])
    assert state == {'cutoff': cutoff, 'after': {'requested_at': requested, 'id': second.id}}
    first.reference.update.assert_not_called()
    second.reference.delete.assert_called_once()

    consumer.run(budget=SweepBudget(60), firestore_client=client)
    assert not state


@pytest.mark.parametrize('completed_days,should_wrap', [(None, True), (0, False), (2, True)])
def test_terminal_sweep_restarts_after_cooldown_and_revisits_earlier_ids(monkeypatch, completed_days, should_wrap):
    client = consumer_client(monkeypatch)
    collection = client.collection.return_value
    cursor = collection.document.return_value
    now = datetime.now(timezone.utc)
    state = {'complete': True, 'after': 'z', 'cutoff': now - timedelta(days=5)}
    if completed_days is not None:
        state['completed_at'] = now - timedelta(days=completed_days)
    cursor.get.return_value.to_dict.return_value = state
    doc = SimpleNamespace(
        id=jobs.marker_id('u', 'c'),
        create_time=now - timedelta(days=1),
        to_dict=lambda: {'kind': jobs.KIND, 'owner_id': 'u', 'conversation_id': 'c'},
    )
    query = collection.order_by.return_value.limit.return_value
    query.stream.return_value = [doc]
    jobs.retire_terminal.return_value = True
    report = {}
    consumer.run_sweep(budget=SweepBudget(60), client=client, report=report)

    assert report['outcome'] == 'complete'
    assert report['scanned'] == int(should_wrap)
    query.start_after.assert_not_called()
    if should_wrap:
        jobs.retire_terminal.assert_called_once()
        checkpoint = cursor.set.call_args.args[0]
        assert checkpoint['cutoff'] >= now
        assert checkpoint['completed_at'] >= checkpoint['cutoff']
        assert checkpoint['after'] == doc.id and checkpoint['complete'] is True
    else:
        cursor.set.assert_not_called()
        jobs.retire_terminal.assert_not_called()


@pytest.mark.parametrize(
    'fence,expected',
    [
        ('owner_off', None),
        ('row_off', False),
        ('v3_audio_erased', 'unchanged'),
        # A trimmed recording keeps its repair. Readers cut the removed part.
        ('v3_audio_purge_pending', True),
        ('deleted_spans', True),
    ],
)
def test_repair_commit_rechecks_storage_after_discovery(client, monkeypatch, fence, expected):
    def discover(*args, **kwargs):
        if fence == 'owner_off':
            client.rows[('users', 'u')]['private_cloud_sync_enabled'] = False
        elif fence == 'row_off':
            client.rows[ROW]['private_cloud_sync_enabled'] = False
        else:
            client.rows[ROW][fence] = True
        return [], [], [SimpleNamespace(model_dump=lambda: {'id': 'new'})], True

    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(repair, 'projection_owner_gone', lambda *_: False)
    monkeypatch.setattr(repair, 'discover', discover)
    assert repair.rebuild('u', 'c') is expected
    listed = [{'id': 'new'}] if expected is True else []
    assert client.rows[ROW]['audio_files'] == listed
    assert bool(client.transactions[-1].updates) is bool(listed)
