"""Private pull/complete RPC enforces identity and stage while admission is off."""

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import asyncio
from dataclasses import asdict
import json
import logging
import threading
from unittest.mock import AsyncMock, Mock

from prometheus_client import CollectorRegistry
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
from types import SimpleNamespace
import pytest

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from routers import batch_pipeline as module
from routers import enrichment as enrichment_adapter
from utils.enrichment import retry_reason
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline.contracts import PoolCapacity
from utils.batch_pipeline.serving import Serving
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler
from utils.batch_pipeline import admission
from utils.batch_pipeline.leader import QUEUE_METRICS, SERVING_LEGACY_METRICS, SERVING_MAINTENANCE, LeaderLease


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    store = MemoryStore()
    service = Serving(store)
    Scheduler(store).enqueue(item('synthetic'), time.time())
    monkeypatch.setattr(module, 'serving_for_stage', lambda stage: service)
    app = FastAPI()
    app.include_router(module.router)
    app.dependency_overrides[module.verify_worker] = lambda: 0
    return TestClient(app), store


def test_unconfigured_or_unauthenticated_worker_cannot_pull(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_AUDIENCE', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', raising=False)
    app = FastAPI()
    app.include_router(module.router)
    response = TestClient(app).post('/v2/batch-pipeline/pull', json={'stage': 'dev'})
    assert response.status_code == 403


def test_stage_and_capacity_required_before_claim(api):
    client, store = api
    assert (
        client.post(
            '/v2/batch-pipeline/pull', json={'stage': 'prod', 'capacity': asdict(PoolCapacity(time.time(), 1))}
        ).status_code
        == 409
    )
    assert client.post('/v2/batch-pipeline/pull', json={'stage': 'dev'}).status_code == 422
    assert store.rows['jobs', 'synthetic']['state'] == 'ready'


def test_flag_off_drains_pull_heartbeat_and_idempotent_complete(api):
    client, store = api
    pulled = client.post(
        '/v2/batch-pipeline/pull', json={'stage': 'dev', 'limit': 1, 'capacity': asdict(PoolCapacity(time.time(), 1))}
    )
    assert pulled.status_code == 200
    lease = pulled.json()['leases'][0]
    token = {'segment_id': 'synthetic', 'token': lease['token']}
    heartbeat = client.post(
        '/v2/batch-pipeline/heartbeat',
        json={'stage': 'dev', 'leases': [token, {'segment_id': 'foreign', 'token': 'stale'}]},
    )
    assert heartbeat.json() == {'accepted': ['synthetic']}
    body = {
        'stage': 'dev',
        'token': lease['token'],
        'result': {'segment_id': 'synthetic', 'result_uri': 'gs://synthetic/result', 'outcome': 'success'},
    }
    assert client.post('/v2/batch-pipeline/complete', json=body).json()['accepted']
    assert client.post('/v2/batch-pipeline/complete', json=body).json()['accepted']
    assert len([1 for table, _ in store.rows if table == 'results']) == 1
    body['token'] = 'old-token'
    assert not client.post('/v2/batch-pipeline/complete', json=body).json()['accepted']


@pytest.mark.parametrize('outbox_enabled', ['off', 'on'])
def test_non_serving_process_does_not_construct_store_or_task(monkeypatch, outbox_enabled):
    from utils.batch_pipeline import serving

    monkeypatch.delenv('BATCH_PIPELINE_SERVING_ENABLED', raising=False)
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', outbox_enabled)

    def forbidden(*args, **kwargs):
        raise AssertionError('disabled serving touched runtime')

    monkeypatch.setattr(serving, 'serving_for_stage', forbidden)
    monkeypatch.setattr(serving, 'start_background_task', forbidden)
    assert serving.start_serving_from_env() is None


def test_residual_kill_switch_off_starts_nothing_when_serving_off(monkeypatch):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_RESIDUAL_LOOPS_WHEN_SERVING_OFF', 'false')

    def forbidden(*args, **kwargs):
        raise AssertionError('kill switch off touched runtime')

    monkeypatch.setattr(serving, 'serving_for_stage', forbidden)
    monkeypatch.setattr(serving, 'start_background_task', forbidden)
    assert serving.start_serving_from_env() is None


def _record_loops(monkeypatch, serving):
    started = []

    def loop(name):
        async def run(*_args, **_kwargs):
            started.append(name)

        return run

    for name in (
        '_supervise_allowance_holds',
        '_supervise_held_dead_letters',
        '_supervise_artifact_cleanup',
        '_supervise_archive_followup',
        '_supervise_staging_reap',
        '_supervise_fresh_guard',
        '_supervise_backlog_heartbeat',
    ):
        monkeypatch.setattr(serving, name, loop(name))
    return started


@pytest.mark.asyncio
async def test_serving_off_starts_record_drain_artifact_cleanup_and_archive_followup(monkeypatch):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_RESIDUAL_LOOPS_WHEN_SERVING_OFF', 'true')
    started = _record_loops(monkeypatch, serving)
    drained = asyncio.Event()

    async def drain_recordings(*_args, **kwargs):
        # The Record drain only resumes or routes to Go: Python admission would strand without supervise().
        assert kwargs['python_admission'] is False
        drained.set()
        return False

    def forbidden(**_kwargs):
        raise AssertionError('serving-off residual ran a serving pass')

    service = SimpleNamespace(store=Mock(), metrics=None, reconcile_async=forbidden, dispatch_recovery=forbidden)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: service)
    monkeypatch.setattr(serving, 'drain_recordings', drain_recordings)
    runtime = serving.start_serving_from_env()
    assert runtime is not None
    try:
        await asyncio.wait_for(drained.wait(), timeout=5)
    finally:
        await serving.stop_serving(runtime)
    assert started == ['_supervise_artifact_cleanup', '_supervise_archive_followup', '_supervise_staging_reap']


@pytest.mark.asyncio
async def test_residual_staging_reap_skips_followers_and_retries(monkeypatch):
    from utils.batch_pipeline import serving

    stop = asyncio.Event()
    service = Serving(MemoryStore(), reap_staging=Mock(side_effect=[TimeoutError(), None]))
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: service)
    lease = Mock()
    lease.acquire.side_effect = [False, True, True]
    monkeypatch.setattr(serving, 'LeaderLease', Mock(return_value=lease))

    async def tick(*_):
        if lease.acquire.call_count == 3:
            stop.set()

    monkeypatch.setattr(serving, 'wait_for_event', tick)
    await asyncio.wait_for(serving._supervise_staging_reap(stop), timeout=5)
    serving.LeaderLease.assert_called_once_with(service.store, serving.STAGING_REAP, ttl_seconds=60)
    assert service.reap_staging.call_count == 2
    assert service.reap_staging.call_args.args[0] is service.store


@pytest.mark.asyncio
async def test_serving_on_starts_every_loop_regardless_of_residual_switch(monkeypatch):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RESIDUAL_LOOPS_WHEN_SERVING_OFF', 'true')
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'off')
    started = _record_loops(monkeypatch, serving)
    reconciled = asyncio.Event()

    async def reconcile_async(**_kwargs):
        reconciled.set()

    service = SimpleNamespace(store=Mock(), metrics=None, reconcile_async=reconcile_async, dispatch_recovery=Mock())
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: service)
    drain_recordings = AsyncMock(return_value=False)
    monkeypatch.setattr(serving, 'drain_recordings', drain_recordings)
    monkeypatch.setattr(serving, 'recovery_dispatch_interval_seconds', lambda: 0)
    runtime = serving.start_serving_from_env()
    try:
        await asyncio.wait_for(reconciled.wait(), timeout=5)
        for _ in range(500):
            if drain_recordings.await_count:
                break
            await asyncio.sleep(0.01)
    finally:
        await serving.stop_serving(runtime)
    assert drain_recordings.await_args.kwargs['python_admission'] is True
    assert sorted(started) == sorted(
        [
            '_supervise_allowance_holds',
            '_supervise_held_dead_letters',
            '_supervise_artifact_cleanup',
            '_supervise_archive_followup',
            '_supervise_fresh_guard',
            '_supervise_backlog_heartbeat',
        ]
    )


@pytest.mark.asyncio
async def test_serving_outbox_recovers_without_legacy_projection_discovery(monkeypatch):
    from utils.batch_pipeline import serving
    from utils.batch_pipeline.projection_drain import recurring_sweep_active

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_SERVING_PROJECTION_SWEEP', 'off')
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'on')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    started = asyncio.Event()
    reconciled = asyncio.Event()

    async def run_outbox(stop):
        assert not recurring_sweep_active()
        started.set()
        await stop.wait()

    reconcile = AsyncMock(side_effect=lambda **_: reconciled.set())
    service = SimpleNamespace(
        store=MemoryStore(),
        outbox=SimpleNamespace(run=run_outbox),
        reconcile_async=reconcile,
        sweep_held_dead_letters=Mock(),
    )
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: service)
    monkeypatch.setattr(serving, 'drain_recordings', AsyncMock(return_value=False))
    monkeypatch.setattr(serving, 'recovery_dispatch_interval_seconds', lambda: 0)
    monkeypatch.setattr(serving, '_supervise_fresh_guard', AsyncMock())
    monkeypatch.setattr(serving, '_supervise_backlog_heartbeat', AsyncMock())
    runtime = serving.start_serving_from_env()
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        await asyncio.wait_for(reconciled.wait(), timeout=5)
    finally:
        await serving.stop_serving(runtime)
    reconcile.assert_awaited_once()


def test_privacy_fenced_held_owner_is_not_retried_on_next_reconcile(monkeypatch, caplog):
    service = Serving(MemoryStore())
    service.merge.held_owners.add('synthetic-owner')
    drain = Mock(side_effect=BatchPrivacyBlocked('synthetic-private-detail'))
    monkeypatch.setattr(service, 'drain_owner_in_maintenance', drain)
    monkeypatch.setattr(service, '_leads', lambda *args, **kwargs: False)
    with caplog.at_level(logging.INFO):
        service.reconcile()
        service.reconcile()
    drain.assert_called_once_with('synthetic-owner')
    assert not service.merge.held_owners
    assert 'outcome=privacy_fenced reason=unknown' in caplog.text
    assert 'synthetic-owner' not in caplog.text and 'synthetic-private-detail' not in caplog.text


