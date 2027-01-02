"""Go wire and mixed GPU Pump tests with synthetic work and a loopback server."""

from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

import asyncio
from contextlib import contextmanager
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
from types import SimpleNamespace

import httpx
from prometheus_client import CollectorRegistry
import pytest

from diarizer import batch_pipeline_runtime as runtime
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import pump as pump_module
from utils.batch_pipeline import remote_scheduler as scheduler_module
from utils.batch_pipeline.compute_client import InvalidReceipt
from utils.batch_pipeline.contracts import PoolCapacity, WorkResult
from utils.batch_pipeline.remote_scheduler import MixedSchedulerPump, RemoteScheduler, RemoteWorkItem
from utils.batch_pipeline.scheduler import Scheduler

TOKEN = '9007199254740993'
UNTIL = '2030-01-01T12:00:00.123456Z'
IDENTITY = {
    'owner_id': 'remote-owner',
    'engine_epoch': 7,
    'segment_id': 'go-segment',
    'job_key': 'bc:12:remote-owner:7:go-segment',
    'token': TOKEN,
}


def claim():
    return {
        **IDENTITY,
        'attempt': 1,
        'lease_until': UNTIL,
        'operation': 'stable-operation',
        'item': {
            'segment_id': IDENTITY['segment_id'],
            'ordinal': 0,
            'capture_at': 1734000000.0000002,
            'duration_seconds': 60,
            'unit_kind': 'conversation',
            'priority': 0,
            'fresh_capture': True,
            'audio': {'uri': 'gs://synthetic/input', 'generation': int(TOKEN)},
            'custody_deadline': UNTIL,
            'route': 'parakeet',
            'funding': 'platform',
            'route_reason': 'synthetic',
            'requires_compute_admission': True,
            'privacy_generation': 3,
        },
    }


@contextmanager
def go_server(respond, *, advertise_recheck: bool = True, route: str = 'parakeet'):
    calls = []

    class GoHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            action = self.path.removeprefix('/internal/batch/compute/')
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((action, body, self.headers.get('Authorization')))
            status, result = respond(action, body)
            data = json.dumps({'version': 1, **result}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            if advertise_recheck:
                self.send_header('X-Omi-Batch-Recheck', '1')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), GoHandler) as server:
        served = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        served.start()
        try:
            with httpx.Client() as transport:

                def loopback(method, url, **kwargs):
                    return transport.stream(
                        method, url.replace('https://go.invalid', f'http://127.0.0.1:{server.server_port}'), **kwargs
                    )

                yield RemoteScheduler(
                    'https://go.invalid',
                    'synthetic-go',
                    route=route,
                    token_source=lambda: 'local-jwt',
                    send=loopback,
                ), calls
        finally:
            server.shutdown()
            served.join(timeout=2)
            assert not served.is_alive()


def test_remote_pull_uses_fresh_capacity_and_preserves_pinned_lease_identity():
    with go_server(lambda action, body: (200, {'leases': [claim()]})) as (client, calls):
        now = time.time()
        assert client.pull(now, capacity=PoolCapacity(now - 16, 8)) == []
        assert client.pull(now, capacity=PoolCapacity(now, 0)) == []
        assert client.pull(now) == []
        assert calls == []
        (leased,) = client.pull(now, 3, capacity=PoolCapacity(now, 4, reserved_fresh_slots=2, max_item_seconds=60))
        assert calls == [
            (
                'pull',
                {'version': 1, 'limit': 3, 'backfill_slots': 2, 'max_item_seconds': 60, 'wait_ms': 0},
                'Bearer local-jwt',
            )
        ]
        assert leased.attempt == 1
        assert leased.item.capture_at == 1734000000.0000002
        assert isinstance(leased.item, RemoteWorkItem)
        assert leased.item.audio_uri == 'gs://synthetic/input#9007199254740993'
        assert leased.item.privacy_generation == 3
        decoded = json.loads(leased.token)
        assert {key: decoded[key] for key in IDENTITY} == IDENTITY
        assert decoded['operation'] == 'stable-operation'


def pull_one(client):
    now = time.time()
    return client.pull(now, 1, capacity=PoolCapacity(now, 4, max_item_seconds=60))


