"""Synthetic paused captures. No socket, vendor or Firestore network access."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from database import _client, record_audio, record_pause_custody as custody
from database.batch_pipeline_intake import admit
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_live import recording
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.live import record_identity, register_recording

UID, CID = 'synthetic', 'record'
CONTENT, SEGMENT = record_identity(UID, CID)
PATH = ('users', UID, 'conversations', CID)
JOB = ('jobs', SEGMENT)
ROW = ('conversations', f'{UID}/{CID}')


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(custody, '_submit', lambda fn, *args: fn(*args))
    client = StrictFirestore({PATH: recording(status='in_progress')})
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    return client


def test_only_four_labels_are_exported():
    assert {sample.labels['outcome'] for sample in custody.FINALIZED.collect()[0].samples} == {
        'go_claimed',
        'python_fallback_fresh',
        'python_fallback_existing',
        'unknown',
    }


def test_reconnect_reseal_and_resume_share_one_exposure(local):
    before = custody.EXPOSURES._value.get(), custody.SEALS._value.get()
    for _ in range(2):
        custody.detached(UID, CID)
        assert local.rows[PATH][custody.EXPOSED]
        assert record_audio.seal_record_audio(UID, CID, firestore_client=local) is None
        assert local.rows[PATH][custody.SEALED]
        local.rows[PATH]['record_audio_closed'] = False
    assert custody.EXPOSURES._value.get() == before[0] + 1
    assert custody.SEALS._value.get() == before[1] + 1


def test_no_recreation_and_late_exposure_holds(local):
    before = custody.FAULTS._value.get()
    custody.detached(UID, 'missing')
    assert ('users', UID, 'conversations', 'missing') not in local.rows
    local.rows[PATH]['record_audio_closed'] = True
    custody.detached(UID, CID)
    assert local.rows[PATH][custody.SEALED]
    assert custody.FAULTS._value.get() == before + 2


def test_telemetry_outage_does_not_block_seal_or_admission(local, monkeypatch):
    monkeypatch.setattr(_client, 'get_firestore_client', Mock(side_effect=TimeoutError))
    custody.detached(UID, CID)
    assert custody.EXPOSED not in local.rows[PATH]
    local.rows[PATH][custody.EXPOSED] = True
    monkeypatch.setattr(custody.SEALS, 'inc', Mock(side_effect=TimeoutError))
    assert record_audio.seal_record_audio(UID, CID, firestore_client=local) is None
    assert local.rows[PATH]['record_audio_closed']
    monkeypatch.setattr(custody.FINALIZED, 'labels', Mock(side_effect=TimeoutError))
    store = make_store()
    assert intake(store)['outcome'] == 'batch'
    assert store.rows[JOB]['state'] == 'ready'


def make_store(*, registered=True):
    store = MemoryStore()
    row = recording(record_audio_closed=True, **{custody.EXPOSED: True})
    assert register_recording(UID, row if registered else recording(), store=store, now=0)
    store.rows[ROW] = row
    return store


def intake(store):
    item = WorkItem(
        SEGMENT, UID, 100, 'gs://synthetic/audio#1', 2, Priority.FRESH, conversation_id=CID, privacy_generation=0
    )
    binding = ProjectionBinding(
        UID,
        'bp_' + CONTENT,
        CONTENT,
        (SEGMENT,),
        target_conversation_id=CID,
        record_origin=True,
        native_record=True,
        privacy_generation=0,
    )
    return admit(store, [item], binding, 1, namespace='batch_pipeline_test_live')


@pytest.mark.parametrize('registered', [True, False])
def test_concurrent_python_and_replay_count_fresh_only_once(registered):
    store = make_store(registered=registered)
    assert (custody.EXPOSED in store.rows[JOB]) is registered
    if registered:
        store.rows[ROW].pop(custody.EXPOSED)
    counters = [custody.FINALIZED.labels(outcome=o) for o in custody.OUTCOMES]
    before = [counter._value.get() for counter in counters]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: intake(store), range(2)))
    assert results[0] == results[1] == {'outcome': 'batch', 'job_id': 'bp_' + CONTENT}
    assert store.rows[JOB][custody.OUTCOME] == 'python_fallback_fresh'
    assert [c._value.get() - v for c, v in zip(counters, before)] == [0, 1, 0, 0]


@pytest.mark.parametrize('match', [True, False])
def test_old_python_receipt_never_counts_as_fresh(match):
    store = make_store()
    store.rows['content', f'{UID}/{CONTENT}'] = {
        'dispatch_protocol': 'batch_v1',
        'job_id': 'bp_' + CONTENT if match else 'other',
    }
    outcome = 'python_fallback_existing' if match else 'unknown'
    counter = custody.FINALIZED.labels(outcome=outcome)
    before = counter._value.get()
    for _ in range(2):
        assert intake(store)['outcome'] == 'batch'
    assert store.rows[JOB][custody.OUTCOME] == outcome
    assert counter._value.get() == before + 1


def test_kill_stops_all_optional_io_and_stamps(local, monkeypatch):
    monkeypatch.setenv('LISTEN_BACKGROUND_STT_CUSTODY_METRICS_ENABLED', 'false')
    submit = Mock()
    monkeypatch.setattr(custody, '_submit', submit)
    custody.detached(UID, CID)
    assert not local.transactions
    local.rows[PATH][custody.EXPOSED] = True
    assert record_audio.seal_record_audio(UID, CID, firestore_client=local) is None
    assert custody.SEALED not in local.rows[PATH]
    store = make_store()
    assert custody.EXPOSED not in store.rows[JOB]
    assert intake(store) == intake(store)
    assert custody.OUTCOME not in store.rows[JOB]
    submit.assert_not_called()


def test_existing_receipt_write_failure_cannot_block_replay(monkeypatch):
    store = make_store()
    store.rows['content', f'{UID}/{CONTENT}'] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_' + CONTENT}
    run = store.run

    def fail_optional(body):
        monkeypatch.setattr(store, 'run', Mock(side_effect=TimeoutError))
        return run(body)

    monkeypatch.setattr(store, 'run', fail_optional)
    assert intake(store) == {'outcome': 'batch', 'job_id': 'bp_' + CONTENT}
    assert custody.OUTCOME not in store.rows[JOB]


def test_transaction_replay_cannot_increment_before_commit(monkeypatch):
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction
    from copy import deepcopy

    store = make_store()
    count = custody.FINALIZED.labels(outcome='python_fallback_fresh')
    before = count._value.get()
    run = store.run

    def replay(body):
        body(MemoryTransaction(deepcopy(store.rows)))
        assert count._value.get() == before
        return run(body)

    monkeypatch.setattr(store, 'run', replay)
    assert intake(store)['outcome'] == 'batch'
    assert count._value.get() == before + 1
