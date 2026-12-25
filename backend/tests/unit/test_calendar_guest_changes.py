"""Changing one guest leaves everyone else's reply alone, and Google emails the guests.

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
    assert sent['params'] == {'sendUpdates': 'all'}


@pytest.mark.asyncio
async def test_removing_a_guest_keeps_the_others_replies(google):
    sent = await _update(google, remove_attendees='ann@example.com')

    assert sent['body'] == {'attendees': [BOB]}
    assert sent['params'] == {'sendUpdates': 'all'}


@pytest.mark.asyncio
async def test_replacing_the_list_keeps_the_reply_of_a_guest_who_stays(google):
    sent = await _update(google, set_attendees='bob@example.com, cat@example.com')

    assert sent['body'] == {'attendees': [BOB, {'email': 'cat@example.com'}]}


@pytest.mark.asyncio
async def test_other_edits_send_no_guest_email(google):
    sent = await _update(google, location='Room 2')

    assert sent['body'] == {'location': 'Room 2'}
    assert sent['params'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(('guests', 'params'), [(['ann@example.com'], {'sendUpdates': 'all'}), (None, None)])
async def test_a_new_event_invites_its_guests(google, guests, params):
    at = datetime(2026, 3, 5, 18, tzinfo=timezone.utc)

    await calendar_tools.create_google_calendar_event('token', 'Sync', at, at, attendees=guests)

    assert google.await_args.kwargs['params'] == params
