"""Offline first terminals through real projection and strict Firestore transactions."""

from copy import deepcopy
from unittest.mock import Mock, call

import pytest
from google.api_core.exceptions import Aborted

from config import firestore_read_pair as pair
from database import batch_pipeline_coalescing_completion as completion
from database import batch_pipeline_projection as projection
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_batch_pipeline_quarantine_recovery import PARTIAL_ACCOUNTING, ledger_row, row, setup  # noqa: F401
from tests.unit.test_batch_projection_source_deleted import lane, make_projector  # noqa: F401


@pytest.fixture(autouse=True)
def metrics(monkeypatch):
    monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)
    assert pair.CONTROL_PERCENT == 0
    monkeypatch.setattr(pair, 'CONTROL_PERCENT', 50)
    monkeypatch.setattr(pair, 'TERMINALS', Mock())
    monkeypatch.setattr(pair, 'LATENCY', Mock())
    monkeypatch.setattr(projection, 'time', lambda: 110)


@pytest.fixture
def observed(setup):
    client, store, binding, *_ = setup
    row(client)['recovery_state'] = 'failed_held'
    ledger_row(client, binding)['created_at'] = 100
    return client, projection.ProjectionStore(store), binding


def merge(client, binding, starts=(10, 40)):
    members = []
    for i, start in enumerate(starts):
        member = dict(job_id=f'bp_{i}', content_id=f'content_{i}', original_units=1, accepted_at=start)
        members.append(member)
        client.rows['batch_pipeline_prod_intakes', member['job_id']] = dict(
            **member,
            owner_id=binding.owner_id,
            conversation_id=binding.target_conversation_id,
            privacy_generation=binding.privacy_generation,
            coalesce_group='group',
        )
        client.rows['users', binding.owner_id, 'sync_content_ledger', member['content_id']] = dict(
            job_id=member['job_id'],
            dispatch_protocol='batch_v1',
            status='processing',
        )
    ledger_row(client, binding).update(completion.manifest(dict(id='group', mode='merged', members=members)))


def finish(client, store, binding, charged=0):
    # The held sibling has now published its ready receipt.
    result = {'segment_id': 'bad', 'result_uri': 'gs://synthetic/bad', 'outcome': 'success'}
    row(client).update(state='committed', result=result)
    client.rows['batch_pipeline_prod_results', 'bad'] = {
        **row(client, 'results', 'good'),
        'segment_id': 'bad',
        'result': result,
        'projection_state': 'ready',
        'projection': dict(state='ready', speech_seconds=2, conversation_id=None, created=False),
    }
    return store.complete('good', binding, 104, {**PARTIAL_ACCOUNTING, 'seconds': 5, 'charged': charged})


def assert_samples(outcome, *durations, arm='control'):
    clocks = ['missing' if seconds is None else 'valid' for seconds in durations]
    valid = [seconds for seconds in durations if seconds is not None]
    assert pair.TERMINALS.labels.call_args_list == [call(arm, outcome, clock) for clock in clocks]
    assert pair.TERMINALS.labels.return_value.inc.call_args_list == [call(1)] * len(clocks)
    assert pair.LATENCY.labels.call_args_list == [call(arm, outcome)] * len(valid)
    assert pair.LATENCY.labels.return_value.observe.call_args_list == [call(seconds) for seconds in valid]


def test_tombstone_preserves_completion(lane, monkeypatch):
    lane.client.rows[lane.ledger_ref.path]['created_at'] = 100
    lane.user.collection('deleted_conversations').document(lane.cid).create({})
    projector = make_projector(lane, monkeypatch)
    result = projector._project('head', *lane.store.read('head'))
    ledger = lane.ledger_ref.get().to_dict()
    assert ledger['status'] == 'completed'
    assert (
        ledger['result']
        == result
        == {
            'reason_code': 'conversation_deleted',
            'outcome': 'success',
            'superseded_segments': 1,
            'failed_segments': 0,
            'total_segments': 1,
            'new_memories': [],
            'updated_memories': [],
            'errors': [],
        }
    )
    projector.publish.assert_called_once_with(lane.binding, result)
    assert_samples('deleted', 10)


def test_deleted_source_preserves_partial(observed):
    client, store, binding = observed
    row(client, 'results', 'good')['projection']['disposition'] = 'source_deleted'
    accounting = {**PARTIAL_ACCOUNTING, 'source_deleted': True}
    result, steps = store.complete_partial(binding, 101, accounting)
    ledger = ledger_row(client, binding)
    assert ledger['status'] == 'partial'
    assert (
        ledger['result']
        == result
        == {
            'reason_code': 'source_deleted',
            'outcome': 'partial',
            'failed_segments': 1,
            'total_segments': 2,
            'new_memories': [],
            'updated_memories': [],
            'errors': [],
            'held_segments': 1,
        }
    )
    assert steps == ([0.0], [])
    assert store.complete_partial(binding, 102, accounting) == (result, steps)
    assert_samples('deleted', 10)


