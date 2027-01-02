"""Manual X sync is rate limited and does not start over a run that is already going."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import x_connector as x_routes
from tests.unit.fixtures.counting_rate_limiter import install_counting_limiter
from utils import x_connector


async def _inline_run_blocking(_executor, func, *args, **kwargs):
    return func(*args, **kwargs)


@pytest.fixture
def connection(monkeypatch):
    row = {'syncing': True}
    writes = []
    monkeypatch.setattr(x_connector, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(x_connector.users_db, 'get_integration', lambda *a: row)
    monkeypatch.setattr(x_connector.users_db, 'set_integration', lambda uid, key, data, **k: writes.append(data))
    fetch, extract = AsyncMock(), Mock()
    monkeypatch.setattr(x_connector, 'fetch_tweets', fetch)
    monkeypatch.setattr(x_connector, '_extract_and_index', extract)
    return row, writes, fetch, extract


@pytest.mark.parametrize('age', [None, timedelta(minutes=5)])
async def test_running_sync_is_not_started_again(connection, age):
    row, writes, fetch, extract = connection
    if age is not None:
        row['updated_at'] = datetime.now(timezone.utc) - age

    result = await x_connector.sync_x_for_user('uid1')

    assert result == {'success': False, 'skipped': 'in_progress', 'new_posts': 0, 'memories_created': 0}
    assert writes == []
    fetch.assert_not_called()
    extract.assert_not_called()


async def test_abandoned_syncing_flag_does_not_block_forever(connection, monkeypatch):
    row, writes, _, _ = connection
    row['updated_at'] = datetime.now(timezone.utc) - timedelta(hours=2)
    monkeypatch.setattr(x_connector.x_posts_db, 'get_newest_tweet_id', lambda uid: None)
    monkeypatch.setattr(x_connector, 'get_valid_access_token', AsyncMock(return_value=None))

    result = await x_connector.sync_x_for_user('uid1')

    assert result['error'] == 'not_connected'
    assert writes == [{'syncing': True}, {'syncing': False}]


async def test_scheduled_sweep_counts_a_running_sync_as_skipped(monkeypatch):
    registry = Mock()
    registry.collection.return_value.stream.return_value = [Mock(id='uid1')]
    monkeypatch.setattr(x_connector, 'db', registry)
    monkeypatch.setattr(x_connector, 'PromotionFlexRunRouter', Mock())
    monkeypatch.setattr(x_connector, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda uid: False)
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
