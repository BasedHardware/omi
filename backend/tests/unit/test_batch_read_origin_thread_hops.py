"""Batch reads made across raw thread hops keep their caller's Firestore read origin.

2026-12-09 (ro-prod, 24h): backend-integration recorded ~796 reads/s and batch-pipeline-worker
~2,575 reads/s under ``origin="unset"``. Every main.py startup loop already runs under
``start_background_task`` (``task:<name>``); the unset reads come from ``executor.submit`` hops,
which start from an empty context, inside already-attributed batch tasks, and from the worker
pump's own lanes, which are created outside any origin. These tests pin the telemetry-only fix.
"""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from database import firestore_read_origin as origin
from database.batch_privacy_cert import store_site
from database.firestore_read_origin import carry_read_origin, current_read_origin, read_origin
from utils.batch_pipeline import projection
from utils.batch_pipeline import pump as pump_module
from utils.batch_pipeline.projection_prefetch import ChainPrefetch
from utils.executors import db_executor, run_blocking


@pytest.fixture(autouse=True)
def isolated_origins(monkeypatch):
    monkeypatch.setattr(origin, '_known_origins', set())
    token = origin._read_origin.set(None)
    yield
    origin._read_origin.reset(token)


def _in_thread(fn, *args):
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args).result(timeout=5)


def test_a_raw_executor_hop_loses_the_origin_without_carry():
    with read_origin('task:batch_projection_followup'):
        assert _in_thread(current_read_origin) == 'unset'


def test_carry_binds_the_task_origin_in_the_worker_thread_and_resets_it():
    seen = []

    def read(tag):
        seen.append((tag, current_read_origin()))
        return tag

    with read_origin('task:batch_projection_followup'):
        bound = carry_read_origin(read)
    assert _in_thread(bound, 'a') == 'a'
    assert seen == [('a', 'task:batch_projection_followup')]
    # The pool thread is reused: the carried origin must not leak into the next task.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(bound, 'b').result(timeout=5)
        assert pool.submit(current_read_origin).result(timeout=5) == 'unset'
    assert current_read_origin() == 'unset'


def test_carry_keeps_the_function_name_used_for_executor_task_labels():
    def _load():
        return None

    with read_origin('task:batch_projection_followup'):
        bound = carry_read_origin(_load)
    assert bound.__name__ == '_load'


@pytest.mark.parametrize('scope', [None, {'type': 'http', 'route': SimpleNamespace(path='/v2/enrichment/run')}])
def test_carry_is_the_identity_outside_a_job_or_task_origin(scope):
    """Request scopes are never carried: batch_privacy_cert.store_site keys on http origins."""

    def fn():
        return None

    token = origin.bind_read_scope(scope)
    try:
        assert carry_read_origin(fn) is fn
    finally:
        origin.reset_read_scope(token)


def test_carry_never_changes_the_privacy_cert_store_site():
    with read_origin('task:batch_projection_followup'):
        bound = carry_read_origin(store_site)
    assert _in_thread(bound) == _in_thread(store_site) == 'store_intake'


def test_chain_prefetch_scout_and_load_read_under_the_walk_origin():
    seen = []
    links = {None: 'seg-1'}

    class Store:
        def projection_successor(self, key, cursor):
            seen.append(('successor', current_read_origin()))
            return links.get(cursor)

        def read(self, segment_id):
            seen.append(('read', current_read_origin()))
            raise LookupError('stop after the read')

    projector = SimpleNamespace(store=SimpleNamespace(store=Store(), read=Store().read))
    with ThreadPoolExecutor(max_workers=2) as pool:
        prefetch = ChainPrefetch(projector, 'owner-key', 2, executor=pool)
        with read_origin('task:batch_projection_followup'):
            prefetch.advance(None)
        deadline = threading.Event()
        for _ in range(100):
            if ('read', 'task:batch_projection_followup') in seen:
                break
            deadline.wait(0.02)
        assert prefetch.take('seg-1', timeout=5) is None  # the failed load falls back to an inline read
        prefetch.close()
    assert ('successor', 'task:batch_projection_followup') in seen
    assert ('read', 'task:batch_projection_followup') in seen
    assert all(label == 'task:batch_projection_followup' for _, label in seen)


def test_parallel_candidate_lookup_reads_under_the_walk_origin(monkeypatch):
    seen = []

    def closest(owner_id, start, end):
        seen.append((owner_id, start, end, current_read_origin(), threading.current_thread().name))
        return {'id': 'candidate'}

    monkeypatch.setattr(projection.conversations_db, 'get_closest_conversation_to_timestamps', closest)
    binding = SimpleNamespace(owner_id='owner')
    part = SimpleNamespace(capture_at=100.0)
    payload = {'words': [{'timestamp': [0.0, 5.0]}]}
    with read_origin('task:batch_projection_owner_drain'):
        span, future = projection.Projector._start_candidate(None, binding, part, payload)
    assert future.result(timeout=5) == {'id': 'candidate'}
    assert span == (100, 105)
    assert seen[0][:4] == ('owner', 100, 105, 'task:batch_projection_owner_drain')
    assert seen[0][4] != threading.current_thread().name


def test_worker_pump_lanes_and_maintenance_read_under_constant_origins():
    seen = []
    pump = pump_module.Pump.__new__(pump_module.Pump)
    pump._local = object()  # a local scheduler is configured, so maintenance runs
    pump.flights = 2

    async def lane(halt, *, maintain, borrow_when_fresh_busy):
        seen.append(('lane', current_read_origin()))

    async def maintain_loop(halt):
        seen.append(('maintenance', current_read_origin()))
        await halt.wait()

    async def close():
        return None

    pump._lane = lane
    pump._maintain_loop = maintain_loop
    pump._wait_timers = SimpleNamespace(close=close)

    async def run():
        await pump.run(asyncio.Event())
        return current_read_origin()

    assert asyncio.run(run()) == 'unset'
    assert sorted(label for kind, label in seen if kind == 'lane') == [
        pump_module.LANE_READ_ORIGIN,
        pump_module.LANE_READ_ORIGIN,
    ]
    assert ('maintenance', pump_module.MAINTENANCE_READ_ORIGIN) in seen
    assert pump_module.LANE_READ_ORIGIN == 'task:batch_worker_lane'
    assert pump_module.MAINTENANCE_READ_ORIGIN == 'task:batch_worker_maintenance'


def test_worker_lane_origin_reaches_run_blocking_threads():
    async def lane():
        return await run_blocking(db_executor, current_read_origin)

    async def run():
        with read_origin(pump_module.LANE_READ_ORIGIN):
            task = asyncio.create_task(lane())
        return await task

    assert asyncio.run(run()) == 'task:batch_worker_lane'
