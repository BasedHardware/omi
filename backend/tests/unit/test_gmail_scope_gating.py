"""Gmail rides the Google Calendar OAuth grant, so its connection state is a scope question.

Gmail has no grant of its own: `get_gmail_messages_tool` calls the Gmail API with the
access token stored under `google_calendar`. A grant minted before the Gmail scope was
requested still says `connected: True`, and using it against Gmail fails with an opaque
403. Connection status, OAuth initiation, disconnect and the tool itself must therefore
all resolve through the source grant and its *granted* scopes.
"""

from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException

import routers.integrations as integrations_router
from database import google_calendar_preferences
from utils.integrations_registry import oauth_authorization_query, resolve_integration_provider
from utils.retrieval.tools import gmail_tools
from utils.retrieval.tools.google_utils import (
    GMAIL_READONLY_SCOPE,
    GOOGLE_OAUTH_SCOPES,
    google_integration_has_scope,
)

CALENDAR_SCOPE = 'https://www.googleapis.com/auth/calendar'

GRANT_WITH_GMAIL = {
    'connected': True,
    'access_token': 'token',
    'granted_scopes': [CALENDAR_SCOPE, GMAIL_READONLY_SCOPE],
}
# Pre-Gmail grant: connected, but the token carries no Gmail scope.
LEGACY_GRANT = {'connected': True, 'access_token': 'token'}


@pytest.fixture
def stored_grants(monkeypatch):
    """Back `users_db.get_integration` with an in-memory grant store."""
    grants: Dict[str, Dict[str, Any]] = {}

    def fake_get_integration(uid: str, app_key: str) -> Optional[Dict[str, Any]]:
        return grants.get(app_key)

    monkeypatch.setattr(integrations_router.users_db, 'get_integration', fake_get_integration)
    # This grant/scope fixture represents a user without a saved calendar
    # preference. Keep the new status read hermetic as well as the grant read.
    monkeypatch.setattr(google_calendar_preferences, 'get_selections', lambda _uid: {})
    return grants


def test_granted_scope_check_ignores_merely_requested_scopes():
    assert google_integration_has_scope(GRANT_WITH_GMAIL, GMAIL_READONLY_SCOPE) is True
    assert google_integration_has_scope(LEGACY_GRANT, GMAIL_READONLY_SCOPE) is False
    assert google_integration_has_scope(None, GMAIL_READONLY_SCOPE) is False


def test_connecting_google_withholds_the_unverified_gmail_scope():
    # gmail.readonly is a Google restricted scope pending verification, so it is
    # withheld from the consent request — requesting it shows users the "unverified
    # app" screen. Calendar is verified and stays requested.
    _, provider = resolve_integration_provider('google_calendar')
    requested = oauth_authorization_query(provider)['scope'].split()

    assert GMAIL_READONLY_SCOPE not in GOOGLE_OAUTH_SCOPES
    assert GMAIL_READONLY_SCOPE not in requested
    assert CALENDAR_SCOPE in requested


def test_gmail_is_disconnected_without_a_google_grant(stored_grants):
    assert integrations_router.get_integration('gmail', uid='u1').connected is False


def test_gmail_is_disconnected_when_the_google_grant_predates_the_gmail_scope(stored_grants):
    stored_grants['google_calendar'] = LEGACY_GRANT

    assert integrations_router.get_integration('google_calendar', uid='u1').connected is True
    # Calendar keeps working; only Gmail needs the user to re-consent.
    assert integrations_router.get_integration('gmail', uid='u1').connected is False


def test_gmail_is_connected_once_the_gmail_scope_is_granted(stored_grants):
    stored_grants['google_calendar'] = GRANT_WITH_GMAIL

    response = integrations_router.get_integration('gmail', uid='u1')
    assert response.connected is True
    assert response.app_key == 'gmail'


def test_disconnecting_gmail_deletes_the_google_grant(monkeypatch):
    deleted = []

    def fake_delete(uid: str, app_key: str) -> bool:
        deleted.append(app_key)
        return True

    monkeypatch.setattr(integrations_router.users_db, 'get_integration', lambda *_: {})
    monkeypatch.setattr(integrations_router.users_db, 'delete_integration', fake_delete)

    integrations_router.delete_integration('gmail', uid='u1')

    assert deleted == ['google_calendar']


def test_gmail_is_reported_unavailable_while_its_scope_cannot_be_requested(stored_grants):
    stored_grants['google_calendar'] = {'connected': True, 'granted_scopes': [CALENDAR_SCOPE]}

    assert integrations_router.get_integration('gmail', uid='u1').available is False
    assert integrations_router.get_integration('google_calendar', uid='u1').available is None


def test_gmail_stays_manageable_for_a_grant_that_already_carries_the_scope(stored_grants):
    stored_grants['google_calendar'] = GRANT_WITH_GMAIL

    assert integrations_router.get_integration('gmail', uid='u1').available is None


def test_gmail_oauth_url_is_refused_while_the_scope_cannot_be_requested():
    # A consent screen that omits gmail.readonly "succeeds" and leaves Gmail disconnected.
    with pytest.raises(HTTPException) as refused:
        integrations_router.get_oauth_url('gmail', uid='u1')

    assert refused.value.status_code == 409
    assert refused.value.detail == 'integration_not_available'


