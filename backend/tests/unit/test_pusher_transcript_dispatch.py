import asyncio
from unittest.mock import ANY, AsyncMock, patch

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
    integration.assert_awaited_once_with("uid-1", segments, "conversation-1", client_kind="mobile_ios", live_check=ANY)
    webhook.assert_awaited_once_with(
        "uid-1", segments, conversation_id="conversation-1", client_kind="mobile_ios", live_check=ANY
    )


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
        webhook.assert_awaited_once_with(
            "uid-1", segments, conversation_id="conversation-1", client_kind="unknown", live_check=ANY
        )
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
    sent = AsyncMock()

    async def sink(*args, live_check, **kwargs):
        if await live_check():
            await sent()

    with patch('routers.pusher.trigger_realtime_integrations', sink), patch(
        'routers.pusher.realtime_transcript_webhook', sink
    ):
        await _dispatch_transcript_item('owner', [{'text': 'first'}], 'pending')
        sent.assert_not_awaited()
        await _dispatch_transcript_item('owner', [{'text': 'second'}], 'pending')
        assert sent.await_count == 2
        assert lookup.call_count == 2


@pytest.mark.asyncio
async def test_no_installs_skips_catalog_and_authority(monkeypatch):
    from utils import apps, app_integrations, webhooks

    def unexpected(*args, **kwargs):
        pytest.fail('idle transcript dispatch read the catalog or account state')

    monkeypatch.setattr(apps, 'get_enabled_apps', lambda uid: [])
    monkeypatch.setattr(apps, 'get_public_approved_apps_cached_db', unexpected)
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', unexpected)
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *_: False)
    monkeypatch.setattr('database.conversations.get_conversation_raw_snapshot', unexpected)
    await _dispatch_transcript_item('owner', [{'text': 'words'}], 'live')
