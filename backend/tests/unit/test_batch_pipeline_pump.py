"""Worker lifetime, lease loss and restart recovery without GPU/cloud IO."""

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import asyncio
from dataclasses import replace
import threading
import time

import pytest

from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import pump as module
from utils.batch_pipeline.contracts import PoolCapacity, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.errors import FatalGpuError
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.scheduler import Scheduler


class Worker:
    def __init__(self, delay=0):
        self.delay = delay
        self.finished = False
        self.calls = 0

    def process_batch(self, items):
        self.calls += 1
        time.sleep(self.delay)
        self.finished = True
        return [WorkResult(v.segment_id, f'gs://synthetic/{v.segment_id}') for v in reversed(items)]


class PausedWorker(Worker):
    """Keep compute in flight until the test has sent its stop/cancel signal."""

    def __init__(self):
        super().__init__()
        self.loop = asyncio.get_running_loop()
        self.started = asyncio.Event()
        self.release = threading.Event()

    def process_batch(self, items):
        self.loop.call_soon_threadsafe(self.started.set)
        assert self.release.wait(5), 'test never released in-flight compute'
        return super().process_batch(items)


def setup(worker=None, **kwargs):
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('first'), time.time())
    pump = Pump(queue, worker or Worker(), capacity=lambda: PoolCapacity(time.time(), 8), **kwargs)
    return store, queue, pump


@pytest.mark.asyncio
async def test_heartbeat_renews_while_blocking_gpu_chain_runs(monkeypatch):
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    release = threading.Event()
    worker = Worker()
    original_process = worker.process_batch

    def process(items):
        assert release.wait(5), 'heartbeat never renewed the in-flight chain twice'
        return original_process(items)

    worker.process_batch = process
    store, queue, pump = setup(worker)
    calls = []
    original = queue.heartbeat

    def renew(*args):
        calls.append(time.monotonic())
        if len(calls) >= 2:
            release.set()
        return original(*args)

    monkeypatch.setattr(queue, 'heartbeat', renew)
    assert await pump.run_once() == 1
    assert len(calls) >= 2
    assert store.rows['jobs', 'first']['state'] == 'committed'
    assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]


@pytest.mark.asyncio
async def test_pump_error_log_adds_static_source_site_without_exception_payload(monkeypatch, caplog):
    import logging

    _, _, pump = setup()
    stop = asyncio.Event()

    async def fail_once(**_kwargs):
        stop.set()
        raise RuntimeError('sensitive provider payload')

    monkeypatch.setattr(pump, 'run_once', fail_once)
    with caplog.at_level(logging.ERROR):
        await pump._lane(stop)

    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 1
    assert 'event=batch_pump outcome=retry exception_type=RuntimeError' in messages[0]
    assert 'site=test_batch_pipeline_pump.py:' in messages[0]
    assert 'sensitive provider payload' not in messages[0]


@pytest.mark.asyncio
async def test_lost_lease_discards_late_result(monkeypatch):
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    release = threading.Event()
    worker = Worker()
    process = worker.process_batch
    worker.process_batch = lambda items: (release.wait(5) and process(items))
    store, queue, pump = setup(worker)

    def lost(*args):
        store.rows['jobs', 'first']['token'] = 'replacement-token'
        release.set()
        return False

    monkeypatch.setattr(queue, 'heartbeat', lost)
    await pump.run_once()
    assert ('results', 'first') not in store.rows
    assert store.rows['jobs', 'first']['state'] == 'leased'
    assert pump.worker.finished


@pytest.mark.asyncio
async def test_sigterm_stops_new_pulls_but_drains_and_commits_current_work(monkeypatch):
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    worker = PausedWorker()
    store, _, pump = setup(worker)
    stop = asyncio.Event()
    task = asyncio.create_task(pump.run(stop))
    try:
        await asyncio.wait_for(worker.started.wait(), 5)
        stop.set()
        await asyncio.sleep(0)
        assert not task.done(), 'shutdown returned before in-flight compute drained'
    finally:
        stop.set()
        worker.release.set()
    await task
    assert worker.finished and worker.calls == 1
    assert store.rows['jobs', 'first']['state'] == 'committed'


