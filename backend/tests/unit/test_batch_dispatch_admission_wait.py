"""SCA-6816 step 1: dispatch admission wait telemetry is metrics only.

A dispatch recheck (``Pump._authorize_dispatch``) blocks the model thread on
per-owner locks, the admission HTTP leaf and, on the overlap path, a pre-issued
``pending.result()``. These tests pin that each stage is observed once per
recheck, that the permit-TTL counter splits at exactly the TTL, that the grant
memo is bounded and dropped with its flight, and that admission answers are
unchanged by the telemetry.
"""

import asyncio
from concurrent.futures import Future
import threading
import time

import pytest
from prometheus_client import REGISTRY

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import pump as module
from utils.batch_pipeline import worker_metrics
from utils.batch_pipeline.contracts import LeasedWork, PoolCapacity, WorkResult
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.scheduler import Scheduler

WAIT = 'omi_batch_pipeline_dispatch_admission_wait_seconds'
RECHECK = 'omi_batch_pipeline_dispatch_recheck_total'


def wait_count(stage):
    return REGISTRY.get_sample_value(f'{WAIT}_count', {'stage': stage}) or 0.0


def wait_sum(stage):
    return REGISTRY.get_sample_value(f'{WAIT}_sum', {'stage': stage}) or 0.0


def rechecks(within):
    return REGISTRY.get_sample_value(RECHECK, {'within_ttl': within}) or 0.0


def stage_snapshot():
    return {stage: (wait_count(stage), wait_sum(stage)) for stage in worker_metrics.DISPATCH_ADMISSION_STAGES}


def lease(segment, owner='owner0', token='token'):
    return LeasedWork(item(segment, owner=owner), token, 0, time.time() + 60)


def mixed_reply(leases):
    """Allow even units, hold odd ones with a reason and retry delay."""
    allowed, held, retry = [], {}, {}
    for v in leases:
        n = int(v.item.segment_id.removeprefix('unit'))
        if n % 2:
            held[v.item.segment_id] = 'allowance_exhausted'
            retry[v.item.segment_id] = 30 + n
        else:
            allowed.append(v.item.segment_id)
    return {'allowed': allowed, 'held_reason': held, 'retry_after': retry}


def unused_loop():
    """The serial path never schedules on the loop; a closed one proves it."""
    loop = asyncio.new_event_loop()
    loop.close()
    return loop


def pump_for(authorize, worker=None, **kwargs):
    return Pump(Scheduler(MemoryStore()), worker or object(), authorize_compute=authorize, **kwargs)


def test_serial_recheck_observes_every_stage_once(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'false')

    def authorize(leases):
        time.sleep(0.03)
        return {'allowed': [v.item.segment_id for v in leases]}

    pump = pump_for(authorize)
    held = pump._admission_locks.setdefault('owner0', [threading.Lock(), 1])
    held[0].acquire()
    releaser = threading.Timer(0.2, held[0].release)
    before = stage_snapshot()
    releaser.start()
    try:
        result = pump._authorize_dispatch([lease('unit0')], unused_loop())
    finally:
        releaser.join()
    after = stage_snapshot()
    assert result['allowed'] == ['unit0']
    for stage in worker_metrics.DISPATCH_ADMISSION_STAGES:
        assert after[stage][0] - before[stage][0] == 1, stage
    lock = after['lock'][1] - before['lock'][1]
    http = after['http'][1] - before['http'][1]
    total = after['total'][1] - before['total'][1]
    assert lock >= 0.1
    assert http >= 0.025
    assert after['overlap_wait'][1] - before['overlap_wait'][1] == 0
    assert total >= lock + http


