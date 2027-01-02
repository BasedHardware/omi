import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from tests.support.account_deletion_store import store  # noqa: F401
from utils import x_connector as x

KEY = ('users', 'u', 'integrations', 'x')


@pytest.fixture
def grant(store, monkeypatch):
    store.rows[KEY] = {'connected': True, 'access_token': 'old', 'refresh_token': 'R1', 'x_user_id': '123'}
    monkeypatch.setattr(x, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(x, 'account_deletion_blocks_user_work', lambda _: False)
    lock = {}

    def acquire(key, owner, *, nx, ex):
        assert nx and ex in (30, x._SYNC_LOCK_TTL_SECONDS)
        return lock.setdefault(key, owner) == owner

    def release(script, count, key, owner, *_args):
        assert lock.pop(key) == owner

    monkeypatch.setattr(x.redis_db, 'r', Mock(set=acquire, eval=release))
    monkeypatch.setattr(x, '_unregister_user', Mock())
    monkeypatch.setattr(x.httpx, 'post', Mock())
    return store.rows


async def test_concurrent_refresh_retries_only_firestore(grant, monkeypatch):
    async def rotate(refresh):
        assert refresh == 'R1'
        await asyncio.sleep(0.02)
        return {'access_token': 'new', 'refresh_token': 'R2'}

    refresh = AsyncMock(side_effect=rotate)
    monkeypatch.setattr(x, '_refresh', refresh)
    fence = x.require_account_not_erasing
    attempts = []

    def transient(*args):
        attempts.append(1)
        if len(attempts) == 1:
            raise ServiceUnavailable('retry')
        fence(*args)

    monkeypatch.setattr(x, 'require_account_not_erasing', transient)
    assert await asyncio.gather(x.get_valid_access_token('u'), x.get_valid_access_token('u')) == ['new', 'new']
    refresh.assert_awaited_once_with('R1')
    assert len(attempts) == 2
    assert grant[KEY]['refresh_token'] == 'R2'
    x.disconnect('u')
    assert not grant[KEY]['connected'] and grant[KEY]['connection_generation'] == 1
    assert [call.kwargs['data']['token'] for call in x.httpx.post.call_args_list] == ['R2']


async def test_redis_unavailable_does_not_block_refresh(grant, monkeypatch):
    monkeypatch.setattr(x.redis_db.r, 'set', Mock(side_effect=ConnectionError()))
    refresh = AsyncMock(return_value={'access_token': 'new', 'refresh_token': 'R2'})
    monkeypatch.setattr(x, '_refresh', refresh)
    assert await x.get_valid_access_token('u') == 'new'
    refresh.assert_awaited_once_with('R1')
    assert grant[KEY]['refresh_token'] == 'R2'


async def test_cross_worker_refresh_failure_rereads_committed_fresh_token(grant, monkeypatch):
    from datetime import datetime, timedelta, timezone

    async def stale_refresh(_refresh_token):
        # Simulate another worker rotating and persisting a fresh token before our call fails.
        grant[KEY].update(
            access_token='from-other-worker',
            refresh_token='R2',
            expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        )
        raise RuntimeError('invalid_grant')

    monkeypatch.setattr(x, '_refresh', AsyncMock(side_effect=stale_refresh))
    assert await x.get_valid_access_token('u') == 'from-other-worker'


async def test_disconnect_rejects_rotation(grant, monkeypatch):
    async def rotate(_):
        x.disconnect('u')
        return {'access_token': 'new', 'refresh_token': 'R2'}

    monkeypatch.setattr(x, '_refresh', rotate)
    assert await x.get_valid_access_token('u') is None
    assert not grant[KEY]['connected'] and grant[KEY]['connection_generation'] == 1
    assert grant[KEY]['refresh_token'] == grant[KEY]['access_token'] == ''
    assert [call.kwargs['data']['token'] for call in x.httpx.post.call_args_list] == ['R1', 'R2']
    assert x.httpx.post.call_args.args == ('https://api.x.com/2/oauth2/revoke',)


@pytest.mark.parametrize('when', ['fetch', 'save'])
async def test_disconnect_mid_sync_stops_later_work(grant, monkeypatch, when):
    async def fetch(*args):
        if when == 'fetch':
            x.disconnect('u')
        return [{'id': '1'}], None

    saved = []

    def save(uid, posts):
        saved.extend(posts)
        if when == 'save':
            x.disconnect(uid)
        return len(posts)

    pending = Mock()
    monkeypatch.setattr(x, 'get_valid_access_token', AsyncMock(return_value='old'))
    monkeypatch.setattr(x, 'fetch_tweets', fetch)
    monkeypatch.setattr(x, 'fetch_bookmarks', AsyncMock(return_value=([], None)))
    monkeypatch.setattr(
        x,
        'x_posts_db',
        SimpleNamespace(
            get_newest_tweet_id=lambda _: None,
            save_x_posts=save,
            get_pending_memory_extraction_posts=pending,
        ),
    )
    result = await x.sync_x_for_user('u')
    assert not result['success'] and result['error'] == 'not_connected'
    assert bool(saved) is (when == 'save')
    pending.assert_not_called()
