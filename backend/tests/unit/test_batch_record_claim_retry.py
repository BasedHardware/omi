"""A slow admission cannot defer the next claimant's retry."""

import time
from types import SimpleNamespace

import pytest

from config.record_audio import BARRIER_NOT_CLOSED
from testing.store_fixtures import store_backend  # noqa: F401
from utils.batch_pipeline import live


@pytest.mark.asyncio
async def test_stale_barrier_refusal_preserves_successor_retry(store_backend, monkeypatch):
    store = store_backend.store
    uid = store_backend.seed_user('owner')
    store_backend.customer.add_conversation(uid, 'capture')
    now = 2_000_000
    monkeypatch.setattr(live, 'time', SimpleNamespace(time=lambda: now, monotonic=time.monotonic))
    monkeypatch.setenv('RECORD_DRAIN_BARRIER_BACKOFF', 'on')
    monkeypatch.setenv('RECORD_DRAIN_LEASE_SECONDS', '60')
    job = {
        'segment_id': 'record',
        'owner_id': uid,
        'conversation_id': 'capture',
        'state': 'record_pending',
        'enqueued_at': now - 2 * 86400,
        'available_at': now,
        'merge_pending': False,
    }
    store.run(lambda tx: tx.put('jobs', 'record', job))

    async def admit(store, pending):
        nonlocal now
        if pending['record_intake_claimed_at'] == job['available_at']:
            now = pending['available_at']
            await live.drain_recordings(store)
            raise ValueError(BARRIER_NOT_CLOSED)
        raise ConnectionError('transient')

    monkeypatch.setattr(live, 'admit_recording', admit)
    await live.drain_recordings(store)
    assert store.due('record_pending', now + 60) == ['record']