@pytest.mark.asyncio
async def test_drain_deadline_refunds_held_chain_without_attempt_charge(monkeypatch):
    # SIGTERM deadline: the chain is still on the GPU, so its unit goes back to
    # the queue uncharged and its late result is fenced off.
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    worker = PausedWorker()
    store, _, pump = setup(worker)
    stop = asyncio.Event()
    task = asyncio.create_task(pump.run(stop))
    try:
        await asyncio.wait_for(worker.started.wait(), 5)
        stop.set()
        assert await pump.refund_held() == 1
        job = store.rows['jobs', 'first']
        assert job['state'] == 'retry' and job['attempt'] == 0 and job['token'] == ''
    finally:
        worker.release.set()
    await task
    assert store.rows['jobs', 'first']['state'] == 'retry'
    assert ('results', 'first') not in store.rows
    assert pump._held == {}
    assert await pump.refund_held() == 0


@pytest.mark.asyncio
async def test_finished_flight_keeps_a_later_claim_of_the_same_segment_refundable():
    # The flight lost the segment mid-chain and a sibling re-claimed it: this
    # flight's cleanup must not drop the sibling's entry.
    newer = object()

    class Reclaimed(Worker):
        def process_batch(self, items):
            pump._held['first'] = (queue, newer)
            return super().process_batch(items)

    store, queue, pump = setup(Reclaimed())
    await pump.run_once()
    assert pump._held == {'first': (queue, newer)}


@pytest.mark.asyncio
async def test_drain_deadline_after_publication_refunds_nothing():
    store, _, pump = setup()
    assert await pump.run_once() == 1
    assert await pump.refund_held() == 0
    assert store.rows['jobs', 'first']['state'] == 'committed'


