"""SCA-2015: an unready head must not hide fresh work behind held provider stock."""

from dataclasses import asdict
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import FailedPrecondition

from tests.unit.test_batch_pipeline_merge_head_wait import admitted, complete
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.merge import OrderedMerge
from tests.unit.test_batch_pipeline_scheduler import item, with_read_only
from utils.batch_pipeline.scheduler import Scheduler, owner_key


def stalled_owner(head_class):
    store, queue, leases = admitted({'head': 1, 'held': 2, 'fresh': 3})
    head = store.rows['jobs', 'head']
    head['state'] = 'retry'
    if head_class is None:
        head.pop('fresh_capture', None)
    else:
        head['fresh_capture'] = head_class
    complete(queue, leases, 'held', 5)
    store.rows['jobs', 'held'].update(fresh_capture=False, stt_route={'stt_route': 'provider'})
    complete(queue, leases, 'fresh', 10)
    store.rows['jobs', 'fresh']['fresh_capture'] = True
    return store


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'true')


@pytest.mark.parametrize('head_class', [True, None, False])
def test_stalled_head_reaches_ready_fresh_past_held_provider_stock(head_class):
    store = stalled_owner(head_class)

    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    entry = merge.commit_next('heavy', 86400)
    assert entry is not None, 'fresh work is stranded behind the held provider result'
    assert entry['segment_id'] == 'fresh'
    assert store.rows['jobs', 'held']['state'] == 'result_ready'


@pytest.mark.parametrize('wait,now', [(0, 86400), (60, 69)])
def test_stalled_head_preserves_disabled_or_unexpired_head_wait(wait, now):
    store = stalled_owner(True)
    assert OrderedMerge(store, head_wait_seconds=wait, catch_up_depth=1).commit_next('heavy', now) is None


def test_stalled_head_honors_transactional_gate_kill(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'false')
    store = stalled_owner(True)
    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 86400) is None


def test_stalled_head_missing_index_backs_off_and_keeps_backlog_held(monkeypatch):
    store = stalled_owner(True)
    tx_type = store.run(type)
    calls = []

    def unavailable(tx, key):
        calls.append(key)
        raise FailedPrecondition('synthetic missing index')

    monkeypatch.setattr(tx_type, 'fresh_first_pending', unavailable)
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 86400) is None
    assert merge.commit_next('heavy', 86401) is None
    assert len(calls) == 1
    assert store.rows['jobs', 'fresh']['state'] == 'result_ready'
    assert store.rows['jobs', 'held']['state'] == 'result_ready'


def dead_owner(*, gpu=True, intervening=False):
    captures = {'dead': 1, 'held': 2}
    if intervening:
        captures['unready'] = 3
    if gpu:
        captures['gpu'] = 4
    store, queue, leases = admitted(captures)
    store.rows['jobs', 'dead'].update(state='dead', dead_letter_reason='held_expired')
    complete(queue, leases, 'held', 5)
    store.rows['jobs', 'held'].update(fresh_capture=False, stt_route={'stt_route': 'provider'})
    if gpu:
        complete(queue, leases, 'gpu', 10)
        store.rows['jobs', 'gpu'].update(fresh_capture=False, stt_route={'stt_route': 'parakeet'})
    return store


def test_gpu_behind_dead_head_and_provider_hold_commits_in_existing_log():
    store = dead_owner()
    entry = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100)
    assert entry['segment_id'] == 'gpu'
    assert entry['head_wait_bypass'] is True
    assert entry['log_sequence'] == 1
    assert store.rows['jobs', 'gpu']['merge_pending'] is False
    assert store.rows['jobs', 'dead']['merge_pending'] is True
    assert store.rows['jobs', 'dead']['state'] == 'dead'
    assert store.rows['jobs', 'held']['merge_pending'] is True
    assert store.rows['jobs', 'held']['state'] == 'result_ready'


