"""One failed owner, row or phase of the recovery sweep must not keep the rest from running."""

import asyncio
import operator
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from database import conversations_v3 as store
from database.recording_purge_proof import Refused
from utils.conversations.v3 import purge_plan
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import backfill, handoff, memory, metrics, recovery_sweep, service

STALE = datetime.now(timezone.utc) - timedelta(hours=1)
WAKE_ERROR = RuntimeError('synthetic queue error')


class Scans:
    """The sweep's collection-group scans, answered by the first filtered field."""

    def __init__(self):
        self.rows = {'v3_pending': [], 'v3_process_pending': [], 'v3_audio_purge_pending': []}
        self.broken = set()
        self.stale_pages = 0
        self.stale_reads = 0
        self.processing_reads = 0
        self.counts = []

    def document(self, path):
        return SimpleNamespace(path=path)

    def add(self, field, uid, cid, **row):
        path = f'users/{uid}/conversations/{cid}'
        stored = {field: True, 'v3_pending_since': STALE, **row}
        if field == 'v3_process_pending':
            stored.setdefault('finished_at', STALE)
        doc = SimpleNamespace(exists=True, to_dict=lambda: dict(stored))
        doc.reference = SimpleNamespace(path=path, get=lambda **_: doc)
        self.rows[field].append(doc)

    def collection_group(self, _name):
        return Scan(self)


class Scan:
    def __init__(self, scans):
        self.scans, self.field = scans, None
        self.after = None
        self.fields = None
        self.bounds = []

    def where(self, *, filter):
        self.field = self.field or filter.field_path
        if filter.field_path == 'v3_pending_since':
            self.bounds.append((filter.op_string, filter.value))
        return self

    def order_by(self, *_args):
        return self

    def limit(self, cap):
        self.cap = cap
        return self

    def select(self, fields):
        self.fields = fields
        return self

    def start_after(self, cursor):
        self.after = (
            cursor if isinstance(cursor, (list, tuple)) else [cursor.to_dict()['v3_pending_since'], cursor.reference]
        )
        return self

    def pending(self):
        match = {'>=': operator.ge, '<=': operator.le, '<': operator.lt}
        rows = [
            doc
            for doc in self.scans.rows['v3_pending']
            if all(match[op](doc.to_dict()['v3_pending_since'], value) for op, value in self.bounds)
        ]
        return sorted(rows, key=lambda doc: (doc.to_dict()['v3_pending_since'], doc.reference.path))

    def count(self):
        assert self.field == 'v3_pending' and self.fields is None

        def get(*, timeout, retry):
            assert timeout == 5 and retry is None
            self.scans.counts.append(self.bounds)
            return [[SimpleNamespace(value=len(self.pending()))]]

        return SimpleNamespace(get=get)

    def stream(self):
        if self.field in self.scans.broken:
            raise RuntimeError('synthetic scan error')
        rows = self.scans.rows[self.field]
        if self.field == 'v3_pending':
            self.scans.stale_pages += 1
            assert self.fields == ['v3_pending_since']
            rows = self.pending()
            if self.after:
                since, ref = self.after
                rows = [r for r in rows if (r.to_dict()['v3_pending_since'], r.reference.path) > (since, ref.path)]
            self.scans.stale_reads += len(rows[: self.cap])
        if self.field == 'v3_process_pending':
            assert 'transcript_segments' not in self.fields
            rows = sorted(rows, key=lambda doc: doc.reference.path)
            if self.after:
                rows = [r for r in rows if r.reference.path > self.after[-1].path]
            self.scans.processing_reads += len(rows[: self.cap])
        return rows[: self.cap]


@pytest.fixture
def sweep(monkeypatch):
    async def inline(_pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    scans = Scans()
    state = SimpleNamespace(
        scans=scans, attempts=[], woken=[], purged=[], fails=set(), redrive=AsyncMock(return_value=None)
    )
    state.backfills = AsyncMock(return_value=0)
    state.cache = {}
    redis = Mock(
        get=state.cache.get, delete=state.cache.pop, set=lambda key, value, ex: state.cache.update({key: value})
    )
    monkeypatch.setattr(recovery_sweep, '_sweep_redis', lambda: redis)
    monkeypatch.setattr(recovery_sweep, 'redis_key', lambda key: key)

    def enqueue(uid, **_):
        state.attempts.append(uid)
        if uid in state.fails or 'all' in state.fails:
            raise WAKE_ERROR
        state.woken.append(uid)

    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    monkeypatch.setattr(service, 'run_blocking', inline)
    monkeypatch.setattr(recovery_sweep, 'run_blocking', inline)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: scans)
    monkeypatch.setattr(recovery_sweep, 'multipart_transcript_reclamation_enabled', lambda: False)
    monkeypatch.setattr(handoff, 'step', lambda *_: None)
    monkeypatch.setattr(service, 'enqueue', enqueue)
    monkeypatch.setattr(service, 'purge_audio', lambda uid, rid: state.purged.append((uid, rid)))
    monkeypatch.setattr(memory, 'redrive_pending', state.redrive)
    monkeypatch.setattr(backfill, 'start_planned', state.backfills)
    return state


