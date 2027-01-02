"""Queued transcript payloads are checked after acquiring the delivery slot."""

from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from testing.bounded_http import mock_post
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
    monkeypatch.setattr(realtime_webhooks, 'try_claim_batch_realtime_webhook_delivery', Mock(return_value=True))
    monkeypatch.setattr(realtime_webhooks, '_has_realtime_app', lambda *_: True)
    monkeypatch.setattr(app_integrations, 'get_available_apps', lambda *a, **kw: [app])
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(app_integrations, 'is_app_webhook_disabled', lambda *_: False)
    monkeypatch.setattr(app_integrations, 'safe_request_target', lambda _: target)
    monkeypatch.setattr(app_integrations, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(app_integrations, 'get_pinned_keepalive_client', lambda _host='': client)
    monkeypatch.setattr(app_integrations, 'send_bounded', mock_post)
    monkeypatch.setattr(app_integrations, 'record_app_webhook_success', Mock())
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *_: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda *_: URL)
    monkeypatch.setattr(webhooks, 'safe_request_targets', lambda _: [target])
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(webhooks, 'send_bounded', mock_post)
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


@pytest.mark.asyncio
async def test_live_fragments_before_and_after_storage(world, delivery):
    from datetime import datetime, timezone, timedelta
    from database import conversations
    from models.transcript_segment import TranscriptSegment, transcript_segment_for_client
    from routers.pusher import _dispatch_transcript_item
    from testing.firestore_read_budget import snapshot_reads, delta_reads

    app, post = delivery
    app.uid = world.uid
    now = datetime.now(timezone.utc) - timedelta(seconds=30)
    doc = world.documents.document('live')
    doc.set(
        dict(
            id='live',
            status='in_progress',
            source='omi',
            language='en',
            created_at=now,
            started_at=now,
            finished_at=now,
            transcript_segments=[],
            structured={'title': '', 'overview': ''},
            discarded=False,
            data_protection_level='standard',
        )
    )
    for index, text in enumerate(('First words', 'and a continuation.', ' Another speaker.')):
        segment = TranscriptSegment(
            id=str(index),
            text=text,
            speaker='SPEAKER_01' if index == 2 else 'SPEAKER_00',
            is_user=False,
            start=index * 2,
            end=index * 2 + 1.5,
        )
        sent = [transcript_segment_for_client(segment.model_dump())]
        conversations.update_conversation_segments(
            world.uid, 'live', [], live_segments=[segment.model_dump()], finished_at=datetime.now(timezone.utc)
        )
        post.reset_mock()
        before = snapshot_reads()
        await _dispatch_transcript_item(world.uid, sent, 'live')
        assert post.await_count == 2
        assert all(call.kwargs['json']['segments'][0]['text'] == text for call in post.await_args_list)
        assert delta_reads(before).reads <= 2
    post.reset_mock()
    await _dispatch_transcript_item(world.uid, sent, 'pending')
    assert post.await_count == 2
    post.reset_mock()
    world.documents.parent.collection('deleted_conversations').document('pending').set({'deleted': True})
    await _dispatch_transcript_item(world.uid, sent, 'pending')
    post.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'field', ['deleted_spans', 'send_blocked_spans', 'is_locked', 'v3_text_erased', 'pre_pairing_quarantined', 'marker']
)
async def test_live_withdrawal(world, delivery, field):
    from routers.pusher import _dispatch_transcript_item

    app, post = delivery
    app.uid = world.uid
    sent = save(world)['transcript_segments']
    if field == 'marker':
        world.documents.parent.collection('deleted_conversations').document('note').set({'deleted': True})
    else:
        world.documents.document('note').update({field: [span(0, 6)] if field.endswith('spans') else True})
    await _dispatch_transcript_item(world.uid, sent, 'note')
    post.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_before_claim(world, delivery, monkeypatch):
    from database import conversations
    from database.conversation_markers import ConversationMarkersUnavailable
    from google.api_core.exceptions import ServiceUnavailable

    monkeypatch.setenv('DEV_WEBHOOK_RETRY_DELAYS', '')
    claim = realtime_webhooks.try_claim_batch_realtime_webhook_delivery
    sent = save(world)['transcript_segments']
    monkeypatch.setattr(conversations, 'get_conversation', Mock(side_effect=ServiceUnavailable('offline')))
    with pytest.raises(ConversationMarkersUnavailable):
        await realtime_webhooks._deliver(
            uid=world.uid,
            conversation_id='note',
            segments=sent,
            segment_id='batch',
            part_index=0,
            source=None,
            client_kind='unknown',
            has_dev_webhook=True,
            has_enabled_apps=False,
        )
    claim.assert_not_called()
