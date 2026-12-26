"""One failed owner, row or phase of the recovery sweep must not keep the rest from running."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from database import conversations_v3 as store
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import backfill, handoff, memory, metrics, recovery_sweep, service

STALE = datetime.now(timezone.utc) - timedelta(hours=1)
WAKE_ERROR = RuntimeError('synthetic queue error')


class Scans:
    """The sweep's collection-group scans, answered by the first filtered field."""

    def __init__(self):
        self.rows = {'v3_pending': [], 'v3_process_pending': [], 'v3_audio_purge_pending': [], 'v3_hidden_until': []}
        self.broken = set()
        self.stale_pages = 0

    def document(self, path):
        return SimpleNamespace(path=path)

    def add(self, field, uid, cid, **row):
        path = f'users/{uid}/conversations/{cid}'
        stored = {field: True, 'v3_pending_since': STALE, **row}
        self.rows[field].append(SimpleNamespace(reference=SimpleNamespace(path=path), to_dict=lambda: dict(stored)))

    def collection_group(self, _name):
        return Scan(self)


class Scan:
    def __init__(self, scans):
        self.scans, self.field = scans, None
        self.after = None
        self.fields = None

    def where(self, *, filter):
        self.field = self.field or filter.field_path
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
        self.after = cursor if isinstance(cursor, list) else [cursor.to_dict()['v3_pending_since'], cursor.reference]
        return self

    def stream(self):
        if self.field in self.scans.broken:
            raise RuntimeError('synthetic scan error')
        rows = self.scans.rows[self.field]
        if self.field == 'v3_pending':
            self.scans.stale_pages += 1
            assert self.fields == ['v3_pending_since']
            if self.after:
                since, ref = self.after
                rows = [r for r in rows if (r.to_dict()['v3_pending_since'], r.reference.path) > (since, ref.path)]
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

    monkeypatch.setattr(service, 'run_blocking', inline)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: scans)
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)
    monkeypatch.setattr(service, 'multipart_transcript_reclamation_enabled', lambda: False)
    monkeypatch.setattr(handoff, 'step', lambda *_: None)
    monkeypatch.setattr(service, 'enqueue', enqueue)
    monkeypatch.setattr(service, 'purge_audio', lambda uid, rid: state.purged.append((uid, rid)))
    monkeypatch.setattr(memory, 'redrive_pending', state.redrive)
    monkeypatch.setattr(backfill, 'start_planned', state.backfills)
    return state


async def post_sweep():
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.verify_cloud_tasks_oidc] = lambda: 0
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        return await client.post('/v1/conversations-v3/sweep')


def steps(phase, outcome):
    return metrics.SWEEP_STEPS.labels(phase, outcome)._value.get()


@pytest.mark.asyncio
async def test_a_failed_first_owner_does_not_stop_the_second_or_a_pending_purge(sweep):
    sweep.scans.add('v3_pending', 'first', 'r')
    sweep.scans.add('v3_pending', 'second', 'r')
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')
    sweep.fails.add('first')
    failed, purges = steps('stale_owners', 'failed'), steps('audio_purges', 'finished')

    response = await post_sweep()

    assert response.status_code == 500
    assert sweep.woken == ['second']
    assert sweep.purged == [('third', 'released')]
    sweep.redrive.assert_awaited_once()
    sweep.backfills.assert_awaited_once()
    assert steps('stale_owners', 'failed') == failed + 1
    assert steps('audio_purges', 'finished') == purges + 1


@pytest.mark.asyncio
async def test_the_end_of_hidden_speech_comes_after_everything_else(sweep, monkeypatch):
    sweep.scans.add('v3_hidden_until', 'first', 'hidden')
    sweep.scans.add('v3_audio_purge_pending', 'second', 'released')
    ended = lambda _client, uid, rid, _now: sweep.purged.append(('ended', uid, rid)) or 'erased'
    sweep.redrive.side_effect = lambda *_: sweep.purged.append('memory') or 0
    monkeypatch.setattr(service.conversations_v3_hidden_speech, 'end', ended)
    assert (await post_sweep()).status_code == 200
    assert sweep.purged == [('second', 'released'), 'memory', ('ended', 'first', 'hidden')]