PARTS = '/v1/conversations-v3/sweep-transcript-parts'


async def post_sweep(path='/v1/conversations-v3/sweep'):
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.verify_cloud_tasks_oidc] = lambda: 0
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        return await client.post(path)


def steps(phase, outcome):
    return metrics.SWEEP_STEPS.labels(phase, outcome)._value.get()


@pytest.mark.asyncio
async def test_parts_route_is_internal_and_requires_task_oidc():
    app = FastAPI()
    app.include_router(route.router)
    assert PARTS not in app.openapi()['paths']
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.post(PARTS)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [None, 'client', 'disabled', 'retirement', 'timeout'])
async def test_only_transcript_parts_run_even_on_failure(sweep, monkeypatch, failure):
    def forbidden(*args, **kwargs):
        pytest.fail('parts-only sweep reached unrelated work')

    for module, names in (
        (
            service,
            (
                'sweep',
                '_sweep_processing',
                '_sweep_audio_purges',
                'purge_audio',
                'enqueue',
                'drain_backfill',
            ),
        ),
        (memory, ('redrive_pending',)),
        (backfill, ('start_planned', 'run_step', 'enqueue_step')),
        (service.transcript_multipart, ('prepare_write',)),
        (
            service.models,
            (
                'outline',
                'background_outline',
                'live_title',
                'short_tasks',
                'notes_client',
                'get_or_create_omi_gateway_llm',
            ),
        ),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)

    client = Mock(return_value=sweep.scans, side_effect=OSError if failure == 'client' else None)
    monkeypatch.setattr(recovery_sweep, 'get_data_plane_firestore_client', client)
    monkeypatch.setattr(recovery_sweep, 'multipart_transcript_reclamation_enabled', lambda: failure != 'disabled')
    retire = Mock(return_value=3, side_effect=OSError if failure == 'retirement' else None)
    monkeypatch.setattr(recovery_sweep.transcript_part_retirement, 'sweep_due_parts', retire)
    if failure == 'timeout':
        monkeypatch.setitem(recovery_sweep.PHASE_SECONDS, 'transcript_parts', 0)
        inline = recovery_sweep.run_blocking

        async def stall(pool, fn, *args, **kwargs):
            if fn is retire:
                await asyncio.Event().wait()
            return await inline(pool, fn, *args, **kwargs)

        monkeypatch.setattr(recovery_sweep, 'run_blocking', stall)

    phase = 'client' if failure == 'client' else 'transcript_parts'
    failed, finished = steps(phase, 'failed'), steps('transcript_parts', 'finished')
    response = await asyncio.wait_for(post_sweep(PARTS), timeout=2)
    client.assert_called_once_with()
    assert response.status_code == (500 if failure else 200)
    assert steps(phase, 'failed') == failed + int(bool(failure))
    assert steps('transcript_parts', 'finished') == finished + int(not failure)
    if failure in (None, 'retirement'):
        retire.assert_called_once()
        assert retire.call_args.kwargs == {'firestore_client': sweep.scans, 'raise_on_error': True}
    else:
        retire.assert_not_called()
    if not failure:
        assert response.json() == {'outcome': 'finished'}


@pytest.mark.asyncio
async def test_a_failed_first_owner_does_not_stop_the_second_or_a_pending_purge(sweep):
    sweep.scans.add('v3_process_pending', 'first', 'r')
    sweep.scans.add('v3_process_pending', 'second', 'r')
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')
    sweep.fails.add('first')
    failed, purges = steps('processing', 'failed'), steps('audio_purges', 'finished')

    response = await post_sweep()

    assert response.status_code == 500
    assert sweep.woken == ['second']
    assert sweep.purged == [('third', 'released')]
    sweep.redrive.assert_awaited_once()
    sweep.backfills.assert_awaited_once()
    assert steps('processing', 'failed') == failed + 1
    assert steps('audio_purges', 'finished') == purges + 1


