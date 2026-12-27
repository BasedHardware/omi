"""Verify CPU sampler lifetime, privacy boundaries and independent accounting."""

import gc
import re
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from utils import cpu_sampler as cpu

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux thread clocks')


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(cpu, '_started', False)
    monkeypatch.setenv('OMI_CPU_SAMPLER', '1')
    monkeypatch.setenv('OMI_CPU_SAMPLER_FRACTION', '1')


def test_disabled(monkeypatch):
    def series():
        return [s for m in REGISTRY.collect() if m.name.startswith('omi_cpu_') for s in m.samples]

    before = series()
    app = FastAPI()
    worker = Mock()
    monkeypatch.setattr(cpu.threading, 'Thread', worker)
    monkeypatch.delenv('OMI_CPU_SAMPLER')
    cpu.start_cpu_sampler(app)
    monkeypatch.setenv('OMI_CPU_SAMPLER', '1')
    monkeypatch.setenv('OMI_CPU_SAMPLER_FRACTION', '0')
    cpu.start_cpu_sampler(app)
    monkeypatch.setenv('OMI_CPU_SAMPLER_FRACTION', '1')
    cpu.start_cpu_sampler(app)
    worker.assert_not_called()
    assert series() == before


def test_shutdown(monkeypatch):
    app = FastAPI()
    worker = Mock()
    monkeypatch.setattr(cpu.threading, 'Thread', worker)
    cpu.start_cpu_sampler(app)
    assert worker.call_args.kwargs['daemon']
    app.router.on_shutdown[-1]()
    assert worker.call_args.kwargs['target'].__self__.stop.is_set()
    worker.return_value.join.assert_not_called()
    cpu.start_cpu_sampler(app)
    assert worker.call_count == 1


def test_fail_open():
    counter = Mock()
    counter.inc.side_effect = RuntimeError
    run = cpu._Run()
    assert run.timed(lambda: 42, counter)() == 42
    with pytest.raises(ZeroDivisionError):
        run.timed(lambda: 1 / 0, counter)()


@pytest.mark.parametrize('timeout', [True, False])
def test_stop_and_routes(monkeypatch, timeout, caplog):
    caplog.set_level('INFO', logger=cpu.logger.name)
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

    run = cpu._Run()
    counter = Mock()
    monkeypatch.setattr(cpu, '_ROUTE', counter)
    monkeypatch.setattr(cpu, '_LIMIT', 0 if timeout else 3600)
    clock = Mock(wraps=time, monotonic=Mock(return_value=0))
    monkeypatch.setattr(cpu, 'time', clock)
    if not timeout:
        run.extra_ns = 51_000_000
    with TestClient(app) as client:

        def tick(delay):
            if wait.call_count > 1:
                return True
            assert client.get('/v1/conversations/private').json() == 'private'
            assert client.get('/unknown/private').json() == 'private'
            assert client.get('/async').json()
            clock.monotonic.return_value = 2
            return False

        wait = Mock(side_effect=tick)
        monkeypatch.setattr(run.stop, 'wait', wait)
        spent = cost()
        run.run(app)
        assert wait.call_count == 1
        reason = 'time_limit' if timeout else 'slow_tick'
        lines = [r.getMessage() for r in caplog.records if r.name == cpu.logger.name]
        assert lines[0].startswith('cpu_sampler started') and f'reason={reason} cost_s=' in lines[1] and len(lines) == 2
        assert cost() - spent > (0 if timeout else 0.05)
        assert run.stop.is_set() and run.on_gc not in gc.callbacks
        assert app.routes[-3].dependant.call is detail
    assert [c.args for c in counter.labels.call_args_list] == [('/v1/conversations/{conversation_id}',), ('other',)]
    assert counter.labels.return_value.inc.call_count == 2


def cost():
    return sum(s.value for m in cpu._COST.collect() for s in m.samples if s.name.endswith('_total'))


@pytest.mark.parametrize('crash', [True, False])
def test_end_reason(monkeypatch, caplog, crash):
    caplog.set_level('INFO', logger=cpu.logger.name)
    run = cpu._Run()
    if crash:
        monkeypatch.setattr(cpu, '_sample', Mock(side_effect=ValueError('private')))
    else:
        run.stop.set()
    run.run(FastAPI())
    assert f"reason={'error:ValueError' if crash else 'shutdown'} cost_s=" in caplog.text
    assert 'private' not in caplog.text


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sidecar.yaml', 'cloud_run_gmp_backend_integration.yaml'])
def test_scrape_profiles_keep_every_counter(profile):
    text = (Path(cpu._ROOT) / 'deploy' / profile).read_text()
    keeps = [k.strip().strip('\'"') for k in re.findall(r'regex: (.*omi_.*)', text)]
    for counter in (v for v in vars(cpu).values() if isinstance(v, cpu.Counter)):
        name = next(iter(counter.collect())).name + '_total'
        assert any(re.fullmatch(keep, name) for keep in keeps), (profile, name)


