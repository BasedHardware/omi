"""Independent media responses and complete portability files over loopback Firestore."""

from unittest.mock import Mock

import pytest

from routers import conversations as routes
from services.users import data_export
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import client_for, span
from tests.integration.test_search_chat_disclosure_firestore import save


@pytest.mark.parametrize('route', ['transcripts', 'photos', 'starred', 'title', 'share-email'])
@pytest.mark.asyncio
async def test_independent_detail(world, monkeypatch, route):
    save(
        world,
        visibility='shared',
        deleted_spans=[span(0, 6)] if route != 'share-email' else [],
        v3_text_erased=route == 'share-email',
    )
    monkeypatch.setattr(routes.conversations_db, 'set_conversation_starred', Mock(return_value=True))
    monkeypatch.setattr(routes.conversations_db, 'update_conversation_title', Mock(return_value=True))
    monkeypatch.setattr(routes.redis_db, 'store_conversation_to_uid', Mock())
    monkeypatch.setattr(routes.redis_db, 'add_public_conversation', Mock())
    monkeypatch.setattr(routes, 'emit_posthog_event', Mock())
    send = Mock()
    monkeypatch.setattr(routes.share_email, 'send_summary_email', send)
    monkeypatch.setattr(
        routes.conversations_db, 'reserve_share_email_recipients', Mock(return_value=(['test@example.com'], [], []))
    )
    monkeypatch.setattr(routes.share_email, 'consume_daily_send_quota', Mock(return_value=True))
    monkeypatch.setattr(routes.conversations_db, 'confirm_share_email_recipients', Mock())
    monkeypatch.setattr(routes.conversations_db, 'release_share_email_recipients', Mock())
    monkeypatch.setattr(routes.share_email, 'refund_daily_send_quota', Mock())
    async with client_for(world.uid, monkeypatch) as client:
        url = '/v1/conversations/note/' + route
        if route in ('starred', 'title'):
            response = await client.patch(url, params={route: 'true'})
            assert response.status_code == 200
            assert 'line 1' in response.text and 'line 0' not in response.text and 'Stale' not in response.text
        elif route == 'share-email':
            response = await client.post(url, json={'recipient_emails': ['test@example.com']})
            assert response.status_code == 404
            send.assert_not_called()
        else:
            response = await client.get(url)
            assert response.status_code == 404


@pytest.mark.parametrize('streaming', [False, True])
def test_export_linked_memory(world, monkeypatch, streaming):
    save(world, v3_text_erased=True)
    memory = Mock(model_dump=Mock(return_value={'id': 'derived', 'conversation_id': 'note', 'content': 'Stale quote'}))
    monkeypatch.setattr(data_export, 'get_user_profile', lambda _: {})
    monkeypatch.setattr(
        data_export,
        'MemoryService',
        Mock(return_value=Mock(iter_portability_export_memories=Mock(return_value=[memory]))),
    )
    monkeypatch.setattr(data_export, 'export_plugin_user_state', Mock(return_value={}))
    export = data_export.iter_user_data_export_streaming if streaming else data_export.iter_user_data_export
    assert 'Stale quote' not in ''.join(export(world.uid))