@pytest.mark.asyncio
async def test_a_sweep_without_failures_still_answers_with_its_counts(sweep):
    sweep.scans.add('v3_process_pending', 'first', 'r')
    sweep.scans.add('v3_process_pending', 'second', 'c')
    response = await post_sweep()
    assert response.status_code == 200
    assert response.json() == {'enqueued': 2, 'backfill_started': 0}


@pytest.mark.asyncio
@pytest.mark.parametrize('value', [None, 'true', 'nonsense'])
async def test_paused_audio_purges_stay_owed_and_every_other_phase_runs(sweep, monkeypatch, value):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME', 'false')
    if value is None:
        monkeypatch.delenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED')
    else:
        monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', value)
    written = Mock()
    monkeypatch.setattr(service.conversations_db, 'update_conversation', written)
    sweep.scans.add('v3_process_pending', 'first', 'r')
    sweep.scans.add('v3_process_pending', 'second', 'c')
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')
    # Not even the scan runs: it cannot fail or time out while paused.
    sweep.scans.broken.add('v3_audio_purge_pending')
    counts = {o: steps('audio_purges', o) for o in ('paused', 'finished', 'failed')}
    parts, summaries = steps('transcript_parts', 'finished'), steps('memory', 'finished')

    response = await post_sweep()

    assert response.status_code == 200
    assert response.json() == {'enqueued': 2, 'backfill_started': 0}
    assert sweep.purged == []
    written.assert_not_called()
    assert steps('audio_purges', 'paused') == counts['paused'] + 1
    assert [steps('audio_purges', o) for o in ('finished', 'failed')] == [counts['finished'], counts['failed']]
    assert (steps('transcript_parts', 'finished'), steps('memory', 'finished')) == (parts + 1, summaries + 1)
    sweep.redrive.assert_awaited_once()
    sweep.backfills.assert_awaited_once()

    # Resuming runs exactly what was left owed.
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'false')
    sweep.scans.broken.clear()
    assert (await post_sweep()).status_code == 200
    assert sweep.purged == [('third', 'released')]


@pytest.mark.asyncio
async def test_a_queue_outage_ends_each_wake_phase_early_but_not_the_sweep(sweep):
    for i in range(10):
        sweep.scans.add('v3_process_pending', f'owed{i}', 'a')
        sweep.scans.add('v3_process_pending', f'owed{i}', 'b')
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')
    sweep.fails.add('all')
    stopped = steps('processing', 'stopped')

    assert (await post_sweep()).status_code == 500

    # Three distinct owners per phase; an owner whose wake failed is not tried again for its next row.
    assert sweep.attempts == ['owed0', 'owed1', 'owed2']
    assert sweep.purged == [('third', 'released')]
    sweep.redrive.assert_awaited_once()
    assert steps('processing', 'stopped') == stopped + 1


@pytest.mark.asyncio
async def test_scattered_failures_do_not_end_the_wake_phase(sweep):
    owners = [f'u{i}' for i in range(9)]
    for uid in owners:
        sweep.scans.add('v3_process_pending', uid, 'r')
    sweep.fails.update(uid for i, uid in enumerate(owners) if i % 3)
    with pytest.raises(service.SweepIncomplete):
        await service.sweep()
    assert sweep.attempts == owners


@pytest.mark.asyncio
async def test_an_unreadable_end_record_does_not_hide_later_rows(sweep, monkeypatch):
    for uid in ('bad', 'good'):
        sweep.scans.add('v3_process_pending', uid, 'c', **{service.policy.END_RECORD: True})
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')

    def repair(uid, _row):
        if uid == 'bad':
            raise OSError('synthetic storage error')
        return {}

    monkeypatch.setattr(service.conversations_db, 'end_record_repair', repair)
    assert (await post_sweep()).status_code == 500
    assert sweep.attempts == ['good']
    assert sweep.purged == [('third', 'released')]


@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['v3_process_pending'])
async def test_a_failed_scan_does_not_stop_later_phases(sweep, field):
    sweep.scans.broken.add(field)
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')
    assert (await post_sweep()).status_code == 500
    assert sweep.purged == [('third', 'released')]
    sweep.redrive.assert_awaited_once()


def test_total_sweep_budget_leaves_response_time_under_scheduler_deadline():
    seconds = (
        recovery_sweep.CLIENT_SECONDS + sum(recovery_sweep.PHASE_SECONDS.values()) + recovery_sweep.BACKFILL_SECONDS
    )
    assert seconds <= 555
    assert recovery_sweep.PROCESSING_WORK_SECONDS < recovery_sweep.PHASE_SECONDS['processing']


