"""Exercise the desktop consent flow without a Google account or live storage."""

from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import google_calendar_preferences
from routers import google_calendar, integrations
from utils.retrieval import google_transport
from utils.retrieval.tools import google_utils
from utils.integrations_registry import CALENDAR_READ_SCOPES, GOOGLE_CALENDAR_SCOPE


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'test-client')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'test-secret')
    monkeypatch.setenv('BASE_API_URL', 'https://omi.example')
    state = {}
    monkeypatch.setattr(
        integrations.redis_db, 'r', Mock(setex=lambda key, ttl, value: state.update({key: value}), getdel=state.pop)
    )
    app = FastAPI()
    app.include_router(integrations.router)
    app.include_router(google_calendar.router)
    app.dependency_overrides[integrations.auth.get_current_user_uid] = lambda: 'owner'
    return TestClient(app)


def consent(client, key='google_calendar_read'):
    response = client.get(f'/v1/integrations/{key}/oauth-url')
    assert response.status_code == 200
    url = urlsplit(response.json()['auth_url'])
    assert url.hostname == 'accounts.google.com'
    return parse_qs(url.query)


def test_mac_requests_only_event_and_calendar_list_reads(client):
    params = consent(client)
    assert params['client_id'] == ['test-client']
    assert params['redirect_uri'] == ['https://omi.example/v2/integrations/google-calendar/callback']
    assert params['access_type'] == ['offline']
    assert set(params['scope'][0].split()) == {
        'https://www.googleapis.com/auth/calendar.events.readonly',
        'https://www.googleapis.com/auth/calendar.calendarlist.readonly',
    }
    assert GOOGLE_CALENDAR_SCOPE in consent(client, 'google_calendar')['scope'][0].split()


@pytest.mark.parametrize('grant', ['complete', 'partial', 'extra', 'no_refresh', 'denied'])
def test_only_complete_read_consent_activates_calendar(client, monkeypatch, grant):
    params = consent(client)
    scopes = list(CALENDAR_READ_SCOPES)
    if grant == 'partial':
        scopes.pop()
    if grant == 'extra':
        scopes.append(GOOGLE_CALENDAR_SCOPE)
    token = {'access_token': 'test-access', 'scope': ' '.join(scopes)}
    if grant != 'no_refresh':
        token['refresh_token'] = 'test-refresh'
    exchange = AsyncMock(return_value=httpx.Response(200, json=token))
    monkeypatch.setattr(integrations, 'get_http_client', lambda: Mock(post=exchange))
    save = Mock()
    monkeypatch.setattr(integrations.users_db, 'set_integration', save)
    callback = {'state': params['state'][0]}
    if grant != 'denied':
        callback['code'] = 'test-code'
    response = client.get('/v2/integrations/google-calendar/callback', params=callback)
    assert response.status_code == 200
    if grant != 'complete':
        save.assert_not_called()
        assert 'success=true' not in response.text
        return
    save.assert_called_once()
    uid, key, row = save.call_args.args
    assert (uid, key) == ('owner', 'google_calendar')
    assert row['connected'] and not row['reauth_required']
    assert row['granted_scopes'] == scopes


def test_consented_event_read_then_google_revocation(client, monkeypatch):
    """Use the serving OAuth callback, selection, transport and refresh logic."""
    grants = {}
    monkeypatch.setattr(integrations.users_db, 'get_integration', lambda uid, key: grants.get((uid, key)))
    monkeypatch.setattr(
        integrations.users_db, 'set_integration', lambda uid, key, data: grants.update({(uid, key): data})
    )
    monkeypatch.setattr(google_calendar_preferences, 'get_selections', lambda uid: {})
    params = consent(client)
    token = {'access_token': 'test-access', 'refresh_token': 'test-refresh', 'scope': params['scope'][0]}
    exchange = AsyncMock(return_value=httpx.Response(200, json=token))
    monkeypatch.setattr(integrations, 'get_http_client', lambda: Mock(post=exchange))
    client.get('/v2/integrations/google-calendar/callback', params={'code': 'test-code', 'state': params['state'][0]})
    event = {
        'id': 'meeting',
        'summary': 'Design review',
        'start': {'dateTime': '2026-12-01T11:00:00Z'},
        'end': {'dateTime': '2026-12-01T12:00:00Z'},
    }
    request = AsyncMock(side_effect=[httpx.Response(200, json={'items': [event]}), httpx.Response(401, json={})])
    refresh = AsyncMock(return_value=httpx.Response(400, json={'error': 'invalid_grant'}))
    provider = Mock(request=request, post=refresh)
    monkeypatch.setattr(google_transport, 'get_auth_client', lambda: provider)
    monkeypatch.setattr(google_utils, 'get_auth_client', lambda: provider)
    url = '/v1/calendar/google/events?time_min=2026-12-01T00:00:00Z&time_max=2026-12-02T00:00:00Z&max_results=500'
    result = client.get(url)
    assert result.status_code == 200
    assert result.json()[0]['title'] == 'Design review'
    sent = request.call_args.kwargs
    assert sent['url'] == 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
    assert sent['headers'] == {'Authorization': 'Bearer test-access'}
    assert 'key' not in sent['params']
    assert client.get(url).status_code == 401
    assert not client.get('/v1/integrations/google_calendar').json()['connected']
    assert grants['owner', 'google_calendar']['reauth_required']
    assert client.get(url).status_code == 400
    assert request.await_count == 2
