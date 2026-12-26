"""An MCP or developer key stops working for an account in deletion and works again after a cancel."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

import dependencies
from routers import developer, developer_read, mcp, voice_inbox
from tests.support.deletion_markers import BLOCKED_STATUSES, markers  # noqa: F401
from utils.mcp_server import auth as mcp_auth
from utils.other import endpoints

OWNER = 'owner'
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