def test_rolling_budget():
    history = deque([(0, 0, 0)])
    process = 0
    for tick in range(1, 31):
        # A quiet first ten seconds would trip the old per-tick check.
        process += 20_000_000 if tick <= 5 else 560_000_000
        assert cpu._budget_stop(history, tick * 2, process, tick * 2_000_000) is None
    # Sustained 2% eventually replaces the healthy samples in the window.
    for tick in range(31, 61):
        process += 100_000_000
        if cpu._budget_stop(history, tick * 2, process, tick * 2_000_000) == 'budget':
            break
    assert 31 < tick < 60


def test_first_window_and_runaway():
    history = deque([(0, 0, 0)])
    for tick in range(1, 31):
        stop = cpu._budget_stop(history, tick * 2, tick * 100_000_000, tick * 2_000_000)
        assert stop == ('budget' if tick == 30 else None)
    assert cpu._budget_stop(deque([(0, 0, 0)]), 2, 1_000_000_000, 50_000_001) == 'slow_tick'


def test_module_cap(monkeypatch):
    monkeypatch.setattr(cpu, '_modules', {'none', 'other'})

    def frame(module, root=cpu._ROOT, parent=None):
        code = SimpleNamespace(co_name='private', co_filename=f"{root}/{module.replace('.', '/')}.py")
        return SimpleNamespace(f_globals={'__name__': module}, f_code=code, f_back=parent)

    outer = frame('routers.conversations')
    inner = frame('database.conversations', parent=outer)
    assert cpu._stack(frame('utils.secret', '/site-packages', inner))[1] == 'database.conversations'
    assert cpu._stack(frame('utils.secret', '/site-packages'))[1] == 'none'
    labels = {cpu._stack(frame(f'models.model_{i}'))[1] for i in range(200)}
    assert 'other' in labels and len(cpu._modules) == 150
    assert cpu._stack(inner)[1] == 'database.conversations'
    assert cpu._stack(outer)[1] == 'other'


def test_stack_labels():
    for module, name, expected in [
        ('utils.encryption', 'decrypt', 'encryption'),
        ('gzip', 'write', 'compression'),
        ('json.encoder', 'encode', 'json'),
        ('pydantic.main', 'model_dump', 'serialization'),
        ('pydantic.main', 'model_dump_json', 'serialization'),
        ('pydantic.type_adapter', 'dump_python', 'serialization'),
        ('pydantic_core', 'to_jsonable_python', 'serialization'),
        ('fastapi.encoders', 'jsonable_encoder', 'serialization'),
        ('fastapi.routing', 'serialize_response', 'serialization'),
        ('jwt.api_jwt', 'decode', 'auth'),
        ('google.auth.jwt', 'decode', 'auth'),
        ('pydantic.main', '__init__', 'model_validation'),
        ('google.cloud.firestore_v1._helpers', 'decode_value', 'database_decode'),
        ('unknown', 'private', 'other'),
    ]:
        frame = SimpleNamespace(
            f_globals={'__name__': module}, f_code=SimpleNamespace(co_name=name, co_filename='<dynamic>'), f_back=None
        )
        assert cpu._stack(frame) == (expected, 'none')
    assert cpu._pool(2, 1, SimpleNamespace(name='private_42')) == 'other'


def test_probe_counts_only_active_threads(monkeypatch):
    clocks = Mock(side_effect=[{1: 0, 2: 0, 3: 0}, {1: 1000, 2: 500_000}])
    monkeypatch.setattr(cpu, '_clocks', clocks)
    ident = threading.get_ident()

    def count():
        return sum(s.value for m in cpu._MODULE.collect() for s in m.samples if s.name.endswith('_total'))

    before = count()
    cpu._probe({1: ident, 2: ident, 3: ident})
    assert count() == before + 1


def burn(seconds):
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        sum(range(1000))


def test_mixed_cpu():
    def totals(metric, label):
        return {s.labels[label]: s.value for m in metric.collect() for s in m.samples if s.name.endswith('_total')}

    with ThreadPoolExecutor(1, thread_name_prefix='db') as db, ThreadPoolExecutor(
        1, thread_name_prefix='unknown'
    ) as other:
        run = cpu._Run()
        pools = totals(cpu._POOL, 'pool')
        previous, _ = cpu._sample(None, run.loop)
        start = time.process_time()
        gc.callbacks.append(run.on_gc)
        try:
            first = db.submit(burn, 0.15)
            second = other.submit(burn, 0.15)
            burn(0.15)
            gc.collect(0)
            first.result()
            second.result()
            cpu._sample(previous, run.loop)
        finally:
            gc.callbacks.remove(run.on_gc)
        elapsed = time.process_time() - start
        delta = {k: v - pools.get(k, 0) for k, v in totals(cpu._POOL, 'pool').items()}
        print(delta, elapsed)
        assert all(delta[k] > 0.12 for k in ('db', 'event_loop', 'other'))
        assert run.gc_ns > 0
        assert sum(delta.values()) == pytest.approx(elapsed, rel=0.05)
