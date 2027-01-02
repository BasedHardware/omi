"""A ready GPU result waits behind a held vendor-route head."""

from dataclasses import asdict

import pytest

from tests.unit.test_batch_pipeline_merge_head_wait import admitted, complete
from tests.unit.test_batch_pipeline_stalled_fresh_regression import dead_owner
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.merge import OrderedMerge


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'true')


def held_owner(*, held_predecessor=False):
    """A ready provider backlog head (held, not dead) with a ready GPU result behind it."""
    captures = {'held': 1}
    if held_predecessor:
        captures['held2'] = 2
    captures['gpu'] = 4
    store, queue, leases = admitted(captures)
    for segment in ('held', 'held2') if held_predecessor else ('held',):
        complete(queue, leases, segment, 5)
        store.rows['jobs', segment].update(fresh_capture=False, stt_route={'stt_route': 'provider'})
    complete(queue, leases, 'gpu', 10)
    store.rows['jobs', 'gpu'].update(fresh_capture=False, stt_route={'stt_route': 'parakeet'})
    return store


def test_gpu_waits_behind_held_head():
    store = held_owner()
    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


@pytest.fixture
def held_native_recording():
    store = held_owner(held_predecessor=True)
    binding = ProjectionBinding('heavy', 'record-job', 'record-content', ('held', 'gpu'), native_record=True)
    for segment in binding.segment_ids:
        store.rows['jobs', segment]['projection_binding'] = asdict(binding)
    return store


@pytest.mark.parametrize('fresh_merge', ['false', 'true'], ids=['fresh_merge_off', 'fresh_merge_on'])
def test_gpu_waits_for_native_sibling(held_native_recording, monkeypatch, fresh_merge):
    monkeypatch.setenv('RECORD_FRESH_MERGE_ENABLED', fresh_merge)
    store = held_native_recording
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)

    assert merge.commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


def test_dead_head_bypass_unchanged():
    store = dead_owner()
    entry = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100)
    assert entry['segment_id'] == 'gpu'
    assert entry['head_wait_bypass'] is True