@pytest.mark.asyncio
async def test_stalled_planned_backfill_cannot_run_out_the_scheduler_deadline(sweep, monkeypatch):
    monkeypatch.setattr(recovery_sweep, 'BACKFILL_SECONDS', 0)
    sweep.backfills.side_effect = asyncio.Event().wait
    failed = steps('backfill', 'failed')
    assert (await asyncio.wait_for(post_sweep(), timeout=2)).status_code == 500
    assert steps('backfill', 'failed') == failed + 1


NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_summaries_take_unused_slots_and_resume_after_soft_stop(sweep, monkeypatch):
    for i in range(256):
        sweep.scans.add('v3_process_pending', f'c{i:03}', 'c')
    monkeypatch.setattr(recovery_sweep, 'PROCESSING_WORK_SECONDS', 0)
    assert await service.sweep() == 32
    monkeypatch.setattr(recovery_sweep, 'PROCESSING_WORK_SECONDS', 65)
    assert await service.sweep() == 224
    assert sweep.attempts == [f'c{i:03}' for i in range(256)]
    assert not sweep.cache


@pytest.mark.asyncio
async def test_failed_silence_never_hands_off_or_falls_back(sweep, monkeypatch):
    sweep.scans.add('v3_process_pending', 'late', 'c', finished_at=NOW - timedelta(days=2))
    monkeypatch.setattr(service.writers, 'prepare_sweep_summary', Mock(side_effect=OSError))
    handoff_task = Mock()
    monkeypatch.setattr(service, '_sweep_summary_task', handoff_task)
    assert await service._sweep_processing(sweep.scans, NOW, set()) == 1
    handoff_task.assert_not_called()
    assert not sweep.attempts


@pytest.mark.asyncio
async def test_controlled_tick_never_falls_through_to_ordinary_paging(sweep, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME', 'true')
    sweep.scans.broken.add('v3_audio_purge_pending')
    # No readable control in this client. Other phases still make progress.
    assert (await post_sweep()).status_code == 500
    assert not sweep.purged
    sweep.redrive.assert_awaited_once()


@pytest.mark.asyncio
async def test_disabled_control_makes_zero_control_reads(sweep, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME', 'false')
    tick = Mock(side_effect=AssertionError)
    monkeypatch.setattr(service.controlled_purge.control, 'tick', tick)
    assert (await post_sweep()).status_code == 200
    tick.assert_not_called()


@pytest.mark.parametrize('pages', [7, 20])
def test_frozen_selection_reaches_past_deferred_pages(monkeypatch, pages):
    cutoff = datetime.now(timezone.utc)

    def page(client, cursor, size, tx=None):
        start = cursor.index + 1 if cursor else 0
        return [
            SimpleNamespace(
                index=i,
                reference=SimpleNamespace(path=f'users/u{i:06}/conversations/root'),
                to_dict=lambda i=i: {'v3_audio_purge_retry_after': cutoff + timedelta(days=int(i < 1000))},
            )
            for i in range(start, min(start + size, pages * 1000))
        ]

    monkeypatch.setattr(purge_plan.queries, 'pending', page)
    counts = Counter()
    due, _ = purge_plan.candidates(None, cutoff, pages * 1000 + 1, set(), counts)
    assert len(due) == (pages - 1) * 1000 and counts['deferred'] == 1000 and due == sorted(due)
    with pytest.raises(Refused, match='scan_budget'):
        purge_plan.candidates(None, cutoff, 1000, set(), Counter())
    monkeypatch.setattr(purge_plan.queries, 'pending', lambda c, cur, n, tx: page(c, None, n))
    with pytest.raises(Refused, match='cursor'):
        purge_plan.candidates(None, cutoff, 2000, set(), Counter())


@pytest.mark.asyncio
async def test_cancelled_controlled_sweep_fences_late_executor(monkeypatch):
    from threading import Event

    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME', 'true')
    runner = service.controlled_purge
    started, release, finished = Event(), Event(), Event()
    late = []

    def delayed(client, row, cancelled):
        started.set()
        release.wait(10)
        late.append(cancelled.is_set())
        finished.set()
        return True

    row = dict(epoch=1, stopped=False, lease=None, remaining=1)
    tick = Mock(return_value=row)
    stop = Mock()
    monkeypatch.setattr(runner.control, 'tick', tick)
    monkeypatch.setattr(runner.control, 'stop', stop)
    monkeypatch.setattr(runner, 'execute', delayed)
    task = asyncio.create_task(runner.sweep(None))
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert await asyncio.to_thread(finished.wait, 10)
    assert late == [True]
    tick.assert_called_once()
    stop.assert_called_once_with(None, 'timeout', expected=1, failure='unknown')
