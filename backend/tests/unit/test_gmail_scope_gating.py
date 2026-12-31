"""Gmail rides the Google Calendar OAuth grant, so its connection state is a scope question.

Gmail has no grant of its own: `get_gmail_messages_tool` calls the Gmail API with the
access token stored under `google_calendar`. A grant minted before the Gmail scope was
requested still says `connected: True`, and using it against Gmail fails with an opaque
403. Connection status, OAuth initiation, disconnect and the tool itself must therefore
all resolve through the source grant and its *granted* scopes.
"""

from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, patch

import pytest

from database import users as users_db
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

    monkeypatch.setattr(users_db, 'get_integration', fake_get_integration)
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
