"""An app, MCP or developer key stops working for an account in deletion and works again after a cancel."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import dependencies
from database import account_deletion_marker, fsr_read_cache
from routers import developer, developer_read, integration, mcp, notifications, voice_inbox
from utils import apps as apps_utils
from utils.mcp_server import auth as mcp_auth
from utils.other import endpoints

APP = 'app-1'
OWNER, OTHER = 'owner', 'other-owner'
HEADERS = {'Authorization': 'Bearer sk_test'}
BLOCKED_STATUSES = ('pending_deletion', 'pending', 'running', 'completed', '')
NOTIFICATION = f'/v2/integrations/{APP}/notification'
CALLS = {
    ('POST', f'/v2/integrations/{APP}/user/conversations'): {'json': {'text': 'hello'}},
    ('POST', f'/v2/integrations/{APP}/user/memories'): {'json': {'text': 'hello'}},
    ('GET', f'/v2/integrations/{APP}/memories'): {},
    ('GET', f'/v2/integrations/{APP}/conversations'): {},
    ('POST', f'/v2/integrations/{APP}/search/conversations'): {'json': {'query': 'hello'}},
    ('POST', NOTIFICATION): {'params': {'message': 'hello'}},
    ('GET', f'/v2/integrations/{APP}/tasks'): {},
    ('POST', '/v1/integrations/notification'): {'json': {'aid': APP, 'message': 'hello'}},
}
NOT_ENABLED = 'App is not enabled for this user'
NOT_INSTALLED = 'User does not have this app installed'


@pytest.fixture
def markers(monkeypatch):
    """The account_deletions collection; the real status reader and access policy run on top of it."""
    rows = {}

    def read(uid):
        if isinstance(rows.get(uid), Exception):
            raise rows[uid]
        return SimpleNamespace(exists=uid in rows, to_dict=lambda: {'wipe_status': rows.get(uid)})

    monkeypatch.setattr(account_deletion_marker, 'account_deletion_firestore_client', lambda **_kw: MagicMock())
    monkeypatch.setattr(account_deletion_marker, 'mcp_auth_client', lambda: None)
    monkeypatch.setattr(
        account_deletion_marker,
        'account_deletion_document',
        lambda uid, **_kw: SimpleNamespace(get=lambda **_options: read(uid)),
    )
    monkeypatch.setattr(fsr_read_cache, 'cached_read', lambda _family, _uid, _variant, fetch, **_kw: fetch())
    return rows


@pytest.fixture
def effects(monkeypatch):
    """Everything a route does with the account's data, replaced by one recorder."""
    seen = MagicMock()
    seen.process.return_value = SimpleNamespace(id='conversation-1')
    seen.search.return_value = {'items': [], 'total_pages': 0, 'current_page': 1, 'per_page': 10}
    seen.memories.return_value.read.return_value = []
    seen.conversations.return_value = []
    seen.tasks.return_value = []
    seen.dispatch.return_value = SimpleNamespace(rate_limit=SimpleNamespace(headers=dict), status='sent')
    app = {'id': APP, 'uid': 'creator', 'private': False}
    model = SimpleNamespace(
        id=APP,
        name='App',
        external_integration=SimpleNamespace(chat_messages_enabled=True, chat_messages_target='app'),
    )

    for module in (integration, notifications):
        monkeypatch.setattr(module, 'verify_api_key', lambda *_args: True)
        monkeypatch.setattr(module, 'get_enabled_apps', lambda _uid: [APP])
        monkeypatch.setattr(module, 'App', lambda **_kw: model)
        monkeypatch.setattr(module, 'dispatch_notification', seen.dispatch)
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda _uid: [APP])
    monkeypatch.setattr(integration.apps_db, 'get_app_by_id_db', lambda _app: app)
    monkeypatch.setattr(apps_utils, 'get_available_app_by_id', lambda *_args, **_kw: app)
    monkeypatch.setattr(notifications, 'get_available_app_by_id', lambda *_args, **_kw: app)
    monkeypatch.setattr(apps_utils, 'app_has_action', lambda *_args: True)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args: None)
    monkeypatch.setattr(integration, 'record_product_event', MagicMock())
    monkeypatch.setattr(integration, 'process_conversation', seen.process)
    monkeypatch.setattr(integration, 'trigger_external_integrations', AsyncMock())
    monkeypatch.setattr(integration, 'process_external_integration_memory', seen.save_memory)
    monkeypatch.setattr(integration, 'MemoryService', seen.memories)
    monkeypatch.setattr(integration.conversations_db, 'get_conversations', seen.conversations)
    monkeypatch.setattr(integration, 'search_conversations', seen.search)
    monkeypatch.setattr(integration.action_items_db, 'get_action_items', seen.tasks)
    monkeypatch.setattr(integration, 'visible_action_items', lambda _uid, rows: rows)
    monkeypatch.setattr(notifications, 'add_integration_chat_message', seen.chat_message)
    return seen


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(integration.router)
    app.include_router(notifications.router)
    return TestClient(app)


def _call(client, call, uid):
    method, path = call
    options = {key: dict(value) for key, value in CALLS[call].items()}
    if path.startswith('/v1/'):
        options['json']['uid'] = uid
    else:
        options.setdefault('params', {})['uid'] = uid
    return client.request(method, path, headers=HEADERS, **options)


def test_every_app_key_route_is_covered():
    routes = {
        (method, route.path.replace('{app_id}', APP)) for route in integration.router.routes for method in route.methods
    }
    assert routes | {('POST', '/v1/integrations/notification')} == set(CALLS)


