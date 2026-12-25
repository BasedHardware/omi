"""One failed owner, row or phase of the recovery sweep must not keep the rest from running."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from database import conversations_v3 as store, recording_deletions
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import backfill, handoff, memory, metrics, service

STALE = datetime.now(timezone.utc) - timedelta(hours=1)
WAKE_ERROR = RuntimeError('synthetic queue error')


class Scans:
    """The sweep's collection-group scans, answered by the first filtered field."""

    def __init__(self):
        self.rows = {'v3_pending': [], 'v3_process_pending': [], 'v3_audio_purge_pending': []}
        self.broken = set()

    def add(self, field, uid, cid, **row):
        path = f'users/{uid}/conversations/{cid}'
        stored = {field: True, 'v3_pending_since': STALE, **row}
        self.rows[field].append(SimpleNamespace(reference=SimpleNamespace(path=path), to_dict=lambda: dict(stored)))

    def collection_group(self, _name):
        return Scan(self)


class Scan:
    def __init__(self, scans):
        self.scans, self.field = scans, None

    def where(self, *, filter):
        self.field = self.field or filter.field_path
        return self

    def order_by(self, *_args):
        return self

    limit = start_after = order_by

    def stream(self):
        if self.field in self.scans.broken:
            raise RuntimeError('synthetic scan error')
        return self.scans.rows[self.field]


@pytest.fixture
def sweep(monkeypatch):
    async def inline(_pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    scans = Scans()
    state = SimpleNamespace(
        scans=scans, attempts=[], woken=[], purged=[], fails=set(), redrive=AsyncMock(return_value=None)
    )
    state.backfills = AsyncMock(return_value=0)

    def enqueue(uid, **_):
        state.attempts.append(uid)
        if uid in state.fails or 'all' in state.fails:
            raise WAKE_ERROR
        state.woken.append(uid)

    monkeypatch.setattr(service, 'run_blocking', inline)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: scans)
    monkeypatch.setattr(recording_deletions, 'next_waits', lambda *_args, **_kwargs: [])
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
