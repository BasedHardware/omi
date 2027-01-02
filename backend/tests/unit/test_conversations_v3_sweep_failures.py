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
from google.cloud import firestore

from database import conversations_v3 as store
from database import conversations_v3_manual_cuts as cuts_db
from database.recording_purge_proof import Refused
from utils.conversations.v3 import purge_plan
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import backfill, handoff, memory, metrics, recovery_sweep, service

STALE = datetime.now(timezone.utc) - timedelta(hours=1)
WAKE_ERROR = RuntimeError('synthetic queue error')


class Scans:
    """The sweep's collection-group scans, answered by the first filtered field."""

    def __init__(self):
        self.rows = {'v3_pending': [], 'v3_process_pending': [], 'v3_audio_purge_pending': [], 'at': []}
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
        self.orders = []

    def where(self, *, filter):
        self.field = self.field or filter.field_path
        if filter.field_path in ('v3_pending_since', 'at'):
            self.bounds.append((filter.op_string, filter.value))
        return self

    def order_by(self, field, *_args):
        self.orders.append(field)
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
        if self.field == 'at':
            assert self.fields == ['at']
            assert self.orders == ['at', 'live_tail_words']
            assert self.cap == cuts_db.TAIL_SWEEP_LIMIT
            ((op, cutoff),) = self.bounds
            assert op == '<'
            rows = [doc for doc in rows if doc.data['at'] < cutoff and all(key in doc.data for key in self.orders)]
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
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)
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
async def test_scheduled_cleanup_isolated_from_full_sweep(sweep, monkeypatch, failure):
    def forbidden(*args, **kwargs):
        pytest.fail('scheduled cleanup reached unrelated work')

    for module, names in (
        (
            service,
            (
                'sweep',
                '_sweep_stale_owners',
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

    expire = Mock(return_value=0)
    monkeypatch.setattr(cuts_db, 'expire_tails', expire)
    phase = 'client' if failure == 'client' else 'transcript_parts'
    failed, finished = steps(phase, 'failed'), steps('transcript_parts', 'finished')
    response = await asyncio.wait_for(post_sweep(PARTS), timeout=2)
    client.assert_called_once_with()
    if failure == 'client':
        expire.assert_not_called()
    else:
        expire.assert_called_once()
        assert expire.call_args.kwargs == {'firestore_client': sweep.scans}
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
async def test_a_sweep_without_failures_still_answers_with_its_counts(sweep):
    sweep.scans.add('v3_pending', 'first', 'r')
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
    sweep.scans.add('v3_pending', 'first', 'r')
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


@pytest.fixture
def parts_job(sweep, monkeypatch):
    monkeypatch.setattr(recovery_sweep, 'get_data_plane_firestore_client', lambda: sweep.scans)
    monkeypatch.setattr(recovery_sweep, 'multipart_transcript_reclamation_enabled', lambda: True)
    retire = Mock(return_value=3)
    monkeypatch.setattr(recovery_sweep.transcript_part_retirement, 'sweep_due_parts', retire)
    return retire


@pytest.mark.asyncio
async def test_draft_expiry_without_recordings_drains_beyond_builder_window(sweep, parts_job):
    def add(at, **fields):
        data = {'at': at, 'source': 'client_finalize', **fields}

        def update(patch):
            assert patch == {'live_tail': firestore.DELETE_FIELD, 'live_tail_words': firestore.DELETE_FIELD}
            for key in patch:
                data.pop(key, None)

        path = f'users/u/{cuts_db.COLLECTION}/{len(sweep.scans.rows["at"])}'
        ref = SimpleNamespace(path=path, update=update)
        sweep.scans.rows['at'].append(SimpleNamespace(data=data, reference=ref))
        return data

    old = STALE - timedelta(days=15)
    for _ in range(cuts_db.READ_LIMIT + 1):
        add(old)
    expired = [add(old, live_tail='encrypted', live_tail_words=1) for _ in range(cuts_db.TAIL_SWEEP_LIMIT)]
    count_only = add(old, live_tail_words=2)
    fresh = add(STALE, live_tail='encrypted', live_tail_words=1)
    # No conversation or recording remains for the builder to revisit.
    assert (await post_sweep(PARTS)).status_code == 200
    assert all(doc == {'at': old, 'source': 'client_finalize'} for doc in expired)
    assert count_only['live_tail_words'] == 2
    assert (await post_sweep(PARTS)).status_code == 200
    assert parts_job.call_count == 2
    assert count_only == {'at': old, 'source': 'client_finalize'}
    assert fresh['live_tail'] == 'encrypted' and fresh['live_tail_words'] == 1
    assert not sweep.woken and not sweep.purged


@pytest.mark.asyncio
async def test_failed_draft_expiry_does_not_hide_the_next_cut(sweep, parts_job):
    failed, next_cut = Mock(), Mock()
    failed.side_effect = RuntimeError('unavailable')
    for i, update in enumerate((failed, next_cut)):
        ref = SimpleNamespace(path=f'users/u/{cuts_db.COLLECTION}/{i}', update=update)
        data = {'at': STALE - timedelta(days=2), 'live_tail_words': 1}
        sweep.scans.rows['at'].append(SimpleNamespace(data=data, reference=ref))
    before = steps('end_drafts', 'failed')
    assert (await post_sweep(PARTS)).status_code == 200
    parts_job.assert_called_once()
    assert steps('end_drafts', 'failed') == before + 1
    failed.assert_called_once()
    next_cut.assert_called_once_with({'live_tail': firestore.DELETE_FIELD, 'live_tail_words': firestore.DELETE_FIELD})


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['scan', 'timeout'])
async def test_draft_failure_preserves_transcript_result(sweep, parts_job, monkeypatch, failure):
    if failure == 'scan':
        sweep.scans.broken.add('at')
    else:
        monkeypatch.setitem(recovery_sweep.PHASE_SECONDS, 'end_drafts', 0)
        inline = recovery_sweep.run_blocking

        async def stall(pool, fn, *args, **kwargs):
            if fn is cuts_db.expire_tails:
                await asyncio.Event().wait()
            return await inline(pool, fn, *args, **kwargs)

        monkeypatch.setattr(recovery_sweep, 'run_blocking', stall)
    before = steps('end_drafts', 'failed')
    response = await asyncio.wait_for(post_sweep(PARTS), timeout=2)
    assert response.status_code == 200 and response.json() == {'outcome': 'finished'}
    parts_job.assert_called_once()
    assert steps('end_drafts', 'failed') == before + 1


def test_total_sweep_budget_leaves_response_time_under_scheduler_deadline():
    phases = recovery_sweep.PHASE_SECONDS.copy()
    drafts = phases.pop('end_drafts')
    assert recovery_sweep.CLIENT_SECONDS + phases['transcript_parts'] + drafts <= 75
    seconds = recovery_sweep.CLIENT_SECONDS + sum(phases.values()) + recovery_sweep.BACKFILL_SECONDS
    assert seconds <= 555
    assert recovery_sweep.STALE_WORK_SECONDS < recovery_sweep.PHASE_SECONDS['stale_owners']


@pytest.mark.asyncio
@pytest.mark.parametrize('stall', ['scan', 'wake'])
async def test_stalled_stale_call_reports_failure_after_every_later_phase(sweep, monkeypatch, stall):
    sweep.scans.add('v3_pending', 'slow', 'r')
    sweep.scans.add('v3_process_pending', 'summary', 'c')
    sweep.scans.add('v3_audio_purge_pending', 'purge', 'r')
    retire = Mock()
    monkeypatch.setattr(recovery_sweep, 'multipart_transcript_reclamation_enabled', lambda: True)
    monkeypatch.setattr(recovery_sweep.transcript_part_retirement, 'sweep_due_parts', retire)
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
    monkeypatch.setattr(recovery_sweep, 'STALE_ROWS', 2048)
    monkeypatch.setattr(recovery_sweep, 'RECENT_OWNER_LIMIT', 1100)
    monkeypatch.setattr(recovery_sweep, 'STALE_OWNER_LIMIT', 1200)
    held = Mock(side_effect=lambda uid: {'held'} if uid == 'a' else set())
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: True)
    monkeypatch.setattr(store, 'size_quarantined', held)
    sweep.scans.add('v3_pending', 'a', 'held')
    for i in range(999):
        sweep.scans.add('v3_pending', 'b', f'{i:04}')
    sweep.scans.add('v3_pending', 'a', 'r', v3_pending_since=STALE + timedelta(seconds=1))
    sweep.scans.add('v3_pending', 'b', 'r', v3_pending_since=STALE + timedelta(seconds=1))
    assert (await post_sweep()).json()['enqueued'] == 2
    assert sweep.scans.stale_pages == 4  # Probe, two recent pages and the older window.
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
    # Isolate the deadline from the per-run wake cap.
    monkeypatch.setattr(recovery_sweep, 'STALE_ROWS', 2048)
    monkeypatch.setattr(recovery_sweep, 'RECENT_OWNER_LIMIT', 1100)
    monkeypatch.setattr(recovery_sweep, 'STALE_OWNER_LIMIT', 1200)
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
    assert sweep.scans.stale_pages == 2
    assert (await post_sweep()).json()['enqueued'] == 1
    assert sweep.woken[-1] == 'u1000'
    assert sweep.scans.stale_pages == 5  # Two probes, two recent pages and the older window.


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


NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


async def scan(sweep, now=NOW):
    sweep.attempts.clear()
    users = set()
    failures = await service._sweep_stale_owners(sweep.scans, now, users)
    assert users == set(sweep.attempts) - sweep.fails
    return failures


@pytest.mark.asyncio
async def test_old_pile_is_only_counted_and_each_boundary_belongs_to_one_window(sweep, caplog):
    oldest = NOW - timedelta(days=7)
    recent = NOW - timedelta(hours=3)
    cutoff = NOW - timedelta(minutes=10)
    tick = timedelta(microseconds=1)
    for i in range(1001):
        sweep.scans.add('v3_pending', f'expired{i}', 'r', v3_pending_since=oldest - tick)
    for uid, since in (
        ('young', cutoff + tick),
        ('due', cutoff),
        ('middle', recent + tick),
        ('priority', recent),
        ('older', recent - tick),
        ('week', oldest),
        ('priority', oldest),
    ):
        sweep.scans.add('v3_pending', uid, since.isoformat(), v3_pending_since=since)

    with caplog.at_level('INFO'):
        assert await scan(sweep) == 0
    assert sweep.attempts == ['priority', 'middle', 'due', 'week', 'older']
    assert sweep.scans.stale_pages == 3
    assert sweep.scans.stale_reads == recovery_sweep.PROBE_ROWS + 6
    assert sweep.scans.counts == [[('<', oldest)]]
    assert metrics.SWEEP_OUTSIDE_WINDOW._value.get() == 1001
    assert caplog.messages.count('event=v3_sweep phase=stale_owners outside_window=1001') == 1


@pytest.mark.asyncio
async def test_new_owners_always_go_first_and_unused_capacity_resumes_the_older_pass(sweep):
    limit = recovery_sweep.STALE_OWNER_LIMIT
    older = [f'old{i:04}' for i in range(limit + 4)]
    for uid in older:
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(days=2))
    for uid in ('a', 'b', 'c'):
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(hours=1))
    assert await scan(sweep) == 0
    assert sweep.attempts == ['a', 'b', 'c', *older[: limit - 3]]
    assert sweep.scans.stale_reads == recovery_sweep.PROBE_ROWS + limit
    assert set(sweep.cache) == {recovery_sweep.STALE_CURSOR_KEY}

    # All previous markers still exist. A new arrival is eligible on the next tick, but a
    # marker that just aged out of the recent window waits for the older pass to wrap.
    sweep.scans.add('v3_pending', 'arrived', 'r', v3_pending_since=NOW)
    sweep.scans.add('v3_pending', 'crossed', 'r', v3_pending_since=NOW - timedelta(hours=2, minutes=45))
    assert await scan(sweep, NOW + timedelta(minutes=30)) == 0
    assert sweep.attempts == ['a', 'b', 'c', 'arrived', *older[limit - 3 :]]
    assert not sweep.cache


