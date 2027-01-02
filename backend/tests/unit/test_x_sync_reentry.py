"""Manual X sync is rate limited and does not start over a run that is already going."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import x_connector as x_routes
from tests.unit.fixtures.counting_rate_limiter import install_counting_limiter
from utils import x_connector


async def _inline_run_blocking(_executor, func, *args, **kwargs):
    return func(*args, **kwargs)


@pytest.fixture
def sync_runtime(monkeypatch):
    monkeypatch.setattr(x_connector, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda uid: False)


@pytest.fixture
def connection(monkeypatch, sync_runtime):
    row = {'syncing': True}
    writes = []
    fake_users = SimpleNamespace(
        get_integration=lambda *a: row,
        set_integration=lambda uid, key, data, **k: writes.append(data),
    )
    fake_posts = SimpleNamespace(
        get_newest_tweet_id=lambda uid: None,
        save_x_posts=lambda uid, posts: 0,
        get_pending_memory_extraction_posts=lambda uid, limit: [],
        count_x_posts=lambda uid: 0,
    )
    token = AsyncMock(return_value=None)
    fetch, extract = AsyncMock(return_value=([], None)), Mock(return_value=0)
    fake_redis = fakeredis.FakeRedis()
    monkeypatch.setattr(x_connector.redis_db, 'r', fake_redis)
    monkeypatch.setattr(x_connector, 'users_db', fake_users)
    monkeypatch.setattr(x_connector, 'x_posts_db', fake_posts)
    monkeypatch.setattr(x_connector, 'get_valid_access_token', token)
    monkeypatch.setattr(x_connector, 'fetch_tweets', fetch)
    monkeypatch.setattr(x_connector, 'fetch_bookmarks', AsyncMock(return_value=([], None)))
    monkeypatch.setattr(x_connector, '_extract_and_index', extract)
    return row, writes, token, fetch, extract, fake_redis


@pytest.mark.parametrize('age', [None, timedelta(minutes=5)])
async def test_running_sync_is_not_started_again(connection, age):
    row, writes, _, fetch, extract, _ = connection
    if age is not None:
        row['sync_started_at'] = datetime.now(timezone.utc) - age

    result = await x_connector.sync_x_for_user('uid1')

    assert result == {'success': False, 'skipped': 'in_progress', 'new_posts': 0, 'memories_created': 0}
    assert writes == []
    fetch.assert_not_called()
    extract.assert_not_called()


async def test_abandoned_syncing_flag_does_not_block_forever_even_if_updated_at_refreshed(connection):
    row, writes, _, _, _, _ = connection
    row['sync_started_at'] = datetime.now(timezone.utc) - timedelta(hours=2)
    row['updated_at'] = datetime.now(timezone.utc)  # refreshed by token/disconnect write

    result = await x_connector.sync_x_for_user('uid1')

    assert result['error'] == 'not_connected'
    assert len(writes) == 2
    assert writes[0]['syncing'] is True
    assert 'sync_started_at' in writes[0]
    assert writes[1] == {'syncing': False}


async def test_concurrent_sync_calls_are_serialized_atomically(connection):
    row, _, token, fetch, extract, _ = connection
    row.clear()
    row.update({'connected': True, 'syncing': False, 'x_user_id': 'x1', 'handle': 'alice'})
    token.return_value = 'tok'

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_fetch(tok, x_user_id, since_id, pagination_token=None):
        started.set()
        await release.wait()
        return [], None

    fetch.side_effect = slow_fetch

    first = asyncio.create_task(x_connector.sync_x_for_user('uid1'))
    await started.wait()
    second_result = await x_connector.sync_x_for_user('uid1')
    release.set()
    first_result = await first

    assert first_result['success'] is True
    assert second_result == {'success': False, 'skipped': 'in_progress', 'new_posts': 0, 'memories_created': 0}
    assert fetch.await_count == 1
    assert extract.call_count == 1
    # Lock was released on completion, so a subsequent sequential sync can acquire it again.
    third_result = await x_connector.sync_x_for_user('uid1')
    assert third_result['success'] is True
    assert fetch.await_count == 2


async def test_sync_fails_closed_when_lock_redis_is_unavailable(connection):
    row, writes, token, fetch, extract, fake_redis = connection
    row.clear()
    row.update({'connected': True, 'syncing': False, 'x_user_id': 'x1', 'handle': 'alice'})
    token.return_value = 'tok'
    fake_redis.set = Mock(side_effect=RuntimeError('redis down'))

    result = await x_connector.sync_x_for_user('uid1')

    assert result == {'success': False, 'skipped': 'in_progress', 'new_posts': 0, 'memories_created': 0}
    assert writes == []
    fetch.assert_not_called()
    extract.assert_not_called()


async def test_long_running_sync_renews_redis_lease_and_sync_started_at(connection):
    row, writes, token, fetch, _, fake_redis = connection
    row.clear()
    row.update({'connected': True, 'syncing': False, 'x_user_id': 'x1', 'handle': 'alice'})
    token.return_value = 'tok'
    original_interval = x_connector._SYNC_LOCK_RENEW_INTERVAL_SECONDS
    x_connector._SYNC_LOCK_RENEW_INTERVAL_SECONDS = 0.01

    async def slow_fetch(tok, x_user_id, since_id, pagination_token=None):
        await asyncio.sleep(0.035)
        return [], None

    fetch.side_effect = slow_fetch
    try:
        result = await x_connector.sync_x_for_user('uid1')
    finally:
        x_connector._SYNC_LOCK_RENEW_INTERVAL_SECONDS = original_interval

    assert result['success'] is True
    # Heartbeat refreshed sync_started_at while running and cleaned up the Redis lease on exit.
    refreshes = [w for w in writes if list(w.keys()) == ['sync_started_at']]
    assert len(refreshes) >= 1
    assert fake_redis.get('x_sync_lock:uid1') is None


async def test_scheduled_sweep_counts_a_running_sync_as_skipped(monkeypatch, sync_runtime):
    registry = Mock()
    registry.collection.return_value.stream.return_value = [Mock(id='uid1')]
    monkeypatch.setattr(x_connector, 'db', registry)
    monkeypatch.setattr(x_connector, 'PromotionFlexRunRouter', Mock())
    monkeypatch.setattr(
        x_connector, 'sync_x_for_user', AsyncMock(return_value={'success': False, 'skipped': 'in_progress'})
    )
    monkeypatch.setattr(x_connector, '_SYNC_JOB_USER_SPACING_SEC', 0)

    summary = await x_connector.run_x_sync_job()

    assert (summary['skipped'], summary['failed']) == (1, 0)


def test_sixth_manual_sync_in_an_hour_is_refused(monkeypatch):
    install_counting_limiter(monkeypatch)
    sync = AsyncMock(return_value={'success': True})
    monkeypatch.setattr(x_routes.x_connector, 'sync_x_for_user', sync)
    app = FastAPI()
    app.include_router(x_routes.router)
    app.dependency_overrides[x_routes.auth.get_current_user_uid] = lambda: 'uid1'
    client = TestClient(app)

    statuses = [client.post('/v1/x/sync').status_code for _ in range(6)]

    assert statuses == [200] * 5 + [429]
    assert sync.await_count == 5
