"""When Google cannot renew a sign-in, only a lost grant may send the person off to reconnect."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

import utils.retrieval.tools.calendar_tools as ct
import utils.retrieval.tools.gmail_tools as gmail_tools
import utils.retrieval.tools.google_utils as google_utils
from utils.model_text import DisplayClock
from utils.retrieval.google_transport import GoogleAPIError

CONFIG = {'configurable': {'user_id': 'uid-1'}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answer, reconnect',
    [
        (httpx.ConnectError('down'), False),
        (httpx.Response(503, text='unavailable'), False),
        (httpx.Response(400, json={'error': 'invalid_grant'}), True),
    ],
)
@pytest.mark.parametrize('tool', ['calendar', 'gmail'])
async def test_only_a_lost_grant_asks_the_person_to_reconnect(monkeypatch, answer, reconnect, tool):
    expired = AsyncMock(side_effect=GoogleAPIError(401, 'expired'))
    integration = {'connected': True, 'refresh_token': 'r', 'granted_scopes': [google_utils.GMAIL_READONLY_SCOPE]}
    post = AsyncMock(side_effect=answer) if isinstance(answer, Exception) else AsyncMock(return_value=answer)
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'secret')
    monkeypatch.setattr(google_utils, 'get_auth_client', lambda: MagicMock(post=post))
    monkeypatch.setattr(google_utils.users_db, 'update_integration_tokens', MagicMock(return_value=True))
    if tool == 'calendar':
        monkeypatch.setattr(ct, 'prepare_access', lambda *a, **k: ('uid-1', integration, 'token', None))
        monkeypatch.setattr(ct, 'google_api_request', expired)
        monkeypatch.setattr(ct, 'clock_for_config', lambda config, uid: DisplayClock.utc())
        text = await ct.delete_calendar_event_tool.coroutine(event_id='evt-a', config=CONFIG)
    else:
        monkeypatch.setattr(gmail_tools, 'prepare_access', lambda *a, **k: ('uid-1', integration, 'token', None))
        monkeypatch.setattr(gmail_tools, 'google_api_request', expired)
        monkeypatch.setattr(gmail_tools, 'scope_consent_pending', lambda *a: False)
        monkeypatch.setattr(gmail_tools, 'clock_for_config', lambda config, uid: DisplayClock.utc())
        text = await gmail_tools.get_gmail_messages_tool.coroutine(config=CONFIG)

    assert ('Please reconnect' in text) is reconnect
    assert ('do not ask the user to reconnect' in text) is (not reconnect)