def test_rollback_reconcile_runs_cleanup_and_projection_without_cohort_check(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    cleanup, projector = Mock(), Mock()
    store = MemoryStore()
    Serving(store, cleanup=cleanup, projector=projector).reconcile()
    cleanup.assert_called_once()
    assert cleanup.call_args.args[0] is store
    projector.sweep.assert_called_once()


def test_storage_cleanup_failure_does_not_stop_projection_or_lease_recovery():
    from unittest.mock import Mock

    projector = Mock()
    cleanup = Mock(side_effect=TimeoutError('synthetic storage unavailable'))
    Serving(MemoryStore(), projector=projector, cleanup=cleanup).reconcile()
    projector.sweep.assert_called_once()


def test_authorize_http_returns_before_worker_timeout_with_blocked_reservation(api, monkeypatch):
    client, store = api
    row = store.rows['jobs', 'synthetic']
    row['requires_compute_admission'] = True
    row['projection_binding'] = {'job_id': 'bp_job', 'content_id': 'content'}
    store.rows['intakes', 'bp_job'] = {'total_audio_seconds': 30}
    (lease,) = Scheduler(store).pull(time.time())
    release, finished = threading.Event(), threading.Event()

    def blocked(*args):
        try:
            release.wait(6)
            return SimpleNamespace(allowed=True)
        finally:
            finished.set()

    monkeypatch.setattr(admission, 'cap_dispatch_enabled', lambda *args: False)
    monkeypatch.setattr(admission, 'reserve_backfill_speech', blocked)
    started = time.monotonic()
    try:
        response = client.post(
            '/v2/batch-pipeline/authorize-compute',
            json={'stage': 'dev', 'leases': [{'segment_id': 'synthetic', 'token': lease.token}]},
        )
        assert time.monotonic() - started < 4.8
        assert response.status_code == 200
        assert response.json() == {'allowed': [], 'retry_after': {'synthetic': 30}, 'held_reason': {}}
    finally:
        release.set()
        assert finished.wait(2)
    assert 'compute_admission_token' not in store.rows['jobs', 'synthetic']


@pytest.mark.asyncio
async def test_production_pump_lazily_composes_rpc_authorization_and_completes(api, monkeypatch):
    """The exact default Pump path used by B's runtime calls the backend seal."""
    import json
    import io
    from types import SimpleNamespace
    from utils.batch_pipeline import pump as pump_module, admission
    from utils.batch_pipeline.compute_client import ComputeClient
    from utils.batch_pipeline.contracts import WorkResult
    from unittest.mock import Mock

    client, store = api
    row = store.rows['jobs', 'synthetic']
    row['requires_compute_admission'] = True
    row['projection_binding'] = {'job_id': 'bp_job', 'content_id': 'content'}
    store.rows['intakes', 'bp_job'] = {'total_audio_seconds': 30}
    monkeypatch.setattr(admission, 'reserve_backfill_speech', Mock(return_value=SimpleNamespace(allowed=True)))
    calls = []
    budgets = []
    deadline = admission.deadline_seconds
    monkeypatch.setattr(admission, 'deadline_seconds', lambda value: budgets.append(value) or deadline(value))

    def send(request, timeout):
        calls.append(request.full_url)
        headers = {'X-Omi-Admission-Seconds': request.get_header('X-omi-admission-seconds')}
        response = client.post('/v2/batch-pipeline/authorize-compute', json=json.loads(request.data), headers=headers)
        assert response.status_code == 200
        return io.BytesIO(response.content)

    transport = ComputeClient('https://synthetic.invalid', 'audience', 'dev', token=lambda: 'service-token', send=send)
    monkeypatch.setattr(pump_module, 'compute_client_from_env', lambda: transport)

    class Worker:
        calls = 0

        def process_batch(self, items):
            self.calls += 1
            return [WorkResult(item.segment_id, 'gs://synthetic/authorized-result') for item in items]

    worker = Worker()
    pump = pump_module.Pump(Scheduler(store), worker, capacity=lambda: PoolCapacity(time.time(), 1))
    assert await pump.run_once() == 1
    assert worker.calls == 1 and len(calls) == 1
    # The worker's advertised deadline reaches the server's clamp.
    assert budgets == ['8.0'] and deadline(budgets[0]) == 8.0
    assert store.rows['jobs', 'synthetic']['state'] == 'committed'
    assert store.rows['jobs', 'synthetic']['compute_admission_token'] == store.rows['jobs', 'synthetic']['token']


@pytest.mark.asyncio
@pytest.mark.parametrize('payload', [{}, {'key': None, 'task_token': 'token'}, {'key': 'key', 'task_token': 1}])
async def test_enrichment_binding_is_validated_before_adapter_or_io(monkeypatch, payload):
    from unittest.mock import Mock

    adapter = Mock(side_effect=AssertionError('invalid request reached adapter'))
    monkeypatch.setattr(enrichment_adapter, 'run_enrichment', adapter)
    assert (await enrichment_adapter.enrichment_response(payload)).status_code == 400
    adapter.assert_not_called()


@pytest.mark.asyncio
async def test_landed_reprocess_runtime_fence_precedes_adapter(monkeypatch):
    from unittest.mock import Mock
    from utils.sync import reprocess

    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: False)
    adapter = Mock(side_effect=AssertionError('foreign runtime reached data'))
    monkeypatch.setattr(enrichment_adapter, 'run_enrichment', adapter)
    response = await enrichment_adapter.enrichment_response(
        {'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}
    )
    assert response.status_code == 200 and b'foreign_runtime' in response.body
    adapter.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('namespace', ['batch_pipeline_dev', 'arbitrary_namespace'])
async def test_dev_reprocess_is_foreign_runtime_for_any_namespace(monkeypatch, namespace):
    from unittest.mock import Mock

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_NAMESPACE', namespace)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    adapter = Mock(side_effect=AssertionError('dev runtime must not reach reprocess data'))
    monkeypatch.setattr(enrichment_adapter, 'run_enrichment', adapter)

    response = await enrichment_adapter.enrichment_response(
        {'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}
    )

    assert response.status_code == 200 and b'foreign_runtime' in response.body
    adapter.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('status,code', [('busy', 200), ('completed', 200)])
async def test_landed_reprocess_response_preserves_status_and_logs_busy_without_ids(monkeypatch, caplog, status, code):
    from unittest.mock import Mock
    from utils.sync import reprocess

    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)

    async def run(executor, func, *args):
        assert executor is enrichment_adapter.postprocess_executor
        return func(*args)

    monkeypatch.setattr(enrichment_adapter, 'run_blocking', run)
    monkeypatch.setattr(enrichment_adapter, 'run_enrichment', Mock(return_value=status))
    caplog.set_level(logging.INFO, logger=enrichment_adapter.__name__)
    response = await enrichment_adapter.enrichment_response(
        {'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}
    )
    assert response.status_code == code
    assert json.loads(response.body) == {'status': status}
    if status == 'busy':
        messages = [record.getMessage() for record in caplog.records if record.levelno == logging.INFO]
        assert messages == ['event=batch_enrichment_sync_reprocess outcome=busy']


@pytest.mark.asyncio
async def test_summary_runs_while_transcription_executor_is_full(monkeypatch):
    from utils.sync import reprocess

    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setattr(enrichment_adapter, 'run_enrichment', lambda *_: 'processed')
    release = threading.Event()
    # Run the real adapter and executors; a route-level mock hides this wait.
    with ThreadPoolExecutor(max_workers=1) as transcription:
        transcription.submit(release.wait)
        try:
            monkeypatch.setattr('utils.executors.sync_executor', transcription)
            response = await asyncio.wait_for(
                enrichment_adapter.enrichment_response(
                    {'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}
                ),
                timeout=2,
            )
            assert response.status_code == 200
            assert json.loads(response.body) == {'status': 'processed'}
        finally:
            release.set()


def test_historical_dead_redrive_is_authenticated_stage_bound_and_idempotent(api, monkeypatch):
    client, store = api
    Scheduler(store).pull(time.time())
    store.rows['jobs', 'synthetic'].update(state='dead', token='', lease_until=0)
    path = '/v2/batch-pipeline/redrive-dead'
    assert client.post(path, json={'stage': 'prod', 'segment_id': 'synthetic'}).status_code == 409
    assert client.post(path, json={'stage': 'dev', 'segment_id': 'synthetic'}).json() == {'accepted': True}
    assert client.post(path, json={'stage': 'dev', 'segment_id': 'synthetic'}).json() == {'accepted': False}
    assert store.rows['jobs', 'synthetic']['merge_pending']
    app = FastAPI()
    app.include_router(module.router)
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_AUDIENCE', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', raising=False)
    assert TestClient(app).post(path, json={'stage': 'dev', 'segment_id': 'synthetic'}).status_code == 403


def test_held_partial_scan_runs_on_a_slow_cadence_behind_its_kill_switch(monkeypatch):
    projector = Mock()
    service = Serving(MemoryStore(), projector=projector)
    service.reconcile()
    service.reconcile()
    projector.sweep_held.assert_called_once()
    service.held_partial_due = 0.0
    monkeypatch.setenv('BATCH_PIPELINE_HELD_PARTIAL_ENABLED', 'false')
    service.reconcile()
    projector.sweep_held.assert_called_once()
    monkeypatch.delenv('BATCH_PIPELINE_HELD_PARTIAL_ENABLED')
    projector.sweep_held.side_effect = TimeoutError('synthetic held scan failure')
    service.reconcile()
    # A failed scan never stops lease recovery or the projection sweep.
    assert projector.sweep_held.call_count == 2 and projector.sweep.call_count == 4
    # Projectors without the scan (the pipeline simulator's model) are skipped.
    Serving(MemoryStore(), projector=SimpleNamespace(sweep=lambda: None)).reconcile()


def test_budget_stopped_held_pass_resumes_next_tick_and_carries_its_bounds(monkeypatch):
    from utils.batch_pipeline import serving as serving_module

    clock = {'monotonic': 10_000.0}
    monkeypatch.setattr(
        serving_module, 'time', SimpleNamespace(monotonic=lambda: clock['monotonic'], time=lambda: 1_000_000.0)
    )
    results = [
        {'partial': 0, 'waiting': 32, 'error': 0, 'units': 32, 'more': 1},
        {'partial': 3, 'waiting': 2, 'error': 0, 'units': 5, 'more': 0},
    ]
    projector = Mock()
    projector.sweep_held = Mock(side_effect=results)
    service = Serving(MemoryStore(), projector=projector)
    service.reconcile()
    call = projector.sweep_held.call_args
    assert call.kwargs['deadline'] - clock['monotonic'] == serving_module.HELD_PARTIAL_TICK_SECONDS
    assert call.kwargs['max_pages'] == (
        serving_module.HELD_PARTIAL_READS_PER_HOUR // (32 * serving_module.HELD_PARTIAL_READS_PER_UNIT)
    )
    # A pass stopped mid-backlog does not wait out the interval.
    assert service.held_partial_due == clock['monotonic']
    clock['monotonic'] += 1
    service.reconcile()
    assert projector.sweep_held.call_count == 2
    # A short page ends the pass and re-arms the slow interval.
    assert service.held_partial_due == clock['monotonic'] + serving_module.HELD_PARTIAL_INTERVAL_SECONDS
    assert service.held_partial_reads == [
        (10_000.0, 32 * serving_module.HELD_PARTIAL_READS_PER_UNIT),
        (10_001.0, 5 * serving_module.HELD_PARTIAL_READS_PER_UNIT),
    ]


def test_held_partial_kill_switch_stops_even_a_resuming_pass(monkeypatch):
    projector = Mock()
    projector.sweep_held = Mock(return_value={'partial': 0, 'waiting': 4, 'error': 0, 'units': 4, 'more': 1})
    service = Serving(MemoryStore(), projector=projector)
    service.reconcile()
    assert projector.sweep_held.call_count == 1 and service.held_partial_due <= time.monotonic()
    monkeypatch.setenv('BATCH_PIPELINE_HELD_PARTIAL_ENABLED', 'false')
    service.reconcile()
    assert projector.sweep_held.call_count == 1


def test_held_partial_governor_charges_the_sweeps_exact_reads(monkeypatch):
    from utils.batch_pipeline import serving as serving_module

    clock = {'monotonic': 20_000.0}
    monkeypatch.setattr(
        serving_module, 'time', SimpleNamespace(monotonic=lambda: clock['monotonic'], time=lambda: 1_000_000.0)
    )
    projector = Mock()
    projector.sweep_held = Mock(
        return_value={'partial': 2, 'waiting': 0, 'error': 0, 'units': 32, 'reads': 500, 'more': 0}
    )
    service = Serving(MemoryStore(), projector=projector)
    service.reconcile()
    # A sweep that reports its own reads (sibling-heavy uploads cost more than
    # the per-unit estimate) is charged exactly what it reported.
    assert projector.sweep_held.call_count == 1
    assert service.held_partial_reads == [(20_000.0, 500)]


@pytest.mark.parametrize('one_page_left', [False, True])
def test_held_partial_read_governor_defers_the_sweep_until_the_window_refills(monkeypatch, one_page_left):
    from utils.batch_pipeline import serving as serving_module

    clock = {'monotonic': 50_000.0}
    monkeypatch.setattr(
        serving_module, 'time', SimpleNamespace(monotonic=lambda: clock['monotonic'], time=lambda: 1_000_000.0)
    )
    projector = Mock()
    projector.sweep_held = Mock(return_value={'partial': 0, 'waiting': 0, 'error': 0, 'units': 0, 'more': 0})
    service = Serving(MemoryStore(), projector=projector)
    page_reads = serving_module.HELD_PARTIAL_PAGE * serving_module.HELD_PARTIAL_READS_PER_UNIT
    spent = serving_module.HELD_PARTIAL_READS_PER_HOUR - (page_reads if one_page_left else 0)
    service.held_partial_reads = [(clock['monotonic'], spent)]
    service.reconcile()
    service.reconcile()
    # Admission reserves room for the checkpoint reads before starting a page.
    assert projector.sweep_held.call_count == 0 and service.held_partial_due == clock['monotonic']
    clock['monotonic'] += serving_module.HELD_PARTIAL_WINDOW_SECONDS
    service.reconcile()
    assert projector.sweep_held.call_count == 1


def _held_partial_clock(monkeypatch, started=10_000.0):
    from utils.batch_pipeline import serving as serving_module

    clock = {'monotonic': started}
    monkeypatch.setattr(
        serving_module, 'time', SimpleNamespace(monotonic=lambda: clock['monotonic'], time=lambda: 1_000_000.0)
    )
    return serving_module, clock


def _held_partial_lines(caplog):
    return [record.getMessage() for record in caplog.records if 'batch_held_partial' in record.getMessage()]


def test_held_partial_segment_lines_sum_into_one_pass_line_on_wrap(monkeypatch, caplog):
    serving_module, clock = _held_partial_clock(monkeypatch)
    results = [
        {'pages': 3, 'units': 96, 'partial': 1, 'waiting': 94, 'error': 1, 'reads': 480, 'more': 1},
        {'pages': 2, 'units': 37, 'partial': 2, 'waiting': 35, 'error': 0, 'reads': 190, 'more': 0},
    ]

    def sweep(**_):
        clock['monotonic'] += 5.0
        return results.pop(0)

    projector = Mock()
    projector.sweep_held = Mock(side_effect=sweep)
    service = Serving(MemoryStore(), projector=projector)
    caplog.set_level(logging.INFO, logger=serving_module.__name__)
    service.reconcile()
    clock['monotonic'] += 1.0
    service.reconcile()
    budget = serving_module.HELD_PARTIAL_READS_PER_HOUR // (
        serving_module.HELD_PARTIAL_PAGE * serving_module.HELD_PARTIAL_READS_PER_UNIT
    )
    resumed_budget = (serving_module.HELD_PARTIAL_READS_PER_HOUR - 480) // (
        serving_module.HELD_PARTIAL_PAGE * serving_module.HELD_PARTIAL_READS_PER_UNIT
    )
    # Two budget-resumed segments, one summed pass line when the scan wraps.
    assert _held_partial_lines(caplog) == [
        f'event=batch_held_partial action=segment pages=3 units=96 partial=1 waiting=94 error=1 reads=480 more=1 '
        f'elapsed_ms=5000 budget_pages={budget}',
        f'event=batch_held_partial action=segment pages=2 units=37 partial=2 waiting=35 error=0 reads=190 more=0 '
        f'elapsed_ms=5000 budget_pages={resumed_budget}',
        'event=batch_held_partial action=pass outcome=completed segments=2 pages=5 units=133 partial=3 waiting=129 '
        'error=1 reads=670 pass_seconds=11.0',
    ]


