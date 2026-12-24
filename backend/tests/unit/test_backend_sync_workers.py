"""Process-boundary checks for the opt-in backend-sync supervisor."""

import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest

from config.batch_pipeline_refused_speech import refused_speech_dir
from config.backend_sync_workers import opted_in, staging_telemetry_enabled, worker_budget
from utils.executors import MonitoredThreadPoolExecutor


def test_worker_option_requires_service_and_supervisor(monkeypatch):
    monkeypatch.setenv('OMI_BACKEND_SYNC_WORKERS', '2')
    monkeypatch.setenv('OMI_SYNC_WORKER_DIRECTORY', '/tmp/test')
    monkeypatch.setenv('K_SERVICE', 'backend-sync-backfill')
    assert not opted_in()
    assert worker_budget(32) == 32
    assert worker_budget(4) == 4
    assert worker_budget(16) == 16

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.delenv('OMI_SYNC_WORKER_DIRECTORY')
    assert opted_in()
    assert worker_budget(32) == 32
    assert worker_budget(4) == 4
    assert worker_budget(16) == 16

    monkeypatch.setenv('OMI_SYNC_WORKER_DIRECTORY', '/tmp/test')
    assert worker_budget(32) == 16
    assert worker_budget(4) == 2
    assert worker_budget(16) == 8
    assert worker_budget(1) == 1
    assert worker_budget(0) == 0
    assert worker_budget(-1) == -1
    for invalid in (0, -1):
        with pytest.raises(ValueError, match='max_workers'):
            MonitoredThreadPoolExecutor('invalid', max_workers=invalid)


@pytest.mark.parametrize(
    ('service', 'deployment', 'workers', 'supervised', 'telemetry'),
    [
        ('backend-sync-staging', 'staging', None, False, True),
        ('backend-sync-staging', 'staging', '2', True, True),
        ('backend-sync-staging', 'prod', '2', False, False),
        ('backend-sync-staging', '', '2', False, False),
        ('backend-sync-backfill-staging', 'staging', '2', False, False),
        ('backend-sync', 'prod', None, False, True),
        ('backend-sync', 'prod', '2', True, True),
    ],
)
def test_sync_worker_and_telemetry_service_gate(monkeypatch, service, deployment, workers, supervised, telemetry):
    monkeypatch.setenv('K_SERVICE', service)
    monkeypatch.setenv('OMI_DEPLOYMENT', deployment)
    if workers is None:
        monkeypatch.delenv('OMI_BACKEND_SYNC_WORKERS', raising=False)
    else:
        monkeypatch.setenv('OMI_BACKEND_SYNC_WORKERS', workers)
    assert opted_in() is supervised
    assert staging_telemetry_enabled() is telemetry


_APP = '''
import asyncio
import os
from pathlib import Path
from fastapi import FastAPI
from prometheus_client import Counter, Gauge, Histogram
from utils.conversations.final_pass_sync import _final_pass_slot
from utils.metrics import LLM_GATEWAY_CIRCUIT_OPEN
from utils.sync.worker_maintenance import run_instance_maintenance
from utils.sync.worker_metrics import start_worker_metrics

app = FastAPI()
events = Counter('fixture_events', 'Orders completed')
duration = Histogram('fixture_duration_seconds', 'Work duration')
inflight = Gauge('omi_pinecone_mutations_inflight', 'Active work')
live = Gauge('fixture_owner', 'Leader PID')
directory = os.environ['OMI_SYNC_WORKER_DIRECTORY']

@app.on_event('startup')
async def startup():
    inflight.set(1)
    app.state.scrape = await start_worker_metrics(directory)
    app.state.lease_task = asyncio.create_task(run_instance_maintenance(directory, lambda: live.set(os.getpid())))

@app.on_event('shutdown')
async def shutdown():
    app.state.scrape.close()
    await app.state.scrape.wait_closed()

@app.get('/')
async def work():
    events.inc()
    duration.observe(0.1)
    return os.getpid()

@app.get('/worker')
async def worker():
    return os.getpid()


@app.get('/circuit/{pid}')
async def open_circuit(pid: int):
    if os.getpid() != pid:
        return False
    LLM_GATEWAY_CIRCUIT_OPEN.set(1)
    return True


@app.get('/slot/{pid}')
async def final_pass_slot(pid: int, hold: bool = False):
    if os.getpid() != pid:
        return 'other'
    with _final_pass_slot() as acquired:
        if not acquired:
            return 'busy'
        if hold:
            (Path(directory) / 'fixture-held').touch()
            while not (Path(directory) / 'fixture-release').exists():
                await asyncio.sleep(0.01)
        return 'acquired'


@app.get('/slot-held')
async def slot_held():
    return (Path(directory) / 'fixture-held').exists()


@app.get('/slot-release')
async def slot_release():
    (Path(directory) / 'fixture-release').touch()


@app.get('/slow')
async def slow():
    inflight.inc()
    try:
        await asyncio.sleep(1)
        return 'drained'
    finally:
        inflight.dec()
'''


