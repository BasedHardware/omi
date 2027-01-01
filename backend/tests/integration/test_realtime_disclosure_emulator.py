"""Queued transcript payloads are checked after acquiring the delivery slot."""

from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import span
from tests.integration.test_search_chat_disclosure_firestore import save
from utils import app_integrations, webhook_delivery, webhooks
from utils.batch_pipeline import realtime_webhooks

URL = 'https://receiver.example/hook'


@pytest.fixture
def delivery(monkeypatch):
    client = Mock(post=AsyncMock(return_value=httpx.Response(200, json={})))
    target = (URL, {'headers': {}, 'extensions': {}})
    app = Mock(id='app', enabled=True)
    app.external_integration.webhook_url = URL
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', lambda *a, **kw: False)
    monkeypatch.setattr(realtime_webhooks, 'try_claim_batch_realtime_webhook_delivery', lambda *_: True)
    monkeypatch.setattr(realtime_webhooks, '_has_realtime_app', lambda *_: True)
    monkeypatch.setattr(app_integrations, 'get_available_apps', lambda *a, **kw: [app])
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(app_integrations, 'is_app_webhook_disabled', lambda *_: False)
    monkeypatch.setattr(app_integrations, 'safe_request_target', lambda _: target)
    monkeypatch.setattr(app_integrations, 'get_webhook_client', lambda: client)
    monkeypatch.setattr(app_integrations, 'record_app_webhook_success', Mock())
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *_: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda *_: URL)
    monkeypatch.setattr(webhooks, 'safe_request_targets', lambda _: [target])
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', Mock())
    return app, client.post


@pytest.mark.asyncio
@pytest.mark.parametrize('sink', ['app', 'webhook'])
@pytest.mark.parametrize(
    'field', ['deleted_spans', 'send_blocked_spans', 'is_locked', 'v3_text_erased', 'marker', 'edited']
)
async def test_queued_transcript(world, delivery, sink, field):
    app, post = delivery
    app.uid = world.uid
    lines = save(world)['transcript_segments']

    async def deliver():
        await realtime_webhooks._deliver(
            uid=world.uid,
            conversation_id='note',
            segments=lines,
            segment_id='batch',
            part_index=0,
            source=None,
            client_kind='unknown',
            has_dev_webhook=sink == 'webhook',
            has_enabled_apps=sink == 'app',
        )

    await deliver()
    post.assert_awaited_once()
    assert post.await_args.kwargs['json']['segments'][0]['text'] == lines[0]['text']
    post.reset_mock()
    if field == 'edited':
        world.documents.document('note').update({'transcript_segments': [{**lines[0], 'text': 'Replacement'}]})
    elif field == 'marker':
        world.documents.parent.collection('deleted_conversations').document('note').set({'deleted': True})
    else:
        world.documents.document('note').update({field: [span(0, 6)] if field.endswith('spans') else True})
    await deliver()
    post.assert_not_awaited()