def test_held_partial_logs_unconfirmed_wrap_separately(monkeypatch, caplog):
    serving_module, _ = _held_partial_clock(monkeypatch)
    projector = Mock()
    projector.sweep_held.return_value = {'pages': 1, 'more': 0, 'wrap_unconfirmed': 1}
    service = Serving(MemoryStore(), projector=projector)
    caplog.set_level(logging.INFO, logger=serving_module.__name__)

    service.reconcile()

    assert _held_partial_lines(caplog)[-1].startswith('event=batch_held_partial action=pass outcome=cursor_unconfirmed')


def test_held_partial_governor_deferred_tick_logs_nothing_and_keeps_the_pass(monkeypatch, caplog):
    serving_module, clock = _held_partial_clock(monkeypatch)
    results = [
        {'pages': 4, 'units': 128, 'partial': 0, 'waiting': 128, 'error': 0, 'reads': 512, 'more': 1},
        {'pages': 1, 'units': 2, 'partial': 0, 'waiting': 2, 'error': 0, 'reads': 2, 'more': 0},
    ]
    projector = Mock()
    projector.sweep_held = Mock(side_effect=lambda **_: results.pop(0))
    service = Serving(MemoryStore(), projector=projector)
    caplog.set_level(logging.INFO, logger=serving_module.__name__)
    service.reconcile()
    budget = serving_module.HELD_PARTIAL_READS_PER_HOUR // (
        serving_module.HELD_PARTIAL_PAGE * serving_module.HELD_PARTIAL_READS_PER_UNIT
    )
    # The hourly read governor is spent: the next tick defers with no sweep call
    # and no new line, and the in-flight pass is not reset by it.
    service.held_partial_reads.append((clock['monotonic'], serving_module.HELD_PARTIAL_READS_PER_HOUR))
    service.reconcile()
    assert projector.sweep_held.call_count == 1
    assert _held_partial_lines(caplog) == [
        f'event=batch_held_partial action=segment pages=4 units=128 partial=0 waiting=128 error=0 reads=512 more=1 '
        f'elapsed_ms=0 budget_pages={budget}',
    ]
    # The window refills and the pass resumes where it stopped: the pass line
    # spans the deferred gap instead of restarting at the resumed segment.
    clock['monotonic'] += serving_module.HELD_PARTIAL_WINDOW_SECONDS
    service.reconcile()
    assert _held_partial_lines(caplog) == [
        f'event=batch_held_partial action=segment pages=4 units=128 partial=0 waiting=128 error=0 reads=512 more=1 '
        f'elapsed_ms=0 budget_pages={budget}',
        f'event=batch_held_partial action=segment pages=1 units=2 partial=0 waiting=2 error=0 reads=2 more=0 '
        f'elapsed_ms=0 budget_pages={budget}',
        'event=batch_held_partial action=pass outcome=completed segments=2 pages=5 units=130 partial=0 waiting=130 '
        f'error=0 reads=514 pass_seconds={serving_module.HELD_PARTIAL_WINDOW_SECONDS:.1f}',
    ]