@pytest.mark.asyncio
async def test_overlap_recheck_observes_pending_result_wait(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_ADMISSION_PARALLEL_CALLS', 'true')

    def authorize(leases):
        time.sleep(0.03)
        return {'allowed': [v.item.segment_id for v in leases]}

    pump = pump_for(authorize)
    # More than one call's worth of leases takes the overlap wave path.
    leases = [lease(f'unit{n}', owner=f'owner{n}') for n in range(module.ADMISSION_LEASES_PER_CALL + 1)]
    loop = asyncio.get_running_loop()
    before = stage_snapshot()
    result = await asyncio.to_thread(pump._authorize_dispatch, leases, loop)
    after = stage_snapshot()
    assert sorted(result['allowed']) == sorted(v.item.segment_id for v in leases)
    for stage in worker_metrics.DISPATCH_ADMISSION_STAGES:
        assert after[stage][0] - before[stage][0] == 1, stage
    assert after['overlap_wait'][1] - before['overlap_wait'][1] >= 0.025
    assert after['http'][1] - before['http'][1] >= 0.05  # two calls, summed


def test_draining_recheck_is_still_observed_once():
    pump = pump_for(lambda leases: {'allowed': [v.item.segment_id for v in leases]})
    pump._draining_dispatch = Future()
    before = stage_snapshot()
    assert pump._authorize_dispatch([lease('unit0')], unused_loop()) == {}
    after = stage_snapshot()
    for stage in worker_metrics.DISPATCH_ADMISSION_STAGES:
        assert after[stage][0] - before[stage][0] == 1, stage


def test_within_ttl_splits_at_the_boundary():
    pump = pump_for(None)
    ttl = module.DISPATCH_PERMIT_TTL_SECONDS
    assert ttl == 15
    granted = lease('unit0', token='lease-a')
    pump._remember_grants([granted], {'unit0': 100.0})
    cases = [
        ([granted], 100.0 + ttl, 'true'),
        ([granted], 100.0 + ttl + 0.001, 'false'),
        # Same segment under a different lease token is a different flight's grant.
        ([lease('unit0', token='lease-b')], 101.0, 'false'),
        # No remembered grant: a permit could not have answered it.
        ([lease('unit9', token='lease-a')], 101.0, 'false'),
    ]
    for leases, now, expected in cases:
        before = {v: rechecks(v) for v in ('true', 'false')}
        pump._count_rechecks(leases, now)
        delta = {v: rechecks(v) - before[v] for v in ('true', 'false')}
        assert delta == {expected: 1.0, ('false' if expected == 'true' else 'true'): 0.0}, (now, expected)


def test_first_grant_is_kept_and_memo_is_bounded():
    pump = pump_for(None)
    first = lease('unit0', token='lease-a')
    pump._remember_grants([first], {'unit0': 100.0})
    pump._remember_grants([first], {'unit0': 200.0})
    assert pump._admission_grants[('unit0', 'lease-a')] == 100.0
    # A held unit is never remembered as granted.
    pump._remember_grants([lease('unit1')], {'unit0': 100.0})
    assert ('unit1', 'token') not in pump._admission_grants
    many = [lease(f'unit{n}', token=f't{n}') for n in range(module.ADMISSION_GRANTS_MEMO + 50)]
    pump._remember_grants(many, {v.item.segment_id: 300.0 for v in many})
    assert len(pump._admission_grants) == module.ADMISSION_GRANTS_MEMO
    pump._forget_grants(many)
    assert not pump._admission_grants


def test_snapshot_counts_a_stage_still_open_at_timeout():
    """A timed-out recheck still reports the lock or HTTP wait its leaf is in."""
    waits = module._AdmissionWaits()
    waits.add('lock', 0.5)
    waits.begin('http')
    time.sleep(0.05)
    seconds = waits.snapshot()
    assert seconds['lock'] == 0.5
    assert seconds['http'] >= 0.04


def test_unknown_admission_stage_is_refused():
    with pytest.raises(ValueError):
        module._AdmissionWaits().add('queue', 1.0)


@pytest.mark.asyncio
async def test_each_grant_is_stamped_by_its_own_admission_call(monkeypatch):
    """Serialized calls for one owner: later grants keep their own, later time."""
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')

    def authorize(leases):
        time.sleep(0.1)
        return {'allowed': [v.item.segment_id for v in leases]}

    pump = pump_for(authorize)
    leases = [lease(f'unit{n}', token=f't{n}') for n in range(module.ADMISSION_LEASES_PER_CALL * 3)]
    granted_at = {}
    start = time.monotonic()
    await pump._authorize_flight_timed(leases, observed=granted_at)
    pump._remember_grants(leases, granted_at)
    times = sorted({pump._admission_grants[(v.item.segment_id, v.token)] for v in leases})
    # One shared owner serializes three calls; each grant carries its own call's time.
    assert len(times) == 3
    assert times[0] - start >= 0.09
    assert times[1] - times[0] >= 0.09 and times[2] - times[1] >= 0.09


class RecheckingWorker:
    def __init__(self, pump_box):
        self.pump_box = pump_box
        self.answers = []
        self.grants_seen = None

    def process_batch(self, items, *, authorize_dispatch=None):
        self.grants_seen = dict(self.pump_box['pump']._admission_grants)
        self.answers.append(authorize_dispatch({v.segment_id for v in items}))
        return [WorkResult(v.segment_id, f'gs://synthetic/{v.segment_id}') for v in items]


@pytest.mark.asyncio
async def test_flight_grants_are_counted_within_ttl_and_dropped_when_the_flight_ends(monkeypatch):
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    box = {}
    worker = RecheckingWorker(box)
    store = MemoryStore()
    queue = Scheduler(store)
    for n in range(3):
        queue.enqueue(item(f'unit{n}', owner=f'owner{n}'), time.time())
    pump = Pump(
        queue,
        worker,
        capacity=lambda: PoolCapacity(time.time(), 3),
        authorize_compute=lambda leases: {'allowed': [v.item.segment_id for v in leases]},
    )
    box['pump'] = pump
    before = rechecks('true')
    assert await pump.run_once() == 3
    assert {segment for segment, _ in worker.grants_seen} == {'unit0', 'unit1', 'unit2'}
    assert rechecks('true') - before == 3
    assert worker.answers == [{f'unit{n}': None for n in range(3)}]
    assert not pump._admission_grants
    assert all(store.rows['jobs', f'unit{n}']['state'] == 'committed' for n in range(3))


@pytest.mark.parametrize('telemetry', ['on', 'failing'])
def test_admission_result_is_identical_with_metrics(monkeypatch, telemetry):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'false')
    leases = [lease(f'unit{n}', owner=f'owner{n % 3}') for n in range(7)]
    baseline_pump = pump_for(mixed_reply)
    baseline = baseline_pump._merge_admission(
        [
            baseline_pump._authorize_call(leases[start : start + module.ADMISSION_LEASES_PER_CALL])
            for start in range(0, len(leases), module.ADMISSION_LEASES_PER_CALL)
        ]
    )
    if telemetry == 'failing':

        def broken(*_args, **_kwargs):
            raise RuntimeError('synthetic registry failure')

        monkeypatch.setattr(worker_metrics.DISPATCH_ADMISSION_WAIT, 'labels', broken)
        monkeypatch.setattr(worker_metrics.DISPATCH_RECHECK, 'labels', broken)
    pump = pump_for(mixed_reply)
    now = time.monotonic()
    pump._remember_grants(leases, {v.item.segment_id: now for v in leases})
    assert pump._authorize_dispatch(leases, unused_loop()) == baseline
    assert baseline['allowed'] == ['unit0', 'unit2', 'unit4', 'unit6']
    # Every owner lock taken for the recheck was released.
    assert not pump._admission_locks