def test_cohere_worker_asks_for_its_own_lane_and_refuses_any_other_work():
    def lease(**item):
        value = claim()
        value['item'].update(item)
        return lambda action, body: (200, {'leases': [value]})

    with go_server(lease(route='cohere', language='ja'), route='cohere') as (client, calls):
        assert [leased.item.segment_id for leased in pull_one(client)] == [IDENTITY['segment_id']]
        assert calls[0][1]['route'] == 'cohere'
    refused = [{'route': 'parakeet', 'language': 'ja'}]
    refused += [{'route': 'cohere', 'language': code} for code in ('he', 'en', 'multi', 'zh-HK', '')]
    for item in refused:
        with go_server(lease(**item), route='cohere') as (client, _), pytest.raises(InvalidReceipt):
            pull_one(client)
    with go_server(lease(route='cohere', language='ja')) as (client, _), pytest.raises(InvalidReceipt):
        pull_one(client)


@pytest.mark.parametrize('value, route', [(None, 'parakeet'), (' ', 'parakeet'), ('cohere', 'cohere')])
def test_compute_route_env_selects_the_lane(monkeypatch, value, route):
    if value is None:
        monkeypatch.delenv('BATCH_PIPELINE_GO_COMPUTE_ROUTE', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_ROUTE', value)
    built = []
    monkeypatch.setattr(scheduler_module, 'RemoteScheduler', lambda *args, **kwargs: built.append((args, kwargs)))
    scheduler_module.mixed_pump_factory(None, 'https://go.invalid', 'synthetic-go')
    assert built == [(('https://go.invalid', 'synthetic-go'), {'route': route})]


def test_unknown_compute_route_stops_the_worker(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_ROUTE', 'soniox')
    with pytest.raises(ValueError, match='parakeet or cohere'):
        scheduler_module.mixed_pump_factory(None, 'https://go.invalid', 'synthetic-go')


@pytest.mark.parametrize('funding', ['platform', 'already_paid', 'byok'])
def test_remote_pull_accepts_go_funding_labels(funding):
    funded = claim()
    funded['item']['funding'] = funding
    with go_server(lambda action, body: (200, {'leases': [funded]})) as (client, _):
        now = time.time()
        (leased,) = client.pull(now, capacity=PoolCapacity(now, 1))
        assert leased.item.segment_id == IDENTITY['segment_id']


def test_remote_rejects_unknown_go_funding_label():
    funded = claim()
    funded['item']['funding'] = 'unfunded'
    with go_server(lambda action, body: (200, {'leases': [funded]})) as (client, _):
        now = time.time()
        with pytest.raises(InvalidReceipt, match='invalid Go claim'):
            client.pull(now, capacity=PoolCapacity(now, 1))


def test_remote_rejects_disagreeing_generation_before_gpu():
    changed = claim()
    changed['item']['audio']['uri'] += '#4'
    with go_server(lambda action, body: (200, {'leases': [changed]})) as (client, _):
        now = time.time()
        with pytest.raises(InvalidReceipt, match='invalid Go claim'):
            client.pull(now, capacity=PoolCapacity(now, 1))


def test_remote_settlement_conflict_is_false_and_completion_replay_is_true():
    def respond(action, body):
        identity = {key: body[key] for key in IDENTITY}
        assert identity == IDENTITY
        if action == 'complete':
            return 200, {'disposition': 'replay_same', 'changed': False}
        return 409, {'error': 'conflict'}

    with go_server(respond) as (client, calls):
        lease = RemoteScheduler._lease(claim())
        token = lease.token
        segment = lease.item.segment_id
        now = time.time()
        assert client.heartbeat(segment, token, now) is False
        vad = {'input_uri_sha256': hashlib.sha256(lease.item.audio_uri.encode()).hexdigest()}
        assert (
            client.fail(
                segment, token, now, padded_retry_empty=True, measured_held_vad_speech_seconds=0, worker_vad_receipt=vad
            )
            is False
        )
        with pytest.raises(InvalidReceipt, match='different input'):
            client.fail(segment, token, now, worker_vad_receipt={'input_uri_sha256': 'wrong'})
        assert client.defer(segment, token, now, 25, held_reason='allowance_exhausted', admission_refused=True) is False
        assert client.release(segment, token, now) is False
        assert client.complete(WorkResult(segment, 'gs://synthetic/result#80'), token, now) is True
        assert calls[1][1]['padded_retry'] == 'empty'
        assert calls[1][1]['measured_held_vad_speech_seconds'] == 0
        assert (
            calls[1][1]['worker_vad_receipt']['input_uri_sha256'] == hashlib.sha256(b'gs://synthetic/input').hexdigest()
        )
        assert calls[2][1]['retry_after_s'] == 25
        assert calls[4][1]['result'] == {
            'operation': 'stable-operation',
            'object': {'uri': 'gs://synthetic/result', 'generation': 80},
            'outcome': 'success',
        }


@pytest.mark.asyncio
async def test_pump_drains_both_schedulers_with_one_gpu_gate(monkeypatch):
    monkeypatch.setattr(pump_module, 'HEARTBEAT_SECONDS', 0.01)
    renewed = threading.Event()
    authorized = threading.Event()
    lock = threading.Lock()
    built = []
    queue = Scheduler(MemoryStore())
    assert queue.enqueue(item('local', priority=0), time.time())

    class Worker:
        def process_batch(self, items):
            assert lock.acquire(blocking=False), 'concurrent GPU chains'
            try:
                assert len(items) == 1
                segment = items[0].segment_id
                if isinstance(items[0], RemoteWorkItem):
                    assert authorized.is_set()
                    assert renewed.wait(2)
                built.append(segment)
                return [WorkResult(segment, 'gs://synthetic/result#41')]
            finally:
                lock.release()

    def respond(action, body):
        if action == 'pull':
            return 200, {'leases': [claim()]}
        if action == 'authorize':
            assert body['leases'] == [IDENTITY]
            authorized.set()
            return 200, {'allowed': [IDENTITY['segment_id']], 'retry_after': {}, 'held_reason': {}}
        if action == 'heartbeat':
            assert body['token'] == TOKEN
            renewed.set()
            return 200, {'lease_until': UNTIL}
        assert action == 'complete' and body['token'] == TOKEN
        return 200, {'disposition': 'result_ready', 'changed': True}

    with go_server(respond) as (client, calls):
        pump = MixedSchedulerPump(queue, Worker(), remote=client, capacity=lambda: PoolCapacity(time.time(), 1))

        async def drain(owner):
            assert owner != IDENTITY['owner_id']
            return await original_drain(owner)

        original_drain = pump.drain_owner
        monkeypatch.setattr(pump, 'drain_owner', drain)
        assert await asyncio.gather(pump.run_once(maintain=False), pump.run_once(maintain=False)) == [1, 1]
        assert sorted(built) == ['go-segment', 'local']
        assert queue.store.run(lambda tx: tx.get('jobs', 'local')['state']) == 'committed'
        assert [action for action, *_ in calls].count('complete') == 1


@pytest.mark.asyncio
async def test_pump_missing_go_policy_decision_defers_without_compute():
    def respond(action, body):
        if action == 'pull':
            return 200, {'leases': [claim()]}
        if action == 'authorize':
            return 200, {'allowed': [], 'retry_after': {}, 'held_reason': {}}
        assert action == 'defer'
        assert body['admission_refused'] is True and body['retry_after_s'] == 30
        return 200, {'disposition': 'deferred', 'changed': True}

    with go_server(respond) as (client, calls):
        fake_worker = SimpleNamespace(process_batch=lambda items: pytest.fail('denied lease started GPU compute'))
        pump = MixedSchedulerPump(
            Scheduler(MemoryStore()), fake_worker, remote=client, capacity=lambda: PoolCapacity(time.time(), 1)
        )
        assert await pump.run_once(maintain=False) == 0
        assert [action for action, *_ in calls] == ['pull', 'authorize', 'defer']


@pytest.mark.parametrize('setting', [None, '0'])
def test_runtime_off_builds_unchanged_local_pump_even_with_invalid_go_config(monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED', setting)
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_URL', 'invalid')
    monkeypatch.setenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    monkeypatch.setattr(scheduler_module, 'mixed_pump_factory', lambda *args: pytest.fail('constructed Go transport'))
    persist = object()
    model = SimpleNamespace(persist=persist)
    monkeypatch.setattr(runtime, 'load_worker', lambda artifacts: model)

    async def supervise(pump, state, stop, **kwargs):
        assert type(pump) is pump_module.Pump
        assert type(pump.scheduler) is Scheduler
        assert pump.scheduler.store is store
        assert pump.worker.worker.persist is persist

    monkeypatch.setattr(runtime, 'supervise', supervise)
    store = MemoryStore()
    asyncio.run(runtime.run_process(store, object(), CollectorRegistry(), runtime.RuntimeState()))


def test_go_result_upload_is_generation_scoped_and_keeps_measured_silence(monkeypatch):
    def store_persist(store, work, payload):
        owner_prefix = store.owner_prefix(work.owner_id)
        unit = hashlib.sha256(work.segment_id.encode()).hexdigest()
        assert owner_prefix.endswith(f'/go/3/7/{unit}/')
        uri = f'gs://synthetic/{owner_prefix}results/synthetic/opaque.enc'
        store.register_artifact(work, uri, 'results', None)
        return uri + '#41'

    monkeypatch.setattr(scheduler_module.ArtifactStore, 'persist_result', store_persist)
    artifacts = SimpleNamespace(
        client=SimpleNamespace(bucket=lambda name: object()),
        bucket_name='synthetic',
        namespace='batch_pipeline_test_go',
        authorize=lambda work: None,
        key_for_owner=lambda owner: None,
    )
    remote_item = RemoteScheduler._lease(claim()).item
    local_item = item('local')
    local = object()
    persist = lambda work, payload: local if work is local_item else pytest.fail('Go result used the local registry')
    assert scheduler_module._persist_for_both_engines(artifacts, persist, None, local_item, {}) is local
    uri = scheduler_module._persist_for_both_engines(artifacts, persist, None, remote_item, {'speech_seconds': 0})
    assert uri.speech_seconds == 0 and uri.endswith('#41')


@pytest.mark.parametrize('setting', [None, 'true'])
def test_runtime_enabled_uses_go_transport_and_retains_local_scheduler(monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv('BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED', setting)
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED', '1')
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_URL', 'https://go.invalid')
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_AUDIENCE', 'synthetic-go')
    monkeypatch.setenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    store = MemoryStore()
    model = SimpleNamespace(persist=lambda item, payload: 'legacy-result')
    monkeypatch.setattr(runtime, 'load_worker', lambda artifacts: model)

    async def supervise(pump, state, stop, **kwargs):
        assert isinstance(pump, MixedSchedulerPump)
        assert pump.scheduler.store is store
        assert pump.metrics.ready_units._name == 'omi_batch_pipeline_admissible_ready_units'
        assert kwargs['sample_queue'] and kwargs['worker_sampler_lease'] is not None
        assert await pump.run_once(maintain=False) == 0

    monkeypatch.setattr(runtime, 'supervise', supervise)
    with go_server(lambda action, body: (200, {'leases': []})) as (client, calls):
        monkeypatch.setattr(scheduler_module, 'RemoteScheduler', lambda url, audience, **kwargs: client)
        asyncio.run(runtime.run_process(store, object(), CollectorRegistry(), runtime.RuntimeState()))
    assert [action for action, *_ in calls] == ['pull']


@pytest.mark.asyncio
async def test_empty_go_probe_falls_through_to_ready_local_without_long_poll():
    queue = Scheduler(MemoryStore())
    assert queue.enqueue(item('local', priority=0), time.time())

    def respond(action, body):
        return 200, {'leases': []}

    with go_server(respond) as (client, calls):
        worker = SimpleNamespace(process_batch=lambda items: [WorkResult(items[0].segment_id, 'gs://synthetic/result')])
        pump = MixedSchedulerPump(queue, worker, remote=client, capacity=lambda: PoolCapacity(time.time(), 1))
        assert await pump.run_once(maintain=False) == 1
        assert [(action, body['wait_ms']) for action, body, _ in calls] == [('pull', 0)]
        assert queue.store.rows['jobs', 'local']['state'] == 'committed'


def test_go_only_requires_a_compute_endpoint_before_starting_models(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED', 'false')
    monkeypatch.delenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED', raising=False)
    monkeypatch.setenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    monkeypatch.setattr(runtime, 'load_worker', lambda _: pytest.fail('loaded models without a scheduler'))
    with pytest.raises(ValueError, match='Go compute'):
        asyncio.run(runtime.run_process(MemoryStore(), object(), CollectorRegistry(), runtime.RuntimeState()))


def test_go_only_worker_runs_remote_and_idle_flights_without_firestore(monkeypatch):
    registry = CollectorRegistry()
    monkeypatch.setattr(runtime, 'CollectorRegistry', lambda: registry)
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_RELEASE', 'batch')
    monkeypatch.setenv('POD_NAMESPACE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED', 'off')
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_ENABLED', '1')
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_URL', 'https://go.invalid')
    monkeypatch.setenv('BATCH_PIPELINE_GO_COMPUTE_AUDIENCE', 'synthetic-go')
    monkeypatch.setenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_PROCESSES', '1')
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_PIPELINE_DEPTH', '1')
    monkeypatch.setenv('BATCH_PIPELINE_NAMESPACE', 'batch_pipeline_dev')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('OMI_FIRESTORE_DATA_PLANE_PROJECT', 'synthetic')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'x' * 32)
    monkeypatch.setenv('PORT', '0')

    def forbidden(*args, **kwargs):
        pytest.fail('Go-only worker touched the local queue or Firestore')

    monkeypatch.setattr(runtime, 'get_data_plane_firestore_client', forbidden)
    monkeypatch.setattr(runtime.FirestoreStore, 'client', property(forbidden))
    for name in ('advertise', 'LeaderLease', 'QueueMetrics', 'Scheduler', 'register_runtime_percent'):
        monkeypatch.setattr(runtime, name, forbidden)
    segment = 'a' * 64
    owner = hashlib.sha256(IDENTITY['owner_id'].encode()).hexdigest()
    prefix = f'batch-pipeline/batch_pipeline_dev/session-staging/owners/{owner}/{segment}/'
    lease = claim()
    lease['segment_id'] = lease['item']['segment_id'] = segment
    lease['item']['audio']['uri'] = f'gs://synthetic/{prefix}audio'
    uploads = []
    blob = SimpleNamespace(generation=41, upload_from_string=lambda data, **kwargs: uploads.append(kwargs))
    bucket = SimpleNamespace(blob=lambda name: blob)
    monkeypatch.setattr(runtime, 'create_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(runtime, 'shutdown_executors', lambda: None)
    monkeypatch.setattr(runtime, 'load_worker', lambda artifacts: SimpleNamespace(persist=forbidden))
    monkeypatch.setattr(pump_module.Pump, '_maintain', forbidden)
    monkeypatch.setattr(pump_module.Pump, 'sample_metrics', forbidden)
    supervise = runtime.supervise

    async def exercise(pump, state, stop, **kwargs):
        assert pump.metrics is pump.leader is pump.shadow is None
        assert not kwargs['sample_queue'] and kwargs['worker_sampler_lease'] is None
        model = pump.worker.worker
        pump.worker.synchronize = lambda: None
        pump.worker.memory_probe = None
        model.process_batch = lambda items, **kw: [WorkResult(segment, model.persist(items[0], {'speech_seconds': 1}))]
        pump.poll_seconds = 0.01
        task = asyncio.create_task(supervise(pump, state, stop, **kwargs))
        try:
            await asyncio.wait_for(asyncio.to_thread(idle.wait, 3), 4)
            assert idle.is_set() and state.ready and state.ticked_at
        finally:
            stop.set()
            await task
        assert not state.ready

    idle = threading.Event()

    def respond(action, body):
        if action == 'pull':
            if len(calls) == 1:
                return 200, {'leases': [lease]}
            idle.set()
            return 200, {'leases': []}
        if action == 'authorize':
            return 200, {'allowed': [segment], 'retry_after': {}, 'held_reason': {}}
        if action == 'heartbeat':
            return 200, {'lease_until': UNTIL}
        assert action == 'complete'
        return 200, {'disposition': 'result_ready', 'changed': True}

    monkeypatch.setattr(runtime, 'supervise', exercise)
    with go_server(respond) as (client, calls):
        monkeypatch.setattr(scheduler_module, 'RemoteScheduler', lambda url, audience, **kwargs: client)
        runtime.main()
    scope = {'namespace': 'dev', 'worker_release': 'batch'}
    assert registry.get_sample_value('omi_batch_pipeline_worker_present', scope) == 1
    assert registry.get_sample_value('omi_batch_pipeline_claimable_refreshed_at_seconds', scope) is None
    (result,) = [body['result']['object'] for action, body, _ in calls if action == 'complete']
    assert result['uri'].startswith(f'gs://synthetic/{prefix}results/') and result['generation'] == 41
    assert len(uploads) == 1 and uploads[0]['if_generation_match'] == 0