def test_no_gpu_behind_dead_head_and_provider_hold_opens_no_gpu_transaction(monkeypatch):
    store = with_read_only(dead_owner(gpu=False))
    run = Mock(wraps=store.run)
    monkeypatch.setattr(store, 'run', run)
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 100) is None
    assert run.call_count == 3  # Strict, ordinary head wait, and the existing fresh gate.
    assert merge.held_owners == set()
    assert store.rows['jobs', 'held']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


@pytest.mark.parametrize('redriven_after_probe', [False, True])
def test_gpu_behind_provider_hold_cannot_pass_unready_row(monkeypatch, redriven_after_probe):
    store = dead_owner(intervening=True)
    if redriven_after_probe:
        store.rows['jobs', 'unready']['state'] = 'dead'
        ready_pending = store.ready_pending

        def probe(*args, **kwargs):
            rows = ready_pending(*args, **kwargs)
            store.rows['jobs', 'unready']['state'] = 'leased'
            return rows

        monkeypatch.setattr(store, 'ready_pending', probe)

    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


def test_gpu_behind_dead_head_and_provider_hold_obeys_depth_cap():
    store = dead_owner()
    key = owner_key('heavy')
    store.rows['owners', key]['log_sequence'] = 1
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 100) is None
    assert merge.held_owners == {'heavy'}
    assert store.rows['merge_holds', key]['held'] is True
    assert store.rows['jobs', 'gpu']['state'] == 'result_ready'


def test_dead_head_gpu_bypass_keeps_later_fresh_work_first():
    store = dead_owner()
    queue = Scheduler(store)
    queue.enqueue(item('fresh', capture=5), 15)
    lease = queue.pull(15, 1)[0]
    complete(queue, {'fresh': lease}, 'fresh', 20)
    store.rows['jobs', 'fresh']['fresh_capture'] = True
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=2)
    assert merge.commit_next('heavy', 100)['segment_id'] == 'fresh'
    assert merge.commit_next('heavy', 100)['segment_id'] == 'gpu'


def wide_held_prefix(provider_count, *, gpu=True, intervening=False):
    store = dead_owner(gpu=gpu, intervening=intervening)
    store.rows['jobs', 'dead-2'] = dict(store.rows['jobs', 'dead'], segment_id='dead-2')
    for index in range(provider_count - 1):
        segment = f'held-{index:04d}'
        # Same capture timestamp forces pagination to use the segment ID tie-breaker.
        store.rows['jobs', segment] = dict(store.rows['jobs', 'held'], segment_id=segment)
    return store


@pytest.mark.parametrize('providers', [34, 161])
def test_gpu_bypass_crosses_wide_held_prefix(monkeypatch, providers):
    store = wide_held_prefix(providers)
    probe = Mock(wraps=store.ready_pending)
    monkeypatch.setattr(store, 'ready_pending', probe)

    entry = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100)

    assert entry['segment_id'] == 'gpu'
    assert entry['head_wait_bypass'] is True
    assert store.rows['jobs', 'gpu']['merge_pending'] is False
    assert all(row['merge_pending'] for (table, key), row in store.rows.items() if table == 'jobs' and key != 'gpu')
    assert probe.call_count == (1 if providers == 34 else 2)


def test_gpu_bypass_refuses_unready_row_at_pending_index_35():
    store = wide_held_prefix(33, intervening=True)
    assert store.rows['jobs', 'unready']['state'] == 'leased'

    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


@pytest.mark.parametrize('providers, pages', [(161, 2), (1280, 8)])
def test_multi_page_gpu_probe_miss_opens_no_gpu_transaction(monkeypatch, providers, pages):
    store = with_read_only(wide_held_prefix(providers, gpu=False))
    run = Mock(wraps=store.run)
    probe = Mock(wraps=store.ready_pending)
    monkeypatch.setattr(store, 'run', run)
    monkeypatch.setattr(store, 'ready_pending', probe)

    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert probe.call_count == pages
    assert run.call_count == 3


