"""The desktop connector reads calendar events through the OAuth grant instead of
scraping browser cookies, so the event payload has to carry the fields the
memory extractor used to get straight from Google: location, description, and
whether the event is all-day.
"""

from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from routers import google_calendar
from routers.google_calendar import _event_to_response
from utils.retrieval import google_transport
from utils.retrieval.tools import calendar_tools, google_utils


@pytest_asyncio.fixture
async def events_client(monkeypatch):
    app = FastAPI()
    app.include_router(google_calendar.router)
    app.dependency_overrides[google_calendar.auth.get_current_user_uid] = lambda: 'test-user'
    integration = {'connected': True, 'access_token': 'old-token', 'refresh_token': 'test-refresh-token'}
    monkeypatch.setattr(google_calendar.users_db, 'get_integration', Mock(return_value=integration))
    monkeypatch.setattr(google_calendar.users_db, 'set_integration', Mock())
    monkeypatch.setattr(google_calendar.users_db, 'update_integration_tokens', Mock(return_value=True))
    monkeypatch.setattr(calendar_tools, 'read_ids', AsyncMock(return_value=['primary']))
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'test-client-id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'test-client-secret')
    provider = Mock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream:
        monkeypatch.setattr(google_transport, 'get_auth_client', lambda: upstream)
        monkeypatch.setattr(google_utils, 'get_auth_client', lambda: upstream)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            yield client, provider


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'stage, message, expected_methods',
    [
        ('fetch', 'Request had insufficient authentication scopes.', ['GET']),
        ('refresh', 'Request had insufficient authentication scopes.', ['GET', 'POST']),
        ('retry', 'Insufficient Permission', ['GET', 'POST', 'GET']),
    ],
)
async def test_events_scope_error_returns_existing_reconnect_response(events_client, stage, message, expected_methods):
    client, provider = events_client
    denied = httpx.Response(403, json={'error': {'message': message}})
    replies = {
        'fetch': [denied],
        'refresh': [httpx.Response(401), denied],
        'retry': [httpx.Response(401), httpx.Response(200, json={'access_token': 'new-token'}), denied],
    }
    provider.side_effect = replies[stage]

    response = await client.get('/v1/calendar/google/events')

    assert response.status_code == 401
    assert response.json() == {'detail': 'Google Calendar authentication expired. Please reconnect.'}
    assert [call.args[0].method for call in provider.call_args_list] == expected_methods


@pytest.mark.asyncio
@pytest.mark.parametrize('status, message', [(500, 'Internal error'), (403, 'Quota Exceeded')])
async def test_events_unexpected_provider_error_returns_generic_500(events_client, monkeypatch, status, message):
    client, provider = events_client
    monkeypatch.setattr(google_transport, '_MAX_RETRIES', 1)
    provider.return_value = httpx.Response(status, json={'error': {'message': message}})

    response = await client.get('/v1/calendar/google/events')

    assert response.status_code == 500
    assert response.json() == {'detail': 'Failed to fetch calendar events from provider.'}


@pytest.mark.asyncio
async def test_events_success_returns_event_payload(events_client):
    client, provider = events_client
    provider.return_value = httpx.Response(200, json={'items': [_timed_event()]})

    response = await client.get('/v1/calendar/google/events')

    assert response.status_code == 200
    assert response.json() == [
        {
            'event_id': 'evt-1',
            'title': 'Design review',
            'attendees': [],
            'attendee_emails': [],
            'start_time': '2026-08-26T15:00:00Z',
            'end_time': '2026-08-26T16:00:00Z',
            'html_link': None,
            'location': 'Room 4',
            'description': 'Walk through the new connector flow.',
            'all_day': False,
            'start_time_local': '2026-08-26T15:00:00Z',
            'end_time_local': '2026-08-26T16:00:00Z',
        }
    ]


@pytest.mark.asyncio
async def test_evening_event_keeps_its_local_day_next_to_the_utc_instant(events_client):
    client, provider = events_client
    event = _timed_event(
        start={'dateTime': '2026-08-26T20:00:00-05:00', 'timeZone': 'America/Chicago'},
        end={'dateTime': '2026-08-26T21:00:00-05:00', 'timeZone': 'America/Chicago'},
    )
    provider.return_value = httpx.Response(200, json={'items': [event]})

    [body] = (await client.get('/v1/calendar/google/events')).json()

    assert body['start_time'] == '2026-08-27T01:00:00Z'
    assert body['start_time_local'] == '2026-08-26T20:00:00-05:00'
    assert body['end_time_local'] == '2026-08-26T21:00:00-05:00'


def _timed_event(**overrides):
    event = {
        'id': 'evt-1',
        'summary': 'Design review',
        'start': {'dateTime': '2026-08-26T15:00:00Z'},
        'end': {'dateTime': '2026-08-26T16:00:00Z'},
        'location': 'Room 4',
        'description': 'Walk through the new connector flow.',
    }
    event.update(overrides)
    return event


def test_timed_event_carries_location_and_description():
    response = _event_to_response(_timed_event())

    assert response is not None
    assert response.location == 'Room 4'
    assert response.description == 'Walk through the new connector flow.'
    assert response.all_day is False


@pytest.mark.parametrize('extra', [{}, {'dateTime': None}])
def test_all_day_event_is_flagged(extra):
    response = _event_to_response(
        _timed_event(start={'date': '2026-08-26', **extra}, end={'date': '2026-08-27', **extra})
    )

    assert response is not None
    assert response.all_day is True
    assert response.start_time_local is None
    assert response.end_time_local is None


def test_missing_optional_fields_become_empty_strings():
    event = _timed_event()
    del event['location']
    event['description'] = None

    response = _event_to_response(event)

    assert response is not None
    assert response.location == ''
    assert response.description == ''


def test_long_free_text_is_truncated_for_transport():
    response = _event_to_response(_timed_event(location='L' * 500, description='D' * 900))

    assert response is not None
    assert len(response.location) == 200
    assert len(response.description) == 300
