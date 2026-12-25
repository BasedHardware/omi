"""Clearing a time range deletes only what lies wholly inside it.

Google returns every event that overlaps the range. Clearing 6-7pm used to delete a
two-week "Vacation" entry together with the call.
"""

from unittest.mock import AsyncMock

import pytest

import utils.retrieval.tools.calendar_tools as calendar_tools
from utils.model_text import DisplayClock
from utils.retrieval.tools.google_utils import GoogleAPIError

CONFIG = {'configurable': {'user_id': 'uid-1'}}
VACATION = {'id': 'vacation', 'summary': 'Vacation', 'start': {'date': '2026-03-01'}, 'end': {'date': '2026-03-15'}}
CALL = {
    'id': 'call',
    'summary': 'Call',
    'start': {'dateTime': '2026-03-05T18:00:00+01:00'},
    'end': {'dateTime': '2026-03-05T18:30:00+01:00'},
}
DINNER = {
    'id': 'dinner',
    'summary': 'Dinner',
    'start': {'dateTime': '2026-03-05T18:45:00+01:00'},
    'end': {'dateTime': '2026-03-05T20:00:00+01:00'},
}
HOLIDAY = {'id': 'holiday', 'summary': 'Holiday', 'start': {'date': '2026-03-05'}, 'end': {'date': '2026-03-06'}}


@pytest.fixture
def google(monkeypatch):
    deleted = []

    async def delete(_token, event_id):
        deleted.append(event_id)
        return True

    monkeypatch.setattr(calendar_tools, 'prepare_access', lambda *_: ('uid-1', {'connected': True}, 'token', None))
    monkeypatch.setattr(
        calendar_tools,
        'clock_for_config',
        lambda *_: DisplayClock.from_name('Europe/Berlin'),
    )
    monkeypatch.setattr(calendar_tools, 'delete_google_calendar_event', delete)

    def use(events, first_error=None):
        read = AsyncMock(side_effect=([first_error] if first_error else []) + [events])
        monkeypatch.setattr(calendar_tools, 'get_google_calendar_events', read)
        return deleted

    return use


async def _clear(start, end, **extra):
    return await calendar_tools.delete_calendar_event_tool.ainvoke(
        {'start_date': start, 'end_date': end, **extra}, config=CONFIG
    )


@pytest.mark.asyncio
async def test_events_that_reach_outside_the_hour_are_listed_not_deleted(google):
    deleted = google([VACATION, CALL, DINNER])

    answer = await _clear('2026-03-05T18:00:00+01:00', '2026-03-05T19:00:00+01:00')

    assert deleted == ['call']
    assert 'Successfully deleted 1' in answer
    assert 'Ask the user first' in answer
    assert 'Event ID: vacation' in answer and 'Event ID: dinner' in answer


@pytest.mark.asyncio
async def test_nothing_is_deleted_when_every_event_reaches_outside(google):
    deleted = google([VACATION])

    answer = await _clear('2026-03-05T18:00:00+01:00', '2026-03-05T19:00:00+01:00')

    assert deleted == []
    assert answer.startswith('Not deleted')


@pytest.mark.asyncio
@pytest.mark.parametrize('end', ['2026-03-06T00:00:00+01:00', '2026-03-05T23:59:59+01:00', '2026-03-05T23:59:00+01:00'])
async def test_all_day_event_is_inside_its_own_local_day(google, end):
    deleted = google([HOLIDAY, CALL])

    answer = await _clear('2026-03-05T00:00:00+01:00', end)

    assert deleted == ['holiday', 'call']
    assert 'Not deleted' not in answer


@pytest.mark.asyncio
async def test_naming_the_event_still_deletes_it(google):
    deleted = google([VACATION, CALL])

    await _clear('2026-03-05T18:00:00+01:00', '2026-03-05T19:00:00+01:00', event_title='vacation')

    assert deleted == ['vacation']


@pytest.mark.asyncio
async def test_the_same_rule_holds_after_a_token_refresh(google, monkeypatch):
    deleted = google([VACATION, CALL], first_error=GoogleAPIError(401, 'expired'))
    monkeypatch.setattr(calendar_tools, 'refresh_google_token', AsyncMock(return_value='new-token'))

    answer = await _clear('2026-03-05T18:00:00+01:00', '2026-03-05T19:00:00+01:00')

    assert deleted == ['call']
    assert 'Event ID: vacation' in answer