@pytest.mark.asyncio
async def test_hidden_speech_that_cannot_be_ended_does_not_keep_the_purges_waiting(sweep, monkeypatch):
    for i in range(10):
        sweep.scans.add('v3_hidden_until', f'owner{i}', 'hidden')
    sweep.scans.add('v3_audio_purge_pending', 'second', 'released')
    asked, stopped = [], steps('hidden_speech', 'stopped')

    def unreachable(_client, uid, _rid, _now):
        asked.append(uid)
        if uid == 'owner1':
            return 'cut'
        raise RuntimeError('synthetic')

    monkeypatch.setattr(service.conversations_v3_hidden_speech, 'end', unreachable)
    assert (await post_sweep()).status_code == 500
    assert asked == ['owner0', 'owner1', 'owner2', 'owner3', 'owner4'], 'three failures in a row'
    assert sweep.purged == [('second', 'released')]
    assert steps('hidden_speech', 'stopped') == stopped + 1


@pytest.mark.asyncio
async def test_the_end_of_hidden_speech_takes_only_the_time_that_is_left(sweep, monkeypatch):
    clock = SimpleNamespace(seconds=1000)
    monkeypatch.setattr(service, 'time', SimpleNamespace(monotonic=lambda: clock.seconds))
    waiting = sweep.scans.rows['v3_hidden_until']
    for i in range(3):
        sweep.scans.add('v3_hidden_until', f'owner{i}', 'hidden')

    def end(*_):
        waiting.pop(0)
        clock.seconds += 200
        return 'erased'

    monkeypatch.setattr(service.conversations_v3_hidden_speech, 'end', end)
    left = []
    monkeypatch.setattr(service.conversations_v3_hidden_speech, 'not_reached', lambda *row: left.append(row[1]))
    # The phases before it take 100 of the 525 seconds: a third one would begin after 500.
    sweep.redrive.side_effect = lambda *_: setattr(clock, 'seconds', clock.seconds + 100) or 0
    deferred = steps('hidden_speech', 'deferred')
    assert (await post_sweep()).status_code == 200
    assert len(waiting) == 1 and steps('hidden_speech', 'deferred') == deferred + 1
    assert (await post_sweep()).status_code == 200
    assert not waiting and steps('hidden_speech', 'deferred') == deferred + 1
    assert left == ['owner2'], 'it is asked how late it is'


