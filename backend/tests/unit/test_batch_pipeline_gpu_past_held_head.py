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


@pytest.fixture
def recent_only(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, 'recent_gpu_past_held_head')
    store = held_owner()
    store.rows['jobs', 'gpu'].update(
        capture_at=90000,
        enqueued_at=91500,
        ready_at=91600,
        projection_binding=asdict(ProjectionBinding('heavy', 'gpu-job', 'gpu-content', ('gpu',))),
    )
    return store


def test_recent_only_keeps_history_pending_and_commits_once(recent_only):
    store = recent_only
    # An independent older GPU row outside the window also stays pending.
    store.rows['jobs', 'older'] = dict(store.rows['jobs', 'gpu'], segment_id='older', capture_at=2)
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)
    assert merge.commit_next('heavy', 91659) is None
    assert merge.commit_next('heavy', 91660)['segment_id'] == 'gpu'
    assert merge.commit_next('heavy', 91661) is None
    assert store.rows['jobs', 'held']['merge_pending']
    assert store.rows['jobs', 'older']['merge_pending']
    assert [k for t, k in store.rows if t == 'results'] == ['gpu']


@pytest.mark.parametrize(
    'changes',
    [
        {'capture_at': 5599},
        {'capture_at': 92001},
        {'capture_time_trust': 'untrusted'},
        {'stt_route': {'stt_route': 'provider'}},
        {'shadow': True},
        {'audio_erased_at': 92000},
    ],
)
def test_recent_only_rejects_ineligible_rows(recent_only, changes):
    recent_only.rows['jobs', 'gpu'].update(changes)
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None


def test_recent_only_respects_binding_across_window(recent_only):
    binding = ProjectionBinding('heavy', 'record-job', 'record-content', ('held', 'gpu'), native_record=True)
    recent_only.rows['jobs', 'gpu']['projection_binding'] = asdict(binding)
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None


@pytest.mark.parametrize('race', ['deleted', 'requeued', 'newer_ready', 'unready_before', 'head_changed'])
def test_recent_only_rechecks_nomination_in_transaction(recent_only, monkeypatch, race):
    store = recent_only
    read = store.ready_pending

    def changed(*args, **kwargs):
        page = read(*args, **kwargs)
        row = store.rows['jobs', 'gpu']
        if race == 'deleted':
            row.update(merge_pending=False, audio_erased_at=91999)
        elif race == 'requeued':
            row.update(ready_at=91999)
        elif race == 'newer_ready':
            store.rows['jobs', 'fresh'] = dict(row, segment_id='fresh', capture_at=91000, fresh_capture=True)
        elif race == 'unready_before':
            store.rows['jobs', 'before'] = dict(row, segment_id='before', capture_at=89999, state='leased')
        else:
            store.rows['jobs', 'held']['state'] = 'leased'
        return page

    monkeypatch.setattr(store, 'ready_pending', changed)
    assert OrderedMerge(store, head_wait_seconds=60).commit_next('heavy', 92000) is None
    assert not any(t == 'results' for t, _ in store.rows)


def test_recent_cannot_commit_a_changed_alias_head(recent_only, monkeypatch):
    read = recent_only.ready_pending

    def changed(*args, **kwargs):
        page = read(*args, **kwargs)
        recent_only.rows['jobs', 'held']['source_alias_fallback'] = True
        return page

    monkeypatch.setattr(recent_only, 'ready_pending', changed)
    monkeypatch.setattr('database.batch_pipeline_source_fallback.merge_ready', lambda *_: pytest.fail('alias merged'))
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None
    assert recent_only.rows['jobs', 'held']['merge_pending']


@pytest.mark.parametrize('state, alias', [('provider_running', False), ('retry', False), ('result_ready', True)])
def test_recent_cannot_cross_unsettled_provider(recent_only, state, alias):
    recent_only.rows['jobs', 'mid'] = dict(
        recent_only.rows['jobs', 'held'], segment_id='mid', capture_at=80000, state=state, source_alias_fallback=alias
    )
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None
    assert recent_only.rows['jobs', 'gpu']['merge_pending']


def test_recent_keeps_depth_hold(recent_only):
    recent_only.rows['owners', owner_key('heavy')]['log_sequence'] = 1
    merge = OrderedMerge(recent_only, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 92000) is None
    assert merge.held_owners == {'heavy'}