def test_single_page_held_pass_logs_one_segment_and_one_pass_line(monkeypatch, caplog):
    serving_module, _ = _held_partial_clock(monkeypatch)
    projector = Mock()
    projector.sweep_held = Mock(
        return_value={'pages': 1, 'units': 7, 'partial': 1, 'waiting': 6, 'error': 0, 'reads': 40, 'more': 0}
    )
    service = Serving(MemoryStore(), projector=projector)
    caplog.set_level(logging.INFO, logger=serving_module.__name__)
    service.reconcile()
    budget = serving_module.HELD_PARTIAL_READS_PER_HOUR // (
        serving_module.HELD_PARTIAL_PAGE * serving_module.HELD_PARTIAL_READS_PER_UNIT
    )
    assert _held_partial_lines(caplog) == [
        f'event=batch_held_partial action=segment pages=1 units=7 partial=1 waiting=6 error=0 reads=40 more=0 '
        f'elapsed_ms=0 budget_pages={budget}',
        'event=batch_held_partial action=pass outcome=completed segments=1 pages=1 units=7 partial=1 waiting=6 '
        'error=0 reads=40 pass_seconds=0.0',
    ]


def test_held_partial_log_lines_carry_only_counts_never_ids(monkeypatch, caplog):
    import re

    serving_module, clock = _held_partial_clock(monkeypatch)
    steps = [
        {'pages': 2, 'units': 64, 'partial': 1, 'waiting': 63, 'error': 0, 'reads': 320, 'more': 1},
        TimeoutError('owner uid12345 content cid9876 segment seg0001'),
        {'pages': 1, 'units': 1, 'partial': 0, 'waiting': 1, 'error': 0, 'reads': 16, 'more': 0},
    ]
    projector = Mock()
    projector.sweep_held = Mock(side_effect=steps)
    service = Serving(MemoryStore(), projector=projector)
    caplog.set_level(logging.INFO, logger=serving_module.__name__)
    service.reconcile()
    clock['monotonic'] += 1.0
    # A failed sweep keeps the existing error line and does not reset the pass;
    # it waits out the interval before the pass can resume.
    service.reconcile()
    clock['monotonic'] += 400.0
    service.reconcile()
    messages = _held_partial_lines(caplog)
    shapes = [
        r'event=batch_held_partial action=segment pages=\d+ units=\d+ partial=\d+ waiting=\d+ error=\d+ reads=\d+ '
        r'more=[01] elapsed_ms=\d+ budget_pages=\d+',
        r'event=batch_held_partial action=pass outcome=completed segments=\d+ pages=\d+ units=\d+ partial=\d+ '
        r'waiting=\d+ error=\d+ reads=\d+ pass_seconds=\d+\.\d',
        r'event=batch_held_partial action=sweep outcome=retry exception_type=\w+',
    ]
    assert messages
    for message in messages:
        assert any(re.fullmatch(shape, message) for shape in shapes), message
    joined = ' '.join(messages)
    for token in ('uid12345', 'cid9876', 'seg0001'):
        assert token not in joined
    # The failed sweep's segment is not lost either: the pass closed two
    # segments after it started, not one.
    assert messages[-1] == (
        'event=batch_held_partial action=pass outcome=completed segments=2 pages=3 units=65 partial=1 waiting=64 '
        'error=0 reads=336 pass_seconds=401.0'
    )


def test_recovery_is_scheduled_inside_service_but_metrics_reconcile_does_not_dispatch(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setenv('BATCH_PIPELINE_INLINE_QUARANTINE_SWEEP_ENABLED', 'false')
    recovery = Mock()
    service = Serving(MemoryStore(), recovery=recovery)
    service.reconcile()
    recovery.sweep.assert_not_called()
    service.reconcile(recover_quarantine=True)
    recovery.sweep.assert_called_once()


def test_reconcile_entry_point_requires_existing_worker_oidc(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_AUDIENCE', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', raising=False)
    app = FastAPI()
    app.include_router(module.router)
    response = TestClient(app).post('/v2/batch-pipeline/reconcile', json={'stage': 'dev'})
    assert response.status_code == 403


@pytest.mark.parametrize('enabled', [False, True])
def test_reconcile_and_metrics_routes_share_flagged_async_coordinator(api, monkeypatch, enabled):
    from unittest.mock import Mock, AsyncMock

    client, _ = api
    monkeypatch.setenv('BATCH_PIPELINE_ASYNC_PROJECTION_ENABLED', str(enabled).lower())
    service = module.serving_for_stage('dev')
    service.projector = Mock(has_async_followups=enabled)
    service.projector.start_followups = AsyncMock()
    service.recovery = Mock()
    response = client.post('/v2/batch-pipeline/reconcile', json={'stage': 'dev'})
    assert response.status_code == 200 and response.json() == {'status': 'reconciled'}
    assert client.get('/v2/batch-pipeline/metrics').status_code == 200
    assert service.projector.sweep.call_count == 2
    assert service.projector.start_followups.await_count == (2 if enabled else 0)
    service.recovery.sweep.assert_called_once()


def test_read_only_metrics_serves_fresh_gauges_while_drain_is_blocked(api, monkeypatch):
    client, store = api
    monkeypatch.setenv('BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    entered, release = threading.Event(), threading.Event()

    def blocked_enrichment():
        entered.set()
        assert release.wait(5)

    enrichment = Mock(side_effect=blocked_enrichment)
    gauges = QueueMetrics(registry=CollectorRegistry())
    service = Serving(store, metrics=gauges, enrichment_sweep=enrichment)
    monkeypatch.setattr(module, 'serving_for_stage', lambda stage: service)
    initial = deepcopy(store.rows)
    drain = threading.Thread(target=service.reconcile)
    drain.start()
    try:
        assert entered.wait(2)
        response = client.get('/v2/batch-pipeline/metrics')
        assert response.status_code == 200
        assert gauges.refreshed_at.labels(*gauges.scope)._value.get() > 0
        assert gauges.ready_age.labels('fresh', *gauges.scope)._value.get() >= 0
        assert enrichment.call_count == 1
        assert store.rows == initial
    finally:
        release.set()
        drain.join(timeout=2)
    assert not drain.is_alive()


@pytest.mark.parametrize('scrape_flag,serving_flag', [(None, 'true'), ('true', 'false')])
def test_metrics_retains_legacy_drain_until_both_controls_are_on(api, monkeypatch, scrape_flag, serving_flag):
    client, store = api
    monkeypatch.delenv('BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED', raising=False)
    if scrape_flag is not None:
        monkeypatch.setenv('BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED', scrape_flag)
    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', serving_flag)
    from unittest.mock import AsyncMock

    service = Mock(store=store)
    service.reconcile_async = AsyncMock()
    monkeypatch.setattr(module, 'serving_for_stage', lambda stage: service)
    assert client.get('/v2/batch-pipeline/metrics').status_code == 200
    service.reconcile_async.assert_awaited_once_with(periodic=True, run_held_expiry=False)
    service.metrics.refresh.assert_not_called()


def test_repeated_legacy_metrics_uses_separate_lease_from_held_expiry_supervisor(api, monkeypatch):
    client, store = api
    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_READ_ONLY_METRICS_ENABLED', 'false')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')

    cleanup = Mock()
    enrichment = Mock()
    fallback = Serving(
        store,
        cleanup=cleanup,
        enrichment_sweep=enrichment,
        leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60, holder='legacy-metrics'),
        legacy_metrics_leader=LeaderLease(store, SERVING_LEGACY_METRICS, ttl_seconds=60, holder='legacy-metrics'),
    )
    monkeypatch.setattr(module, 'serving_for_stage', lambda stage: fallback)

    for _ in range(4):
        assert client.get('/v2/batch-pipeline/metrics').status_code == 200

    assert store.rows['leases', SERVING_LEGACY_METRICS]['holder'] == 'legacy-metrics'
    assert ('leases', SERVING_MAINTENANCE) not in store.rows
    assert cleanup.call_count == 4
    assert enrichment.call_count == 4

    supervisor = Serving(
        store,
        leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60, holder='serving-supervisor'),
    )
    supervisor.held_dead_letter.tick = Mock()
    supervisor.sweep_held_dead_letters(periodic=True)

    assert store.rows['leases', SERVING_MAINTENANCE]['holder'] == 'serving-supervisor'
    supervisor.held_dead_letter.tick.assert_called_once()


def test_explicit_reconcile_that_skips_held_expiry_uses_separate_lease():
    store = MemoryStore()
    metrics = SimpleNamespace(fresh_guard=Mock(), delivered_share=Mock(), refresh=Mock())
    cleanup, enrichment = Mock(), Mock()
    service = Serving(
        store,
        metrics=metrics,
        cleanup=cleanup,
        enrichment_sweep=enrichment,
        leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60, holder='expiry-supervisor'),
        legacy_metrics_leader=LeaderLease(store, SERVING_LEGACY_METRICS, ttl_seconds=60, holder='request'),
    )
    service.held_dead_letter.tick = Mock()

    service.reconcile(run_held_expiry=False)

    assert store.rows['leases', SERVING_LEGACY_METRICS]['holder'] == 'request'
    assert ('leases', SERVING_MAINTENANCE) not in store.rows
    cleanup.assert_called_once()
    enrichment.assert_called_once()
    service.held_dead_letter.tick.assert_not_called()

    supervisor = Serving(
        store,
        leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60, holder='expiry-supervisor'),
    )
    supervisor.held_dead_letter.tick = Mock()
    supervisor.sweep_held_dead_letters(periodic=True)
    assert store.rows['leases', SERVING_MAINTENANCE]['holder'] == 'expiry-supervisor'
    supervisor.held_dead_letter.tick.assert_called_once()