@pytest.mark.asyncio
async def test_recent_cap_leaves_older_capacity_and_both_cursors_advance(sweep):
    share = recovery_sweep.RECENT_OWNER_LIMIT
    rest = recovery_sweep.STALE_OWNER_LIMIT - share
    recent = [f'n{i:04}' for i in range(share + 2)]
    older = [f'o{i:04}' for i in range(rest + 2)]
    for uid in recent:
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(hours=1))
    for uid in older:
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(days=1))
    assert await scan(sweep) == 0
    assert sweep.attempts == recent[:share] + older[:rest]
    assert set(sweep.cache) == {recovery_sweep.RECENT_CURSOR_KEY, recovery_sweep.STALE_CURSOR_KEY}
    sweep.scans.add('v3_pending', 'new', 'r', v3_pending_since=NOW)
    assert await scan(sweep, NOW + timedelta(minutes=30)) == 0
    assert sweep.attempts == recent[share:] + ['new'] + older[rest:]
    assert not sweep.cache


@pytest.mark.asyncio
async def test_old_cursor_cannot_wake_a_marker_that_aged_out_and_loss_repeats_the_head(sweep, monkeypatch):
    monkeypatch.setattr(recovery_sweep, 'STALE_OWNER_LIMIT', 2)
    for uid in ('a', 'b', 'c'):
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(days=7))
    for uid in ('d', 'e', 'f'):
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(days=1))
    await scan(sweep)
    assert sweep.attempts == ['a', 'b']
    await scan(sweep, NOW + timedelta(minutes=30))
    assert sweep.attempts == ['d', 'e']
    assert metrics.SWEEP_OUTSIDE_WINDOW._value.get() == 3
    sweep.cache.clear()
    await scan(sweep, NOW + timedelta(hours=1))
    assert sweep.attempts == ['d', 'e']
    await scan(sweep, NOW + timedelta(minutes=90))
    assert sweep.attempts == ['f']


