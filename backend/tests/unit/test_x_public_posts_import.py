"""Importing an X account's public posts by the name a person typed and confirmed."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.cloud.firestore import DELETE_FIELD

from routers import x_connector as x_router
from scripts.clear_x_oauth_tokens import clear_tokens
from utils import social, x_connector


@pytest.fixture
def account(monkeypatch):
    """One user's stored X connection, with a lookup that finds two public posts."""

    class Account:
        saved: dict = {}
        registered: list = []
        looked_up: list = []
        posts = [{'id': '1', 'text': 'first', 'created_at': 'd'}, {'id': '2', 'text': 'second', 'created_at': 'd'}]

    state = Account()
    state.saved, state.registered, state.looked_up = {}, [], []

    async def inline(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    async def timeline(handle):
        state.looked_up.append(handle)
        return social.TwitterTimeline(timeline=state.posts)

    monkeypatch.setattr(x_connector, 'run_blocking', inline)
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(x_connector.users_db, 'get_integration', lambda *_args: dict(state.saved))
    monkeypatch.setattr(x_connector.users_db, 'set_integration', lambda _uid, _key, data: state.saved.update(data))
    monkeypatch.setattr(x_connector, '_register_user', state.registered.append)
    monkeypatch.setattr(x_connector.x_posts_db, 'save_x_posts', lambda _uid, posts: len(posts))
    monkeypatch.setattr(x_connector.x_posts_db, 'get_pending_memory_extraction_posts', lambda *_args: [])
    monkeypatch.setattr(x_connector.x_posts_db, 'count_x_posts', lambda _uid: len(state.posts))
    monkeypatch.setattr(social, 'is_rapid_api_configured', lambda: True)
    monkeypatch.setattr(social, 'get_twitter_timeline', timeline)
    return state


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(x_router.router)
    app.dependency_overrides[x_router.auth.get_current_user_uid] = lambda: 'uid-1'
    return TestClient(app)


def test_a_confirmed_name_imports_and_is_saved_for_the_scheduled_read(client, account):
    body = client.post('/v1/x/sync', params={'handle': '@some_one'}).json()

    assert (body['success'], body['new_posts']) == (True, 2)
    assert account.looked_up == ['some_one']
    assert (account.saved['connected'], account.saved['handle'], account.saved['syncing']) == (True, 'some_one', False)
    assert account.registered == ['uid-1']


def test_an_account_without_public_posts_is_not_a_success_and_is_not_saved(client, account):
    account.posts = []

    body = client.post('/v1/x/sync', params={'handle': 'private_one'}).json()

    assert (body['success'], body['error'], body['new_posts']) == (False, 'no_public_posts', 0)
    assert account.saved == {'syncing': False}
    assert account.registered == []


@pytest.mark.parametrize('name', ['', ' ', 'two words', 'x.com/someone', 'a' * 16])
def test_text_that_is_not_an_x_name_is_never_looked_up(client, account, name):
    body = client.post('/v1/x/sync', params={'handle': name}).json()

    assert (body['success'], body['error']) == (False, 'invalid_handle')
    assert account.looked_up == []


def test_a_failed_or_unconfigured_lookup_is_not_a_success(client, account, monkeypatch):
    async def broken(_handle):
        raise RuntimeError('provider down')

    monkeypatch.setattr(social, 'get_twitter_timeline', broken)
    assert client.post('/v1/x/sync?handle=someone').json()['error'] == 'fetch_failed'
    assert account.saved == {'syncing': False}

    monkeypatch.setattr(social, 'is_rapid_api_configured', lambda: False)
    assert client.post('/v1/x/sync?handle=someone').json()['error'] == 'rapidapi_not_configured'


def test_released_apps_refresh_the_saved_account_without_sending_a_name(client, account):
    account.saved = {'connected': True, 'handle': 'someone', 'access_token': 'old'}
    assert client.post('/v1/x/sync').json()['success'] is True
    assert account.looked_up == ['someone']

    account.saved = {'connected': False, 'handle': 'someone'}
    assert client.post('/v1/x/sync').json()['error'] == 'not_connected'


async def test_a_disconnect_during_a_refresh_stays_disconnected(account, monkeypatch):
    account.saved = {'connected': True, 'handle': 'someone'}

    def save(_uid, posts):
        account.saved['connected'] = False
        return len(posts)

    monkeypatch.setattr(x_connector.x_posts_db, 'save_x_posts', save)
    await x_connector.sync_x_for_user('uid-1')

    assert account.saved['connected'] is False
    assert account.registered == []


def test_released_apps_get_the_answer_that_ends_their_sign_in(client):
    # Mac and Windows both stop on success=false and have words for exactly this code.
    assert client.get('/v1/x/oauth-url', params={'success_redirect_url': 'omi-computer://x/callback'}).json() == {
        'success': False,
        'auth_url': None,
        'error': 'x_oauth_not_configured',
    }


async def test_accounts_with_nothing_to_read_do_not_fail_the_scheduled_run(monkeypatch):
    registry = Mock()
    registry.collection.return_value.stream.return_value = [Mock(id='no-name'), Mock(id='private')]
    errors = {'no-name': 'not_connected', 'private': 'no_public_posts'}

    async def sync(uid, **_kwargs):
        return {'success': False, 'error': errors[uid]}

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(x_connector, 'db', registry)
    monkeypatch.setattr(x_connector, 'PromotionFlexRunRouter', Mock())
    monkeypatch.setattr(x_connector, 'sync_x_for_user', sync)
    monkeypatch.setattr(x_connector.asyncio, 'sleep', no_sleep)

    summary = await x_connector.run_x_sync_job()

    assert (summary['skipped'], summary['failed']) == (2, 0)
    x_connector.raise_if_x_sync_job_failed(summary)


async def test_pending_deletion_skips_before_loading_the_connection(monkeypatch):
    get_integration = Mock()
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda _uid: True)
    monkeypatch.setattr(x_connector.users_db, 'get_integration', get_integration)

    result = await x_connector.sync_x_for_user('pending-owner', handle='someone')

    assert (result['success'], result['skipped']) == (False, 'account_deletion')
    get_integration.assert_not_called()


def test_clearing_tokens_touches_only_x_connections_and_only_when_applied():
    def connection(doc_id, data):
        snapshot = Mock(id=doc_id)
        snapshot.to_dict.return_value = data
        return snapshot

    x = connection('x', {'access_token': 'a', 'refresh_token': 'r'})
    cleared = connection('x', {})
    other = connection('google_calendar', {'access_token': 'keep'})
    db = Mock()
    db.collection_group.return_value.select.return_value.stream.return_value = [x, cleared, other]

    assert clear_tokens(db, apply=False) == 1
    x.reference.update.assert_not_called()

    assert clear_tokens(db, apply=True) == 1
    x.reference.update.assert_called_once_with({'access_token': DELETE_FIELD, 'refresh_token': DELETE_FIELD})
    cleared.reference.update.assert_not_called()
    other.reference.update.assert_not_called()
