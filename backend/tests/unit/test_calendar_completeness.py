from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import google_calendar as route
from utils.retrieval.tools import calendar_tools as calendar


def event(i):
    return {
        'id': str(i),
        'summary': 'Meeting',
        'status': 'confirmed',
        'start': {'dateTime': '2026-01-02T10:00:00Z'},
        'end': {'dateTime': '2026-01-02T11:00:00Z'},
        'attendees': [{'self': True, 'responseStatus': 'accepted'}],
    }


@pytest.mark.parametrize('scenario', ['full', 'lost', 'complete', 'empty_partial'])
def test_http_lists_disclose_incomplete_calendar_reads(monkeypatch, scenario):
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.auth.get_current_user_uid] = lambda: 'u'
    monkeypatch.setattr(route, '_get_google_calendar_token', lambda _: ('token', {}))
    monkeypatch.setattr(route.conversations_db, 'get_conversations', lambda *args, **kwargs: [])
    calendars = ['primary', 'other'] if scenario in ('lost', 'empty_partial') else ['primary']
    monkeypatch.setattr(calendar, 'read_ids', AsyncMock(return_value=calendars))

    async def fetch(method, url, token, **kwargs):
        if '/other/' in url:
            raise calendar.GoogleAPIError(403, 'forbidden')
        count = {'full': 501, 'empty_partial': 0}.get(scenario, 1)
        return {'items': [event(i) for i in range(1, count + 1)]}

    monkeypatch.setattr(calendar, 'google_api_request', fetch)
    with TestClient(app) as client:
        events = client.get('/v1/calendar/google/events?max_results=500')
        gaps = client.get('/v1/calendar/capture-gaps?start=2026-01-01T00:00:00Z&end=2026-01-11T00:00:00Z')
    truncated = scenario != 'complete'
    for response in (events, gaps):
        assert response.status_code == 200 and isinstance(response.json(), list)
        assert response.headers['X-Omi-Truncated'] == str(truncated).lower()
    assert all(row['truncated'] == truncated for row in gaps.json())
    if scenario == 'full':
        assert len(events.json()) == 500 and len(gaps.json()) == 250
        assert events.json()[0]['event_id'] == '1' and events.json()[-1]['event_id'] == '500'


async def test_newest_window_with_unread_page_is_partial(monkeypatch):
    monkeypatch.setattr(calendar, 'read_ids', AsyncMock(return_value=['primary']))
    monkeypatch.setattr(
        calendar,
        'google_api_request',
        AsyncMock(
            return_value={
                'items': [event(i) for i in range(2500)],
                'nextPageToken': 'more',
            }
        ),
    )
    end = datetime.now(timezone.utc)
    _, partial = await calendar._newest_past_events('u', 'token', end - timedelta(days=1), end, 10)
    assert partial
