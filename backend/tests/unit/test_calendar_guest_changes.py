"""Changing one guest leaves everyone else's reply alone.

Google replaces the whole guest list on an update. It used to receive bare addresses, which
reset every accepted reply and every optional flag.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

import utils.retrieval.tools.calendar_tools as calendar_tools

ANN = {'email': 'ann@example.com', 'responseStatus': 'accepted'}
BOB = {'email': 'bob@example.com', 'responseStatus': 'accepted', 'optional': True}
CONFIG = {'configurable': {'user_id': 'uid-1'}}


@pytest.fixture
def google(monkeypatch):
    async def request(method, _url, _token, params=None, body=None, allow_204=False):
        if method == 'GET':
            return {'summary': 'Sync', 'attendees': [dict(ANN), dict(BOB)]}
        return {'summary': 'Sync', **body}

    api = AsyncMock(side_effect=request)
    monkeypatch.setattr(calendar_tools, 'google_api_request', api)
    monkeypatch.setattr(calendar_tools, 'prepare_access', lambda *_: ('uid-1', {'connected': True}, 'token', None))
    return api


async def _update(google, **changes):
    answer = await calendar_tools.update_calendar_event_tool.ainvoke({'event_id': 'e1', **changes}, config=CONFIG)
    assert 'Successfully updated' in answer
    return google.await_args.kwargs


@pytest.mark.asyncio
async def test_adding_a_guest_keeps_the_others_replies(google):
    sent = await _update(google, add_attendees='cat@example.com')

    assert sent['body'] == {'attendees': [ANN, BOB, {'email': 'cat@example.com'}]}


@pytest.mark.asyncio
async def test_removing_a_guest_keeps_the_others_replies(google):
    sent = await _update(google, remove_attendees='ann@example.com')

    assert sent['body'] == {'attendees': [BOB]}


@pytest.mark.asyncio
async def test_replacing_the_list_keeps_the_reply_of_a_guest_who_stays(google):
    sent = await _update(google, set_attendees='bob@example.com, cat@example.com')

    assert sent['body'] == {'attendees': [BOB, {'email': 'cat@example.com'}]}


@pytest.mark.asyncio
async def test_other_edits_leave_the_guest_list_out(google):
    sent = await _update(google, location='Room 2')

    assert sent['body'] == {'location': 'Room 2'}


@pytest.mark.asyncio
async def test_google_is_not_asked_to_email_guests(google):
    """Whether chat may email a user's guests is a product decision that has not been made."""
    at = datetime(2026, 3, 5, 18, tzinfo=timezone.utc)

    await calendar_tools.create_google_calendar_event('token', 'event-1', 'Sync', at, at, attendees=['ann@example.com'])
    assert google.await_args.kwargs.get('params') is None

    sent = await _update(google, add_attendees='cat@example.com')
    assert sent.get('params') is None


@pytest.mark.asyncio
async def test_an_address_in_other_capitals_is_the_same_guest(google):
    assert (await _update(google, set_attendees='Bob@Example.com, bob@example.com'))['body'] == {'attendees': [BOB]}
    assert (await _update(google, add_attendees='Ann@Example.com'))['body'] == {'attendees': [ANN, BOB]}
    assert (await _update(google, remove_attendees='Ann@Example.com'))['body'] == {'attendees': [BOB]}
