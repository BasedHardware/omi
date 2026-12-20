"""End-to-end queue decisions using the transactional scheduler test store."""

from datetime import datetime, timezone

import pytest

from config import batch_pipeline_ambient as ambient
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline.contracts import Priority, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler
from utils.batch_pipeline.vendor_health import NO_LEASE, MemoryStore as Slots, VendorHealthService
from utils.conversations.v3 import metrics
from utils.observability import ambient as observations

NOW = 2_000_000.0


@pytest.mark.parametrize('protected', ['true', 'false'])
def test_idle_stock_yields_to_every_fresh_pull_and_drains_after_restart(monkeypatch, protected):
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_ENABLED', protected)
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_PERCENT', '100')
    monkeypatch.setenv('BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED', 'off')
    store = MemoryStore()
    scheduler = Scheduler(store)
    old = item('old', capture=NOW - 931, priority=Priority.FRESH)
    scheduler.enqueue(old, NOW)
    assert not scheduler.enqueue(old, NOW + 1)
    for turn in range(20):
        name = str(turn)
        # Exactly 15 minutes is still foreground even from a sync backfill lane.
        scheduler.enqueue(item(name, capture=NOW - 930 + turn, priority=Priority.RECENT), NOW + turn)
        leases = scheduler.pull(NOW + turn, limit=8, borrow_when_fresh_busy=True)
        assert [lease.item.segment_id for lease in leases] == [name]
        assert store.rows['jobs', 'old']['attempt'] == 0
    job = store.rows['jobs', 'old']
    assert job['priority'] == Priority.DEEP and job['admitted_priority'] == Priority.FRESH
    assert 'idle_backlog' not in job
    restarted = Scheduler(store)
    (lease,) = restarted.pull(NOW + 21, limit=8)
    assert lease.item.segment_id == 'old'
    assert restarted.release('old', lease.token, NOW + 22)
    assert store.rows['jobs', 'old']['priority'] == Priority.DEEP
    retry = store.rows['jobs', 'old']['available_at']
    assert restarted.recover(retry)
    assert restarted.pull(retry)[0].item.segment_id == 'old'


def test_legacy_ready_prefix_moves_without_spending_an_attempt(monkeypatch):
    store = MemoryStore()
    scheduler = Scheduler(store)
    monkeypatch.setenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', 'false')
    for index in range(3):
        scheduler.enqueue(item(str(index), capture=NOW - 2000 + index, priority=Priority.RECENT), NOW)
    scheduler.enqueue(item('new', capture=NOW - 50, priority=Priority.RECENT), NOW)
    monkeypatch.setenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', 'true')
    assert [l.item.segment_id for l in scheduler.pull(NOW, limit=8)] == ['new']
    assert [l.item.segment_id for l in scheduler.pull(NOW, limit=8)] == ['0', '1', '2']
    assert all(store.rows['jobs', str(i)]['attempt'] == 1 for i in range(3))


def test_vendor_idle_check_and_reservation_are_shared_across_workers():
    shared = Slots()
    first, second = (VendorHealthService(shared=shared, clock=lambda: NOW, background=False) for _ in range(2))
    fresh = first.acquire_slot('modulate', 'fresh')
    assert fresh
    assert second.acquire_slot('modulate', 'old', idle_only=True) is None
    first.release_reservation('modulate', 'fresh', fresh)
    idle = second.acquire_slot('modulate', 'old', idle_only=True)
    assert idle
    assert first.acquire_slot('modulate', 'another-old', idle_only=True) is None
    assert first.acquire_slot('modulate', 'new')
    assert second.acquire_slot('modulate', 'old', idle_only=True, expected_lease=idle)


def test_idle_adoption_waits_for_other_calls_without_losing_reservation():
    health = VendorHealthService(shared=Slots(), clock=lambda: NOW, background=False)
    reserved = health.acquire_slot('modulate', 'overflow')
    other = health.acquire_slot('modulate', 'fresh')
    assert reserved and other
    assert health.acquire_slot('modulate', 'overflow', adopt=True, idle_only=True) is None
    health.release_reservation('modulate', 'fresh', other)
    adopted = health.acquire_slot('modulate', 'overflow', adopt=True, idle_only=True)
    assert adopted and adopted > reserved