def test_serving_loop_and_fresh_guard_share_the_skipped_expiry_lease():
    store = MemoryStore()

    def instance(holder):
        return Serving(
            store,
            metrics=SimpleNamespace(fresh_guard=Mock(), delivered_share=Mock(), refresh=Mock()),
            leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60, holder=holder),
            legacy_metrics_leader=LeaderLease(store, SERVING_LEGACY_METRICS, ttl_seconds=60, holder=holder),
        )

    serving_instance, guard_follower = instance('serving'), instance('guard-follower')

    serving_instance.reconcile(periodic=True, run_held_expiry=False)

    assert store.rows['leases', SERVING_LEGACY_METRICS]['holder'] == 'serving'
    assert ('leases', SERVING_MAINTENANCE) not in store.rows
    assert not guard_follower.refresh_serving_fresh_guard()
    guard_follower.metrics.fresh_guard.deactivate.assert_called_once()
    assert ('leases', SERVING_MAINTENANCE) not in store.rows


@pytest.mark.asyncio
async def test_recovery_request_awaits_paid_intent_before_response_and_projection(api, monkeypatch, caplog):
    from routers import batch_pipeline as routes

    _, store = api
    caplog.set_level(logging.INFO, logger=routes.__name__)
    service = routes.serving_for_stage('dev')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on')
    events = []

    async def recover(segment, owner):
        events.append('recognition')
        return 'recovered'

    async def reconcile(**kwargs):
        events.append(('owner_reconcile', kwargs['owner_only']))

    service.recovery = Mock()
    from unittest.mock import AsyncMock

    service.recovery.recover_async = AsyncMock(side_effect=recover)
    service.reconcile_async = AsyncMock(side_effect=reconcile)
    result = await routes.recover_quarantine(
        routes.RedriveRequest(stage='dev', segment_id='synthetic'), SimpleNamespace(headers={})
    )
    assert result == {'status': 'recovered'}
    assert events == ['recognition', ('owner_reconcile', True)]
    service.reconcile_async.assert_awaited_once_with(
        owner_id=store.rows['jobs', 'synthetic']['owner_id'],
        recovered='synthetic',
        owner_only=True,
        run_held_expiry=False,
    )
    assert service.recovery.recover_async.await_args.args == ('synthetic', store.rows['jobs', 'synthetic']['owner_id'])
    service.recovery.recover.assert_not_called()
    stages = [record.getMessage() for record in caplog.records if 'event=batch_recovery_stage ' in record.getMessage()]
    assert len(stages) == 2
    assert stages[0].startswith('event=batch_recovery_stage stage=recognition duration_seconds=')
    assert stages[1].startswith('event=batch_recovery_stage stage=post_recovery duration_seconds=')
    assert all('synthetic' not in line and store.rows['jobs', 'synthetic']['owner_id'] not in line for line in stages)


@pytest.mark.asyncio
async def test_recovery_request_disables_held_expiry_when_owner_only_falls_back_to_global_maintenance(api, monkeypatch):
    from routers import batch_pipeline as routes
    from utils.batch_pipeline import serving

    _, store = api
    service = routes.serving_for_stage('dev')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_MODE', 'on')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_OWNER_ONLY_ENABLED', 'false')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    service.recovery = Mock()
    service.recovery.recover_async = AsyncMock(return_value='recovered')
    service.metrics = SimpleNamespace(fresh_guard=Mock(), delivered_share=Mock(), refresh=Mock())
    service.cleanup = Mock()
    service.enrichment_sweep = Mock()
    service.leader = LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60, holder='expiry-supervisor')
    service.legacy_metrics_leader = LeaderLease(store, SERVING_LEGACY_METRICS, ttl_seconds=60, holder='recovery')
    service.held_dead_letter.tick = Mock()
    monkeypatch.setattr(serving, 'run_blocking', _inline_serving_call)

    result = await routes.recover_quarantine(
        routes.RedriveRequest(stage='dev', segment_id='synthetic'), SimpleNamespace(headers={})
    )

    assert result == {'status': 'recovered'}
    assert store.rows['leases', SERVING_LEGACY_METRICS]['holder'] == 'recovery'
    assert ('leases', SERVING_MAINTENANCE) not in store.rows
    service.cleanup.assert_called_once()
    service.enrichment_sweep.assert_called_once()
    service.held_dead_letter.tick.assert_not_called()
    service.sweep_held_dead_letters(periodic=True)
    assert store.rows['leases', SERVING_MAINTENANCE]['holder'] == 'expiry-supervisor'
    service.held_dead_letter.tick.assert_called_once()


def test_recovery_task_rejects_foreign_stage_and_missing_oidc(api, monkeypatch):
    client, _ = api
    path = '/v2/batch-pipeline/recover-quarantine'
    assert client.post(path, json={'stage': 'prod', 'segment_id': 'synthetic'}).status_code == 409
    monkeypatch.delenv('BATCH_PIPELINE_WORKER_AUDIENCE', raising=False)
    app = FastAPI()
    app.include_router(module.router)
    assert TestClient(app).post(path, json={'stage': 'dev', 'segment_id': 'synthetic'}).status_code == 403


@pytest.mark.parametrize(
    'path,expected', [('/v2/batch-pipeline/recover-quarantine', 'tasks-sa'), ('/v2/batch-pipeline/pull', 'worker-sa')]
)
def test_recovery_invoker_cannot_gain_worker_authority(monkeypatch, path, expected):
    from starlette.requests import Request
    from utils import cloud_tasks

    monkeypatch.setenv('BATCH_PIPELINE_WORKER_AUDIENCE', 'https://worker.run.app')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', 'https://integration.run.app')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', 'worker-sa')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'tasks-sa')
    verify = Mock(return_value=0)
    monkeypatch.setattr(cloud_tasks, 'verify_configured_cloud_tasks_oidc', verify)
    module.verify_worker(Request({'type': 'http', 'path': path, 'headers': []}))
    assert verify.call_args.kwargs['invoker_sa'] == expected
    assert verify.call_args.kwargs['audience'] == (
        'https://integration.run.app' if expected == 'tasks-sa' else 'https://worker.run.app'
    )


@pytest.mark.asyncio
async def test_real_adapter_logs_closed_class_site_without_exception_text(monkeypatch, caplog):
    from utils.sync import reprocess

    adapter = enrichment_adapter
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)

    async def run(*_):
        raise reprocess.FirstSummaryCallbackPending('DO-NOT-LOG synthetic payload')

    monkeypatch.setattr(adapter, 'run_blocking', run)
    caplog.set_level(logging.WARNING, logger=adapter.__name__)
    response = await adapter.enrichment_response({'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32})
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'callback_pending'}
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        'event=batch_enrichment_sync_reprocess outcome=retry retry_class=callback_pending site=run_enrichment '
        'exception_type=FirstSummaryCallbackPending'
    ]


def _retry_count(reason):
    return enrichment_adapter.ENRICHMENT_RETRIES.labels(reason)._value.get()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['callback_pending', 'persistence_fenced', 'fenced_subclass', 'unexpected'])
async def test_expected_enrichment_retries_are_409_and_unexpected_stay_500(monkeypatch, caplog, kind):
    from utils.sync import reprocess

    from utils.enrichment.admission import SyncConversationPersistenceFenced

    class StaleSnapshot(SyncConversationPersistenceFenced):
        pass

    error, code, reason = {
        'callback_pending': (reprocess.FirstSummaryCallbackPending('x'), 409, 'callback_pending'),
        'persistence_fenced': (SyncConversationPersistenceFenced('x'), 409, 'persistence_fenced'),
        'fenced_subclass': (StaleSnapshot('x'), 409, 'persistence_fenced'),
        # Same class name from another module is not a deliberate retry.
        'unexpected': (type('FirstSummaryCallbackPending', (RuntimeError,), {})('x'), 500, 'unexpected'),
    }[kind]
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)

    async def run(*_):
        raise error

    monkeypatch.setattr(enrichment_adapter, 'run_blocking', run)
    before = _retry_count(reason)
    caplog.set_level(logging.WARNING, logger=enrichment_adapter.__name__)
    response = await enrichment_adapter.enrichment_response(
        {'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}
    )
    # Never 429/503: those throttle the whole Cloud Tasks queue.
    assert response.status_code == code
    assert json.loads(response.body)['status'] == 'retry'
    assert _retry_count(reason) == before + 1
    [record] = [record for record in caplog.records if record.name == enrichment_adapter.__name__]
    assert f'retry_class={reason} ' in record.getMessage()
    assert record.levelno == (logging.ERROR if code == 500 else logging.WARNING)


def test_first_summary_callback_pending_from_its_defining_module_is_an_expected_retry():
    # #22431 moved the class to utils.enrichment.outbox; a key on the old module path turned the
    # expected retry back into a fast 500 (the Cloud Tasks stall pattern of 10-18 and 10-19).
    from utils.enrichment.outbox import FirstSummaryCallbackPending
    from utils.sync import reprocess

    assert enrichment_adapter.expected_retry_reason(FirstSummaryCallbackPending('x')) == 'callback_pending'
    assert enrichment_adapter.expected_retry_reason(reprocess.FirstSummaryCallbackPending('x')) == 'callback_pending'


def test_expected_retry_classes_are_defined_where_the_router_matches_them():
    import ast
    from pathlib import Path

    backend = Path(module.__file__).resolve().parents[1]
    for (module_name, class_name), _ in retry_reason.EXPECTED_RETRIES.items():
        tree = ast.parse((backend / (module_name.replace('.', '/') + '.py')).read_text())
        assert class_name in {node.name for node in tree.body if isinstance(node, ast.ClassDef)}


def test_artifact_cleanup_runs_on_one_instance_even_for_explicit_reconcile(monkeypatch):
    """SCA-8001: cleanup's pace is fleet-wide, so its strict lease holds also where maintenance fails open."""
    from utils.batch_pipeline import leader as leader_module
    from utils.batch_pipeline.leader import ARTIFACT_CLEANUP, SERVING_MAINTENANCE, LeaderLease

    # BATCH_PIPELINE_LEADER_LEASE_ENABLED=false: every advisory role leads; the strict cleanup role still elects.
    monkeypatch.setattr(leader_module, 'leader_lease_enabled', lambda: False)
    store = MemoryStore()
    instances = []
    for _ in range(2):
        instance = Serving(
            store,
            projector=Mock(),
            cleanup=Mock(),
            enrichment_sweep=Mock(),
            recovery=Mock(),
            metrics=Mock(),
            leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60),
            cleanup_leader=LeaderLease(store, ARTIFACT_CLEANUP, ttl_seconds=60),
        )
        instance.held_dead_letter.tick = Mock()
        instances.append(instance)
    for instance in instances:
        instance.reconcile(recover_quarantine=True)  # explicit: the advisory maintenance lease is not asked
    first, second = instances
    first.cleanup.assert_called_once()
    second.cleanup.assert_not_called()
    assert first.cleanup.call_args.kwargs['lease'].is_current_holder() is True


