"""Real pump lanes, synchronous model boundaries, deterministic allowance replies."""

import asyncio
from collections import Counter
import threading
import time

import pytest

from diarizer.batch_pipeline_runtime import SynchronizedWorker
from tests.unit.test_batch_pipeline_worker import item, setup_worker
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.scheduler import Scheduler


@pytest.mark.asyncio
@pytest.mark.parametrize('decision', ['after_handoff', 'early_grant', 'early_revoked', 'delayed_cleanup'])
async def test_waiting_flight_vad_runs_while_first_flight_waits_for_fresh_allowance(monkeypatch, decision):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    loop = asyncio.get_running_loop()
    first_vad = asyncio.Event()
    queued_decode = threading.Event()
    second_vad = threading.Event()
    check_outstanding = threading.Event()
    answer_received = threading.Event()
    in_cleanup = threading.Event()
    leaf = threading.local()
    model_handoff = threading.Event()
    calls = Counter()
    model_calls = []
    store = MemoryStore()
    queue = Scheduler(store)

    def vad(samples):
        short = len(samples) == 16000
        model_calls.append(('first' if short else 'second', threading.get_ident()))
        if short:
            loop.call_soon_threadsafe(first_vad.set)
            assert queued_decode.wait(5)
        else:
            assert check_outstanding.wait(5)
            second_vad.set()
            if decision == 'delayed_cleanup':
                assert in_cleanup.wait(5)
            elif decision != 'after_handoff':
                assert answer_received.wait(5)
        return [(0, len(samples) / 16000)]

    worker, words, saved, _, _, failures = setup_worker(vad=vad, io_concurrency=3)
    monitor = worker._lookahead
    offer, save = monitor.offer, monitor.save

    def observed_offer(prepared, valid):
        offer(prepared, valid)
        if prepared.item.segment_id == 'second':
            prepared.future.add_done_callback(lambda _: queued_decode.set())

    def observed_save(prepared, spans):
        save(prepared, spans)
        model_handoff.set()

    monkeypatch.setattr(monitor, 'offer', observed_offer)
    monkeypatch.setattr(monitor, 'save', observed_save)
    wrapped = SynchronizedWorker(worker, synchronize=lambda: None)
    prepared_vad = wrapped.run_prepared_vad

    def observe_overlap(candidate, pending):
        pending.add_done_callback(lambda _: answer_received.set())
        return prepared_vad(candidate, pending)

    monkeypatch.setattr(wrapped, 'run_prepared_vad', observe_overlap)

    if decision == 'delayed_cleanup':
        from utils.batch_pipeline import worker_metrics

        record = worker_metrics.admission

        def delayed_record(outcome):
            if outcome == 'received' and getattr(leaf, 'delay_cleanup', False):
                # The backend already returned. Delay completing its HTTP leaf
                # until the borrowed GPU stage synchronizes and releases custody.
                leaf.delay_cleanup = False
                in_cleanup.set()
                assert model_handoff.wait(5)
            record(outcome)

        monkeypatch.setattr(worker_metrics, 'admission', delayed_record)

    def authorize(leases):
        [lease] = leases
        segment = lease.item.segment_id
        calls[segment] += 1
        if segment == 'first' and calls[segment] == 2:
            check_outstanding.set()
            assert second_vad.wait(5)
            if decision == 'after_handoff':
                assert model_handoff.wait(5)
            leaf.delay_cleanup = decision == 'delayed_cleanup'
        if segment == 'first' and calls[segment] >= 3 and decision in ('early_revoked', 'delayed_cleanup'):
            return {'allowed': [], 'held_reason': {'first': 'allowance_exhausted'}}
        return {'allowed': [segment]}

    pump = Pump(queue, wrapped, batch_size=1, flights=2, authorize_compute=authorize)
    queue.enqueue(item('first', 1), time.time())
    first = asyncio.create_task(pump.run_once(maintain=False))
    await asyncio.wait_for(first_vad.wait(), 3)
    queue.enqueue(item('second', 2), time.time())
    later = asyncio.create_task(pump.run_once(maintain=False))
    assert await asyncio.wait_for(asyncio.gather(first, later), 12) == [1, 1]
    assert [s for s, _ in model_calls] == ['first', 'second']
    assert len({tid for _, tid in model_calls}) == 1
    revoke_during_vad = decision in ('early_revoked', 'delayed_cleanup')
    assert calls == {'first': 2 if decision == 'after_handoff' else 3, 'second': 2}
    assert words.calls == ([[2]] if revoke_during_vad else [[1], [2]])
    assert set(saved) == ({'second'} if revoke_during_vad else {'first', 'second'})
    assert store.rows['jobs', 'first']['state'] == ('allowance_held' if revoke_during_vad else 'committed')
    assert worker._decode_budget.seconds == 0
    if not revoke_during_vad:
        # A refreshed grant attests the same lease and incurs exactly one accepted model dispatch.
        assert saved['first']['cap_dispatch']['omi_funded_accepted_provider_audio_seconds'] == 1
    assert not failures