@pytest.mark.asyncio
async def test_time_stop_advances_past_a_held_row_and_does_not_start_another_window(sweep, monkeypatch):
    clock = SimpleNamespace(seconds=0)
    monkeypatch.setattr(service, 'time', SimpleNamespace(monotonic=lambda: clock.seconds))
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: True)

    def held(uid):
        if uid == 'a':
            clock.seconds += recovery_sweep.STALE_WORK_SECONDS
            return {'r'}
        return set()

    monkeypatch.setattr(store, 'size_quarantined', held)
    for uid in ('a', 'b'):
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(hours=1))
    sweep.scans.add('v3_pending', 'older', 'r', v3_pending_since=NOW - timedelta(days=1))
    await scan(sweep)
    assert not sweep.attempts and sweep.scans.stale_pages == 1
    assert not sweep.scans.counts
    await scan(sweep)
    assert sweep.attempts == ['b', 'older']


@pytest.mark.asyncio
async def test_failure_limit_spans_both_windows_and_counts_once(sweep):
    for uid in ('a', 'b'):
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(hours=1))
    for uid in ('a', 'c', 'd'):
        sweep.scans.add('v3_pending', uid, 'old', v3_pending_since=NOW - timedelta(days=1))
    sweep.fails.update(('a', 'b', 'c'))
    assert await scan(sweep) == 3
    assert sweep.attempts == ['a', 'b', 'c']
    assert not sweep.scans.counts