def test_periodic_maintenance_runs_on_one_serving_instance_per_lease():
    from utils.batch_pipeline.leader import SERVING_MAINTENANCE, LeaderLease

    store = MemoryStore()
    instances = []
    for _ in range(2):
        instance = Serving(
            store,
            projector=Mock(),
            cleanup=Mock(),
            enrichment_sweep=Mock(),
            recovery=Mock(),
            metrics=Mock(),
            leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60),
        )
        instances.append(instance)
    for instance in instances:
        instance.held_dead_letter.tick = Mock()
        instance.reconcile(recover_quarantine=True, periodic=True)
    leader, follower = instances
    for maintenance in ('cleanup', 'enrichment_sweep'):
        assert getattr(leader, maintenance).call_count == 1
        assert getattr(follower, maintenance).call_count == 0
    leader.recovery.sweep.assert_called_once()
    follower.recovery.sweep.assert_not_called()
    leader.held_dead_letter.tick.assert_called_once()
    follower.held_dead_letter.tick.assert_not_called()
    follower.sweep_held_dead_letters(periodic=True)
    follower.held_dead_letter.tick.assert_not_called()
    # Projection throughput and each instance's own gauges are not leader-gated.
    for instance in instances:
        instance.projector.sweep.assert_called_once()
        instance.metrics.refresh.assert_called_once()
    # Explicit RPC reconcile always runs, lease or not.
    follower.reconcile(recover_quarantine=True)
    follower.recovery.sweep.assert_called_once()
    follower.cleanup.assert_called_once()
    follower.held_dead_letter.tick.assert_called_once()
    leader.reconcile(periodic=True, run_held_expiry=False)
    leader.held_dead_letter.tick.assert_called_once()


def test_recovery_dispatch_tick_runs_only_recovery_on_the_maintenance_leader():
    from utils.batch_pipeline.leader import SERVING_MAINTENANCE, LeaderLease

    store = MemoryStore()
    leader, follower = (
        Serving(
            store,
            projector=Mock(),
            cleanup=Mock(),
            recovery=Mock(),
            leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60),
        )
        for _ in range(2)
    )
    leader.recovery.sweep.return_value = {'queued': 1}
    assert leader.dispatch_recovery() == {'queued': 1}
    assert follower.dispatch_recovery() is None
    follower.recovery.sweep.assert_not_called()
    for instance in (leader, follower):
        instance.cleanup.assert_not_called()
        instance.projector.sweep.assert_not_called()
    assert Serving(store).dispatch_recovery() is None  # No recovery configured.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'interval,inline_flag,dispatches,recovers_inline',
    [('1', None, True, True), ('1', 'true', True, True), ('1', 'false', True, False), ('off', 'false', False, True)],
)
async def test_serving_runtime_dispatches_recovery_beside_the_serving_pass(
    monkeypatch, interval, inline_flag, dispatches, recovers_inline
):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', interval)
    if inline_flag is None:
        monkeypatch.delenv('BATCH_PIPELINE_INLINE_QUARANTINE_SWEEP_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_INLINE_QUARANTINE_SWEEP_ENABLED', inline_flag)
    observe = AsyncMock(wraps=serving.observe_stock_pass)
    monkeypatch.setattr(serving, 'observe_stock_pass', observe)
    passes = asyncio.Event()

    async def reconcile_async(**kwargs):
        assert kwargs == {'recover_quarantine': recovers_inline, 'periodic': True, 'run_held_expiry': False}
        passes.set()

    service = SimpleNamespace(
        store=Mock(),
        metrics=None,
        reconcile_async=reconcile_async,
        dispatch_recovery=Mock(),
        sweep_held_dead_letters=Mock(),
    )

    async def drain_recordings(store, **kwargs):
        return None

    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'drain_recordings', drain_recordings)
    runtime = serving.start_serving_from_env()
    await asyncio.wait_for(passes.wait(), timeout=5)
    for _ in range(50):
        if service.dispatch_recovery.called or not dispatches:
            break
        await asyncio.sleep(0.01)
    await serving.stop_serving(runtime)
    observe.assert_awaited_once()
    assert service.dispatch_recovery.called is dispatches
    assert runtime[1].done()


@pytest.mark.asyncio
async def test_serving_expires_held_jobs_while_reconciliation_is_blocked(monkeypatch):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', 'off')
    reconciling, expired, resume = asyncio.Event(), asyncio.Event(), asyncio.Event()
    service = Serving(MemoryStore())

    async def blocked_reconcile(**options):
        assert options['run_held_expiry'] is False
        reconciling.set()
        await resume.wait()

    async def drain_recordings(*args, **kwargs):
        return None

    monkeypatch.setattr(service, 'reconcile_async', blocked_reconcile)
    monkeypatch.setattr(service.held_dead_letter, 'tick', lambda now: expired.set())
    monkeypatch.setattr(serving, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'run_blocking', _inline_serving_call)
    monkeypatch.setattr(serving, 'drain_recordings', drain_recordings)
    runtime = serving.start_serving_from_env()
    try:
        await asyncio.wait_for(reconciling.wait(), timeout=2)
        await asyncio.wait_for(expired.wait(), timeout=2)
    finally:
        resume.set()
        await serving.stop_serving(runtime)
    assert runtime[1].done()


@pytest.mark.asyncio
async def test_held_expiry_supervisor_uses_db_executor_for_lookup_and_sweep(monkeypatch):
    from utils.batch_pipeline import serving

    stop = asyncio.Event()
    calls = []
    service = SimpleNamespace(sweep_held_dead_letters=Mock(side_effect=lambda **_: stop.set()))

    async def run_on(executor, fn, *args, **kwargs):
        calls.append(executor)
        return fn(*args, **kwargs)

    monkeypatch.setattr(serving, 'batch_held_dead_letter_enabled', lambda: True)
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'run_blocking', run_on)

    await serving._supervise_held_dead_letters(stop)

    assert calls == [serving.db_executor, serving.db_executor]
    service.sweep_held_dead_letters.assert_called_once_with(periodic=True)


@pytest.mark.asyncio
async def test_held_expiry_supervisor_skips_lookup_when_disabled(monkeypatch):
    from utils.batch_pipeline import serving

    stop = asyncio.Event()
    lookup = Mock(side_effect=AssertionError('disabled expiry must not construct a service'))
    run_blocking = AsyncMock(side_effect=AssertionError('disabled expiry must not use the DB executor'))

    async def stop_after_poll(awaitable, timeout):
        stop.set()
        return await awaitable

    monkeypatch.setattr(serving, 'batch_held_dead_letter_enabled', lambda: False)
    monkeypatch.setattr(serving, 'serving_for_stage', lookup)
    monkeypatch.setattr(serving, 'run_blocking', run_blocking)
    monkeypatch.setattr(serving.asyncio, 'wait_for', stop_after_poll)

    await serving._supervise_held_dead_letters(stop)

    lookup.assert_not_called()
    run_blocking.assert_not_awaited()


def test_request_paths_leave_held_expiry_to_supervisor(api, monkeypatch):
    client, _ = api
    service = module.serving_for_stage('dev')
    service.metrics = Mock()
    service.reconcile_async = AsyncMock()
    monkeypatch.setattr(module, 'read_only_metrics_enabled', lambda: False)

    response = client.post('/v2/batch-pipeline/reconcile', json={'stage': 'dev'})
    assert response.status_code == 200
    service.reconcile_async.assert_awaited_once_with(recover_quarantine=True, run_held_expiry=False)

    service.reconcile_async.reset_mock()
    response = client.get('/v2/batch-pipeline/metrics')
    assert response.status_code == 200
    service.reconcile_async.assert_awaited_once_with(periodic=True, run_held_expiry=False)


def test_held_expiry_tick_failure_does_not_abort_maintenance(monkeypatch):
    from utils.batch_pipeline import serving

    service = Serving(MemoryStore())
    service.held_dead_letter.tick = Mock(side_effect=RuntimeError('synthetic tick failure'))
    service.projection_held_dead_letter.tick = Mock()
    recover = Mock()
    service.queue = Mock(return_value=SimpleNamespace(recover=recover))
    service.ready_discovery.page = Mock(return_value=None)
    service._drain_ready_page = Mock()
    service.merge.reoffer_marked = Mock()
    monkeypatch.setattr(serving, 'batch_held_dead_letter_enabled', lambda: True)

    assert service.reconcile() == []

    service.held_dead_letter.tick.assert_called_once()
    service.projection_held_dead_letter.tick.assert_called_once()
    recover.assert_called_once()
    service.merge.reoffer_marked.assert_called_once()