@pytest.mark.parametrize('call', CALLS, ids=lambda call: ' '.join(call))
def test_app_key_is_refused_during_deletion_and_works_after_cancel(client, markers, effects, call):
    refusal = NOT_INSTALLED if call[1].endswith('/notification') else NOT_ENABLED
    for status in BLOCKED_STATUSES:
        markers[OWNER] = status
        response = _call(client, call, OWNER)
        assert (response.status_code, response.json()) == (403, {'detail': refusal}), status
    assert effects.mock_calls == []

    assert _call(client, call, OTHER).status_code == 200
    effects.reset_mock()

    markers[OWNER] = 'cancelled'
    assert _call(client, call, OWNER).status_code == 200
    assert effects.mock_calls


@pytest.mark.parametrize('call', CALLS, ids=lambda call: ' '.join(call))
def test_app_key_gets_a_retryable_refusal_when_the_state_is_unreadable(client, markers, effects, call):
    markers[OWNER] = RuntimeError('private outage detail')

    response = _call(client, call, OWNER)

    assert response.status_code == 503
    assert response.json() == {'detail': 'Temporarily unavailable. Try again shortly.'}
    assert response.headers['retry-after'] == '1'
    assert effects.mock_calls == []


def test_refusal_matches_an_app_the_person_never_enabled(client, markers, effects, monkeypatch):
    call = ('GET', f'/v2/integrations/{APP}/memories')
    markers[OWNER] = 'pending_deletion'
    in_deletion = _call(client, call, OWNER)
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda _uid: [])
    never_enabled = _call(client, call, OTHER)

    assert (in_deletion.status_code, in_deletion.content) == (never_enabled.status_code, never_enabled.content)


KEY_GATES = {
    dependencies.get_api_key_auth: ('dev_api_key_db', 'omi_dev_' + 'a' * 32),
    dependencies.get_uid_from_mcp_api_key: ('mcp_api_key_db', 'omi_mcp_' + 'a' * 32),
    dependencies.get_mcp_api_key_auth: ('mcp_api_key_db', 'omi_mcp_' + 'a' * 32),
}


def _key_lookup(monkeypatch, module, name):
    result = SimpleNamespace(
        repairs=(), context={'user_id': OWNER, 'scopes': ['memories.read'], 'app_id': 'app', 'key_id': 'key'}
    )
    monkeypatch.setattr(getattr(module, name), 'get_api_key_auth_result', lambda _token: result)


@pytest.mark.parametrize('gate', KEY_GATES, ids=lambda gate: gate.__name__)
def test_mcp_and_developer_rest_keys_follow_the_account_state(markers, monkeypatch, gate):
    database, token = KEY_GATES[gate]
    _key_lookup(monkeypatch, dependencies, database)
    monkeypatch.setattr(dependencies, 'schedule_mcp_key_first_used', lambda _context: None)
    monkeypatch.setattr(dependencies, '_enforce_ladder_api', AsyncMock())
    monkeypatch.setattr(dependencies, '_check_api_key_rate_limit_async', AsyncMock())
    monkeypatch.setattr(dependencies.directory_routing, 'routing_off', lambda: True)
    monkeypatch.setattr(dependencies.feature_activity, 'note', lambda *_args: None)

    for state, expected in (*((status, 403) for status in BLOCKED_STATUSES), (RuntimeError('outage'), 503)):
        markers[OWNER] = state
        with pytest.raises(HTTPException) as refused:
            asyncio.run(gate(f'Bearer {token}'))
        assert refused.value.status_code == expected

    markers[OWNER] = 'cancelled'
    result = asyncio.run(gate(f'Bearer {token}'))
    assert getattr(result, 'uid', result) == OWNER


@pytest.mark.parametrize('kind', ['key', 'oauth'])
def test_hosted_mcp_credentials_follow_the_account_state(markers, monkeypatch, kind):
    token = 'omi_mcp_' + 'a' * 32 if kind == 'key' else 'omi_oat_token'
    _key_lookup(monkeypatch, mcp_auth, 'mcp_api_key_db')
    monkeypatch.setattr(
        mcp_auth.mcp_oauth_db, 'validate_access_token', lambda *_args: {'uid': OWNER, 'scopes': [], 'client_id': 'c'}
    )
    monkeypatch.setattr(mcp_auth, 'schedule_mcp_key_first_used', lambda _context: None)
    monkeypatch.setattr(mcp_auth.agent_reader_db, 'note', lambda _uid: None)

    for state, expected in (('pending_deletion', 403), ('running', 403), (RuntimeError('outage'), 503)):
        markers[OWNER] = state
        with pytest.raises(HTTPException) as refused:
            mcp_auth.authenticate_mcp_request(f'Bearer {token}')
        assert refused.value.status_code == expected

    markers[OWNER] = 'cancelled'
    assert mcp_auth.authenticate_mcp_request(f'Bearer {token}').uid == OWNER


def _dependency_calls(dependant):
    for child in dependant.dependencies:
        yield child.call
        yield from _dependency_calls(child)


def test_every_mcp_and_developer_route_uses_a_checked_credential():
    checked = {
        *KEY_GATES,
        dependencies.get_current_user_id,
        endpoints.get_current_user_uid,
        # These two call get_mcp_api_key_auth themselves, inside the list deadline.
        mcp.get_uid_with_mcp_conversations_list_read,
        mcp.get_uid_with_mcp_conversations_detail_read,
    }
    unchecked = {
        route.path
        for module in (developer, developer_read, mcp, voice_inbox)
        for route in module.router.routes
        if isinstance(route, APIRoute) and route.path.startswith(('/v1/dev/', '/v1/mcp/'))
        if checked.isdisjoint(_dependency_calls(route.dependant))
    }
    assert unchecked == {'/v1/mcp/voice-inbox/guide'}  # a static text without any account
