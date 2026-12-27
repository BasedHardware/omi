import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from utils import cpu_sampler as cpu


def test_disabled(monkeypatch):
    app = Mock()
    monkeypatch.delenv('OMI_CPU_SAMPLER', raising=False)
    cpu.start_cpu_sampler(app)
    monkeypatch.setenv('OMI_CPU_SAMPLER', '1')
    monkeypatch.setattr(sys, 'platform', 'darwin')
    cpu.start_cpu_sampler(app)
    assert not app.mock_calls


def test_fail_open():
    counter = Mock()
    counter.inc.side_effect = RuntimeError
    assert cpu._timed(lambda: 42, counter)() == 42
    with pytest.raises(ZeroDivisionError):
        cpu._timed(lambda: 1 / 0, counter)()


@pytest.mark.skipif(sys.platform != 'linux', reason='procfs')
def test_routes(monkeypatch):
    app = FastAPI()

    @app.get('/v1/conversations/{conversation_id}')
    def detail(conversation_id: str):
        return conversation_id

    @app.get('/unknown/{value}')
    def unknown(value: str):
        return value

    @app.get('/async')
    async def coroutine():
        return True

    monkeypatch.setenv('OMI_CPU_SAMPLER', '1')
    counter = Mock()
    monkeypatch.setattr(cpu, '_ROUTE', counter)
    cpu.start_cpu_sampler(app)
    with TestClient(app) as client:
        assert client.get('/v1/conversations/private').json() == 'private'
        assert client.get('/unknown/private').json() == 'private'
        assert client.get('/async').json()
    assert [c.args for c in counter.labels.call_args_list] == [('detail',), ('other',)]
    assert counter.labels.return_value.inc.call_count == 2


def burn(seconds):
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        sum(range(1000))


@pytest.mark.skipif(sys.platform != 'linux', reason='procfs')
def test_mixed_cpu():
    def totals():
        return {s.labels['pool']: s.value for m in cpu._GROUP.collect() for s in m.samples if s.name.endswith('_total')}

    with ThreadPoolExecutor(1, thread_name_prefix='db') as db, ThreadPoolExecutor(
        1, thread_name_prefix='unknown'
    ) as other:
        loop = threading.get_native_id()
        before = totals()
        previous = cpu._sample(None, loop)
        start = time.process_time()
        first = db.submit(burn, 0.15)
        second = other.submit(burn, 0.15)
        burn(0.15)
        first.result()
        second.result()
        cpu._sample(previous, loop)
        elapsed = time.process_time() - start
        delta = {k: v - before.get(k, 0) for k, v in totals().items()}
        print(delta, elapsed)
        assert all(delta[k] > 0.12 for k in ('db', 'event_loop', 'other'))
        assert sum(delta.values()) == pytest.approx(elapsed, rel=0.05)
