import asyncio
import copy
import os
from typing import Any
from unittest.mock import AsyncMock, Mock

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402

from database import apps as apps_db  # noqa: E402
from routers import apps as apps_router  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from utils import mcp_client  # noqa: E402


class _FakeRedis:
    def __init__(self):
        self.store = {}

    def setex(self, key, ttl, value):
        self.store[key] = value

    def getdel(self, key):
        return self.store.pop(key, None)


def _registered(uid='owner') -> dict[str, Any]:
    return {
        'id': 'app-1',
        'uid': uid,
        'private': True,
        'status': 'pending_mcp_auth',
        'external_integration': {
            'mcp_server_url': 'https://mcp.example.test/mcp',
            'mcp_oauth_tokens': {
                'client_id': 'client-1',
                'client_secret': None,
                'token_endpoint': 'https://auth.example.test/token',
                'redirect_uri': 'https://api.example.test/v1/apps/mcp/callback',
                'code_verifier': 'original-verifier',
            },
        },
    }


@pytest.fixture
def route(monkeypatch):
    redis = _FakeRedis()
    monkeypatch.setattr(mcp_client.redis_db, 'r', redis)
    state: dict[str, Any] = {'app': _registered()}

    async def _passthrough(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def _complete(app_id, uid, tokens, server_url, tools):
        path = (apps_db.apps_collection, app_id)
        database = StrictFirestore({path: state['app']})
        committed = apps_db.complete_mcp_oauth_authorization(
            app_id, uid, tokens, server_url, tools, firestore_client=database
        )
        state['app'] = database.rows[path]
        return committed

    monkeypatch.setattr(apps_router, 'run_blocking', _passthrough)
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', lambda _app_id: copy.deepcopy(state['app']))
    monkeypatch.setattr(apps_router, 'complete_mcp_oauth_authorization', _complete)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', lambda: None)
    return state


def test_mcp_oauth_callback_auto_enable_saves_requested_access(route, monkeypatch):
    route['app']['capabilities'] = ['external_integration']
    enable = Mock()
    monkeypatch.setattr(apps_router, 'enable_app', enable)
    monkeypatch.setattr(
        apps_router, 'exchange_oauth_code', AsyncMock(return_value={'access_token': 'synthetic-access'})
    )
    monkeypatch.setattr(apps_router, 'discover_mcp_tools', AsyncMock(return_value=[]))

    state = mcp_client.create_mcp_oauth_state('app-1', 'owner')
    response = asyncio.run(apps_router.mcp_oauth_callback(code='synthetic-code', state=state))

    assert response.status_code == 200
    enable.assert_called_once_with('owner', 'app-1', access={'capability:external_integration'})


@pytest.mark.parametrize('held_stage', ['exchange', 'discovery'])
@pytest.mark.parametrize('finish_latest', [False, True])
def test_an_old_callback_cannot_overwrite_a_retry_or_its_completed_tokens(
    route, monkeypatch, held_stage, finish_latest
):
    """Exercise both provider awaits with real single-use state and the commit helper."""

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        enabled = []

        async def exchange(_endpoint, code, *_args, **_kwargs):
            if code == 'old-code' and held_stage == 'exchange':
                entered.set()
                await release.wait()
            return {'access_token': code + '-access', 'refresh_token': code + '-refresh'}

        async def tools(_url, token, *, uid):
            if token == 'old-code-access' and held_stage == 'discovery':
                entered.set()
                await release.wait()
            return []

        monkeypatch.setattr(apps_router, 'exchange_oauth_code', exchange)
        monkeypatch.setattr(apps_router, 'discover_mcp_tools', tools)
        monkeypatch.setattr(apps_router, 'enable_app', lambda uid, app_id, access: enabled.append((uid, app_id)))

        original_state = mcp_client.create_mcp_oauth_state('app-1', 'owner')
        old = asyncio.create_task(apps_router.mcp_oauth_callback(code='old-code', state=original_state))
        await entered.wait()
        latest_verifier = 'replacement-verifier'
        route['app']['external_integration']['mcp_oauth_tokens']['code_verifier'] = latest_verifier
        new_state = mcp_client.create_mcp_oauth_state('app-1', 'owner')
        if finish_latest:
            new = await apps_router.mcp_oauth_callback(code='new-code', state=new_state)
            assert new.status_code == 200
        committed = copy.deepcopy(route['app'])
        release.set()
        assert (await old).status_code == 409
        assert route['app'] == committed
        tokens = route['app']['external_integration']['mcp_oauth_tokens']
        assert tokens['code_verifier'] == latest_verifier
        if finish_latest:
            assert tokens['access_token'] == 'new-code-access'
            assert tokens['refresh_token'] == 'new-code-refresh'
            assert enabled == [('owner', 'app-1')]
            assert (await apps_router.mcp_oauth_callback(code='new-code', state=new_state)).status_code == 400
        else:
            assert 'access_token' not in tokens
            assert enabled == []

    asyncio.run(scenario())


@pytest.mark.parametrize('change', ['retry', 'owner', 'deleted'])
def test_atomic_commit_rejects_retired_authority_without_writes(change):
    app = _registered()
    captured = copy.deepcopy(app['external_integration']['mcp_oauth_tokens'])
    captured['access_token'] = 'synthetic-access'
    path = (apps_db.apps_collection, 'app-1')
    if change == 'retry':
        app['external_integration']['mcp_oauth_tokens']['code_verifier'] = 'new-verifier'
    elif change == 'owner':
        app['uid'] = 'different-owner'
    database = StrictFirestore({path: app} if change != 'deleted' else {})
    before = copy.deepcopy(database.rows)
    assert not apps_db.complete_mcp_oauth_authorization(
        'app-1', 'owner', captured, 'https://mcp.example.test/mcp', [], firestore_client=database
    )
    assert database.rows == before
    assert database.transactions[0].updates == []


def test_atomic_commit_preserves_other_current_integration_fields():
    app = _registered()
    app['external_integration']['setup_completed_url'] = 'https://example.test/setup'
    app['description'] = 'Unrelated current description'
    tokens = {**app['external_integration']['mcp_oauth_tokens'], 'access_token': 'synthetic-access'}
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: app})
    assert apps_db.complete_mcp_oauth_authorization(
        'app-1', 'owner', tokens, 'https://mcp.example.test/resolved', [], firestore_client=database
    )
    saved = database.rows[path]
    candidate = database.rows['marketplace_drafts', 'app-1']['fields']
    assert candidate['external_integration']['setup_completed_url'] == 'https://example.test/setup'
    assert candidate['description'] == app['description']
    assert 'mcp_oauth_tokens' not in candidate['external_integration']
    assert saved['external_integration']['mcp_oauth_tokens']['access_token'] == 'synthetic-access'
    assert saved['status'] == 'approved'