def _port() -> int:
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def _read(port: int, path: str = '/') -> str:
    with urlopen(f'http://127.0.0.1:{port}{path}', timeout=5) as response:
        return response.read().decode()


def _until(predicate, *, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if result := predicate():
                return result
        except URLError:
            pass
        time.sleep(0.05)
    raise AssertionError('condition did not become true')


def _sample(port, metric):
    lines = _read(port, '/metrics').splitlines()
    values = [float(line.split()[1]) for line in lines if line.startswith(f'{metric} ')]
    assert len(values) <= 1
    return values[0] if values else 0


@pytest.mark.slow
def test_metrics_and_maintenance_across_worker_replacement_and_term(tmp_path):
    (tmp_path / 'fixture_app.py').write_text(_APP)
    (tmp_path / 'run.py').write_text(
        "from backend_server import run_workers\n"
        "if __name__ == '__main__':\n"
        "    import sys\n"
        "    run_workers('fixture_app:app', int(sys.argv[1]))\n"
    )
    port = _port()
    scrape_port = _port()
    backend_path = Path(__file__).resolve().parents[2]
    env = dict(
        os.environ,
        K_SERVICE='backend-sync',
        OMI_BACKEND_SYNC_WORKERS='2',
        PROMETHEUS_SIDECAR_PORT=str(scrape_port),
        PYTHONPATH=str(backend_path),
    )
    with (tmp_path / 'workers.log').open('w+') as log, subprocess.Popen(
        [sys.executable, str(tmp_path / 'run.py'), str(port)],
        cwd=tmp_path,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    ) as parent:
        try:
            _until(lambda: _sample(scrape_port, 'omi_pinecone_mutations_inflight') == 2)
            leader = int(_until(lambda: _sample(scrape_port, 'fixture_owner')))
            follower = int(_until(lambda: (pid := int(_read(port, '/worker'))) != leader and pid))
            assert _sample(scrape_port, 'llm_gateway_circuit_open') == 0
            _until(lambda: _read(port, f'/circuit/{follower}') == 'true')
            assert _sample(scrape_port, 'llm_gateway_circuit_open') == 1

            with ThreadPoolExecutor(max_workers=1) as client:
                held = client.submit(
                    _until, lambda: (result := _read(port, f'/slot/{leader}?hold=true')) != '"other"' and result
                )
                try:
                    _until(lambda: _read(port, '/slot-held') == 'true')
                    _until(lambda: (result := _read(port, f'/slot/{follower}')) != '"other"' and result == '"busy"')
                finally:
                    _read(port, '/slot-release')
                assert held.result(timeout=5) == '"acquired"'
                _until(lambda: _read(port, f'/slot/{follower}') == '"acquired"')

            completed = 16
            for _ in range(completed):
                _read(port)
            assert _sample(scrape_port, 'fixture_events_total') == completed
            assert _sample(scrape_port, 'fixture_duration_seconds_count') == completed

            left_by_killed, left_at_exit = (tmp_path / refused_speech_dir(pid) for pid in (leader, follower))
            for left in (left_by_killed, left_at_exit):
                left.mkdir(parents=True)
                (left / 'audio.bin').touch()
            os.kill(leader, signal.SIGKILL)
            _until(lambda: _sample(scrape_port, 'fixture_owner') not in (0, leader))
            _until(lambda: _sample(scrape_port, 'omi_pinecone_mutations_inflight') == 2)
            assert _sample(scrape_port, 'fixture_events_total') == completed
            assert _sample(scrape_port, 'fixture_duration_seconds_count') == completed
            assert not left_by_killed.exists() and left_at_exit.exists()
            _read(port)
            assert _sample(scrape_port, 'fixture_events_total') == completed + 1

            with ThreadPoolExecutor(max_workers=1) as client:
                inflight = client.submit(_read, port, '/slow')
                _until(lambda: _sample(scrape_port, 'omi_pinecone_mutations_inflight') == 3)
                started = time.monotonic()
                parent.terminate()
                assert inflight.result(timeout=5) == '"drained"'
                assert parent.wait(timeout=9) == 0
                assert time.monotonic() - started < 9
            assert not left_at_exit.exists()
        finally:
            if parent.poll() is None:
                parent.terminate()
                try:
                    parent.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    parent.kill()
                    parent.wait()
