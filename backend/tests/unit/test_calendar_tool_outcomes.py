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
from utils.model_text import DisplayClock
from utils.retrieval.google_transport import GoogleAPIError

CONFIG = {'configurable': {'user_id': 'uid-1'}}
WHEN = {'start_time': '2026-09-28T10:00:00+00:00', 'end_time': '2026-09-28T11:00:00+00:00'}


class FakeGoogle:
    def __init__(self):
        self.events = {}
        self.writes = []
        self.windows = []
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
            self.windows.append((params['timeMin'], params['timeMax']))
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


async def _lines(calls):
    """The last progress line of each tool call, run through the chat loop as one turn."""
    tools = {f'{verb}_calendar_event{"s" if verb == "get" else ""}_tool': verb for verb, _ in calls}
    registry = {name: getattr(ct, name) for name in tools}
    names = {verb: name for name, verb in tools.items()}
    callback = MagicMock(put_thought=AsyncMock(), end=AsyncMock())
    guard = MagicMock(should_warn_user=MagicMock(return_value=None))
    await agentic.execute_independent_tool_calls(
        [{'name': names[verb], 'input': args} for verb, args in calls],
        name_of=lambda call: call['name'],
        input_of=lambda call: call['input'],
        id_of=lambda call: call['name'],
        result_factory=lambda call, result: result,
        tool_registry=registry,
        configurable=dict(CONFIG['configurable']),
        safety_guard=guard,
        callback=callback,
        full_response=[],
    )
    return [call.args[0] for call in callback.put_thought.await_args_list][len(calls) :]


async def _line(verb, **args):
    return (await _lines([(verb, args)]))[-1]


def _hide_team_calendar(google, monkeypatch):
    async def request(method, url, *args, **kwargs):
        if 'team%40example.com' in url:
            raise GoogleAPIError(403, 'forbidden')
        return await google(method, url, *args, **kwargs)

    monkeypatch.setattr(ct, 'google_api_request', request)
    monkeypatch.setattr(ct, 'read_ids', AsyncMock(return_value=['primary', 'team@example.com']))


def _use_transport(monkeypatch, request):
    """The real transport, without its waits, over a fake HTTP client."""
    monkeypatch.setattr(ct, 'google_api_request', transport.google_api_request)
    monkeypatch.setattr(transport, 'get_auth_client', lambda: MagicMock(request=request))
    monkeypatch.setattr(transport.asyncio, 'sleep', AsyncMock())


def _google_answers(monkeypatch, *answers):
    """The real transport; every create is saved on its first arrival, then the scripted answer is given."""
    saved, script = {}, list(answers)

    async def request(method, url, headers, json=None, params=None):
        answer = script.pop(0) if script else 200
        if isinstance(answer, httpx.ConnectError):
            raise answer
        if method == 'POST' and answer not in (401, 403):
            if json['id'] in saved:
                return httpx.Response(409, json={'error': 'duplicate'})
            saved[json['id']] = json
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json=dict(json or {}, htmlLink='https://calendar.example/e'))

    _use_transport(monkeypatch, request)
    return saved


LOST = httpx.ReadTimeout('answer lost')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answers',
    [[LOST, None, 401], [LOST, None, 403], [LOST, None, LOST, LOST, LOST], [LOST, 401]],
    ids=['read-needs-new-token', 'read-refused', 'read-lost', 'repeat-needs-new-token'],
)
async def test_a_lost_answer_never_leads_to_a_second_event(google, monkeypatch, answers):
    saved = _google_answers(monkeypatch, *answers)

    assert 'Successfully created calendar event: Design sync' in await _create()
    assert len(saved) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('then', [[403], [httpx.ConnectError('down')] * 2], ids=['refused', 'unreachable'])