def test_idle_slot_respects_vendor_health_rollback(monkeypatch):
    health = VendorHealthService(shared=Slots(), enabled=lambda: False, background=False)
    assert health.acquire_slot('modulate', 'old', idle_only=True) == NO_LEASE
    monkeypatch.setattr('config.batch_pipeline_vendor_health.in_flight_limit', lambda *_: 0)
    health = VendorHealthService(shared=Slots(), enabled=lambda: True, background=False)
    assert health.acquire_slot('modulate', 'old', idle_only=True) == NO_LEASE


def test_gap_bypass_is_bounded_and_recovery_appends_to_the_same_log(monkeypatch):
    monkeypatch.setenv('RECORD_FRESH_MERGE_ENABLED', 'false')
    store = MemoryStore()
    queue, merge = Scheduler(store), OrderedMerge(store)
    for name, at in [('head', NOW - 160), ('later', NOW - 100)]:
        queue.enqueue(item(name, capture=at), NOW)
        store.rows['jobs', name]['projection_binding'] = {'native_record': True, 'segment_ids': [name]}
    leases = {l.item.segment_id: l for l in queue.pull(NOW, 2)}
    assert queue.complete(WorkResult('later', 'gs://result/later'), leases['later'].token, NOW + 1)
    assert merge.commit_next('heavy', NOW + 10) is None
    assert merge.wait_due('heavy') == NOW + 11
    with monkeypatch.context() as rolled_back:
        rolled_back.setenv('BATCH_PIPELINE_AMBIENT_FAST_MERGE_ENABLED', 'false')
        assert merge.commit_next('heavy', NOW + 11) is None
    assert OrderedMerge(store, head_wait_seconds=0).commit_next('heavy', NOW + 11) is None
    store.rows['jobs', 'later']['projection_binding']['segment_ids'] = ['head', 'later']
    assert merge.commit_next('heavy', NOW + 11) is None
    store.rows['jobs', 'later']['projection_binding']['segment_ids'] = ['later']
    assert merge.commit_next('heavy', NOW + 11)['segment_id'] == 'later'
    assert store.rows['jobs', 'head']['merge_pending']
    assert queue.complete(WorkResult('head', 'gs://result/head'), leases['head'].token, NOW + 12)
    recovered = OrderedMerge(store).commit_next('heavy', NOW + 12)
    assert recovered['late_capture'] and recovered['previous_segment_id'] == 'later'
    assert recovered['log_sequence'] == 2


@pytest.mark.parametrize(
    'options,first',
    [({}, 'new'), ({'head_wait_seconds': 0}, 'old'), ({'catch_up_depth': 0}, 'old')],
)
def test_ready_idle_result_respects_ordering_switches(options, first):
    store = MemoryStore()
    queue, merge = Scheduler(store), OrderedMerge(store, **options)
    for name, age in [('old', 10000), ('new', 80)]:
        queue.enqueue(item(name, capture=NOW - age), NOW)
        store.rows['jobs', name]['projection_binding'] = {'segment_ids': [name]}
        lease = queue.pull(NOW)[0]
        assert queue.complete(WorkResult(name, 'gs://result/' + name), lease.token, NOW + 1)
    assert merge.commit_next('heavy', NOW + 1)['segment_id'] == first
    assert merge.commit_next('heavy', NOW + 1)['previous_segment_id'] == first


def test_projection_clock_is_internal_to_the_conversation():
    from models.conversation import Conversation

    row = {}
    ambient.stamp_clock(row, dict(capture_at=NOW - 40, duration_seconds=10, enqueued_at=NOW))
    assert row[ambient.CLOCK] == {'end': NOW - 30, 'admitted': NOW}
    conversation = Conversation.model_construct(**row)
    assert conversation.batch_ambient_clock == row[ambient.CLOCK]
    assert ambient.CLOCK not in conversation.model_dump()
    assert ambient.CLOCK not in Conversation.model_json_schema()['properties']
    ambient.stamp_clock(row, dict(capture_at=NOW, duration_seconds=10, enqueued_at=NOW + 10, direct_finish=True))
    assert row[ambient.CLOCK]['end'] == NOW - 30