@pytest.mark.parametrize('invalid', ['lease_lost', 'cancelled', 'oversize'])
def test_invalid_prepared_attempt_never_lends_model_work(monkeypatch, invalid):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    worker, *_ = setup_worker(vad=lambda samples: pytest.fail('ineligible VAD reached GPU'), io_concurrency=2)
    prepared = worker.prepare_first([item('other', 31 if invalid == 'oversize' else 1)])
    prepared.future.result(timeout=2)
    worker.offer_vad(prepared, lambda: invalid != 'lease_lost')
    if invalid == 'cancelled':
        prepared.cancel()
    try:
        assert worker.dispatch_vad_candidate() is None
    finally:
        prepared.close()
    assert worker._decode_budget.seconds == 0


def test_failed_gpu_fence_aborts_asr_and_drains_pinned_decode(monkeypatch):
    from concurrent.futures import Future, ThreadPoolExecutor
    from diarizer.batch_pipeline import FatalGpuError

    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    check = Future()
    in_vad = threading.Event()
    finish_vad = threading.Event()

    def vad(samples):
        in_vad.set()
        assert finish_vad.wait(3)
        return [(0, 1)]

    worker, words, *_ = setup_worker(vad=vad, io_concurrency=2)
    queued = worker.prepare_first([item('other', 1)])
    queued.future.result(timeout=2)
    worker.offer_vad(queued, lambda: True)

    def fail_sync():
        raise RuntimeError('failed to synchronize borrowed model stage')

    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(worker.run_prepared_vad, queued, check, fail_sync)
        assert in_vad.wait(2)
        queued.cancel()
        closing = pool.submit(queued.close)
        assert worker._decode_budget.seconds == 1 and not closing.done()
        finish_vad.set()
        check.set_result(({'allowed': ['requesting']}, time.monotonic()))
        with pytest.raises(FatalGpuError):
            pending.result(timeout=3)
        closing.result(timeout=2)
    assert worker._unavailable and not words.calls
    assert worker._decode_budget.seconds == 0 and worker._lookahead.candidate() is None


@pytest.mark.asyncio
@pytest.mark.parametrize('invalid', ['lost', 'stop'])
async def test_waiting_lane_loses_eligibility_during_borrow_and_never_reaches_asr(monkeypatch, invalid):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    store = MemoryStore()
    queue = Scheduler(store)
    loop = asyncio.get_running_loop()
    in_first_vad, in_borrowed_vad = asyncio.Event(), asyncio.Event()
    waiting_offered, invalidated = threading.Event(), threading.Event()
    stop = asyncio.Event()
    live = {}

    def vad(samples):
        if len(samples) == 16000:
            loop.call_soon_threadsafe(in_first_vad.set)
            assert waiting_offered.wait(3)
        else:
            loop.call_soon_threadsafe(in_borrowed_vad.set)
            assert invalidated.wait(3)
        return [(0, len(samples) / 16000)]

    worker, words, saved, _, _, failures = setup_worker(vad=vad, io_concurrency=2)
    monitor = worker._lookahead
    offer = monitor.offer

    def observed_offer(prepared, valid):
        offer(prepared, valid)
        if prepared.item.segment_id == 'queued':
            prepared.future.add_done_callback(lambda _: waiting_offered.set())

    monkeypatch.setattr(monitor, 'offer', observed_offer)
    calls = Counter()

    def authorize(leases):
        ids = [lease.item.segment_id for lease in leases]
        calls.update(ids)
        if ids == ['first'] and calls['first'] == 2:
            assert invalidated.wait(3)
        return {'allowed': ids}

    pump = Pump(queue, SynchronizedWorker(worker, lambda: None), flights=2, batch_size=1, authorize_compute=authorize)

    async def renewal(leases, done, lost):
        for lease in leases:
            live[lease.item.segment_id] = lost
        await done.wait()

    monkeypatch.setattr(pump, '_renew', renewal)
    queue.enqueue(item('first', 1), time.time())
    first = asyncio.create_task(pump.run_once(maintain=False, stop_event=stop))
    await asyncio.wait_for(in_first_vad.wait(), 3)
    queue.enqueue(item('queued', 2), time.time())
    other = asyncio.create_task(pump.run_once(maintain=False, stop_event=stop))
    await asyncio.wait_for(in_borrowed_vad.wait(), 3)
    if invalid == 'lost':
        live['queued'].add('queued')
    else:
        stop.set()
    invalidated.set()
    await asyncio.wait_for(asyncio.gather(first, other), 5)
    assert words.calls == [[1]] and set(saved) == {'first'}
    assert calls['queued'] == 1 and ('results', 'queued') not in store.rows
    assert not failures and worker._decode_budget.seconds == 0