async def test_a_refused_repeat_does_not_prove_that_nothing_was_created(google, monkeypatch, then):
    saved = _google_answers(monkeypatch, LOST, *then)

    assert await _create() == ct.CREATE_UNCONFIRMED
    assert len(saved) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('new_token, then', [(None, []), ('fresh', [403]), ('fresh', [httpx.ConnectError('down')] * 3)])
async def test_a_lost_create_stays_unknown_when_the_new_sign_in_does_not_help(google, monkeypatch, new_token, then):
    monkeypatch.setattr(ct, 'refresh_google_token', AsyncMock(return_value=new_token))
    saved = _google_answers(monkeypatch, LOST, 401, *then)

    assert await _create() == ct.CREATE_UNCONFIRMED
    assert len(saved) == 1

    _google_answers(monkeypatch, LOST, 401, *then)
    assert await _line('create', title='Design sync', **WHEN) == "Couldn't confirm the new event"


def _mutation_answers(google, monkeypatch, method, *answers):
    """The real transport; the first change or delete is carried out, then the scripted answer is given."""
    script = list(answers)

    async def request(method, url, headers, json=None, params=None):
        answer = script.pop(0) if method == wanted and script else None
        if isinstance(answer, httpx.ConnectError):
            raise answer
        if answer in (401, 403):
            return httpx.Response(answer, json={})
        try:
            body = await google(method, url, headers['Authorization'], params=params, body=json)
        except GoogleAPIError as error:
            return httpx.Response(error.status_code, json={})
        if isinstance(answer, Exception):
            raise answer
        if answer:
            return httpx.Response(answer, json={})
        return httpx.Response(204) if body is None else httpx.Response(200, json=body)

    wanted = method
    _use_transport(monkeypatch, request)


DOWN = httpx.ConnectError('down')
CUT = httpx.RemoteProtocolError('cut')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answers',
    [[LOST], [504], [LOST, LOST, LOST], [LOST, DOWN, DOWN], [CUT], [LOST, 403], [LOST, 401]],
    ids=['then-gone', 'server-error-then-gone', 'lost', 'then-unreachable', 'cut', 'then-refused', 'then-new-token'],
)
async def test_a_delete_without_an_answer_is_neither_done_nor_not_done(google, monkeypatch, answers):
    google.add('evt-a', 'Standup')
    _mutation_answers(google, monkeypatch, 'DELETE', *answers)
    assert await _delete(event_id='evt-a') == ct.DELETE_UNCONFIRMED
    assert 'evt-a' not in google.events

    google.add('evt-a', 'Standup')
    _mutation_answers(google, monkeypatch, 'DELETE', *answers)
    assert await _line('delete', event_id='evt-a') == "Couldn't confirm the event was deleted"


@pytest.mark.asyncio
async def test_a_lost_answer_keeps_a_delete_unknown_when_the_sign_in_cannot_be_renewed(google, monkeypatch):
    google.add('evt-a', 'Standup')
    _mutation_answers(google, monkeypatch, 'DELETE', LOST, 401)
    monkeypatch.setattr(ct, 'refresh_google_token', AsyncMock(return_value=None))

    assert await _delete(event_id='evt-a') == ct.DELETE_UNCONFIRMED


@pytest.mark.asyncio
async def test_one_unanswered_delete_of_several_is_named_apart(google, monkeypatch):
    google.add('evt-a', 'Standup A')
    google.add('evt-b', 'Standup B')
    _mutation_answers(google, monkeypatch, 'DELETE', LOST)

    text = await _delete(event_title='Standup')

    assert 'Successfully deleted 1 calendar event(s)' in text and 'Failed' not in text
    assert 'may already be gone: Standup A.' in text

    google.add('evt-a', 'Standup A')
    google.add('evt-b', 'Standup B')
    _mutation_answers(google, monkeypatch, 'DELETE', LOST)
    assert await _line('delete', event_title='Standup') == "Couldn't confirm the event was deleted"