@pytest.mark.parametrize('app_key', ['google_calendar', 'gmail'])
def test_google_oauth_url_runs_the_google_flow(monkeypatch, app_key):
    _, provider = resolve_integration_provider('google_calendar')
    if app_key == 'gmail':
        monkeypatch.setitem(provider, 'consent_pending_scopes', ())
    stored_state: Dict[str, str] = {}

    class FakeRedis:
        def setex(self, key: str, ttl: int, value: str) -> None:
            stored_state[key] = value

    monkeypatch.setattr(integrations_router.redis_db, 'r', FakeRedis())
    monkeypatch.setenv('BASE_API_URL', 'https://api.example.com')
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'client-id')

    auth_url = integrations_router.get_oauth_url(app_key, uid='u1').auth_url

    params = parse_qs(urlparse(auth_url).query)
    # Gmail routes through the Google flow, and asks for its scope once that is no longer pending.
    assert (GMAIL_READONLY_SCOPE in params['scope'][0]) is (app_key == 'gmail')
    assert CALENDAR_SCOPE in params['scope'][0]
    assert params['redirect_uri'] == ['https://api.example.com/v2/integrations/google-calendar/callback']
    # The callback validates state against the source key, so state must carry it.
    assert '"app_key": "google_calendar"' in next(iter(stored_state.values()))


async def test_gmail_tool_says_unavailable_instead_of_asking_for_a_reconnect_that_cannot_work():
    config = {"configurable": {"user_id": "u1", "user_timezone": "UTC"}}
    with patch.object(gmail_tools, 'prepare_access', return_value=('u1', LEGACY_GRANT, 'token', None)):
        result = await gmail_tools.get_gmail_messages_tool.ainvoke({}, config=config)

    assert 'not available' in result.lower()
    assert 'reconnect' not in result.lower()


async def test_gmail_tool_asks_for_reconnect_when_the_scope_is_missing(monkeypatch):
    _, provider = resolve_integration_provider('google_calendar')
    monkeypatch.setitem(provider, 'consent_pending_scopes', ())
    config = {"configurable": {"user_id": "u1", "user_timezone": "UTC"}}
    with patch.object(gmail_tools, 'prepare_access', return_value=('u1', LEGACY_GRANT, 'token', None)):
        result = await gmail_tools.get_gmail_messages_tool.ainvoke({}, config=config)

    assert 'reconnect' in result.lower()


async def test_gmail_tool_queries_gmail_once_the_scope_is_granted():
    config = {"configurable": {"user_id": "u1", "user_timezone": "UTC"}}

    async def fake_retry_on_auth_async(*args, **kwargs):
        return [], None

    with (
        patch.object(gmail_tools, 'prepare_access', return_value=('u1', GRANT_WITH_GMAIL, 'token', None)),
        patch.object(gmail_tools, 'retry_on_auth_async', fake_retry_on_auth_async),
    ):
        result = await gmail_tools.get_gmail_messages_tool.ainvoke({}, config=config)

    assert result == 'No emails found.'


@pytest.mark.parametrize('consent_pending', [True, False])
async def test_gmail_missing_token_only_suggests_reconnect_when_consent_can_succeed(
    stored_grants, monkeypatch, consent_pending
):
    _, provider = resolve_integration_provider('google_calendar')
    if not consent_pending:
        monkeypatch.setitem(provider, 'consent_pending_scopes', ())
    stored_grants['google_calendar'] = {**GRANT_WITH_GMAIL, 'access_token': None}

    result = await gmail_tools.get_gmail_messages_tool.ainvoke(
        {}, config={'configurable': {'user_id': 'u1', 'user_timezone': 'UTC'}}
    )

    assert ('not available' in result.lower()) is consent_pending
    assert ('reconnect' in result.lower()) is not consent_pending


@pytest.mark.parametrize('consent_pending', [True, False])
@pytest.mark.parametrize('refresh_raises', [True, False])
async def test_gmail_expired_grant_only_suggests_reconnect_when_consent_can_succeed(
    stored_grants, monkeypatch, consent_pending, refresh_raises
):
    _, provider = resolve_integration_provider('google_calendar')
    if not consent_pending:
        monkeypatch.setitem(provider, 'consent_pending_scopes', ())
    stored_grants['google_calendar'] = GRANT_WITH_GMAIL
    fetch = AsyncMock(side_effect=RuntimeError('Google API error 401'))
    refresh = AsyncMock(side_effect=RuntimeError('refresh denied') if refresh_raises else None, return_value=None)
    monkeypatch.setattr(gmail_tools, 'get_gmail_messages', fetch)
    monkeypatch.setattr(gmail_tools, 'refresh_google_token', refresh)

    result = await gmail_tools.get_gmail_messages_tool.ainvoke(
        {}, config={'configurable': {'user_id': 'u1', 'user_timezone': 'UTC'}}
    )

    fetch.assert_awaited_once()
    refresh.assert_awaited_once_with('u1', GRANT_WITH_GMAIL)
    assert ('not available' in result.lower()) is consent_pending
    assert ('reconnect' in result.lower()) is not consent_pending


async def test_existing_gmail_grant_can_refresh_while_new_consent_is_pending(stored_grants, monkeypatch):
    stored_grants['google_calendar'] = GRANT_WITH_GMAIL
    fetch = AsyncMock(side_effect=[RuntimeError('Google API error 401'), []])
    refresh = AsyncMock(return_value='refreshed-token')
    monkeypatch.setattr(gmail_tools, 'get_gmail_messages', fetch)
    monkeypatch.setattr(gmail_tools, 'refresh_google_token', refresh)

    result = await gmail_tools.get_gmail_messages_tool.ainvoke(
        {}, config={'configurable': {'user_id': 'u1', 'user_timezone': 'UTC'}}
    )

    assert result == 'No emails found.'
    assert fetch.await_count == 2
    assert fetch.await_args.kwargs['access_token'] == 'refreshed-token'