@pytest.mark.asyncio
async def test_the_end_of_hidden_speech_stops_with_the_time_of_the_sweep(sweep, monkeypatch):
    sweep.scans.add('v3_hidden_until', 'owner', 'hidden')
    monkeypatch.setattr(recovery_sweep, 'WORK_SECONDS', 0)
    inline = service.run_blocking

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.conversations_v3_hidden_speech.due:
            await asyncio.Event().wait()
        return await inline(pool, fn, *args, **kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    failed = steps('hidden_speech', 'failed')
    assert (await asyncio.wait_for(post_sweep(), timeout=2)).status_code == 500
    assert steps('hidden_speech', 'failed') == failed + 1
    sweep.backfills.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_sweep_that_dies_before_its_last_phase_leaves_a_number(sweep, monkeypatch):
    """An alert compares the sweeps that began with those that ended hidden speech."""

    def numbers():
        return [steps('hidden_speech', outcome) for outcome in ('begun', 'finished')]

    begun, finished = numbers()
    assert (await post_sweep()).status_code == 200
    assert numbers() == [begun + 1, finished + 1]

    async def dies(*_):
        raise asyncio.CancelledError

    monkeypatch.setattr(recovery_sweep, 'run_phase', dies)
    with pytest.raises(asyncio.CancelledError):
        await service.sweep()
    assert numbers() == [begun + 2, finished + 1]


@pytest.mark.asyncio
async def test_a_sweep_without_failures_still_answers_with_its_counts(sweep):
    sweep.scans.add('v3_pending', 'first', 'r')
    sweep.scans.add('v3_process_pending', 'second', 'c')
    response = await post_sweep()
    assert response.status_code == 200
    assert response.json() == {'enqueued': 2, 'backfill_started': 0}


@pytest.mark.asyncio
async def test_a_queue_outage_ends_each_wake_phase_early_but_not_the_sweep(sweep):
    for i in range(10):
        sweep.scans.add('v3_pending', f'stale{i}', 'r')
        sweep.scans.add('v3_process_pending', f'owed{i}', 'a')
        sweep.scans.add('v3_process_pending', f'owed{i}', 'b')
    sweep.scans.add('v3_audio_purge_pending', 'third', 'released')
    sweep.fails.add('all')
    stopped = steps('stale_owners', 'stopped')

    assert (await post_sweep()).status_code == 500

    # Three distinct owners per phase; an owner whose wake failed is not tried again for its next row.
    assert sweep.attempts == ['stale0', 'stale1', 'stale2', 'owed0', 'owed1', 'owed2']
    assert sweep.purged == [('third', 'released')]
    sweep.redrive.assert_awaited_once()
    assert steps('stale_owners', 'stopped') == stopped + 1


@pytest.mark.asyncio
async def test_scattered_failures_do_not_end_the_wake_phase(sweep):
    owners = [f'u{i}' for i in range(9)]
    for uid in owners:
        sweep.scans.add('v3_pending', uid, 'r')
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
@pytest.mark.parametrize('field', ['v3_pending', 'v3_process_pending'])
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
    assert recovery_sweep.STALE_WORK_SECONDS < recovery_sweep.PHASE_SECONDS['stale_owners']


@pytest.mark.asyncio
@pytest.mark.parametrize('stall', ['scan', 'wake'])
async def test_stalled_stale_call_reports_failure_after_every_later_phase(sweep, monkeypatch, stall):
    sweep.scans.add('v3_pending', 'slow', 'r')
    sweep.scans.add('v3_process_pending', 'summary', 'c')
    sweep.scans.add('v3_audio_purge_pending', 'purge', 'r')
    retire = Mock()
    monkeypatch.setattr(service, 'multipart_transcript_reclamation_enabled', lambda: True)
    monkeypatch.setattr(service.transcript_part_retirement, 'sweep_due_parts', retire)
    monkeypatch.setitem(recovery_sweep.PHASE_SECONDS, 'stale_owners', 0)
    inline = service.run_blocking
    stalled = []

    async def blocking(pool, fn, *args, **kwargs):
        if stall == 'wake' and fn is service.enqueue and args == ('slow',):
            stalled.append(stall)
            await asyncio.Event().wait()
        pages = sweep.scans.stale_pages
        result = await inline(pool, fn, *args, **kwargs)
        if stall == 'scan' and sweep.scans.stale_pages > pages:
            stalled.append(stall)
            await asyncio.Event().wait()
        return result

    monkeypatch.setattr(service, 'run_blocking', blocking)
    failed = steps('stale_owners', 'failed')
    finished = steps('stale_owners', 'finished')
    response = await asyncio.wait_for(post_sweep(), timeout=2)

    assert response.status_code == 500 and stalled == [stall]
    assert steps('stale_owners', 'failed') == failed + 1
    assert steps('stale_owners', 'finished') == finished
    assert sweep.woken == ['summary']
    assert sweep.purged == [('purge', 'r')]
    retire.assert_called_once()
    sweep.redrive.assert_awaited_once()
    sweep.backfills.assert_awaited_once()
    assert sweep.scans.rows['v3_pending'][0].to_dict()['v3_pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('failed', [False, True])
async def test_defer_between_wakes_resumes_tied_timestamps_and_wraps(sweep, monkeypatch, failed):
    for uid in ('a', 'b'):
        sweep.scans.add('v3_pending', uid, 'r')
    if failed:
        sweep.fails.add('a')
    sweep.scans.add('v3_process_pending', 'later', 'c')
    monkeypatch.setattr(recovery_sweep, 'STALE_WORK_SECONDS', 0)
    deferred = steps('stale_owners', 'deferred')
    response = await post_sweep()
    assert response.status_code == (500 if failed else 200)
    assert sweep.attempts == ['a', 'later']
    assert steps('stale_owners', 'deferred') == deferred + 1
    assert sweep.cache

    sweep.fails.clear()
    assert (await post_sweep()).status_code == 200
    assert sweep.attempts[-2:] == ['b', 'later']
    assert not sweep.cache
    assert (await post_sweep()).status_code == 200
    assert sweep.attempts[-2:] == ['a', 'later']


@pytest.mark.asyncio
async def test_stale_pages_wake_once_and_hold_only_quarantined_rows(sweep, monkeypatch):
    held = Mock(side_effect=lambda uid: {'held'} if uid == 'a' else set())
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: True)
    monkeypatch.setattr(store, 'size_quarantined', held)
    sweep.scans.add('v3_pending', 'a', 'held')
    for i in range(999):
        sweep.scans.add('v3_pending', 'b', f'{i:04}')
    sweep.scans.add('v3_pending', 'a', 'r', v3_pending_since=STALE + timedelta(seconds=1))
    sweep.scans.add('v3_pending', 'b', 'r', v3_pending_since=STALE + timedelta(seconds=1))
    assert (await post_sweep()).json()['enqueued'] == 2
    assert sweep.scans.stale_pages == 2
    assert sweep.attempts == ['b', 'a']
    assert held.call_count == 2


@pytest.mark.asyncio
async def test_stalled_planned_backfill_cannot_run_out_the_scheduler_deadline(sweep, monkeypatch):
    monkeypatch.setattr(recovery_sweep, 'BACKFILL_SECONDS', 0)
    sweep.backfills.side_effect = asyncio.Event().wait
    failed = steps('backfill', 'failed')
    assert (await asyncio.wait_for(post_sweep(), timeout=2)).status_code == 500
    assert steps('backfill', 'failed') == failed + 1


@pytest.mark.asyncio
async def test_slow_last_wake_of_page_defers_before_starting_another_scan(sweep, monkeypatch):
    for i in range(1001):
        sweep.scans.add('v3_pending', f'u{i:04}', 'r')
    clock = SimpleNamespace(seconds=0)
    monkeypatch.setattr(service, 'time', SimpleNamespace(monotonic=lambda: clock.seconds))
    enqueue = service.enqueue

    def slow_wake(uid, **kwargs):
        enqueue(uid, **kwargs)
        if uid == 'u0999':
            clock.seconds += recovery_sweep.STALE_WORK_SECONDS

    monkeypatch.setattr(service, 'enqueue', slow_wake)
    assert (await post_sweep()).json()['enqueued'] == 1000
    assert sweep.scans.stale_pages == 1
    assert (await post_sweep()).json()['enqueued'] == 1
    assert sweep.woken[-1] == 'u1000'
    assert sweep.scans.stale_pages == 2


@pytest.mark.asyncio
async def test_losing_cursor_repeats_work_without_dropping_markers(sweep, monkeypatch):
    for uid in ('a', 'b'):
        sweep.scans.add('v3_pending', uid, 'r')
    monkeypatch.setattr(recovery_sweep, 'STALE_WORK_SECONDS', 0)
    redis = recovery_sweep._sweep_redis()
    redis.set = Mock(side_effect=OSError('unavailable'))
    failed = steps('stale_owners', 'failed')
    assert (await post_sweep()).status_code == 500
    assert steps('stale_owners', 'failed') == failed + 1
    sweep.redrive.assert_awaited_once()
    redis.get = Mock(side_effect=OSError('unavailable'))
    monkeypatch.setattr(recovery_sweep, 'STALE_WORK_SECONDS', 210)
    assert (await post_sweep()).status_code == 200
    assert sweep.woken == ['a', 'a', 'b']