@pytest.mark.asyncio
@pytest.mark.parametrize('expired', [False, True])
async def test_deleting_a_full_page_says_more_may_remain(google, expired):
    for n in range(60):
        google.add(f'evt-{n}', 'Standup', days=n + 1)
    if expired:
        google.expired_tokens.add('token')
    now = datetime.now(timezone.utc)
    dates = {'start_date': now.isoformat(), 'end_date': (now + timedelta(days=61)).isoformat()}

    text = await _delete(event_title='Standup', **dates)
    assert 'Successfully deleted 50 calendar event(s)' in text and 'more may remain' in text
    assert len(google.events) == 10

    text = await _delete(event_title='Standup', **dates)
    assert 'Successfully deleted 10 calendar event(s)' in text and 'more may remain' not in text
    assert not google.events


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answers',
    [[LOST, LOST, LOST], [504, 504, 504], [LOST, DOWN, DOWN], [CUT], [LOST, 403]],
    ids=['lost', 'server-error', 'then-unreachable', 'cut', 'then-refused'],
)
async def test_a_change_without_an_answer_is_neither_done_nor_not_done(google, monkeypatch, answers):
    google.add('evt-a', 'Standup')
    _mutation_answers(google, monkeypatch, 'PATCH', *answers)
    assert await _update(event_id='evt-a', title='Daily') == ct.UPDATE_UNCONFIRMED
    assert google.events['evt-a']['summary'] == 'Daily'

    _mutation_answers(google, monkeypatch, 'PATCH', *answers)
    assert await _line('update', event_id='evt-a', title='Daily') == "Couldn't confirm the event change"


@pytest.mark.asyncio
@pytest.mark.parametrize('answers', [[DOWN, DOWN, DOWN], [403]], ids=['unreachable', 'refused'])
async def test_a_change_or_delete_that_certainly_did_not_happen_says_so(google, monkeypatch, answers):
    google.add('evt-a', 'Standup')
    _mutation_answers(google, monkeypatch, 'DELETE', *answers)
    assert await _line('delete', event_id='evt-a') == 'No event deleted'
    _mutation_answers(google, monkeypatch, 'PATCH', *answers)
    assert await _line('update', event_id='evt-a', title='Daily') == 'No event updated'
    assert google.events['evt-a']['summary'] == 'Standup'


@pytest.mark.asyncio
async def test_a_repeated_change_that_is_answered_is_done(google, monkeypatch):
    google.add('evt-a', 'Standup')
    _mutation_answers(google, monkeypatch, 'PATCH', LOST)

    assert await _line('update', event_id='evt-a', title='Daily') == 'Event updated successfully'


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


READS = {
    'get': lambda **dates: ct.get_calendar_events_tool.coroutine(config=CONFIG, **dates),
    'delete': lambda **dates: _delete(event_title='Dentist', **dates),
    'update': lambda **dates: _update(event_title='Dentist', **dates),
}
START, END = '2026-03-01T00:00:00+00:00', '2026-03-10T00:00:00+00:00'


@pytest.mark.asyncio
@pytest.mark.parametrize('read', READS.values(), ids=READS)
async def test_a_past_end_without_a_start_reads_the_week_before_it(google, read):
    await read(end_date=END)

    assert google.windows == [('2026-03-03T00:00:00Z', '2026-03-10T00:00:00Z')]


@pytest.mark.asyncio
@pytest.mark.parametrize('read', READS.values(), ids=READS)
async def test_an_end_before_the_start_is_named_and_never_sent(google, read):
    assert 'end_date must be after start_date' in await read(start_date=END, end_date=START)
    assert google.windows == []


