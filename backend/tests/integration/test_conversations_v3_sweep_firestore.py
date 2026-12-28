"""Run both recovery windows and the age count through the Firestore SDK on synthetic markers."""

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from utils.conversations.v3 import metrics, recovery_sweep, service

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch):
    if urlparse('//' + os.getenv('FIRESTORE_EMULATOR_HOST', '')).hostname not in ('localhost', '127.0.0.1', '::1'):
        pytest.skip('requires a loopback Firestore emulator')
    db = firestore.Client(project='demo-sweep-' + uuid4().hex[:12], credentials=AnonymousCredentials())
    cache = {}
    redis = Mock(get=cache.get, delete=cache.pop, set=lambda key, value, ex: cache.update({key: value}))
    monkeypatch.setattr(recovery_sweep, '_sweep_redis', lambda: redis)
    monkeypatch.setattr(recovery_sweep, 'redis_key', lambda key: key)
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)
    try:
        yield db
    finally:
        db.close()


def seed(client, rows):
    for start in range(0, len(rows), 400):
        batch = client.batch()
        for uid, rid, since in rows[start : start + 400]:
            ref = client.document(f'users/{uid}/conversations/{rid}')
            batch.set(ref, {'v3_pending': True, 'v3_pending_since': since})
        batch.commit()


@pytest.mark.asyncio
async def test_pending_age_ranges_count_and_resume_with_equal_timestamps(client, monkeypatch):
    oldest = NOW - timedelta(days=7)
    recent = NOW - timedelta(hours=3)
    cutoff = NOW - timedelta(minutes=10)
    tick = timedelta(microseconds=1)
    cap = recovery_sweep.STALE_OWNER_LIMIT
    backlog = [f'b{i:04}' for i in range(cap + 1)]
    seed(
        client,
        [
            *((f'expired{i}', 'r', oldest - tick) for i in range(1001)),
            ('week', 'r', oldest),
            ('priority', 'also-older', oldest),
            *((uid, 'r', NOW - timedelta(days=2)) for uid in backlog),
            ('before', 'r', recent - tick),
            ('priority', 'r', recent),
            ('middle', 'r', recent + tick),
            ('due', 'r', cutoff),
            ('young', 'r', cutoff + tick),
        ],
    )
    client.document('users/cleared/conversations/r').set({'v3_pending': False, 'v3_pending_since': oldest - tick})
    expired = client.document('users/expired0/conversations/r')
    before = expired.get()
    woken = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **_: woken.append(uid))
    assert await service._sweep_stale_owners(client, NOW, set()) == 0
    assert woken == ['priority', 'middle', 'due', 'week', *backlog[: cap - 4]]
    assert metrics.SWEEP_OUTSIDE_WINDOW._value.get() == 1001
    after = expired.get()
    assert before.exists and after.to_dict() == before.to_dict() and after.update_time == before.update_time
    woken.clear()
    assert await service._sweep_stale_owners(client, NOW, set()) == 0
    assert woken == ['priority', 'middle', 'due', *backlog[cap - 4 :], 'before']


@pytest.mark.asyncio
async def test_recent_cursor_includes_new_arrivals_and_older_cursor_respects_moving_floor(client, monkeypatch):
    monkeypatch.setattr(recovery_sweep, 'RECENT_OWNER_LIMIT', 1)
    monkeypatch.setattr(recovery_sweep, 'STALE_OWNER_LIMIT', 2)
    seed(
        client,
        [
            ('a', 'r', NOW - timedelta(hours=1)),
            ('b', 'r', NOW - timedelta(hours=1)),
            ('c', 'r', NOW - timedelta(days=7)),
            ('d', 'r', NOW - timedelta(days=7)),
            ('e', 'r', NOW - timedelta(days=1)),
        ],
    )
    woken = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **_: woken.append(uid))
    assert await service._sweep_stale_owners(client, NOW, set()) == 0
    assert woken == ['a', 'c']
    seed(client, [('f', 'r', NOW)])
    monkeypatch.setattr(recovery_sweep, 'RECENT_OWNER_LIMIT', 2)
    monkeypatch.setattr(recovery_sweep, 'STALE_OWNER_LIMIT', 3)
    woken.clear()
    assert await service._sweep_stale_owners(client, NOW + timedelta(minutes=30), set()) == 0
    assert woken == ['b', 'f', 'e']
    assert metrics.SWEEP_OUTSIDE_WINDOW._value.get() == 2