def test_ambient_observations_keep_upload_delay_and_count_only_first_text(monkeypatch):
    text, summaries, waits = [], [], []
    monkeypatch.setattr(observations.ADMITTED_TO_TEXT, 'observe', text.append)
    monkeypatch.setattr(observations.READY_TO_COMMIT, 'observe', waits.append)
    monkeypatch.setattr(observations.END_TO_SUMMARY, 'observe', summaries.append)
    job = dict(capture_at=NOW - 40, duration_seconds=10, enqueued_at=NOW, ready_at=NOW + 10)
    row = {
        ambient.CLOCK: {'end': NOW - 30, 'admitted': NOW},
        'finished_at': datetime.fromtimestamp(NOW - 30, timezone.utc),
    }
    entry = {'committed_at': NOW + 15}
    observations.observe_text(job, entry, row, NOW + 25)
    observations.observe_text(job, {'projection_parts': {'0': {'conversation_id': 'first'}}}, row, NOW + 28)
    now = datetime.fromtimestamp(NOW + 45, timezone.utc)
    metrics.observe_server_to_summary(row, now)
    for marker in (
        'v3_native_manual_stop',
        'manual_end',
        'v3_manual_end_requested',
        'v3_finish_requested',
        'direct_finish',
    ):
        observations.observe_text({**job, marker: True}, entry, row, NOW + 25)
        metrics.observe_server_to_summary({**row, marker: True}, now)
    for extra in ({'capture_time_trust': 'untrusted'}, {'capture_at': NOW - 911}, {'enqueued_at': NOW + 100}):
        observations.observe_text({**job, **extra}, entry, row, NOW + 25)
    for age in (901, -1):
        metrics.observe_server_to_summary({**row, ambient.CLOCK: {'end': NOW - age, 'admitted': NOW}}, now)
    assert text == [25] and waits == [5] and summaries == [75]
    assert {60, 180} <= set(observations.BUCKETS)


def test_fresh_capture_skips_the_600_gate_and_stays_fresh_on_retry():
    from utils.batch_pipeline import fresh_class
    from unittest.mock import Mock

    store = MemoryStore()
    store.ready_for_capacity = Mock(return_value=1000)
    served = fresh_class.service_priority(
        store, 'heavy', lane='backfill', recording_age_seconds=90, admitted=Priority.RECENT
    )
    assert served == Priority.FRESH
    store.ready_for_capacity.assert_not_called()
    scheduler = Scheduler(store)
    work = item('recent', capture=NOW - 90, priority=Priority.RECENT)
    store.run(lambda tx: scheduler.enqueue_in_transaction(tx, work, NOW, service_priority=served))
    (lease,) = scheduler.pull(NOW)
    assert scheduler.fail('recent', lease.token, NOW)
    due = store.rows['jobs', 'recent']['available_at']
    assert Scheduler(store).recover(due)
    assert store.rows['jobs', 'recent']['admitted_priority'] == Priority.RECENT
    assert scheduler.pull(due)[0].item.priority == Priority.FRESH


def test_idle_only_rollback_keeps_the_admitted_lane(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED', 'false')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('old', priority=Priority.RECENT, capture=NOW - 5000), NOW)
    assert store.rows['jobs', 'old']['priority'] == Priority.RECENT
    assert not ambient.late(store.rows['jobs', 'old'])


def test_recent_native_row_stays_fresh_beside_another_fresh_owner():
    # LC-1: a native recording that ended 25 minutes ago is on time even though its
    # capture lag passes the ambient window; it must not be demoted to idle DEEP.
    store = MemoryStore()
    scheduler = Scheduler(store)
    native = item('native', capture=NOW - 1500, duration=1, priority=Priority.FRESH)
    store.run(lambda tx: scheduler.enqueue_in_transaction(tx, native, NOW, recording_end=NOW - 1500))
    job = store.rows['jobs', 'native']
    assert job['record_finished_at'] == NOW - 1500
    assert job['priority'] == Priority.FRESH
    assert 'admitted_priority' not in job
    scheduler.enqueue(item('other', owner='other', capture=NOW - 10, priority=Priority.FRESH), NOW)
    leased = {lease.item.segment_id for lease in scheduler.pull(NOW, limit=8)}
    assert leased == {'native', 'other'}
    assert store.rows['jobs', 'native']['priority'] == Priority.FRESH
