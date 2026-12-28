"""Run both recovery windows and the age count through the Firestore SDK on synthetic markers."""

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database.account_deletion_marker import account_deletion_document
from utils.conversations.v3 import delivery_origin, metrics, recovery_sweep, service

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


@pytest.mark.asyncio
async def test_summary_cursor_priority_age_and_quiet_write_before_dispatch(client, monkeypatch):
    monkeypatch.setattr(recovery_sweep, 'PROCESSING_ROWS', 6)
    tick = timedelta(microseconds=1)
    day = timedelta(days=1)
    docs = {}
    for uid, age in [
        ('a', 7 * day + tick),
        ('b', 7 * day),
        ('c', day + tick),
        ('d', day),
        ('e', 2 * day),
        ('f', tick),
        ('g', tick),
    ]:
        ref = client.document(f'users/{uid}/conversations/c')
        ref.set(
            dict(
                v3_process_pending=True,
                v3_derived=True,
                manual_end=uid == 'e',
                sync_content_revision=1,
                finished_at=NOW - 10 * day,
                v3_speech_landed_at=NOW - age,
                transcript_segments=['omitted'],
            )
        )
        docs[uid] = ref
    expired = docs['a'].get()
    handed = []

    def dispatch(uid, cid, row):
        assert 'transcript_segments' not in row
        handed.append((uid, bool(docs[uid].get().to_dict().get('v3_quiet_repair'))))
        return True

    monkeypatch.setattr(service, '_sweep_summary_task', dispatch)
    assert await service._sweep_processing(client, NOW, set()) == 0
    assert handed == [('f', False), ('d', False), ('c', True), ('e', False), ('b', True)]
    assert expired.update_time == docs['a'].get().update_time
    assert await service._sweep_processing(client, NOW, set()) == 0
    assert handed[-1] == ('g', False) and len(handed) == 6


@pytest.mark.parametrize(
    'change',
    [
        {'manual_end': True},
        {'sync_content_revision': 2},
        {'v3_process_pending': False},
        {'v3_speech_landed_at': NOW},
        {'finalization_engine': 'go', 'finalization_owner_epoch': 1},
    ],
)
def test_quiet_write_rechecks_the_current_row(client, change):
    row = dict(v3_process_pending=True, v3_derived=True, sync_content_revision=1, finished_at=NOW - timedelta(days=2))
    ref = client.document('users/owner/conversations/c')
    ref.set({**row, **change})
    before = ref.get()
    assert not service.writers.prepare_sweep_summary('owner', 'c', row, NOW, firestore_client=client)
    after = ref.get()
    assert after.update_time == before.update_time and after.to_dict() == before.to_dict()


@pytest.mark.parametrize('written, wipe, ready', [(True, None, True), (False, 'pending_deletion', False)])
def test_written_or_deleting_rows_are_left_unmarked(client, written, wipe, ready):
    row = dict(v3_process_pending=True, v3_derived=True, sync_content_revision=1, finished_at=NOW - timedelta(days=2))
    row['v3_notes_written'] = written
    ref = client.document('users/owner/conversations/c')
    ref.set(row)
    if wipe:
        account_deletion_document('owner', firestore_client=client).set({'wipe_status': wipe})
    before = ref.get()
    assert service.writers.prepare_sweep_summary('owner', 'c', row, NOW, firestore_client=client) is ready
    assert before.update_time == ref.get().update_time


def test_delayed_created_claim_is_scoped_to_sweep_delivery(client):
    now = datetime.now(timezone.utc)
    for cid, days in [('late', 2), ('ordinary', 2), ('manual', 2), ('expired', 8)]:
        ref = client.document(f'users/owner/conversations/{cid}')
        ref.set(
            dict(
                v3_created_pending=True,
                v3_notes_written=True,
                v3_derived=True,
                status='completed',
                manual_end=cid == 'manual',
                finished_at=now - timedelta(days=days),
            )
        )
        before = ref.get()
        with delivery_origin(None if cid == 'ordinary' else 'sweep'):
            attempt = service.writers.claim_created('owner', cid, firestore_client=client)
        if cid == 'expired':
            assert attempt is None and before.update_time == ref.get().update_time
        elif cid == 'late':
            assert attempt is None and ref.get().to_dict()['v3_created_withheld']
        else:
            assert attempt == 1


def test_expired_created_deliveries_do_not_hide_newer_ones_from_a_sweep(client, monkeypatch):
    now = datetime.now(timezone.utc)
    page = service.writers.CREATED_PAGE
    rows = [(f'a{i:02}', 8) for i in range(page + 1)] + [('z-recent', 2)]
    for cid, days in rows:
        client.document(f'users/owner/conversations/{cid}').set(
            {'v3_created_pending': True, 'finished_at': now - timedelta(days=days)}
        )
    with delivery_origin('sweep'):
        assert service.writers.pending_created('owner', firestore_client=client) == ['z-recent']
    assert service.writers.pending_created('owner', firestore_client=client) == [cid for cid, _ in rows[:page]]

    # The read stays bounded when an owner has nothing but expired rows ahead.
    monkeypatch.setattr(service.writers, 'CREATED_SWEEP_SCAN', page)
    with delivery_origin('sweep'):
        assert service.writers.pending_created('owner', firestore_client=client) == []