def test_new_series_use_closed_labels():
    for collector in (worker_metrics.DISPATCH_ADMISSION_WAIT, worker_metrics.DISPATCH_RECHECK):
        assert collector in worker_metrics.COLLECTORS
        for metric in collector.collect():
            for sample in metric.samples:
                assert set(sample.labels) <= {'stage', 'within_ttl', 'le'}
                assert sample.labels.get('stage', 'total') in worker_metrics.DISPATCH_ADMISSION_STAGES
                assert sample.labels.get('within_ttl', 'true') in ('true', 'false')


@pytest.mark.asyncio
async def test_dispatch_uses_two_disjoint_calls_for_three_plus_two_leases(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_ADMISSION_PARALLEL_CALLS', 'true')
    both_in_http = threading.Barrier(2)
    calls = []

    def authorize(leases):
        calls.append([v.item.segment_id for v in leases])
        both_in_http.wait(timeout=3)
        return mixed_reply(leases)

    pump = pump_for(authorize)
    leases = [lease(f'unit{n}', owner=owner) for n, owner in enumerate('aaabb')]
    receipt = await asyncio.to_thread(pump._authorize_dispatch, leases, asyncio.get_running_loop())
    assert sorted(calls) == [['unit0', 'unit1', 'unit2'], ['unit3', 'unit4']]
    assert receipt == mixed_reply(leases)
    assert not pump._admission_locks


@pytest.mark.asyncio
async def test_blocked_owner_cannot_be_overtaken_by_a_later_call(monkeypatch):
    monkeypatch.setenv('BATCH_ADMISSION_PARALLEL_CALLS', 'true')
    calls = []

    def authorize(leases):
        calls.append([v.item.segment_id for v in leases])
        return mixed_reply(leases)

    # The middle call is blocked by b in the first call. The final call
    # must wait for c in the middle call, even though it shares no b.
    leases = [lease(f'unit{n}', owner=owner) for n, owner in enumerate('aaabbbcccddd')]
    await pump_for(authorize)._authorize_flight(leases)
    assert calls == [[f'unit{n}' for n in range(start, start + 4)] for start in (0, 4, 8)]