@pytest.mark.asyncio
async def test_cancel_waits_for_nonpreemptible_compute_before_heartbeat_stops(monkeypatch):
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    worker = PausedWorker()
    store, _, pump = setup(worker)
    task = asyncio.create_task(pump.run_once())
    try:
        await asyncio.wait_for(worker.started.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done(), 'cancellation returned before nonpreemptible compute drained'
    finally:
        worker.release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert worker.finished
    assert ('results', 'first') not in store.rows


@pytest.mark.asyncio
async def test_rollback_drains_and_out_of_order_completion_commits_capture_order(monkeypatch):
    store, queue, pump = setup()
    queue.enqueue(item('second', capture=2), time.time())
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    committed = []
    pump.on_committed = lambda entry: committed.append(entry['segment_id'])
    await pump.run_once()
    assert committed == ['first', 'second']
    assert store.rows['results', 'second']['previous_segment_id'] == 'first'


@pytest.mark.asyncio
async def test_restart_recovers_result_persisted_before_merge():
    store, queue, pump = setup()
    lease = queue.pull(time.time())[0]
    queue.complete(WorkResult('first', 'gs://synthetic/result'), lease.token, time.time())
    assert await pump.run_once() == 0
    assert store.rows['jobs', 'first']['state'] == 'committed'
    assert ('results', 'first') in store.rows


def test_production_heartbeat_interval_is_at_most_thirty_seconds():
    assert 0 < module.HEARTBEAT_SECONDS <= 30


@pytest.mark.asyncio
async def test_one_owner_commit_failure_does_not_suppress_other_batch_results(monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    store, queue, pump = setup()
    queue.enqueue(item('other', owner='light'), time.time())
    original = queue.complete

    def complete(result, token, now):
        if result.segment_id == 'first':
            raise BatchPrivacyBlocked('synthetic revoked owner')
        return original(result, token, now)

    monkeypatch.setattr(queue, 'complete', complete)
    assert await pump.run_once() == 2
    assert ('results', 'first') not in store.rows
    assert store.rows['jobs', 'other']['state'] == 'committed'


@pytest.mark.asyncio
async def test_required_compute_admission_missing_callback_never_runs_gpu(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_API_URL', raising=False)
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(replace(item('gated'), requires_compute_admission=True), time.time())
    worker = Worker()
    pump = Pump(queue, worker, capacity=lambda: PoolCapacity(time.time(), 8))
    assert await pump.run_once() == 0
    assert worker.calls == 0
    assert store.rows['jobs', 'gated']['state'] == 'retry'
    assert store.rows['jobs', 'gated']['attempt'] == 0


@pytest.mark.asyncio
async def test_single_missed_heartbeat_retries_and_does_not_requeue_long_chain(monkeypatch):
    from types import SimpleNamespace

    actual_monotonic = time.monotonic
    clock = [0.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(time=lambda: clock[0], monotonic=actual_monotonic))
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.002)
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('long', duration=30), 0)
    release = threading.Event()
    worker = Worker()
    process = worker.process_batch
    worker.process_batch = lambda items: (release.wait(5) and process(items))
    heartbeat = queue.heartbeat
    calls = [0]

    def renew(segment, token, now):
        calls[0] += 1
        clock[0] += 20
        if calls[0] == 1:
            raise TimeoutError('one missed heartbeat')
        valid = heartbeat(segment, token, now)
        assert queue.recover(clock[0]) == 0
        if clock[0] >= 140:
            release.set()
        return valid

    monkeypatch.setattr(queue, 'heartbeat', renew)
    pump = Pump(queue, worker, capacity=lambda: PoolCapacity(clock[0], 1))
    assert await pump.run_once() == 1
    assert clock[0] >= 140  # The chain crossed the original 120s lease horizon.
    assert store.rows['jobs', 'long']['state'] == 'committed'
    assert store.rows['jobs', 'long']['attempt'] == 1


@pytest.mark.asyncio
async def test_fatal_gpu_restarts_without_fail_or_attempt_charge_then_fresh_worker_completes(monkeypatch):
    class Poisoned:
        def process_batch(self, items):
            raise FatalGpuError('synthetic CUDA OOM')

    store, queue, pump = setup(Poisoned())
    queue.enqueue(item('second', capture=2), time.time())
    monkeypatch.setattr(queue, 'fail', lambda *args: pytest.fail('fatal GPU must not fail a segment'))
    for _ in range(7):
        with pytest.raises(FatalGpuError):
            await pump.run(asyncio.Event())
        for segment in ('first', 'second'):
            job = store.rows['jobs', segment]
            assert job['state'] == 'retry' and job['attempt'] == 0
            assert job['merge_pending'] and ('results', segment) not in store.rows
            job['available_at'] = time.time() - 1
        pump._last_recovery = float('-inf')
    pump.worker = Worker()
    assert await pump.run_once() == 2
    assert store.rows['jobs', 'first']['state'] == 'committed'
    assert store.rows['jobs', 'second']['state'] == 'committed'
    assert store.rows['results', 'second']['previous_segment_id'] == 'first'


@pytest.mark.asyncio
async def test_flight_admission_hold_defers_with_the_receipt_reason(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')

    def authorize(leases):
        return {
            'allowed': [],
            'retry_after': {v.item.segment_id: 3600 for v in leases},
            'held_reason': {v.item.segment_id: 'allowance_exhausted' for v in leases},
        }

    store, _, pump = setup(Worker(), authorize_compute=authorize)
    assert await pump.run_once() == 0
    job = store.rows['jobs', 'first']
    assert job['state'] == 'allowance_held' and job['attempt'] == 0
    assert job['compute_decision'] == {
        'reason': 'allowance_exhausted',
        'outcome': 'held',
        'at': job['available_at'] - 3600,
    }
    assert ('results', 'first') not in store.rows


@pytest.mark.asyncio
async def test_empty_asr_handoff_quarantines_first_attempt_and_stale_token_cannot_complete():
    from utils.batch_pipeline.contracts import RecoveryWork

    worker = Worker()
    worker.process_batch = lambda items: [RecoveryWork(v.segment_id) for v in items]
    store, queue, pump = setup(worker)
    await pump.run_once()
    job = store.rows['jobs', 'first']
    assert job['state'] == 'quarantined' and job['attempt'] == 1
    assert job['recovery_state'] == 'held' and not job['merge_pending']
    assert ('results', 'first') not in store.rows
    assert not queue.complete(WorkResult('first', 'gs://synthetic/stale'), '', time.time())


class ExclusiveWorker(Worker):
    """Records chain overlap; the GPU chain must never run twice at once."""

    def __init__(self, delay=0):
        super().__init__(delay)
        self.active = 0
        self.peak = 0
        self.started = threading.Event()
        self.guard = threading.Lock()

    def process_batch(self, items):
        with self.guard:
            self.active += 1
            self.peak = max(self.peak, self.active)
            if self.calls:
                self.started.set()  # a second chain began
        try:
            return super().process_batch(items)
        finally:
            with self.guard:
                self.active -= 1


def pipelined(worker, *, slots=1, flights=2):
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('first'), time.time())
    queue.enqueue(item('second', capture=2), time.time())
    pump = Pump(queue, worker, capacity=lambda: PoolCapacity(time.time(), slots), flights=flights)
    return store, queue, pump


@pytest.mark.parametrize('flights', [0, 5])
def test_pipeline_depth_is_bounded(flights):
    with pytest.raises(ValueError):
        Pump(Scheduler(MemoryStore()), Worker(), flights=flights)


@pytest.mark.asyncio
async def test_pipelined_publication_overlaps_next_exclusive_chain_and_keeps_capture_order(monkeypatch):
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    worker = ExclusiveWorker()
    store, queue, pump = pipelined(worker)
    original = queue.complete
    overlapped = []

    def complete(result, token, now):
        if result.segment_id == 'first':
            # Serial pumps would deadlock here: the next chain cannot start
            # until this publication returns.
            overlapped.append(worker.started.wait(5))
        return original(result, token, now)

    monkeypatch.setattr(queue, 'complete', complete)
    stop = asyncio.Event()
    task = asyncio.create_task(pump.run(stop))
    for _ in range(500):
        if store.rows['jobs', 'second']['state'] == 'committed':
            break
        await asyncio.sleep(0.01)
    stop.set()
    await task
    assert overlapped == [True]
    assert worker.peak == 1 and worker.calls == 2
    assert store.rows['jobs', 'first']['state'] == 'committed'
    assert store.rows['results', 'second']['previous_segment_id'] == 'first'


def blocked_chain(worker):
    """Hold the first chain until released; record which segment entered it."""
    release, entered = threading.Event(), []
    process = worker.process_batch

    def chain(items):
        entered.extend(v.segment_id for v in items)
        return release.wait(5) and process(items)

    worker.process_batch = chain
    return release, entered


def assert_refunded_waiter(store, entered):
    # Lanes race for the GPU lock; either claimed segment may run first.
    assert len(entered) == 1
    computed = entered[0]
    waiting = 'second' if computed == 'first' else 'first'
    # The computed result is published, but never merged past its predecessor.
    assert store.rows['jobs', computed]['state'] == ('committed' if computed == 'first' else 'result_ready')
    job = store.rows['jobs', waiting]
    assert job['state'] == 'retry' and job['attempt'] == 0 and job['merge_pending'] and job['token'] == ''
    return waiting


@pytest.mark.asyncio
async def test_waiting_lane_refunds_claimed_leases_on_stop_without_attempt_charge(monkeypatch):
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    worker = ExclusiveWorker()
    release, entered = blocked_chain(worker)
    store, queue, pump = pipelined(worker)
    stop = asyncio.Event()
    task = asyncio.create_task(pump.run(stop))
    for _ in range(500):
        if entered and all(store.rows['jobs', v]['state'] == 'leased' for v in ('first', 'second')):
            break
        await asyncio.sleep(0.01)
    stop.set()
    release.set()
    await task
    assert worker.calls == 1
    assert_refunded_waiter(store, entered)


@pytest.mark.asyncio
async def test_pipelined_fatal_gpu_refunds_every_lane_and_raises(monkeypatch):
    class Poisoned:
        calls = 0

        def process_batch(self, items):
            Poisoned.calls += 1
            time.sleep(0.02)
            raise FatalGpuError('synthetic CUDA OOM')

    store, queue, pump = pipelined(Poisoned())
    monkeypatch.setattr(queue, 'fail', lambda *args: pytest.fail('fatal GPU must not fail a segment'))
    with pytest.raises(FatalGpuError):
        await pump.run(asyncio.Event())
    for segment in ('first', 'second'):
        job = store.rows['jobs', segment]
        assert job['state'] == 'retry' and job['attempt'] == 0
        assert job['merge_pending'] and ('results', segment) not in store.rows


@pytest.mark.asyncio
@pytest.mark.parametrize('flights', [1, 2])
async def test_maintenance_runs_off_lane_and_recovers_persisted_results(flights):
    store, queue, pump = pipelined(ExclusiveWorker())
    pump.flights = flights
    lease = queue.pull(time.time())[0]
    queue.complete(WorkResult(lease.item.segment_id, 'gs://synthetic/result'), lease.token, time.time())
    lanes = []
    original = pump.run_once

    async def run_once(**kwargs):
        lanes.append(kwargs.get('maintain'))
        return await original(**kwargs)

    pump.run_once = run_once
    stop = asyncio.Event()
    task = asyncio.create_task(pump.run(stop))
    for _ in range(500):
        if all(store.rows['jobs', v]['state'] == 'committed' for v in ('first', 'second')):
            break
        await asyncio.sleep(0.01)
    stop.set()
    await task
    assert store.rows['results', 'second']['previous_segment_id'] == 'first'
    assert lanes and not any(lanes)


@pytest.mark.asyncio
@pytest.mark.parametrize('late', ['before_refund', 'after_refund'])
async def test_stopped_waiting_lane_refunds_lease_lost_to_a_timed_out_heartbeat(monkeypatch, late):
    """A timed-out renewal marks the lease lost while the token may still be ours.

    SIGTERM must still hand it back (retry, attempt unchanged); a late renewal
    landing before or after the refund must leave the job recoverable.
    """
    monkeypatch.setattr(module, 'HEARTBEAT_SECONDS', 0.01)
    monkeypatch.setattr(module, 'HEARTBEAT_TIMEOUT_SECONDS', 0.05)
    worker = ExclusiveWorker()
    release_chain, entered = blocked_chain(worker)
    store, queue, pump = pipelined(worker)
    original = queue.heartbeat
    late_started, release_late, late_result = threading.Event(), threading.Event(), []

    def heartbeat(segment, token, now):
        # Only the lane waiting behind the chain loses its renewals.
        if not entered or segment in entered:
            return original(segment, token, now)
        if not late_started.is_set():
            late_started.set()
            release_late.wait(5)  # outlives the renewal timeout, then lands
            late_result.append(original(segment, token, time.time()))
            return late_result[-1]
        raise TimeoutError('synthetic renewal timeout')

    monkeypatch.setattr(queue, 'heartbeat', heartbeat)
    stop = asyncio.Event()
    task = asyncio.create_task(pump.run(stop))

    async def until(condition):
        for _ in range(500):
            if condition():
                return
            await asyncio.sleep(0.01)
        pytest.fail('condition not reached')

    await until(late_started.is_set)
    await asyncio.sleep(0.1)  # the 0.05 s renewal wait has timed out: the waiter's lease is lost
    if late == 'before_refund':
        release_late.set()
        await until(lambda: bool(late_result))
        assert late_result == [True]  # the late beat extended a lease we still own
    stop.set()
    release_chain.set()
    await task
    waiting = assert_refunded_waiter(store, entered)
    if late == 'after_refund':
        release_late.set()
        await until(lambda: bool(late_result))
        assert late_result == [False]  # fenced by the cleared token
        assert store.rows['jobs', waiting]['state'] == 'retry'
    assert worker.calls == 1
    assert queue.recover(store.rows['jobs', waiting]['available_at'] + 1) >= 1
    assert store.rows['jobs', waiting]['state'] == 'ready'


@pytest.mark.asyncio
async def test_only_the_lease_holder_runs_recovery_and_global_drain():
    from utils.batch_pipeline.leader import PUMP_RECOVERY, LeaderLease

    store, queue, _ = setup()
    lease = queue.pull(time.time())[0]
    queue.complete(WorkResult('first', 'gs://synthetic/result'), lease.token, time.time())
    pumps = [
        Pump(
            queue,
            Worker(),
            capacity=lambda: PoolCapacity(time.time(), 8),
            leader=LeaderLease(store, PUMP_RECOVERY, ttl_seconds=30),
        )
        for _ in range(2)
    ]
    assert pumps[0].leader.acquire()  # Replica 0 already leads this tick.
    recovered = []
    original = queue.recover
    queue.recover = lambda now, **kwargs: recovered.append(now) or original(now, **kwargs)
    assert await pumps[1].run_once() == 0
    assert not recovered and store.rows['jobs', 'first']['state'] == 'result_ready'
    assert await pumps[0].run_once() == 0
    assert len(recovered) == 1 and store.rows['jobs', 'first']['state'] == 'committed'


@pytest.mark.asyncio
async def test_lease_store_failure_keeps_per_replica_recovery():
    from unittest.mock import Mock

    from utils.batch_pipeline.leader import PUMP_RECOVERY, LeaderLease

    broken = Mock()
    broken.run.side_effect = RuntimeError('lease store down')
    store, queue, _ = setup()
    lease = queue.pull(time.time())[0]
    queue.complete(WorkResult('first', 'gs://synthetic/result'), lease.token, time.time())
    pump = Pump(queue, Worker(), leader=LeaderLease(broken, PUMP_RECOVERY, ttl_seconds=30))
    assert await pump.run_once() == 0
    assert store.rows['jobs', 'first']['state'] == 'committed'


@pytest.mark.asyncio
async def test_external_sampler_owns_metrics_when_inline_sampling_is_off():
    from unittest.mock import Mock

    metrics = Mock()
    _, _, inline = setup(metrics=metrics)
    await inline.run_once()
    assert metrics.refresh.call_count == 1
    metrics.reset_mock()
    store, _, external = setup(metrics=metrics, inline_metrics=False)
    await external.run_once()
    metrics.refresh.assert_not_called()
    await external.sample_metrics()
    assert metrics.refresh.call_args.args[0] is store


@pytest.mark.asyncio
async def test_foreign_results_release_every_lease_instead_of_stranding_it():
    class Foreign:
        def process_batch(self, items):
            return [WorkResult('someone-else', 'gs://synthetic/x')]

    store, queue, pump = setup(Foreign())
    queue.enqueue(item('second', capture=2), time.time())
    with pytest.raises(ValueError):
        await pump.run_once()
    for segment in ('first', 'second'):
        job = store.rows['jobs', segment]
        assert job['state'] == 'retry' and job['token'] == '' and job['attempt'] == 1
        assert job['available_at'] - time.time() < 10  # Not LEASE_SECONDS.
        assert ('results', segment) not in store.rows


@pytest.mark.asyncio
async def test_admission_refund_error_releases_the_whole_flight(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_API_URL', raising=False)
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(replace(item('gated'), requires_compute_admission=True), time.time())
    queue.enqueue(item('plain', owner='light'), time.time())
    worker = Worker()
    pump = Pump(queue, worker, capacity=lambda: PoolCapacity(time.time(), 8))

    def defer(*args, **kwargs):
        raise RuntimeError('ambiguous defer')

    monkeypatch.setattr(queue, 'defer', defer)
    with pytest.raises(RuntimeError):
        await pump.run_once()
    assert worker.calls == 0
    for segment in ('gated', 'plain'):
        assert store.rows['jobs', segment]['state'] == 'retry'


@pytest.mark.asyncio
async def test_partial_claim_failure_computes_and_commits_the_claimed_leases(monkeypatch):
    store, queue, pump = setup()
    queue.enqueue(item('other', owner='light'), time.time())
    original, calls = queue._pull_one, [0]

    def pull_one(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 2:
            raise RuntimeError('synthetic Aborted')
        return original(*args, **kwargs)

    monkeypatch.setattr(queue, '_pull_one', pull_one)
    assert await pump.run_once() == 1
    states = sorted(store.rows['jobs', v]['state'] for v in ('first', 'other'))
    # The claimed lease ran at once; the unclaimed job never left the queue.
    assert states == ['committed', 'ready']


@pytest.mark.asyncio
@pytest.mark.parametrize('maximum, expected', [('10', [2, 4, 8, 10, 10, 2, 4]), ('2', [2] * 7)])
async def test_idle_backoff_ladder_and_productive_reset(monkeypatch, maximum, expected):
    monkeypatch.setenv('BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS', maximum)
    _, _, pump = setup()
    stop = asyncio.Event()
    counts = iter([0, 0, 0, 0, 0, 1, 0, 0])
    sleeps = []

    async def run_once(**kwargs):
        return next(counts)

    async def wait_for(awaitable, *, timeout):
        awaitable.close()
        sleeps.append(timeout)
        if len(sleeps) == len(expected):
            stop.set()
        raise asyncio.TimeoutError

    monkeypatch.setattr(pump, 'run_once', run_once)
    monkeypatch.setattr(module.asyncio, 'wait_for', wait_for)
    await pump._lane(stop)
    assert sleeps == expected


@pytest.mark.parametrize('raw, expected', [('bad', 10), ('nan', 10), ('inf', 10), ('0', 2), ('100', 30)])
def test_idle_backoff_configuration_is_bounded(monkeypatch, raw, expected):
    from config.batch_pipeline import idle_poll_max_seconds

    monkeypatch.setenv('BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS', raw)
    assert idle_poll_max_seconds() == expected


@pytest.mark.asyncio
async def test_maintenance_reads_follow_executor_and_reset_after_failure():
    from utils.observability.firestore_request_reads import trace_request_reads

    metrics = module.worker_metrics
    counter = metrics.MAINTENANCE_READS.labels('recover')
    before = counter._value.get()
    with pytest.raises(RuntimeError, match='retry'):
        with metrics.maintenance_reads('recover'):
            await module.run_blocking(module.db_executor, trace_request_reads, 7)
            raise RuntimeError('retry')
    trace_request_reads(3)
    assert counter._value.get() - before == 7


@pytest.mark.asyncio
async def test_reduced_maintenance_keeps_lease_and_marker_cadence_and_rolls_back(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    flag = 'BATCH_PIPELINE_PUMP_READ_SAVINGS_ENABLED'
    monkeypatch.setenv(flag, 'true')
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_PERCENT', '0')
    leader = Mock()
    leader.acquire.return_value = True
    shadow = AsyncMock()
    _, scheduler, pump = setup(leader=leader, shadow=shadow)
    scheduler.recover = Mock()
    pump.ready_discovery.page = Mock(return_value=None)
    scheduler.store.due = Mock(return_value=[])
    pump.merge.marked_page = Mock(return_value=[])
    pump.merge.held_owners.add('old')
    pump.drain_owner = AsyncMock()
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: now, time=time.time))
    for now in (0, 5, 10, 15, 20, 25):
        if now == 5:
            pump.merge.held_owners.add('new')
        await pump._maintain()
    assert leader.acquire.call_count == pump.merge.marked_page.call_count == 6
    assert scheduler.recover.call_count == pump.ready_discovery.page.call_count == scheduler.store.due.call_count == 1
    assert [call.args[0] for call in pump.drain_owner.await_args_list] == ['old', 'new']
    shadow.maintain.assert_not_awaited()

    now = 30
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_PERCENT', '1')
    await pump._maintain()
    shadow.maintain.assert_awaited_once()
    pump.drain_owner.assert_awaited_with('old')
    assert scheduler.recover.call_count == scheduler.store.due.call_count == 2

    now = 35
    monkeypatch.setenv(flag, 'false')
    monkeypatch.setenv('BATCH_PIPELINE_SHADOW_PERCENT', '0')
    await pump._maintain()
    assert shadow.maintain.await_count == 2
    assert scheduler.recover.call_count == scheduler.store.due.call_count == 3
    assert pump.drain_owner.await_count == 5
    assert not pump._held_probed_at


@pytest.mark.asyncio
async def test_held_retry_does_not_suppress_errors_or_reappearing_owners():
    from unittest.mock import AsyncMock

    _, _, pump = setup()
    pump.merge.held_owners.add('held')
    pump.drain_owner = AsyncMock(side_effect=[RuntimeError('retry'), None, None])
    await pump._reoffer_held(0, True)
    await pump._reoffer_held(5, True)
    await pump._reoffer_held(10, True)
    assert pump.drain_owner.await_count == 2
    pump.merge.held_owners.clear()
    await pump._reoffer_held(15, True)
    pump.merge.held_owners.add('held')
    await pump._reoffer_held(20, True)
    assert pump.drain_owner.await_count == 3
