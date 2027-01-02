"""Owns: an X sync that is already running when the person asks for the deletion of their account.

While the deletion can still be cancelled the sync closes its own state, so a cancelled deletion leaves a
connection that is not marked as syncing, with the right memory count and a usable token.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import fakeredis
import pytest

from database.conversation_effect_fence import AccountUnavailable
from tests.support.account_deletion_store import store  # noqa: F401
from utils import x_connector

UID = 'u1'
CONNECTION = ('users', UID, 'integrations', x_connector.INTEGRATION_KEY)
MARKER = ('account_deletions', UID)


def _connect(store, *, expires_in=timedelta(days=1)):
    store.rows[CONNECTION] = {
        'connected': True,
        'access_token': 'old',
        'refresh_token': 'old-refresh',
        'expires_at': (datetime.now(timezone.utc) + expires_in).isoformat(),
        'x_user_id': 'x',
        'handle': 'h',
        'memory_count': 5,
        'syncing': False,
    }


@pytest.fixture
def sync(store, monkeypatch):
    """Run one sync in which the deletion reaches ``status`` while the posts are being fetched."""

    async def nothing(*_, **__):
        return [], None

    def run(status, extract=lambda *_, **__: 2):
        async def fetch(*_):
            assert store.rows[CONNECTION]['syncing'] is True
            store.rows[MARKER] = {'wipe_status': status}
            return [], None

        monkeypatch.setattr(x_connector, 'fetch_tweets', fetch)
        monkeypatch.setattr(x_connector, '_extract_and_index', extract)
        return asyncio.run(x_connector.sync_x_for_user(UID))

    monkeypatch.setattr(x_connector.redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda _: False)
    monkeypatch.setattr(x_connector, 'fetch_bookmarks', nothing)
    monkeypatch.setattr(x_connector.x_posts_db, 'get_newest_tweet_id', lambda _: None)
    monkeypatch.setattr(x_connector.x_posts_db, 'get_pending_memory_extraction_posts', lambda *_: [])
    monkeypatch.setattr(x_connector.x_posts_db, 'count_x_posts', lambda _: 9)
    _connect(store)
    return run


def test_a_cancelled_deletion_leaves_a_finished_sync(store, sync):
    assert sync('pending_deletion')['success']
    store.rows[MARKER] = {'wipe_status': 'cancelled'}
    connection = store.rows[CONNECTION]
    assert (connection['syncing'], connection['memory_count'], connection['post_count']) == (False, 7, 9)

    assert sync('cancelled')['success']
    assert store.rows[CONNECTION]['memory_count'] == 9


def test_a_failed_sync_is_not_left_marked_as_running(store, sync):
    def fail(*_, **__):
        raise RuntimeError('extraction failed')

    with pytest.raises(RuntimeError):
        sync('pending_deletion', fail)
    assert store.rows[CONNECTION]['syncing'] is False
    assert store.rows[CONNECTION]['memory_count'] == 5


def test_a_postponed_sync_is_not_left_marked_as_running(store, sync):
    def postpone(*_, **__):
        raise x_connector.PromotionFlexDeferred('later')

    with pytest.raises(x_connector.PromotionFlexDeferred):
        sync('pending_deletion', postpone)
    assert store.rows[CONNECTION]['syncing'] is False


def test_a_sync_writes_nothing_once_the_erasure_started(store, sync):
    with pytest.raises(AccountUnavailable):
        sync('running')
    assert store.rows[CONNECTION]['memory_count'] == 5
    assert 'post_count' not in store.rows[CONNECTION]


def test_a_renewed_token_is_kept_while_the_deletion_can_be_cancelled(store, monkeypatch):
    _connect(store, expires_in=-timedelta(minutes=5))

    async def renew(_):
        store.rows[MARKER] = {'wipe_status': 'pending_deletion'}
        return {'access_token': 'new', 'refresh_token': 'new-refresh', 'expires_in': 3600}

    monkeypatch.setattr(x_connector, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(x_connector.redis_db, 'r', Mock())
    monkeypatch.setattr(x_connector, '_refresh', renew)
    assert asyncio.run(x_connector.get_valid_access_token(UID)) == 'new'
    assert store.rows[CONNECTION]['refresh_token'] == 'new-refresh'


@pytest.mark.parametrize('race', ['disconnect', 'reconnect'])
def test_x_refresh_cannot_replace_a_newer_connection(store, monkeypatch, race):
    _connect(store, expires_in=-timedelta(minutes=5))

    async def refresh(token):
        assert token == 'old-refresh'
        if race == 'disconnect':
            del store.rows[CONNECTION]
        else:
            store.rows[CONNECTION] = {'refresh_token': 'replacement', 'handle': 'new'}
        return {'access_token': 'stale', 'refresh_token': 'rotated'}

    monkeypatch.setattr(x_connector, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(x_connector.redis_db, 'r', Mock())
    monkeypatch.setattr(x_connector, '_revoke', Mock())
    monkeypatch.setattr(x_connector, '_refresh', refresh)
    assert asyncio.run(x_connector.get_valid_access_token(UID)) is None
    assert store.rows.get(CONNECTION) == (
        None if race == 'disconnect' else {'refresh_token': 'replacement', 'handle': 'new'}
    )
