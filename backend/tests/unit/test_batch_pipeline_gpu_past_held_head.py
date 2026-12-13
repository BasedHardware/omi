"""Rule gpu_past_held_head: a ready GPU result behind a held vendor-route head."""

from dataclasses import asdict

import pytest
from google.api_core.exceptions import ServiceUnavailable

from config import reliability_experiments
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_batch_pipeline_merge_head_wait import admitted, complete
from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction, item
from tests.unit.test_batch_pipeline_stalled_fresh_regression import dead_owner
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler, owner_key

RULE = reliability_experiments.GPU_PAST_HELD_HEAD_FLAG_KEY


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'true')
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


@pytest.fixture
def rule_on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, RULE)


def held_owner(*, held_predecessor=False, unready=False):
    """A ready provider backlog head (held, not dead) with a ready GPU result behind it."""
    captures = {'held': 1}
    if held_predecessor:
        captures['held2'] = 2
    if unready:
        captures['unready'] = 3
    captures['gpu'] = 4
    store, queue, leases = admitted(captures)
    for segment in ('held', 'held2') if held_predecessor else ('held',):
        complete(queue, leases, segment, 5)
        store.rows['jobs', segment].update(fresh_capture=False, stt_route={'stt_route': 'provider'})
    complete(queue, leases, 'gpu', 10)
    store.rows['jobs', 'gpu'].update(fresh_capture=False, stt_route={'stt_route': 'parakeet'})
    return store


def test_rule_off_gpu_waits_behind_held_head():
    store = held_owner()
    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


def test_rule_on_gpu_commits_past_held_head(rule_on):
    store = held_owner()
    entry = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100)
    assert entry['segment_id'] == 'gpu'
    assert entry['head_wait_bypass'] is True
    assert entry['log_sequence'] == 1
    assert store.rows['jobs', 'gpu']['merge_pending'] is False
    # The held head keeps its place for its own release.
    assert store.rows['jobs', 'held']['merge_pending'] is True
    assert store.rows['jobs', 'held']['state'] == 'result_ready'


def test_rule_on_gpu_passes_held_predecessors(rule_on):
    store = held_owner(held_predecessor=True)
    entry = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100)
    assert entry['segment_id'] == 'gpu'
    assert store.rows['jobs', 'held2']['merge_pending'] is True


@pytest.fixture
def held_native_recording():
    store = held_owner(held_predecessor=True)
    binding = ProjectionBinding('heavy', 'record-job', 'record-content', ('held', 'gpu'), native_record=True)
    for segment in binding.segment_ids:
        store.rows['jobs', segment]['projection_binding'] = asdict(binding)
    return store


@pytest.mark.parametrize('fresh_merge', ['false', 'true'], ids=['fresh_merge_off', 'fresh_merge_on'])
def test_rule_on_gpu_waits_for_native_sibling(rule_on, held_native_recording, monkeypatch, fresh_merge):
    monkeypatch.setenv('RECORD_FRESH_MERGE_ENABLED', fresh_merge)
    store = held_native_recording
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)

    assert merge.commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


def test_rule_on_gpu_passes_held_head_after_native_sibling_commits(rule_on, held_native_recording, monkeypatch):
    monkeypatch.setenv('RECORD_FRESH_MERGE_ENABLED', 'false')
    store = held_native_recording
    store.rows['jobs', 'held']['fresh_capture'] = True
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)
    assert merge.commit_next('heavy', 100)['segment_id'] == 'held'

    entry = merge.commit_next('heavy', 101)
    assert entry['segment_id'] == 'gpu'
    assert entry['head_wait_bypass'] is True
    assert entry['previous_segment_id'] == 'held'
    assert store.rows['jobs', 'held2']['merge_pending'] is True
    assert store.rows['jobs', 'gpu']['merge_pending'] is False


def test_rule_on_unready_predecessor_still_blocks(rule_on):
    store = held_owner(unready=True)
    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True


@pytest.mark.parametrize('wait,now', [(60, 69), (0, 100)])
def test_rule_on_keeps_unexpired_or_disabled_head_wait(rule_on, wait, now):
    store = held_owner()
    assert OrderedMerge(store, head_wait_seconds=wait, catch_up_depth=1).commit_next('heavy', now) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True


def test_rule_on_obeys_depth_cap(rule_on):
    store = held_owner()
    store.rows['owners', owner_key('heavy')]['log_sequence'] = 1
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 100) is None
    assert merge.held_owners == {'heavy'}
    assert store.rows['jobs', 'gpu']['state'] == 'result_ready'


@pytest.fixture
def held_owner_with_fresh():
    store = held_owner()
    queue = Scheduler(store)
    queue.enqueue(item('fresh', capture=5), 15)
    lease = queue.pull(15, 1)[0]
    complete(queue, {'fresh': lease}, 'fresh', 20)
    store.rows['jobs', 'fresh']['fresh_capture'] = True
    return store


def test_rule_on_keeps_later_fresh_work_first(rule_on, held_owner_with_fresh):
    store = held_owner_with_fresh
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)
    assert merge.commit_next('heavy', 100)['segment_id'] == 'fresh'
    assert merge.commit_next('heavy', 100)['segment_id'] == 'gpu'


@pytest.mark.parametrize('transactional', [False, True], ids=['outside_probe', 'transactional_gate'])
def test_rule_on_defers_gpu_when_fresh_read_fails(rule_on, held_owner_with_fresh, monkeypatch, transactional):
    store = held_owner_with_fresh
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)

    def fail_read(*args):
        raise ServiceUnavailable('transient fresh read')

    if not transactional:
        monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'false')
    with monkeypatch.context() as failing:
        if transactional:
            failing.setattr(MemoryTransaction, 'fresh_first_ready_pending', fail_read)
        else:
            failing.setattr(store, 'fresh_pending', fail_read)
        assert merge.commit_next('heavy', 100) is None

    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert merge.commit_next('heavy', 101)['segment_id'] == 'fresh'
    assert store.rows['jobs', 'gpu']['merge_pending'] is True


def test_rule_on_defers_gpu_when_fresh_commit_is_refused(rule_on, held_owner_with_fresh, monkeypatch):
    store = held_owner_with_fresh
    put = MemoryTransaction.put

    def refuse_fresh(tx, table, key, value):
        if (table, key) == ('results', 'fresh'):
            raise BatchPrivacyBlocked('fresh commit refused')
        put(tx, table, key, value)

    monkeypatch.setattr(MemoryTransaction, 'put', refuse_fresh)
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)
    assert merge.commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert store.rows['jobs', 'fresh']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


@pytest.mark.parametrize('on', [False, True])
def test_dead_head_bypass_unchanged(monkeypatch, on):
    if on:
        monkeypatch.setenv(reliability_experiments.ENV, RULE)
    store = dead_owner()
    entry = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100)
    assert entry['segment_id'] == 'gpu'
    assert entry['head_wait_bypass'] is True


def test_rule_is_read_only_behind_a_held_head(monkeypatch):
    reads = []
    real = reliability_experiments.enabled

    def spy(name, uid=None):
        reads.append(name)
        return real(name, uid)

    monkeypatch.setattr(reliability_experiments, 'enabled', spy)
    store, queue, leases = admitted({'a': 1, 'b': 2})
    complete(queue, leases, 'a', 5)
    complete(queue, leases, 'b', 6)
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 100)['segment_id'] == 'a'
    assert RULE not in reads
    assert OrderedMerge(held_owner(), head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert reads.count(RULE) == 1
