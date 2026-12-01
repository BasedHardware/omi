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

from config.backend_sync_workers import opted_in, worker_budget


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


_APP = '''
import asyncio
import os
from fastapi import FastAPI
from prometheus_client import Counter, Gauge, Histogram
from utils.sync.worker_maintenance import run_instance_maintenance
from utils.sync.worker_metrics import start_worker_metrics

app = FastAPI()
events = Counter('fixture_events', 'Orders completed')
duration = Histogram('fixture_duration_seconds', 'Work duration')
inflight = Gauge('omi_executor_task_active', 'Active work')
live = Gauge('fixture_owner', 'Leader PID')
directory = os.environ['OMI_SYNC_WORKER_DIRECTORY']

@app.on_event('startup')
async def startup():
    inflight.set(1)
    app.state.scrape = start_worker_metrics(directory)
    app.state.lease_task = asyncio.create_task(run_instance_maintenance(directory, lambda: live.set(os.getpid())))

@app.get('/')
async def work():
    events.inc()
    duration.observe(0.1)
    return os.getpid()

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
            _until(lambda: _sample(scrape_port, 'omi_executor_task_active') == 2)
            leader = int(_until(lambda: _sample(scrape_port, 'fixture_owner')))
            completed = 16
            for _ in range(completed):
                _read(port)
            assert _sample(scrape_port, 'fixture_events_total') == completed
            assert _sample(scrape_port, 'fixture_duration_seconds_count') == completed

            os.kill(leader, signal.SIGKILL)
            _until(lambda: _sample(scrape_port, 'fixture_owner') not in (0, leader))
            _until(lambda: _sample(scrape_port, 'omi_executor_task_active') == 2)
            assert _sample(scrape_port, 'fixture_events_total') == completed
            assert _sample(scrape_port, 'fixture_duration_seconds_count') == completed
            _read(port)
            assert _sample(scrape_port, 'fixture_events_total') == completed + 1

            with ThreadPoolExecutor(max_workers=1) as client:
                inflight = client.submit(_read, port, '/slow')
                _until(lambda: _sample(scrape_port, 'omi_executor_task_active') == 3)
                started = time.monotonic()
                parent.terminate()
                assert inflight.result(timeout=5) == '"drained"'
                assert parent.wait(timeout=9) == 0
                assert time.monotonic() - started < 9
        finally:
            if parent.poll() is None:
                parent.terminate()
                try:
                    parent.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    parent.kill()
                    parent.wait()
