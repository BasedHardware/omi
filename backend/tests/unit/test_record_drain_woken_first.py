"""Rows a seal woke (``available_at`` 0) are claimed before the backlog, which keeps half of every page."""

import asyncio
import random

import pytest

from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import live

NOW = 100_000.0


def _store(woken=0, backlog=0):
    store = MemoryStore()
    clocks = [(f'old{i:03}', 1.0 + i) for i in range(backlog)] + [(f'woken{i:03}', 0) for i in range(woken)]
    for key, available_at in clocks:
        store.rows['jobs', key] = {
            'owner_id': f'synthetic-{key}',
            'segment_id': key,
            'state': 'record_pending',
            'available_at': available_at,
            'enqueued_at': NOW - 60,
        }
    return store


@pytest.fixture
def drain(monkeypatch):
    """One worker, wakes sorted last by the shuffle: only the partition can move them forward."""
    monkeypatch.setenv('RECORD_DRAIN_BATCH', '100')
    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '1')
    monkeypatch.delenv('RECORD_DRAIN_WOKEN_FIRST', raising=False)
    monkeypatch.setattr(live.time, 'time', lambda: NOW)
    monkeypatch.setattr(random, 'shuffle', lambda rows: rows.sort())
    order = []

    async def admit(store, pending, **_):
        order.append(pending['segment_id'])
        await asyncio.sleep(0)
        store.rows['jobs', pending['segment_id']]['state'] = 'ready'

    monkeypatch.setattr(live, 'admit_recording', admit)
    return order


def test_a_woken_row_last_in_a_full_page_is_claimed_first(drain):
    asyncio.run(live.drain_recordings(_store(woken=1, backlog=99)))
    assert len(drain) == 100
    assert drain[0] == 'woken000'


@pytest.mark.parametrize('off', ['false', 'off', '0', 'no'])
def test_kill_switch_restores_one_shuffled_page(drain, monkeypatch, off):
    monkeypatch.setenv('RECORD_DRAIN_WOKEN_FIRST', off)
    store = _store(woken=1, backlog=99)
    monkeypatch.setattr(store, 'due_records', None)  # Off never touches the new read.
    asyncio.run(live.drain_recordings(store))
    assert len(drain) == 100
    assert drain[-1] == 'woken000'


@pytest.mark.parametrize('woken', [51, 60, 100, 250])
def test_the_backlog_keeps_half_the_page(drain, woken):
    asyncio.run(live.drain_recordings(_store(woken=woken, backlog=200)))
    assert len(drain) == 100
    assert all(key.startswith('woken') for key in drain[:50])
    # The oldest backlog rows, even when wakes alone overflow the page.
    assert drain[50:] == [f'old{i:03}' for i in range(50)]


def test_spare_backlog_room_goes_to_the_remaining_wakes(drain):
    asyncio.run(live.drain_recordings(_store(woken=150, backlog=10)))
    assert len(drain) == 100
    assert [key for key in drain if key.startswith('old')] == [f'old{i:03}' for i in range(10)]


@pytest.mark.parametrize(
    'toss,backlog,admitted', [(0, 5, 'old000'), (1, 5, 'woken000'), (0, 0, 'woken000')], ids=['old', 'woken', 'no-old']
)
def test_a_page_of_one_alternates_so_wakes_cannot_starve_the_backlog(drain, monkeypatch, toss, backlog, admitted):
    monkeypatch.setenv('RECORD_DRAIN_BATCH', '1')
    monkeypatch.setattr(random, 'randrange', lambda stop: toss)
    asyncio.run(live.drain_recordings(_store(woken=5, backlog=backlog)))
    assert drain == [admitted]


def test_two_replicas_admit_a_woken_row_once(drain):
    store = _store(woken=3, backlog=20)

    async def race():
        await asyncio.gather(live.drain_recordings(store), live.drain_recordings(store))

    asyncio.run(race())
    assert len(drain) == len(set(drain)) == 23
    assert set(drain[:3]) == {'woken000', 'woken001', 'woken002'}


def test_a_contended_claim_leaves_the_row_woken(drain, monkeypatch):
    """A lost claim writes nothing, so the row stays first in line instead of waiting out a retry delay."""
    store = _store(woken=1)
    run = store.run

    def contended(body):
        if getattr(body, '__name__', '') == '<lambda>' and 'lookup' in body.__code__.co_freevars:
            raise RuntimeError('synthetic contention')
        return run(body)

    monkeypatch.setattr(store, 'run', contended)
    with pytest.raises(RuntimeError, match='synthetic contention'):
        asyncio.run(live.drain_recordings(store))
    assert drain == []
    assert store.rows['jobs', 'woken000']['available_at'] == 0