@pytest.mark.asyncio
async def test_other_date_combinations_keep_their_range(google):
    future = (datetime.now(timezone.utc) + timedelta(days=30)).replace(microsecond=0)
    await _delete(event_title='Dentist', end_date=future.isoformat())
    assert google.windows[-1][0] >= (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ')

    await READS['get'](search_query='Dentist', end_date=END)
    assert google.windows[-1] == ('2025-03-10T00:00:00Z', '2026-03-10T00:00:00Z')
    await READS['get'](search_query='Dentist', start_date=END, end_date=START)
    assert google.windows[-1] == ('2025-09-02T00:00:00Z', '2026-03-01T00:00:00Z')

    assert 'Please provide either event_id' in await _delete(end_date=END)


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

    _use_transport(monkeypatch, request)

    text = await _create()

    assert 'Successfully created calendar event: Design sync' in text
    assert len(saved) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('has_event', [True, False])
async def test_an_unreadable_selected_calendar_is_admitted(google, monkeypatch, has_event):
    if has_event:
        google.add('evt-a', 'Standup')

    _hide_team_calendar(google, monkeypatch)

    text = await ct.get_calendar_events_tool.coroutine(config=CONFIG)

    assert ct.UNREADABLE_CALENDAR_NOTE in text
    assert ('Standup' in text) is has_event


@pytest.mark.asyncio
async def test_an_unreadable_calendar_is_admitted_in_a_long_past_range(google, monkeypatch):
    _hide_team_calendar(google, monkeypatch)

    text = await ct.get_calendar_events_tool.coroutine(
        start_date='2025-01-01T00:00:00+00:00', end_date='2025-06-01T00:00:00+00:00', config=CONFIG
    )

    assert ct.UNREADABLE_CALENDAR_NOTE in text


@pytest.mark.asyncio
async def test_the_progress_line_matches_what_happened(google):
    assert await _line('get') == 'No events found'
    assert await _line('create', title='Design sync', **WHEN) == 'Event created successfully'
    google.events.clear()
    google.add('evt-a', '✅ Error review')
    google.add('evt-b', '✅ Error review')
    assert await _line('get') == 'Found calendar events'
    assert await _line('update', event_title='review', title='New') == 'No event updated'
    assert await _line('update', event_id='evt-a', title='New') == 'Event updated successfully'
    assert await _line('delete', event_id='gone') == 'No event deleted'
    assert await _line('delete', event_id='evt-a') == 'Event deleted successfully'
    google.fail.update(GET=[GoogleAPIError(500, 'down')], POST=[httpx.ReadTimeout('t')])
    assert await _line('get') == 'Could not read the calendar'
    assert await _line('create', title='Design sync', **WHEN) == "Couldn't confirm the new event"


@pytest.mark.asyncio
async def test_the_progress_line_admits_an_unreadable_calendar(google, monkeypatch):
    _hide_team_calendar(google, monkeypatch)

    assert await _line('get') == 'Could not read the whole calendar'


@pytest.mark.asyncio
async def test_the_progress_line_admits_a_delete_that_only_partly_worked(google):
    google.add('evt-a', 'Standup', days=1)
    google.add('evt-b', 'Standup', days=2)
    google.fail['DELETE'] = [GoogleAPIError(400, 'no')]

    assert await _line('delete', event_title='Standup') == 'Some events could not be deleted'


@pytest.mark.asyncio
async def test_parallel_reads_keep_their_own_progress_lines(google, monkeypatch):
    google.add('evt-a', 'Standup')
    calls = [('get', {}), ('delete', {'event_id': 'gone'}), ('update', {'event_id': 'evt-a', 'title': 'New'})]

    assert await _lines(calls) == ['Found calendar events', 'No event deleted', 'Event updated successfully']


@pytest.mark.asyncio
async def test_an_installed_apps_calendar_tool_gets_no_line_of_ours():
    callback = MagicMock(put_thought=AsyncMock())
    await agentic._emit_calendar_status(callback, 'app1_get_calendar', None)
    callback.put_thought.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_complete_read_carries_no_warning(google):
    google.add('evt-a', 'Standup')

    assert ct.UNREADABLE_CALENDAR_NOTE not in await ct.get_calendar_events_tool.coroutine(config=CONFIG)