def test_two_originals_partial_upgrade_replay(observed):
    client, store, binding = observed
    merge(client, binding)
    partial = store.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    assert partial[0]['outcome'] == 'partial'
    assert_samples('partial', 100, 70)
    assert store.complete_partial(binding, 102, PARTIAL_ACCOUNTING) == partial
    assert_samples('partial', 100, 70)
    result = finish(client, store, binding, charged=3)
    assert result['failed_segments'] == 0
    for i in range(2):
        original = client.rows['users', binding.owner_id, 'sync_content_ledger', f'content_{i}']
        assert original['status'] == 'completed'
        assert original['result'] == {**result, 'total_segments': 1}
    assert_samples('partial', 100, 70)
    assert store.complete('good', binding, 105, {**PARTIAL_ACCOUNTING, 'seconds': 5, 'charged': 5}) == result
    assert_samples('partial', 100, 70)


@pytest.mark.parametrize('partial', [False, True])
def test_older_manifest_uses_only_available_clocks(observed, monkeypatch, partial):
    client, store, binding = observed
    with monkeypatch.context() as patch:
        patch.setattr(pair, 'CONTROL_PERCENT', 0)
        merge(client, binding)
    members = ledger_row(client, binding)['coalescing']['members']
    assert all(set(member) == {'job_id', 'content_id', 'original_units'} for member in members)
    if partial:
        assert store.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
        assert_samples('partial', None, None)
        finish(client, store, binding, charged=3)
        assert_samples('partial', None, None)
    else:
        result = finish(client, store, binding)
        assert_samples('complete', 100, 70)
        assert store.complete('good', binding, 105, {**PARTIAL_ACCOUNTING, 'seconds': 5}) == result
        assert_samples('complete', 100, 70)


@pytest.mark.parametrize('partial', [False, True])
def test_missing_member_clock_never_uses_merged_timestamp(observed, partial):
    client, store, binding = observed
    merge(client, binding, starts=(10, None))
    if partial:
        assert store.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
        assert_samples('partial', 100, None)
    else:
        assert finish(client, store, binding)
        assert_samples('complete', 100, None)


@pytest.mark.parametrize('disabled', [False, True])
def test_kill_excludes_both_members_and_default_off_emits_nothing(observed, monkeypatch, disabled):
    client, store, binding = observed
    if disabled:
        monkeypatch.setattr(pair, 'CONTROL_PERCENT', 0)
    else:
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"sync_upload_transaction_reads":0}')
    merge(client, binding)
    assert store.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    assert finish(client, store, binding, charged=3)
    if disabled:
        pair.TERMINALS.labels.assert_not_called()
        pair.LATENCY.labels.assert_not_called()
    else:
        assert_samples('partial', 100, 70, arm='excluded')


def test_partial_retry_uses_only_winning_manifest(observed, monkeypatch):
    client, store, binding = observed
    merge(client, binding)
    get = StrictFirestoreDocument.get
    attempts = []

    def abort_after_ledger(ref, *args, **kwargs):
        if ref.path == ('batch_pipeline_prod_jobs', 'bad'):
            attempts.append(ref.path)
            if len(attempts) == 1:
                merge(client, binding, starts=(20, 50))
                raise Aborted('The referenced transaction has expired or is no longer valid')
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', abort_after_ledger)
    assert store.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
    assert len(attempts) == 2
    assert_samples('partial', 90, 60)


def test_same_storage_operations_and_results_with_pair_off_and_on(observed, monkeypatch):
    client, store, binding = observed
    initial = deepcopy(client.rows)
    get = StrictFirestoreDocument.get
    reads = []

    def track(ref, *args, **kwargs):
        reads.append(ref.path)
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', track)

    def publish(percent):
        monkeypatch.setattr(pair, 'CONTROL_PERCENT', percent)
        client.rows = deepcopy(initial)
        client.transactions.clear()
        reads.clear()
        merge(client, binding)
        partial = store.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
        result = finish(client, store, binding, charged=3)
        writes = [(tx.creates, tx.sets, tx.updates, tx.deletes) for tx in client.transactions]
        return list(reads), writes, partial, result

    assert publish(0) == publish(50)
    assert_samples('partial', 100, 70)


def test_failed_publication_emits_nothing_and_revised_partial_is_not_a_new_terminal(observed):
    client, store, binding = observed
    merge(client, binding)
    with pytest.raises(projection.ProjectionBlocked, match='speech accounting changed'):
        store.complete_partial(binding, 101, {**PARTIAL_ACCOUNTING, 'seconds': 0})
    pair.TERMINALS.labels.assert_not_called()
    pair.LATENCY.labels.assert_not_called()
    assert store.complete_partial(binding, 102, PARTIAL_ACCOUNTING)
    assert_samples('partial', 100, 70)
    row(client, 'results', 'good')['projection']['disposition'] = 'source_deleted'
    result, _ = store.complete_partial(binding, 103, {**PARTIAL_ACCOUNTING, 'source_deleted': True})
    assert result['reason_code'] == 'source_deleted'
    assert_samples('partial', 100, 70)