@pytest.mark.parametrize('idle', [True, False])
def test_allowance_hold_tick_uses_maintenance_lease_and_full_batch(monkeypatch, idle):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED', 'on' if idle else 'off')
    monkeypatch.setenv('BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED', 'on')
    service = Serving(MemoryStore())
    controller = SimpleNamespace(tick=Mock())
    factory = Mock(return_value=controller)
    service._maintenance_leader = Mock(return_value='maintenance')
    service._leads = Mock(return_value=True)
    monkeypatch.setattr(serving, 'AllowanceHolds', factory)

    assert service.tick_allowance_holds() == controller.tick.return_value
    assert service.tick_allowance_holds() == 0

    # An empty store opens an idle window only while the controller is enabled.
    assert (service.idle_sample_due > 0) is idle
    factory.assert_called_once_with(
        service.store, serving.entitlement, idle_until=service.idle_sample_due, grace=service.allowance_grace.offer
    )
    assert service._maintenance_leader.call_count == 2
    assert service._leads.call_count == 2
    controller.tick.assert_called_once()
    assert controller.tick.call_args.kwargs['owners'] == serving.OWNER_BATCH_SIZE


def test_skipped_expiry_maintenance_runs_allowance_hold_tick():
    service = Serving(MemoryStore())
    service.tick_allowance_holds = Mock()
    service.projection_held_dead_letter.tick = Mock()
    service.queue = Mock(return_value=SimpleNamespace(recover=Mock()))
    service.ready_discovery.page = Mock(return_value=None)
    service._drain_ready_page = Mock()
    service.merge.reoffer_marked = Mock()

    service._maintain(recover_quarantine=False, run_held_expiry=False)

    service.tick_allowance_holds.assert_called_once_with()


def test_serving_maintenance_fails_open_when_lease_store_errors():
    from utils.batch_pipeline.leader import SERVING_MAINTENANCE, LeaderLease

    broken = Mock()
    broken.run.side_effect = RuntimeError('lease store down')
    store = MemoryStore()
    service = Serving(store, cleanup=Mock(), leader=LeaderLease(broken, SERVING_MAINTENANCE, ttl_seconds=60))
    service.reconcile(periodic=True)
    service.cleanup.assert_called_once()


def _sweep_instance(store, lease_store=None):
    from utils.batch_pipeline.leader import SERVING_SWEEP

    projector = Mock(has_async_followups=True, owes_followups=False, owes_drains=False, owes_index=False)
    projector.start_followups = AsyncMock()
    return Serving(
        store, projector=projector, sweep_leader=LeaderLease(lease_store or store, SERVING_SWEEP, ttl_seconds=60)
    )


@pytest.mark.asyncio
async def test_idle_sweep_leader_needs_no_additional_followup_pass(monkeypatch, sweep_runtime):
    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_LEADER_ONLY', 'true')
    leader = _sweep_instance(MemoryStore())
    leader.projector.has_async_followups = False
    await leader.reconcile_async(periodic=True, run_held_expiry=False)
    leader.projector.sweep.assert_called_once()
    leader.projector.start_followups.assert_not_awaited()

    leader.projector.owes_followups = True
    await leader.reconcile_async(periodic=True, run_held_expiry=False)
    leader.projector.start_followups.assert_awaited_once_with(())


def _leader_skips():
    from utils.batch_pipeline.metrics import PROJECTION_STOCK_PASSES

    return PROJECTION_STOCK_PASSES.labels('leader_skip')._value.get()


@pytest.fixture
def sweep_runtime(monkeypatch):
    from utils.batch_pipeline import projection_drain

    monkeypatch.setattr(projection_drain, '_recurring_sweep', 'serving')
    monkeypatch.setattr(projection_drain, '_sweep_lead', True)
    return projection_drain


