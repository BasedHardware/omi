"""SCA-5987: the batch worker supervisor serves live /v2/embedding as one more MPS client."""

from contextlib import nullcontext
from io import BytesIO
import importlib.util
from pathlib import Path
import signal
import sys
import time
import tomllib

import pytest
import yaml

from diarizer import batch_pipeline_runtime as runtime
from tests.support.ast_scan import ImportTreesByPath, cyclic_gc_paused

BACKEND_DIR = Path(__file__).resolve().parents[2]
EMBEDDING_ENV = {
    runtime.LIVE_EMBEDDING_PORT_ENV: '8090',
    runtime.LIVE_EMBEDDING_MEMORY_ENV: '2560m',
}
MPS_ENV = {'CUDA_MPS_PIPE_DIRECTORY': '/tmp/p', 'CUDA_MPS_LOG_DIRECTORY': '/tmp/l'}


class FakePopen:
    def __init__(self):
        self.returncode = None
        self.signals = []

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append(sig)
        self.returncode = 0


@pytest.fixture
def embedding_env(monkeypatch):
    for key, value in EMBEDDING_ENV.items():
        monkeypatch.setenv(key, value)


def test_unset_port_serves_no_embedding(monkeypatch):
    monkeypatch.delenv(runtime.LIVE_EMBEDDING_PORT_ENV, raising=False)
    assert runtime.live_embedding_config() is None


def test_config_normalises_the_cap(embedding_env):
    assert runtime.live_embedding_config() == (8090, '2560M', runtime.LIVE_EMBEDDING_DRAIN_SECONDS)


@pytest.mark.parametrize(
    'key,value,message',
    [
        (runtime.LIVE_EMBEDDING_PORT_ENV, '8082', 'collide'),
        (runtime.LIVE_EMBEDDING_PORT_ENV, '8080', 'collide'),
        (runtime.LIVE_EMBEDDING_MEMORY_ENV, '', 'cap'),
        (runtime.LIVE_EMBEDDING_MEMORY_ENV, '2.5G', 'cap'),
    ],
)
def test_config_refuses_a_port_collision_or_an_uncapped_client(embedding_env, monkeypatch, key, value, message):
    monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError, match=message):
        runtime.live_embedding_config()


def test_spawned_server_is_a_capped_mps_client_on_its_own_port(monkeypatch):
    launched = {}
    monkeypatch.setenv(runtime.PROCESS_INDEX_ENV, '0')  # never leaks into the server
    monkeypatch.setattr(
        runtime.subprocess, 'Popen', lambda argv, env: launched.update(argv=argv, env=env) or FakePopen()
    )
    child = runtime.EmbeddingProcess.spawn_server(2, 8090, '2560M', 10.0)
    assert launched['argv'][1:] == ['-m', 'diarizer.live_embedding_app']
    assert launched['env']['PORT'] == '8090' and child.port == 8090 and child.index == 2
    assert launched['env']['CUDA_MPS_PINNED_DEVICE_MEM_LIMIT'] == '0=2560M'
    assert launched['env']['LIVE_EMBEDDING_MEMORY_LIMIT'] == '2560M'
    assert runtime.PROCESS_INDEX_ENV not in launched['env']


def test_sigterm_reaches_the_server_only_after_its_drain():
    child = runtime.EmbeddingProcess(2, 0, FakePopen(), drain_seconds=0.2)
    child.terminate()
    child.terminate()  # A second request never schedules a second signal.
    assert child.process.signals == []
    time.sleep(0.4)
    assert child.process.signals == [signal.SIGTERM]


