"""What the calendar tools say must match what Google Calendar did.

A fake Google at the HTTP boundary (`google_api_request`) stores events; each case checks both the words
the model gets and what is on the calendar afterwards.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import unquote

import httpx
import pytest

import utils.retrieval.agentic as agentic
import utils.retrieval.google_transport as transport
import utils.retrieval.tools.calendar_tools as ct
import utils.retrieval.tools.gmail_tools as gmail_tools
import utils.retrieval.tools.google_utils as google_utils
from utils.model_text import DisplayClock
from utils.retrieval.google_transport import GoogleAPIError

CONFIG = {'configurable': {'user_id': 'uid-1'}}
WHEN = {'start_time': '2026-09-28T10:00:00+00:00', 'end_time': '2026-09-28T11:00:00+00:00'}


class FakeGoogle:
    def __init__(self):
        self.events = {}
        self.writes = []
        self.fail = {}  # method -> exceptions raised before the request does anything
        self.expired_tokens = set()

    def add(self, event_id, summary, days=1, **extra):
        start = datetime.now(timezone.utc) + timedelta(days=days)
        self.events[event_id] = {
            'id': event_id,
            'summary': summary,
            'start': {'dateTime': start.isoformat()},
            'end': {'dateTime': (start + timedelta(hours=1)).isoformat()},
            **extra,
        }

    async def __call__(self, method, url, access_token, params=None, body=None, allow_204=False):
        if access_token in self.expired_tokens:
            raise GoogleAPIError(401, 'expired')
        if self.fail.get(method):
            raise self.fail[method].pop(0)
        tail = unquote(url.rsplit('/', 1)[1])
        if method == 'POST':
            self.events[body['id']] = dict(body)
            return dict(body)
        if tail == 'events':
            return {'items': [dict(e) for e in self.events.values() if e.get('status') != 'cancelled']}
        if tail not in self.events:
            raise GoogleAPIError(404, 'Not Found')
        if method == 'GET':
            return dict(self.events[tail])
        self.writes.append((method, tail, body))
        if method == 'DELETE':
            del self.events[tail]
            return None
        self.events[tail].update(body)
        return dict(self.events[tail])


@pytest.fixture
def google(monkeypatch):
    fake = FakeGoogle()
    monkeypatch.setattr(ct, 'google_api_request', fake)
    monkeypatch.setattr(ct, 'read_ids', AsyncMock(return_value=['primary']))
    integration = {'connected': True, 'access_token': 'token', 'refresh_token': 'r'}
    monkeypatch.setattr(ct, 'prepare_access', lambda *a: ('uid-1', integration, 'token', None))
    monkeypatch.setattr(ct, 'clock_for_config', lambda config, uid: DisplayClock.utc())
    monkeypatch.setattr(ct, '_read_device_events', AsyncMock(return_value=None))
    monkeypatch.setattr(ct, 'refresh_google_token', AsyncMock(return_value='fresh'))
    return fake


async def _update(**kwargs):
    return await ct.update_calendar_event_tool.coroutine(config=CONFIG, **kwargs)


async def _delete(**kwargs):
    return await ct.delete_calendar_event_tool.coroutine(config=CONFIG, **kwargs)


async def _create():
    return await ct.create_calendar_event_tool.coroutine(title='Design sync', config=CONFIG, **WHEN)


@pytest.mark.asyncio
async def test_several_matches_can_be_told_apart_and_picked(google):
    google.add('evt-a', 'Standup', days=1, location='Room 1')
    google.add('evt-b', 'Standup', days=2, location='Room 2')

    text = await _update(event_title='standup', title='Daily')

    assert 'event_id: evt-a' in text and 'event_id: evt-b' in text
    assert 'Room 1' in text and 'When:' in text
    assert google.writes == []


@pytest.mark.asyncio
async def test_removing_someone_who_is_not_a_guest_is_not_a_success(google):
    google.add('evt-a', 'Standup', attendees=[{'email': 'Kim@example.com'}])

    text = await _update(event_id='evt-a', remove_attendees='sam@example.com')

    assert text.startswith('Error') and 'sam@example.com' in text and 'Kim@example.com' in text
    assert google.writes == []


@pytest.mark.asyncio
async def test_removing_a_guest_ignores_letter_case(google):
    google.add('evt-a', 'Standup', attendees=[{'email': 'Kim@example.com'}, {'email': 'lee@example.com'}])

    text = await _update(event_id='evt-a', remove_attendees='kim@example.com')

    assert 'Successfully updated' in text
    assert google.events['evt-a']['attendees'] == [{'email': 'lee@example.com'}]


@pytest.mark.asyncio
@pytest.mark.parametrize('call', [lambda: _delete(event_title='Dentist'), lambda: _update(event_title='Dentist')])
async def test_a_search_without_dates_says_it_only_covered_a_week(google, call):
    text = await call()

    assert "No calendar events found matching 'Dentist' in the next 7 days, the only range searched" in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'call',
    [
        lambda: _delete(event_id='gone'),
        lambda: _update(event_id='gone', title='New'),
        lambda: _update(event_id='cancelled', title='New'),
    ],
)
async def test_an_event_that_is_gone_is_not_a_reason_to_try_again(google, call):
    google.add('cancelled', 'Old', status='cancelled')

    text = await call()

    assert text == ct.EVENT_GONE
    assert google.writes == []


@pytest.mark.asyncio
async def test_update_by_title_renews_an_expired_token(google):
    google.add('evt-a', 'Standup')
    google.expired_tokens.add('token')

    assert 'Successfully updated' in await _update(event_title='Standup', title='Daily')
    assert google.events['evt-a']['summary'] == 'Daily'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'error', [httpx.ReadTimeout('t'), httpx.RemoteProtocolError('cut'), GoogleAPIError(503, 'unavailable')]
)
async def test_a_create_without_an_answer_is_unknown(google, error):
    google.fail['POST'] = [error]

    assert await _create() == ct.CREATE_UNCONFIRMED


@pytest.mark.asyncio
@pytest.mark.parametrize('error', [httpx.ConnectError('refused'), GoogleAPIError(400, 'bad')])
async def test_a_create_that_certainly_did_not_happen_may_be_retried(google, error):
    google.fail['POST'] = [error]

    text = await _create()

    assert 'try again' in text and text != ct.CREATE_UNCONFIRMED


@pytest.mark.asyncio
async def test_a_resent_create_makes_one_event_and_reports_it(google, monkeypatch):
    """The transport resends after a timeout. Google saved the first one and answers 409 to the second."""
    saved = {}

    async def request(method, url, headers, json=None, params=None):
        if method == 'GET':
            return httpx.Response(200, json=saved[url.rsplit('/', 1)[1]])
        # Without a client-chosen id Google would make another event each time.
        event_id = json.get('id') or f'server-{len(saved)}'
        if event_id in saved:
            return httpx.Response(409, json={'error': 'duplicate'})
        saved[event_id] = {**json, 'id': event_id, 'htmlLink': 'https://calendar.example/e'}
        if len(saved) == 1:
            raise httpx.ReadTimeout('answer lost')
        return httpx.Response(200, json=saved[event_id])

    monkeypatch.setattr(ct, 'google_api_request', transport.google_api_request)
    monkeypatch.setattr(transport, 'get_auth_client', lambda: MagicMock(request=request))
    monkeypatch.setattr(transport.asyncio, 'sleep', AsyncMock())

    text = await _create()

    assert 'Successfully created calendar event: Design sync' in text
    assert len(saved) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('has_event', [True, False])
async def test_an_unreadable_selected_calendar_is_admitted(google, monkeypatch, has_event):
    if has_event:
        google.add('evt-a', 'Standup')

    async def request(method, url, *args, **kwargs):
        if 'team%40example.com' in url:
            raise GoogleAPIError(403, 'forbidden')
        return await google(method, url, *args, **kwargs)

    monkeypatch.setattr(ct, 'google_api_request', request)
    monkeypatch.setattr(ct, 'read_ids', AsyncMock(return_value=['primary', 'team@example.com']))

    text = await ct.get_calendar_events_tool.coroutine(config=CONFIG)

    assert ct.UNREADABLE_CALENDAR_NOTE in text
    assert ('Standup' in text) is has_event


@pytest.mark.asyncio
async def test_the_progress_line_matches_what_happened(google):
    async def line(name, result):
        callback = MagicMock(put_thought=AsyncMock())
        await agentic._emit_calendar_status(callback, name, result)
        return callback.put_thought.await_args.args[0]

    read = lambda: ct.get_calendar_events_tool.coroutine(config=CONFIG)
    assert await line('get_calendar_events_tool', await read()) == 'No events found'
    assert await line('create_calendar_event_tool', await _create()) == 'Event created successfully'
    google.events.clear()
    google.add('evt-a', '✅ Error review')
    google.add('evt-b', '✅ Error review')
    assert await line('get_calendar_events_tool', await read()) == 'Found calendar events'
    choose = await _update(event_title='review', title='New')
    assert await line('update_calendar_event_tool', choose) == 'No event updated'
    assert await line('update_calendar_event_tool', await _update(event_id='evt-a', title='New')) == (
        'Event updated successfully'
    )
    assert await line('delete_calendar_event_tool', await _delete(event_id='gone')) == 'No event deleted'
    assert await line('delete_calendar_event_tool', await _delete(event_id='evt-a')) == 'Event deleted successfully'
    google.fail.update(GET=[GoogleAPIError(500, 'down')], POST=[httpx.ReadTimeout('t')])
    assert await line('get_calendar_events_tool', await read()) == 'Could not read the calendar'
    assert await line('create_calendar_event_tool', await _create()) == 'Event not confirmed'


@pytest.mark.asyncio
async def test_a_complete_read_carries_no_warning(google):
    google.add('evt-a', 'Standup')

    assert ct.UNREADABLE_CALENDAR_NOTE not in await ct.get_calendar_events_tool.coroutine(config=CONFIG)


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
async def test_only_a_lost_grant_asks_the_person_to_reconnect(google, monkeypatch, answer, reconnect, tool):
    google.expired_tokens.add('token')
    post = AsyncMock(side_effect=answer) if isinstance(answer, Exception) else AsyncMock(return_value=answer)
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'secret')
    monkeypatch.setattr(google_utils, 'get_auth_client', lambda: MagicMock(post=post))
    monkeypatch.setattr(google_utils.users_db, 'set_integration', MagicMock())
    if tool == 'calendar':
        monkeypatch.setattr(ct, 'refresh_google_token', google_utils.refresh_google_token)
        text = await _delete(event_id='evt-a')
    else:
        integration = {'connected': True, 'refresh_token': 'r', 'granted_scopes': [google_utils.GMAIL_READONLY_SCOPE]}
        monkeypatch.setattr(gmail_tools, 'prepare_access', lambda *a, **k: ('uid-1', integration, 'token', None))
        monkeypatch.setattr(gmail_tools, 'google_api_request', google)
        monkeypatch.setattr(gmail_tools, 'scope_consent_pending', lambda *a: False)
        monkeypatch.setattr(gmail_tools, 'clock_for_config', lambda config, uid: DisplayClock.utc())
        text = await gmail_tools.get_gmail_messages_tool.coroutine(config=CONFIG)

    assert ('Please reconnect' in text) is reconnect
    assert ('do not ask the user to reconnect' in text) is (not reconnect)
