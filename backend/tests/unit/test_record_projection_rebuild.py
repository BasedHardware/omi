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
from utils.batch_pipeline.record_seal_budget import SweepBudget

ROW = ('users', 'u', 'conversations', 'c')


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


@pytest.mark.parametrize('completed_days,should_wrap', [(None, True), (0, False), (2, True)])
def test_terminal_sweep_restarts_after_cooldown_and_revisits_earlier_ids(monkeypatch, completed_days, should_wrap):
    client = MagicMock()
    monkeypatch.setattr(jobs, 'retire_terminal', MagicMock(return_value=True))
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