def test_production_drain_outlasts_neg_detach_and_the_gateway_policy_drains_connections():
    assert runtime.LIVE_EMBEDDING_DRAIN_SECONDS == 16.0
    assert runtime.LIVE_EMBEDDING_DRAIN_SECONDS >= 13  # NEG detach measured at up to 12.5s.
    assert runtime.LIVE_EMBEDDING_DRAIN_SECONDS + 30 <= 480  # Uvicorn's graceful drain fits the pod grace.
    chart = BACKEND_DIR / 'charts' / 'batch-pipeline-worker'
    template = (chart / 'templates' / 'live-embedding.yaml').read_text(encoding='utf-8')
    assert (
        '    connectionDraining:\n' '      drainingTimeoutSec: {{ int .Values.liveEmbedding.gatewayTimeoutSeconds }}\n'
    ) in template
    values = yaml.safe_load((chart / 'prod_omi_batch-pipeline-worker_values.yaml').read_text(encoding='utf-8'))
    defaults = yaml.safe_load((chart / 'values.yaml').read_text(encoding='utf-8'))
    merged = {**defaults['liveEmbedding'], **values['liveEmbedding']}
    assert merged['gatewayTimeoutSeconds'] == 30


def test_supervisor_adds_the_server_after_the_pumps_and_restarts_the_pod_when_it_exits():
    pumps = [runtime.WorkerProcess(index, 0, FakePopen()) for index in range(2)]
    server = runtime.EmbeddingProcess(2, 0, FakePopen())
    indices = []

    def extra(index):
        indices.append(index)
        server.process.returncode = 1  # A crashed server is a crashed child.
        return server

    assert runtime.supervise_processes(2, 0, spawn=lambda i: pumps[i], poll_seconds=0.01, extra=extra) == 1
    assert indices == [2]
    assert all(pump.process.signals == [signal.SIGTERM] for pump in pumps)


def test_pod_readiness_waits_for_the_server():
    pumps = [runtime.WorkerProcess(index, 0, FakePopen()) for index in range(2)]
    server = runtime.EmbeddingProcess(2, 0, FakePopen())
    state = runtime.SupervisorState(pumps + [server])
    statuses = {0: 200, 1: 200, 2: 0}  # The server's socket opens only once its model loaded.
    state.probe = lambda children, path: [(statuses[child.index], b'') for child in children]
    assert not state.ready()
    statuses[2] = 200
    assert state.ready()


def _main(monkeypatch, client_env, processes=2):
    calls = []
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_ENABLED', 'true')
    monkeypatch.setenv('PORT', '8080')
    monkeypatch.delenv(runtime.PROCESS_INDEX_ENV, raising=False)
    monkeypatch.setattr(runtime, 'worker_processes', lambda: processes)
    monkeypatch.setattr(runtime, 'mps_daemon', lambda _: nullcontext(client_env))
    monkeypatch.setattr(runtime, 'supervise_processes', lambda count, port, **kw: calls.append(kw) or 0)
    monkeypatch.setattr(runtime, 'FirestoreStore', lambda *a, **k: pytest.fail('touched Firestore'))
    with pytest.raises(SystemExit) as exited:
        runtime.main()
    return exited.value.code, calls


def test_supervisor_spawns_the_server_only_with_the_mps_daemon(embedding_env, monkeypatch):
    spawned = []
    monkeypatch.setattr(runtime.EmbeddingProcess, 'spawn_server', lambda *args: spawned.append(args) or 'server')
    code, calls = _main(monkeypatch, MPS_ENV)
    assert code == 0 and calls[0]['extra'](2) == 'server'
    assert spawned == [(2, 8090, '2560M', runtime.LIVE_EMBEDDING_DRAIN_SECONDS)]
    with pytest.raises(RuntimeError, match='MPS daemon'):
        _main(monkeypatch, {})


def test_without_the_port_the_supervisor_is_unchanged(monkeypatch):
    monkeypatch.delenv(runtime.LIVE_EMBEDDING_PORT_ENV, raising=False)
    assert _main(monkeypatch, {}) == (0, [{}])


