"""Profiling must retain failed work, stay content-free, honor its flag, and drain."""

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import asyncio
from contextlib import contextmanager
import threading
from types import SimpleNamespace

from prometheus_client import CollectorRegistry
import pytest

from config.batch_pipeline import stage_profiling_enabled
from tests.unit.test_batch_pipeline_pump import setup
from tests.unit.test_batch_pipeline_worker import setup_worker, item
from utils.batch_pipeline import stage_timings as module
from utils.batch_pipeline.stage_timings import StageTimings


@pytest.fixture(autouse=True)
def _profiling_enabled(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_STAGE_PROFILING_ENABLED', 'true')


@pytest.mark.parametrize(
    'flag,stage,expected',
    [
        (None, 'dev', True),
        (None, 'prod', False),
        (None, None, False),
        (None, 'local', False),
        (None, 'offline', False),
        ('true', 'prod', True),
        ('TRUE', 'prod', True),
        ('1', None, True),
        ('on', 'local', True),
        ('false', 'dev', False),
        ('0', 'dev', False),
        ('off', 'offline', False),
        ('no', 'prod', False),
        ('garbage', 'dev', True),
        ('garbage', 'prod', False),
    ],
)
def test_flag_defaults_to_dev_stage_with_explicit_override(monkeypatch, flag, stage, expected):
    monkeypatch.delenv('BATCH_PIPELINE_STAGE_PROFILING_ENABLED', raising=False)
    if flag is not None:
        monkeypatch.setenv('BATCH_PIPELINE_STAGE_PROFILING_ENABLED', flag)
    if stage is None:
        monkeypatch.delenv('OMI_ENV_STAGE', raising=False)
    else:
        monkeypatch.setenv('OMI_ENV_STAGE', stage)
    assert stage_profiling_enabled() is expected
    registry = CollectorRegistry()
    assert (StageTimings(registry).duration is not None) is expected
    assert ('omi_batch_pipeline_stage_seconds' in [metric.name for metric in registry.collect()]) is expected


def test_disabled_timings_process_work_without_any_samples(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_STAGE_PROFILING_ENABLED', 'false')
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    worker, _, saved, _, _, failures = setup_worker(timings=timings)
    assert worker.process_batch([item()])[0].segment_id == 'a'
    assert saved and not failures
    assert not list(registry.collect())


def test_failed_stage_is_observed_without_error_text_or_dynamic_labels(monkeypatch):
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    clock = iter([10.0, 12.5])
    monkeypatch.setattr(module.time, 'perf_counter', lambda: next(clock))
    with pytest.raises(RuntimeError, match='synthetic-private'):
        with timings.measure('fetch_decode'):
            raise RuntimeError('synthetic-private')
    assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_sum', {'stage': 'fetch_decode'}) == 2.5
    for metric in registry.collect():
        for sample in metric.samples:
            assert set(sample.labels) <= {'stage', 'le'}
            assert 'synthetic-private' not in str(sample)
    with pytest.raises(ValueError):
        with timings.measure('synthetic-owner'):
            pass


def test_cancelled_stage_keeps_cancellation_and_observes_partial_time():
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    with pytest.raises(asyncio.CancelledError):
        with timings.measure('vad'):
            raise asyncio.CancelledError()
    assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': 'vad'}) == 1


def test_background_thread_stages_are_observed_where_they_run():
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    off_main_thread = []

    def io_work():
        off_main_thread.append(threading.current_thread() is not threading.main_thread())
        timings.call('persist', lambda: 'uri')

    runner = threading.Thread(target=io_work)
    runner.start()
    runner.join()
    assert off_main_thread == [True]
    assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': 'persist'}) == 1


@pytest.mark.asyncio
async def test_real_pump_and_worker_export_one_cycle_with_nested_leaf_stages():
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    worker, _, _, _, _, _ = setup_worker(timings=timings)
    store, _, pump = setup(worker, timings=timings)
    assert await pump.run_once() == 1
    assert store.rows['jobs', 'first']['state'] == 'committed'
    for stage in [
        'pump_cycle',
        'pull',
        'pull_queue',
        'pull_firestore',
        'worker_flight_deep',  # The fixture's job is DEEP: idle-only work the HPA must not size on.
        'fetch_decode',
        'vad',
        'windows',
        'asr',
        'diarize',
        'persist',
        'publication',
    ]:
        assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': stage}) == 1
    for stage in ['ordered_merge', 'maintenance']:
        assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': stage}) >= 1
    for absent in ['pull_go', 'worker_flight', 'asr_recovery', 'cuda_sync', 'flight_segment', 'flight_diarize']:
        assert not registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': absent})
    assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]


@pytest.mark.asyncio
@pytest.mark.parametrize('go_error', [False, True])
async def test_pull_separates_queue_and_each_empty_or_failed_attempt(monkeypatch, go_error):
    from utils.batch_pipeline import pump as pump_module
    from utils.batch_pipeline.remote_scheduler import MixedSchedulerPump

    registry = CollectorRegistry()
    _, queue, local = setup()
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(module, 'time', SimpleNamespace(perf_counter=lambda: clock.now))
    run_blocking = pump_module.run_blocking

    async def queued(*args, **kwargs):
        clock.now += 2
        return await run_blocking(*args, **kwargs)

    def go_pull(*args, **kwargs):
        clock.now += 3
        if go_error:
            raise OSError('unavailable')
        return []

    def local_pull(*args, **kwargs):
        clock.now += 5
        return []

    monkeypatch.setattr(pump_module, 'run_blocking', queued)
    monkeypatch.setattr(queue, 'pull', local_pull)
    pump = MixedSchedulerPump(queue, local.worker, remote=SimpleNamespace(pull=go_pull), timings=StageTimings(registry))
    assert await pump.run_once(maintain=False) == 0
    for stage, count, seconds in [('pull_queue', 2, 4), ('pull_go', 1, 3), ('pull_firestore', 1, 5), ('pull', 2, 12)]:
        assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': stage}) == count
        assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_sum', {'stage': stage}) == seconds


def test_broken_telemetry_does_not_lose_persisted_result(monkeypatch):
    timings = StageTimings(CollectorRegistry())

    def broken(*args):
        raise RuntimeError('telemetry unavailable')

    monkeypatch.setattr(timings.duration, 'labels', broken)
    worker, _, saved, _, _, failures = setup_worker(timings=timings)
    assert worker.process_batch([item()])[0].segment_id == 'a'
    assert saved and not failures


def test_broken_start_clock_preserves_the_operation_and_its_exception(monkeypatch):
    timings = StageTimings(CollectorRegistry())

    def broken():
        raise RuntimeError('clock failed')

    monkeypatch.setattr(module.time, 'perf_counter', broken)
    assert timings.call('asr', lambda: 7) == 7
    failure = ValueError('model failed')
    with pytest.raises(ValueError) as raised:
        with timings.measure('asr'):
            raise failure
    assert raised.value is failure


CHAIN_PHASES = ['chain_vad_phase', 'chain_asr_phase', 'chain_assemble_phase', 'chain_diarize_phase']


@pytest.mark.parametrize('io_concurrency', [1, 3])
def test_chain_phases_partition_the_gpu_section_and_time_prefetch_wait(io_concurrency):
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    worker, _, saved, _, _, failures = setup_worker(timings=timings, io_concurrency=io_concurrency)
    results = worker.process_batch([item(), item('b')])
    assert [r.segment_id for r in results] == ['a', 'b'] and len(saved) == 2 and not failures
    for stage in CHAIN_PHASES:
        assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': stage}) == 1
    prefetched = registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': 'prefetch_wait'})
    # Only the IO pool prefetches; serial decode is already timed as fetch_decode.
    assert prefetched == (2 if io_concurrency > 1 else None)


def test_phase_clock_observes_back_to_back_intervals(monkeypatch):
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    clock = iter([1.0, 1.5, 4.0])
    monkeypatch.setattr(module.time, 'perf_counter', lambda: next(clock))
    phase = timings.phases()
    phase.mark('chain_vad_phase')
    phase.mark('chain_asr_phase')
    assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_sum', {'stage': 'chain_vad_phase'}) == 0.5
    assert registry.get_sample_value('omi_batch_pipeline_stage_seconds_sum', {'stage': 'chain_asr_phase'}) == 2.5
    with pytest.raises(ValueError):
        phase.mark('synthetic-owner')


def test_phase_clock_is_inert_when_disabled_or_the_clock_fails(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_STAGE_PROFILING_ENABLED', 'false')
    calls = []
    monkeypatch.setattr(module.time, 'perf_counter', lambda: calls.append(1) or 0.0)
    StageTimings(CollectorRegistry()).phases().mark('chain_vad_phase')
    assert not calls  # Disabled profiling never reads the clock.
    monkeypatch.setenv('BATCH_PIPELINE_STAGE_PROFILING_ENABLED', 'true')

    def broken():
        raise RuntimeError('clock failed')

    monkeypatch.setattr(module.time, 'perf_counter', broken)
    registry = CollectorRegistry()
    phase = StageTimings(registry).phases()
    phase.mark('chain_vad_phase')  # A failed clock drops the sample, never the chain.
    assert not registry.get_sample_value('omi_batch_pipeline_stage_seconds_count', {'stage': 'chain_vad_phase'})


def test_chain_phases_are_ordered_contiguous_and_contain_their_leaves(monkeypatch):
    registry = CollectorRegistry()
    timings = StageTimings(registry)
    ticks = iter(range(100_000))
    monkeypatch.setattr(module.time, 'perf_counter', lambda: float(next(ticks)))
    marks, leaves = [], []
    clock = timings.phases

    def recording_phases():
        phase = clock()
        start = phase._last
        mark = phase.mark

        def recorded(stage):
            mark(stage)
            marks.append((stage, phase._last))

        phase.mark = recorded
        marks.append(('start', start))
        return phase

    measure = timings.measure

    @contextmanager
    def recording_measure(stage):
        begin = float(next(ticks))
        with measure(stage):
            yield
        leaves.append((stage, begin, float(next(ticks))))

    monkeypatch.setattr(timings, 'phases', recording_phases)
    monkeypatch.setattr(timings, 'measure', recording_measure)
    worker, _, saved, _, _, failures = setup_worker(timings=timings)
    assert worker.process_batch([item(), item('b')]) and len(saved) == 2 and not failures
    assert [stage for stage, _ in marks] == ['start', *CHAIN_PHASES]
    bounds = {stage: (marks[i][1], marks[i + 1][1]) for i, stage in enumerate(CHAIN_PHASES)}
    # Back-to-back marks: the observed phase sums cover the whole chain span exactly.
    total = sum(registry.get_sample_value('omi_batch_pipeline_stage_seconds_sum', {'stage': s}) for s in CHAIN_PHASES)
    assert total == marks[-1][1] - marks[0][1]
    owner = {
        'vad': 'chain_vad_phase',
        'windows': 'chain_vad_phase',
        'asr': 'chain_asr_phase',
        'diarize': 'chain_diarize_phase',
    }
    seen = set()
    for stage, begin, end in leaves:
        if stage in owner:
            low, high = bounds[owner[stage]]
            assert low <= begin and end <= high, (stage, begin, end, bounds[owner[stage]])
            seen.add(stage)
    assert seen == set(owner)