@pytest.mark.asyncio
@pytest.mark.parametrize('flag', [None, 'true'])
async def test_sweep_leader_only_sweeps_on_the_lease_holder_and_discovers_everywhere(monkeypatch, sweep_runtime, flag):
    if flag is None:  # Ship-on: unset is on.
        monkeypatch.delenv('BATCH_PIPELINE_SWEEP_LEADER_ONLY', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_SWEEP_LEADER_ONLY', flag)
    store = MemoryStore()
    leader, follower = _sweep_instance(store), _sweep_instance(store)
    # A follower never sweeps, so it never learns that async rows wait; it still makes its discovery pass.
    follower.projector.has_async_followups = False
    before = _leader_skips()

    await leader.reconcile_async(periodic=True, run_held_expiry=False)
    assert sweep_runtime.recurring_sweep_active() is True
    await follower.reconcile_async(periodic=True, run_held_expiry=False)

    leader.projector.sweep.assert_called_once()
    leader.projector.start_followups.assert_awaited_once_with(())
    follower.projector.sweep.assert_not_called()
    # Follow-up discovery and attempts stay on every instance: they are the fleet's capacity for rows no
    # wake or walk names.
    follower.projector.start_followups.assert_awaited_once_with(())
    assert _leader_skips() - before == 1
    # The follower runs no recurring sweep, so its live-target holds keep their wake (CONTRACT.md).
    assert sweep_runtime.recurring_sweep_active() is False

    # An explicit request sweeps and discovers wherever it lands.
    await follower.reconcile_async(recover_quarantine=True, run_held_expiry=False)
    follower.projector.sweep.assert_called_once()


@pytest.mark.asyncio
async def test_sweep_leader_only_fails_open_on_a_lease_store_error(monkeypatch, sweep_runtime):
    monkeypatch.delenv('BATCH_PIPELINE_SWEEP_LEADER_ONLY', raising=False)
    broken = Mock()
    broken.run.side_effect = RuntimeError('lease store down')
    instances = [_sweep_instance(MemoryStore(), broken) for _ in range(2)]
    for instance in instances:
        await instance.reconcile_async(periodic=True, run_held_expiry=False)
        instance.projector.sweep.assert_called_once()
        instance.projector.start_followups.assert_awaited_once_with(())
    assert sweep_runtime.recurring_sweep_active() is True


@pytest.mark.asyncio
@pytest.mark.parametrize('flag', ['false', 'FALSE'])
async def test_sweep_leader_only_killed_keeps_every_instance_sweeping(monkeypatch, sweep_runtime, flag):
    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_LEADER_ONLY', flag)
    store = MemoryStore()
    instances = [_sweep_instance(store) for _ in range(2)]
    before = _leader_skips()
    for instance in instances:
        await instance.reconcile_async(periodic=True, run_held_expiry=False)
        instance.projector.sweep.assert_called_once()
        instance.projector.start_followups.assert_awaited_once_with(())
    assert _leader_skips() == before
    assert ('leases', 'serving_sweep') not in store.rows  # The lease is not even asked.


@pytest.mark.asyncio
@pytest.mark.parametrize('blocked', ['reconcile', 'drain', None])
async def test_record_drain_is_independent_contained_and_stopped(monkeypatch, blocked):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', 'off')
    counts = {'reconcile': 0, 'drain': 0}
    cancelled = asyncio.Event()
    progressed = asyncio.Event()
    stages = []
    stage = 'dev'
    original_wait_for = asyncio.wait_for

    async def short_wait(awaitable, timeout):
        return await original_wait_for(awaitable, timeout=0.01 if timeout == 5 else 0.001)

    async def tick(kind):
        nonlocal stage
        counts[kind] += 1
        if kind == blocked:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        elif counts[kind] >= 2 and (blocked is not None or min(counts.values()) >= 2):
            progressed.set()
        stage = 'prod'
        if kind == 'drain':
            raise RuntimeError('synthetic drain failure')

    async def reconcile_async(**kwargs):
        await tick('reconcile')

    async def drain_recordings(store, **kwargs):
        assert callable(kwargs['provider_outbox_factory'])
        assert store is service.store
        assert kwargs['metrics'] is service.metrics
        await tick('drain')

    service = SimpleNamespace(
        store=object(),
        metrics=Mock(),
        reconcile_async=reconcile_async,
        dispatch_recovery=Mock(),
        sweep_held_dead_letters=Mock(),
    )

    def resolve(selected):
        stages.append(selected)
        return service

    monkeypatch.setattr(serving, 'run_blocking', _inline_serving_call)
    monkeypatch.setattr(serving, 'current_stage', lambda: stage)
    monkeypatch.setattr(serving, 'serving_for_stage', resolve)
    monkeypatch.setattr(serving, 'drain_recordings', drain_recordings)
    monkeypatch.setattr(serving.asyncio, 'wait_for', short_wait)
    runtime = serving.start_serving_from_env()
    try:
        await original_wait_for(progressed.wait(), timeout=1)
    finally:
        await serving.stop_serving(runtime)
    assert runtime[1].done()
    assert counts['reconcile'] >= (1 if blocked == 'reconcile' else 2)
    assert counts['drain'] >= (1 if blocked == 'drain' else 2)
    assert 'dev' in stages and 'prod' in stages
    assert cancelled.is_set() is (blocked is not None)
    stopped_counts = counts.copy()
    await asyncio.sleep(0)
    assert counts == stopped_counts


async def _inline_serving_call(executor, fn, *args, **kwargs):
    return fn(*args, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize('first_full', [True, False])
async def test_full_record_pass_repeats_after_yield_without_idle_wait(monkeypatch, first_full):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_INTERVAL_SECONDS', 'off')
    calls, waits, yields = [], [], []
    second = asyncio.Event()
    original_wait_for, original_sleep = asyncio.wait_for, asyncio.sleep
    drain_task = None

    async def admission(store, **kwargs):
        nonlocal drain_task
        drain_task = asyncio.current_task()
        calls.append(1)
        if len(calls) == 2:
            second.set()
        return first_full if len(calls) == 1 else False

    async def wait_for(awaitable, timeout):
        if asyncio.current_task() is drain_task:
            waits.append(len(calls))
            assert timeout == 20
            if len(calls) == 1:
                awaitable.close()
                raise asyncio.TimeoutError
        return await original_wait_for(awaitable, timeout)

    async def sleep(delay):
        if asyncio.current_task() is drain_task:
            yields.append((len(calls), delay))
        await original_sleep(delay)

    async def reconcile_async(**kwargs):
        return None

    service = SimpleNamespace(
        store=object(), metrics=None, reconcile_async=reconcile_async, sweep_held_dead_letters=Mock()
    )
    monkeypatch.setattr(serving, 'run_blocking', _inline_serving_call)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'drain_recordings', admission)
    monkeypatch.setattr(serving.asyncio, 'wait_for', wait_for)
    monkeypatch.setattr(serving.asyncio, 'sleep', sleep)
    runtime = serving.start_serving_from_env()
    try:
        await original_wait_for(second.wait(), timeout=2)
    finally:
        await serving.stop_serving(runtime)
    assert calls == [1, 1]
    assert waits == ([2] if first_full else [1, 2])
    assert yields == ([(1, 0)] if first_full else [])


def test_stage_serving_initializes_once_and_keeps_independent_metrics_lease(monkeypatch):
    from utils.batch_pipeline import serving

    store = MemoryStore()
    metrics = QueueMetrics(CollectorRegistry(), min_refresh_seconds=30)
    cold_callers = threading.Barrier(2)

    def load_serving():
        cold_callers.wait(5)
        return serving.serving_for_stage('dev')

    def build_store(_namespace):
        time.sleep(0.03)  # Let both callers enter the cold-cache path.
        return store

    build = Mock(side_effect=build_store)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(serving, 'FirestoreStore', build)
    monkeypatch.setattr(serving, 'shadow_from_env', lambda value: value)
    monkeypatch.setattr(serving, 'artifacts_for', lambda _: Mock())
    monkeypatch.setattr(serving, 'Projector', Mock())
    monkeypatch.setattr(serving, '_metrics', lambda: metrics)
    serving._serving_for_stage.cache_clear()
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = (workers.submit(load_serving) for _ in range(2))
            service = first.result(10)
            assert second.result(10) is service
        build.assert_called_once()
        assert service.metrics is metrics
        assert metrics.oldest_leader.store is store
        assert metrics.oldest_leader.role == QUEUE_METRICS
        assert metrics.oldest_leader.ttl_seconds == 20
        assert service.leader.role == SERVING_MAINTENANCE
        assert service.leader.ttl_seconds == 60
        assert service.legacy_metrics_leader.role == SERVING_LEGACY_METRICS
        assert service.legacy_metrics_leader.ttl_seconds == 60
    finally:
        serving._serving_for_stage.cache_clear()


@pytest.mark.parametrize(
    'path,admission,expected',
    [
        # backend-integration (SCA-5987 Track 1A): only authorize-compute takes the admission audience.
        ('/v2/batch-pipeline/authorize-compute', 'https://integration.run.app', 'https://integration.run.app'),
        ('/v2/batch-pipeline/pull', 'https://integration.run.app', ''),
        ('/v2/batch-pipeline/heartbeat', 'https://integration.run.app', ''),
        # backend-sync: no admission audience, so authorize-compute keeps the worker audience.
        ('/v2/batch-pipeline/authorize-compute', None, ''),
    ],
)
def test_admission_audience_scopes_to_authorize_compute(monkeypatch, path, admission, expected):
    from starlette.requests import Request
    from utils import cloud_tasks

    monkeypatch.setenv('BATCH_PIPELINE_WORKER_AUDIENCE', '')
    if admission is None:
        monkeypatch.delenv('BATCH_PIPELINE_ADMISSION_AUDIENCE', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_ADMISSION_AUDIENCE', admission)
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', 'worker-sa')
    verify = Mock(return_value=0)
    monkeypatch.setattr(cloud_tasks, 'verify_configured_cloud_tasks_oidc', verify)
    module.verify_worker(Request({'type': 'http', 'path': path, 'headers': []}))
    assert verify.call_args.kwargs['audience'] == expected
    assert verify.call_args.kwargs['invoker_sa'] == 'worker-sa'


INTEGRATION = 'https://integration.run.app'
SYNC = 'https://sync.run.app'


@pytest.mark.parametrize(
    'path,body,token,expected',
    [
        # Worker identity + integration audience passes auth; the empty lease list then fails validation
        # (422), so this is also the pre-switch production probe that cannot seal a job.
        ('/v2/batch-pipeline/authorize-compute', {'stage': 'dev', 'leases': []}, ('worker-sa', INTEGRATION), 422),
        ('/v2/batch-pipeline/authorize-compute', {'stage': 'dev', 'leases': []}, None, 403),
        ('/v2/batch-pipeline/authorize-compute', {'stage': 'dev', 'leases': []}, ('other-sa', INTEGRATION), 403),
        ('/v2/batch-pipeline/authorize-compute', {'stage': 'dev', 'leases': []}, ('worker-sa', SYNC), 403),
        # Ordinary worker RPCs stay closed on integration (empty worker audience).
        ('/v2/batch-pipeline/pull', {'stage': 'dev'}, ('worker-sa', INTEGRATION), 403),
        ('/v2/batch-pipeline/heartbeat', {'stage': 'dev', 'leases': []}, ('worker-sa', INTEGRATION), 403),
        ('/v2/batch-pipeline/complete', {'stage': 'dev'}, ('worker-sa', INTEGRATION), 403),
        ('/v2/batch-pipeline/fail', {'stage': 'dev'}, ('worker-sa', INTEGRATION), 403),
        # Existing recovery branches are unchanged: worker principal on the recovery audience ...
        ('/v2/batch-pipeline/shadow-recover', {'stage': 'dev'}, ('worker-sa', INTEGRATION), 422),
        # ... and the Cloud Tasks principal, not the worker, for paid quarantine recovery.
        ('/v2/batch-pipeline/recover-quarantine', {'stage': 'dev'}, ('worker-sa', INTEGRATION), 403),
        ('/v2/batch-pipeline/recover-quarantine', {'stage': 'dev'}, ('tasks-sa', INTEGRATION), 422),
    ],
)
def test_integration_auth_matrix_admits_only_worker_authorize(monkeypatch, path, body, token, expected):
    """backend-integration's prod shape (SCA-5987 Track 1A), through the real OIDC dependency."""
    from utils import cloud_tasks

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_AUDIENCE', '')
    monkeypatch.setenv('BATCH_PIPELINE_ADMISSION_AUDIENCE', INTEGRATION)
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE', INTEGRATION)
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT', 'worker-sa')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'tasks-sa')

    def verify(raw, _request, audience):
        email, minted_for = raw.split('|')
        if minted_for != audience:
            raise ValueError('audience mismatch')
        return {'email': email, 'email_verified': True}

    monkeypatch.setattr(cloud_tasks.id_token, 'verify_oauth2_token', verify)
    monkeypatch.setattr(cloud_tasks, '_get_auth_request', lambda: None)
    app = FastAPI()
    app.include_router(module.router)
    headers = {'Authorization': f'Bearer {token[0]}|{token[1]}'} if token else {}
    assert TestClient(app).post(path, json=body, headers=headers).status_code == expected


def test_prod_runtime_env_serves_gpu_admission_on_integration_with_sync_policy():
    """The composed prod env matches the auth matrix above and sync's GPU spend policy (SCA-5987 Track 1A)."""
    from pathlib import Path

    import yaml

    composed = yaml.safe_load((Path(__file__).resolve().parents[2] / 'deploy' / 'runtime_env.yaml').read_text())
    services = composed['environments']['prod']['cloud_run']['services']

    def env(name):
        return {k: v.get('value') if isinstance(v, dict) else v for k, v in services[name]['env'].items()}

    sync, integration = env('backend-sync'), env('backend-integration')
    assert integration['BATCH_PIPELINE_ADMISSION_AUDIENCE'] == 'https://backend-integration-hhibjajaja-uc.a.run.app'
    assert integration['BATCH_PIPELINE_WORKER_AUDIENCE'] == ''
    assert integration['BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT'] == sync['BATCH_PIPELINE_WORKER_SERVICE_ACCOUNT']
    assert 'BATCH_PIPELINE_ADMISSION_AUDIENCE' not in sync
    assert integration['BATCH_ALLOWANCE_GPU_HOLD_RETRY_SECONDS'] == sync['BATCH_ALLOWANCE_HOLD_RETRY_SECONDS']
    assert integration['SYNC_BACKFILL_GLOBAL_DAILY_HOURS'] == sync['SYNC_BACKFILL_GLOBAL_DAILY_HOURS']


@pytest.mark.asyncio
async def test_artifact_cleanup_runs_on_its_own_tick_not_the_maintenance_cycle(monkeypatch):
    """SCA-8001: inside maintenance alone a pass ran once per 200-460 s cycle with a one-tick budget (~2 rows/s)."""
    from utils.batch_pipeline import serving

    stop = asyncio.Event()
    passes, waits = [], []
    service = SimpleNamespace(clean_artifacts=Mock(side_effect=lambda: passes.append(1)))

    async def run_on(executor, fn, *args, **kwargs):
        assert executor is serving.batch_serving_executor()  # the pass itself waits on storage_executor
        return fn(*args, **kwargs)

    async def tick(awaitable, timeout):
        waits.append(timeout)
        awaitable.close()
        if len(waits) == 3:
            stop.set()
        raise asyncio.TimeoutError

    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(serving, 'run_blocking', run_on)
    monkeypatch.setattr(serving.asyncio, 'wait_for', tick)

    await serving._supervise_artifact_cleanup(stop)

    assert len(passes) == 3
    assert all(0 < timeout <= serving.CLEANUP_TICK_SECONDS for timeout in waits)


def test_clean_artifacts_keeps_a_cleanup_error_inside_the_pass():
    store = MemoryStore()
    service = Serving(store, cleanup=Mock(side_effect=TimeoutError('synthetic')))
    service.clean_artifacts()  # logged, not raised: the loop and maintenance go on
    service.cleanup.assert_called_once()


def test_serving_reads_every_legal_hold_document_for_cleanup(monkeypatch):
    """SCA-8001: serving passes cleanup its hold reader, so the batch worker never imports database.legal_holds."""
    from database import legal_holds
    from utils.batch_pipeline import serving

    calls = []
    monkeypatch.setattr(
        legal_holds, 'list_legal_holds', lambda **kwargs: calls.append(kwargs) or [{'uid': 'u', 'active': True}]
    )
    assert serving._read_legal_holds(7) == [{'uid': 'u', 'active': True}]
    assert calls == [{'active_only': False, 'limit': 7}]