def test_a_single_process_pod_refuses_the_server(embedding_env, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_WORKER_ENABLED', 'true')
    monkeypatch.delenv(runtime.PROCESS_INDEX_ENV, raising=False)
    monkeypatch.setattr(runtime, 'worker_processes', lambda: 1)
    with pytest.raises(RuntimeError, match='processes >= 2'):
        runtime.main()


@pytest.fixture(scope='module')
def batch_image_closure():
    """Walked once per file (an AST closure walk over the worker's source tree)."""
    spec = importlib.util.spec_from_file_location(
        'runtime_image_contracts_live_embedding', BACKEND_DIR / 'scripts' / 'runtime_image_contracts.py'
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    contract = next(c for c in module.load_contracts() if c.name == 'batch-pipeline-worker')
    with cyclic_gc_paused():
        dependencies = module.third_party_dependency_modules(contract, _trees=ImportTreesByPath(module._import_tree))
    return contract.entrypoints, set(dependencies)


def test_batch_image_lock_carries_the_t4_server_pins_and_the_probe_sees_them(batch_image_closure):
    live = (BACKEND_DIR / 'diarizer' / 'requirements.txt').read_text(encoding='utf-8').splitlines()
    pins = {
        line.split('==')[0]: line.split('==')[1]
        for line in live
        if line.startswith(('uvicorn==', 'python-multipart=='))
    }
    lock = tomllib.loads((BACKEND_DIR / 'diarizer' / 'pylock.batch-pipeline.toml').read_text(encoding='utf-8'))
    packages = {p['name']: p['version'] for p in lock['packages']}
    assert pins and all(packages.get(name) == version for name, version in pins.items())
    entrypoints, modules = batch_image_closure
    assert 'diarizer.live_embedding_app' in entrypoints
    assert {'uvicorn', 'python_multipart'} <= modules


@pytest.fixture
def app_module(monkeypatch):
    from testing.import_isolation import AutoMockModule, stub_modules

    # Registers process-global Prometheus families: import once, outside the evicting stub scope.
    import diarizer.request_metrics  # noqa: F401

    stubs = {
        name: AutoMockModule(name)
        for name in ('torch', 'torchaudio', 'pyannote', 'pyannote.audio', 'pyannote.audio.pipelines')
    }
    with stub_modules({**stubs, 'diarizer.live_embedding_app': None, 'diarizer.embedding': None}):
        import diarizer.live_embedding_app as app_module

        yield app_module


def test_server_serves_only_v2_embedding_after_its_capped_model_loads(app_module, monkeypatch):
    from fastapi.testclient import TestClient

    loaded = []
    monkeypatch.setattr(app_module, 'cap_torch_memory', lambda: loaded.append('cap'))
    monkeypatch.setattr(app_module, 'initialize_embeddings', lambda **kw: loaded.append(kw))
    monkeypatch.setattr(app_module, 'embedding_endpoint_v2', lambda file: [0.5] * 256)
    with TestClient(app_module.app) as client:
        assert loaded == ['cap', {'batch_only': True}]  # WeSpeaker v2 only, after the cap.
        response = client.post('/v2/embedding', files={'file': ('a.wav', BytesIO(b'x'), 'audio/wav')})
        assert response.status_code == 200 and response.json() == [0.5] * 256
        assert client.get('/ready').status_code == 200
        assert client.post('/v1/embedding', files={'file': ('a.wav', BytesIO(b'x'), 'audio/wav')}).status_code == 404
        assert 'omi_diarizer_requests_total' in client.get('/metrics').text


@pytest.mark.parametrize('raw,expected', [('2560M', 2560 * 2**20), ('3g', 3 * 2**30), ('', None), ('0M', None)])
def test_memory_limit_parsing(app_module, raw, expected):
    assert app_module.memory_limit_bytes(raw) == expected


def test_uncapped_server_refuses_to_start(app_module, monkeypatch):
    monkeypatch.delenv(app_module.MEMORY_LIMIT_ENV, raising=False)
    with pytest.raises(RuntimeError, match='2560M'):
        app_module.cap_torch_memory()


def test_latency_histogram_has_an_exact_bucket_at_the_150_ms_gate():
    import diarizer.request_metrics as metrics

    assert 0.15 in metrics.LATENCY._upper_bounds