@pytest.mark.asyncio
async def test_empty_and_short_probe_avoid_range_reads_and_count(sweep):
    await scan(sweep)
    assert sweep.scans.stale_pages == 1 and not sweep.scans.counts
    for uid, age in [('expired', 169), ('old', 168), ('recent', 3)]:
        sweep.scans.add('v3_pending', uid, 'r', v3_pending_since=NOW - timedelta(hours=age))
    await scan(sweep)
    assert sweep.attempts == ['recent', 'old']
    assert sweep.scans.stale_pages == 2 and not sweep.scans.counts
    assert metrics.SWEEP_OUTSIDE_WINDOW._value.get() == 1


@pytest.mark.asyncio
async def test_expired_count_timeout_preserves_last_gauge_and_wakes(sweep, monkeypatch):
    for i in range(recovery_sweep.PROBE_ROWS):
        sweep.scans.add('v3_pending', f'old{i}', 'r', v3_pending_since=NOW - timedelta(days=8))
    sweep.scans.add('v3_pending', 'recent', 'r', v3_pending_since=NOW - timedelta(hours=1))
    metrics.SWEEP_OUTSIDE_WINDOW.set(42)
    timeout = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(Scan, 'count', lambda self: SimpleNamespace(get=timeout))
    assert await scan(sweep) == 0 and sweep.attempts == ['recent']
    timeout.assert_called_once_with(timeout=5, retry=None)
    assert metrics.SWEEP_OUTSIDE_WINDOW._value.get() == 42