def test_gpu_bypass_refuses_nominee_beyond_transaction_page_cap():
    # Ready discovery excludes the two dead rows, so it still finds the GPU.
    store = wide_held_prefix(1278)

    assert OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1).commit_next('heavy', 100) is None
    assert store.rows['jobs', 'gpu']['merge_pending'] is True
    assert not any(table == 'results' for table, _ in store.rows)


PARTS = [f'part-{n}' for n in range(1, 7)]


def split_recording():
    # Already admitted: the first part missed the per-unit cutoff, but all
    # six share a recent recording end. The queued gap prevents a GPU bypass.
    captures = {'dead': 1, 'held': 2, 'gap': 3, **dict(zip(PARTS, range(4, 10))), 'later': 10}
    store, queue, leases = admitted(captures)
    store.rows['jobs', 'dead'].update(state='dead', dead_letter_reason='held_expired', fresh_capture=False)
    store.rows['jobs', 'gap'].update(state='ready', fresh_capture=False)
    complete(queue, leases, 'held', 5)
    store.rows['jobs', 'held'].update(fresh_capture=False, stt_route={'stt_route': 'provider'})
    binding = ProjectionBinding(
        'heavy', 'job', 'content', tuple(PARTS), native_record=True, target_conversation_id='record'
    )
    for segment in [*PARTS, 'later']:
        complete(queue, leases, segment, 100)
        job = store.rows['jobs', segment]
        job.update(fresh_capture=segment != PARTS[0], stt_route={'stt_route': 'parakeet'})
        if segment in PARTS:
            job.update(
                projection_binding=asdict(binding),
                privacy_generation=0,
                conversation_id='record',
                record_finished_at=50,
                enqueued_at=94,
            )
    return store


def test_existing_split_recording_drains_before_independent_work():
    store = split_recording()
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=8)
    entries = [merge.commit_next('heavy', 200) for _ in range(7)]
    assert [entry['segment_id'] for entry in entries if entry] == [*PARTS, 'later']
    assert [entry['previous_segment_id'] for entry in entries] == [None, *PARTS]
    assert entries[0]['fresh_capture'] is False
    assert all(store.rows['jobs', segment]['merge_pending'] for segment in ('dead', 'held', 'gap'))


def test_split_recording_skips_consumed_predecessor_and_respects_depth():
    store = split_recording()
    store.rows['jobs', PARTS[1]]['fresh_capture'] = False
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=1)
    assert merge.commit_next('heavy', 200)['segment_id'] == PARTS[0]
    assert merge.commit_next('heavy', 200) is None
    store.rows['owners', owner_key('heavy')]['projection_watermark'] = PARTS[0]
    entry = merge.commit_next('heavy', 200)
    assert entry['segment_id'] == PARTS[1]
    assert entry['previous_segment_id'] == PARTS[0]


@pytest.mark.parametrize(
    'change',
    [
        {'state': 'ready'},
        {'merge_pending': False},
        {'stt_route': {'stt_route': 'provider'}},
        {'projection_binding': {'native_record': True, 'segment_ids': PARTS[:1]}},
        {'owner_key': owner_key('other')},
        {'owner_id': 'other'},
        {'privacy_generation': 99},
        {'protocol_version': 999},
        {'result': None},
        {'result': {'segment_id': 'other', 'result_uri': 'gs://results/other'}},
        {'record_lane_owner': 'batch_sync_v1'},
        {'conversation_id': 'other'},
        {'shadow': True},
    ],
)
def test_split_recording_refuses_ineligible_predecessor(change):
    store = split_recording()
    store.rows['jobs', PARTS[0]].update(change)
    merge = OrderedMerge(store, head_wait_seconds=60, catch_up_depth=8)
    assert merge.commit_next('heavy', 200) is None
    assert not any(table == 'results' for table, _ in store.rows)