def test_recent_keeps_privacy_fence(recent_only, monkeypatch):
    original = MemoryTransaction.put

    def deny(tx, table, key, value):
        if table == 'results':
            raise BatchPrivacyBlocked('deleted')
        original(tx, table, key, value)

    monkeypatch.setattr(MemoryTransaction, 'put', deny)
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None
    assert recent_only.rows['jobs', 'gpu']['merge_pending'] is True


def test_recent_declines_on_second_fresh_read_error(recent_only, monkeypatch):
    def fail(*args):
        raise ServiceUnavailable('unavailable')

    original = recent_only.ready_pending

    def nominate(*args, **kwargs):
        monkeypatch.setattr(MemoryTransaction, 'fresh_first_ready_pending', fail)
        return original(*args, **kwargs)

    monkeypatch.setattr(recent_only, 'ready_pending', nominate)
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None
    assert recent_only.rows['jobs', 'gpu']['merge_pending'] is True


@pytest.mark.parametrize('native', [True, False])
def test_recent_cannot_pass_a_sibling_before_cutoff(recent_only, native):
    binding = asdict(ProjectionBinding('heavy', 'upload-job', 'upload-content', ('first', 'gpu'), native_record=native))
    row = recent_only.rows['jobs', 'gpu']
    row['projection_binding'] = binding
    recent_only.rows['jobs', 'first'] = dict(row, segment_id='first', capture_at=2)
    merge = OrderedMerge(recent_only, head_wait_seconds=60, catch_up_depth=2)
    assert merge.commit_next('heavy', 92000) is None
    recent_only.rows['jobs', 'first'].update(merge_pending=False, state='committed')
    assert merge.commit_next('heavy', 92001)['segment_id'] == 'gpu'


@pytest.mark.parametrize('risk', ['missing', 'same_record', 'recent_head', 'partial', 'target', 'untrusted', 'alias'])
def test_recent_requires_independent_binding(recent_only, risk):
    row = recent_only.rows['jobs', 'gpu']
    head = recent_only.rows['jobs', 'held']
    if risk == 'missing':
        row.pop('projection_binding')
    elif risk == 'same_record':
        head['projection_binding'] = dict(row['projection_binding'])
    elif risk == 'recent_head':
        head['capture_at'] = 89900
    elif risk == 'partial':
        row['projection_binding']['partial_record'] = True
    elif risk == 'target':
        row['projection_binding']['target_conversation_id'] = 'same'
    elif risk == 'untrusted':
        row['capture_time_trust'] = 'untrusted'
    else:
        row['source_alias_of'] = 'old'
    assert OrderedMerge(recent_only, head_wait_seconds=60).commit_next('heavy', 92000) is None
    assert row['merge_pending'] and head['merge_pending']


def test_recent_wins_over_broad_and_old_result_lands_late_once(recent_only, monkeypatch):
    from copy import deepcopy
    from utils.batch_pipeline import projection
    from utils import fair_use

    monkeypatch.setenv(reliability_experiments.ENV, RULE + ',recent_gpu_past_held_head')
    old = deepcopy(recent_only.rows['jobs', 'held'])
    recent_only.rows['jobs', 'older'] = dict(recent_only.rows['jobs', 'gpu'], capture_at=2, segment_id='older')
    merge = OrderedMerge(recent_only, head_wait_seconds=60, catch_up_depth=4)
    assert merge.commit_next('heavy', 92000)['segment_id'] == 'gpu'
    assert merge.commit_next('heavy', 92001) is None
    assert recent_only.rows['jobs', 'held'] == old
    binding = ProjectionBinding(**recent_only.rows['jobs', 'gpu']['projection_binding'])
    calls = []
    monkeypatch.setattr(fair_use, 'record_speech_ms', lambda uid, ms, **kw: calls.append((kw['idempotency_key'], ms)))
    accounting = dict(completed=False, seconds=30, source='omi')
    projection.record_speech(binding, accounting, 92001)
    projection.record_speech(binding, accounting, 92002)
    projection.record_speech(binding, dict(accounting, completed=True), 92003)
    assert calls == [('gpu-content', 30000)] * 2
    # A later ordinary release still has the original result and its own position.
    monkeypatch.setenv('BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'true')
    later = merge.commit_next('heavy', 92003)
    assert later['segment_id'] == 'held' and later['late_capture']
    assert later['result'] == old['result'] and later['previous_segment_id'] == 'gpu'
