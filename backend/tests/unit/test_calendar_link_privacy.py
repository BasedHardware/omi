from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import BackgroundTasks

from models.conversation_enums import ConversationVisibility
from routers import conversations as router
from utils.conversations import calendar_linking as calendar

LINK = calendar.build_share_url('/conversations/c')
ARGS = ('u', 'event', 'c')


@pytest.fixture
def google(monkeypatch):
    integration = Mock(return_value={'connected': True, 'access_token': 'token'})
    monkeypatch.setattr(calendar.users_db, 'get_integration', integration)
    monkeypatch.setattr(calendar, 'get_google_calendar_event', AsyncMock(return_value={'description': 'Agenda'}))
    monkeypatch.setattr(calendar, 'update_google_calendar_event', AsyncMock())
    for name in ('emit_sync_attempted', 'emit_sync_succeeded', 'emit_sync_failed'):
        monkeypatch.setattr(calendar, name, Mock())
    return integration


@pytest.mark.asyncio
@pytest.mark.parametrize('row', [None, {}, {'visibility': 'private'}, {'visibility': 'public', 'deleted': True}])
async def test_unshared_skips_google(monkeypatch, google, row):
    read = Mock(return_value=row)
    monkeypatch.setattr(calendar.conversations_db, 'get_conversation_raw_snapshot', read)
    await calendar.write_conversation_link_to_calendar_event(*ARGS)
    read.assert_called_once()
    google.assert_not_called()
    calendar.get_google_calendar_event.assert_not_awaited()
    calendar.update_google_calendar_event.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('visibility', ['shared', ConversationVisibility.public])
async def test_append_share_link(monkeypatch, google, visibility):
    monkeypatch.setattr(
        calendar.conversations_db, 'get_conversation_raw_snapshot', Mock(return_value={'visibility': visibility})
    )
    await calendar.write_conversation_link_to_calendar_event(*ARGS)
    calendar.update_google_calendar_event.assert_awaited_once_with(
        access_token='token', event_id='event', description=f'Agenda\n\n{LINK}'
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'description, expected',
    [
        (LINK, ''),
        (f'Agenda\n\n{LINK}', 'Agenda'),
        (f'Agenda\n\n{LINK}\n\nNotes', 'Agenda\n\nNotes'),
        (f'Agenda\n\n{LINK}\n\nNotes\n', 'Agenda\n\nNotes\n'),
        (f'{LINK}\n\nNotes', 'Notes'),
        (f'Agenda\n\n{LINK}2', None),
        ('Agenda', None),
    ],
)
async def test_remove_only_the_link_line(google, description, expected):
    calendar.get_google_calendar_event.return_value = {'description': description, 'etag': '"e1"'}
    await calendar.remove_conversation_link_from_calendar_event(*ARGS)
    calendar.get_google_calendar_event.assert_awaited_once_with('token', 'event')
    if expected is None:
        calendar.update_google_calendar_event.assert_not_awaited()
    else:
        calendar.update_google_calendar_event.assert_awaited_once_with(
            access_token='token', event_id='event', description=expected, if_match='"e1"'
        )


@pytest.mark.asyncio
async def test_removal_retries_once_on_412_and_preserves_concurrent_edit(google):
    class _PreconditionError(Exception):
        status_code = 412

    calendar.get_google_calendar_event.side_effect = [
        {'description': f'Agenda\n\n{LINK}', 'etag': '"v1"'},
        {'description': f'Agenda\n\n{LINK}\n\nUser edit', 'etag': '"v2"'},
    ]
    calendar.update_google_calendar_event.side_effect = [_PreconditionError('412'), {'id': 'event'}]

    await calendar.remove_conversation_link_from_calendar_event(*ARGS)

    assert calendar.get_google_calendar_event.await_count == 2
    assert calendar.update_google_calendar_event.await_count == 2
    assert calendar.update_google_calendar_event.await_args_list[0].kwargs == {
        'access_token': 'token',
        'event_id': 'event',
        'description': 'Agenda',
        'if_match': '"v1"',
    }
    assert calendar.update_google_calendar_event.await_args_list[1].kwargs == {
        'access_token': 'token',
        'event_id': 'event',
        'description': 'Agenda\n\nUser edit',
        'if_match': '"v2"',
    }


@pytest.mark.asyncio
async def test_removal_refreshes_once_and_tolerates_update_failure(monkeypatch, google):
    calendar.get_google_calendar_event.side_effect = [RuntimeError('error 401'), {'description': LINK}]
    monkeypatch.setattr(calendar, 'refresh_google_token', AsyncMock(return_value='fresh'))
    calendar.update_google_calendar_event.side_effect = RuntimeError('unavailable')
    await calendar.remove_conversation_link_from_calendar_event(*ARGS)
    calendar.update_google_calendar_event.assert_awaited_once_with(
        access_token='fresh', event_id='event', description=''
    )


@pytest.mark.asyncio
async def test_unlink_clears_before_background_removal(monkeypatch):
    row = {'calendar_event': {'event_id': 'event'}}
    monkeypatch.setattr(router, '_get_valid_conversation_by_id', Mock(return_value=row))
    monkeypatch.setattr(router.conversations_db, 'update_conversation', Mock())
    remove = AsyncMock()
    monkeypatch.setattr(router, 'remove_conversation_link_from_calendar_event', remove)
    tasks = BackgroundTasks()
    assert router.unlink_calendar_event('c', tasks, uid='u') == {'status': 'Ok'}
    router.conversations_db.update_conversation.assert_called_once_with('u', 'c', {'calendar_event': None})
    remove.assert_not_awaited()
    await tasks()
    remove.assert_awaited_once_with(*ARGS)