@pytest.mark.parametrize('packed,switch', [(True, True), (False, False)])
def test_packed_or_disabled_worker_leaves_vad_on_owning_flight(monkeypatch, packed, switch):
    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', str(switch).lower())
    worker, *_ = setup_worker(flight_models=object() if packed else None, io_concurrency=2)
    prepared = worker.prepare_first([item('other')])
    try:
        worker.offer_vad(prepared, lambda: True)
        assert worker.dispatch_vad_candidate() is None
    finally:
        prepared.close()


@pytest.mark.asyncio
async def test_overlapped_single_check_timeout_holds_and_drains(monkeypatch):
    from utils.batch_pipeline import pump as pump_module
    from utils.batch_pipeline.contracts import LeasedWork

    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    monkeypatch.setattr(pump_module, 'ADMISSION_CALL_TIMEOUT_SECONDS', 0.5)
    started, release = threading.Event(), threading.Event()
    model_calls, auth_calls = [], []

    def vad(samples):
        assert started.wait(10)
        model_calls.append(len(samples))
        return [(0, 1)]

    def authorize(leases):
        ids = [lease.item.segment_id for lease in leases]
        auth_calls.append(ids)
        started.set()
        assert release.wait(10)
        return {'allowed': ids}

    worker, words, *_ = setup_worker(vad=vad, io_concurrency=2)
    waiting = worker.prepare_first([item('waiting', 1)])
    waiting.future.result(2)
    worker.offer_vad(waiting, lambda: True)
    pump = Pump(
        Scheduler(MemoryStore()), SynchronizedWorker(worker, lambda: None), flights=2, authorize_compute=authorize
    )
    leases = [LeasedWork(item('active', 1), 'token', 0, 0)]
    loop = asyncio.get_running_loop()
    try:
        assert await asyncio.to_thread(pump._authorize_dispatch, leases, loop) == {}
        assert await asyncio.to_thread(pump._authorize_dispatch, leases, loop) == {}
        assert auth_calls == [['active']] and model_calls == [16000] and not words.calls
        release.set()
        await asyncio.wait_for(asyncio.wrap_future(pump._draining_dispatch), 2)
        assert (await asyncio.to_thread(pump._authorize_dispatch, leases, loop))['allowed'] == ['active']
    finally:
        release.set()
        waiting.close()


@pytest.mark.parametrize('seconds', [0, 2, 30.05])
def test_invalid_decoded_duration_never_warms_a_gpu_model(monkeypatch, seconds):
    from concurrent.futures import Future
    from tests.unit.test_batch_pipeline_worker import Samples

    monkeypatch.setenv('BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED', 'true')
    worker, *_ = setup_worker(decode=lambda _: Samples(seconds), vad=lambda _: pytest.fail('invalid input reached VAD'))
    waiting = worker.prepare_first([item('other', 30 if seconds > 30 else 1)])
    waiting.future.result(timeout=2)
    worker.offer_vad(waiting, lambda: True)
    try:
        assert worker.run_prepared_vad(waiting, Future(), lambda: pytest.fail('unexpected CUDA work')) is None
    finally:
        waiting.close()
