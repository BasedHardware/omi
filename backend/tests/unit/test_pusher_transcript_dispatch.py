import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from routers.pusher import _dispatch_transcript_item


@pytest.fixture(autouse=True)
def in_progress(monkeypatch):
    monkeypatch.setattr('database.conversations.get_conversation_raw_snapshot', lambda uid, cid, **kw: {'id': cid})
    monkeypatch.setattr('utils.conversations.outgoing.deleted_ids', lambda *a, **kw: set())


@pytest.mark.asyncio
async def test_webhook_runs_when_realtime_integration_fails():
    segments = [{"id": "segment-1", "text": "hello"}]
    with patch(
        "routers.pusher.trigger_realtime_integrations",
        AsyncMock(side_effect=RuntimeError("integration failed")),
    ) as integration, patch("routers.pusher.realtime_transcript_webhook", AsyncMock()) as webhook:
        await _dispatch_transcript_item("uid-1", segments, "conversation-1", "mobile_ios")

    # Both sinks carry the client population, so a failure in one client can be
    # told apart from a platform-wide one.
    integration.assert_awaited_once_with("uid-1", segments, "conversation-1", client_kind="mobile_ios")
    webhook.assert_awaited_once_with("uid-1", segments, conversation_id="conversation-1", client_kind="mobile_ios")


@pytest.mark.asyncio
async def test_webhook_starts_while_realtime_integration_is_blocked():
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_integration(*args, **kwargs):
        started.set()
        await release.wait()

    webhook = AsyncMock()
    segments = [{"id": "segment-1", "text": "hello"}]
    with patch("routers.pusher.trigger_realtime_integrations", blocked_integration), patch(
        "routers.pusher.realtime_transcript_webhook", webhook
    ):
        task = asyncio.create_task(_dispatch_transcript_item("uid-1", segments, "conversation-1"))
        await started.wait()
        await asyncio.sleep(0)
        webhook.assert_awaited_once_with("uid-1", segments, conversation_id="conversation-1", client_kind="unknown")
        release.set()
        await task


@pytest.mark.asyncio
async def test_unwritten_live_marker_outage(monkeypatch):
    from database.conversation_markers import ConversationMarkersUnavailable
    from utils.conversations import outgoing
    from unittest.mock import Mock

    monkeypatch.setattr('database.conversations.get_conversation_raw_snapshot', lambda *args, **kw: None)
    lookup = Mock(side_effect=[ConversationMarkersUnavailable('offline'), set()])
    monkeypatch.setattr(outgoing, 'deleted_ids', lookup)
    with patch('routers.pusher.trigger_realtime_integrations', AsyncMock()) as app, patch(
        'routers.pusher.realtime_transcript_webhook', AsyncMock()
    ) as webhook:
        await _dispatch_transcript_item('owner', [{'text': 'first'}], 'pending')
        app.assert_not_awaited()
        webhook.assert_not_awaited()
        await _dispatch_transcript_item('owner', [{'text': 'second'}], 'pending')
        app.assert_awaited_once()
        webhook.assert_awaited_once()