@pytest.mark.asyncio
async def test_row_limits_include_probe_and_advance_past_held_and_expired(sweep, monkeypatch, caplog):
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: True)
    monkeypatch.setattr(store, 'size_quarantined', lambda uid: {'held'})
    for i in range(600):
        sweep.scans.add('v3_pending', f'n{i:04}', 'held', v3_pending_since=NOW - timedelta(hours=1))
        sweep.scans.add('v3_pending', f'o{i:04}', 'held', v3_pending_since=NOW - timedelta(hours=4))
    for i in range(recovery_sweep.PROCESSING_ROWS):
        sweep.scans.add('v3_process_pending', f'a{i:04}', 'c', finished_at=NOW - timedelta(days=8))
    sweep.scans.add('v3_process_pending', 'z', 'c', finished_at=NOW)
    assert await scan(sweep) == 0 and not sweep.attempts
    assert sweep.scans.stale_reads == recovery_sweep.STALE_ROWS
    assert set(sweep.cache) == {recovery_sweep.RECENT_CURSOR_KEY, recovery_sweep.STALE_CURSOR_KEY}
    with caplog.at_level('INFO'):
        assert await service._sweep_processing(sweep.scans, NOW, set()) == 0
    assert not sweep.attempts and sweep.scans.processing_reads == recovery_sweep.PROCESSING_ROWS
    assert f'event=v3_sweep phase=processing outside_window={recovery_sweep.PROCESSING_ROWS}' in caplog.messages
    assert await service._sweep_processing(sweep.scans, NOW, set()) == 0
    assert sweep.attempts == ['z'] and recovery_sweep.PROCESSING_CURSOR_KEY not in sweep.cache


@pytest.mark.asyncio
async def test_owner_limit_counts_failures_and_reserves_half_for_summaries(sweep, monkeypatch):
    now = datetime.now(timezone.utc)
    for i in range(256):
        sweep.scans.add('v3_pending', f'a{i:03}', 'new')
        sweep.scans.add('v3_pending', f'b{i:03}', 'old', v3_pending_since=now - timedelta(days=1))
        sweep.scans.add('v3_process_pending', f'c{i:03}', 'c')
    sweep.fails.add('a000')
    with pytest.raises(service.SweepIncomplete):
        await service.sweep()
    assert len(set(sweep.attempts)) == 256
    assert sum(uid.startswith('c') for uid in sweep.attempts) == 128
    assert recovery_sweep.PROCESSING_CURSOR_KEY in sweep.cache
    sweep.attempts.clear()
    sweep.fails.clear()
    assert await service.sweep() == 256
    assert sweep.attempts[128] == 'c128'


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
