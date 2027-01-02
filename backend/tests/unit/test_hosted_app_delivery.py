"""Hosted app sends check delivery inside the outbound slot."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import httpx
import pytest

from testing.bounded_http import mock_post
from prometheus_client import REGISTRY

from utils import app_integrations as apps, http_client, webhook_delivery

URL = 'https://app.example/hook'


@pytest.fixture
def delivery(monkeypatch):
    app = Mock(id='app', uid='uid', enabled=True)
    app.external_integration.webhook_url = URL
    installed = [app]
    early = Mock(return_value=False)
    conversation = SimpleNamespace(id='c', discarded=False, is_locked=False, source=None)
    client = Mock(post=AsyncMock(return_value=httpx.Response(200, json={})))
    cb = Mock()
    check = Mock(return_value=False)
    refused = Mock()
    failure = Mock()
    settled = Mock()
    slot = asyncio.Semaphore(1)
    monkeypatch.setattr(apps, 'get_available_apps', lambda *a, **kw: list(installed))
    monkeypatch.setattr(apps, 'account_deletion_blocks_user_work', early)
    monkeypatch.setattr(apps, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(apps, 'as_sent', lambda *a, **kw: conversation)
    monkeypatch.setattr(apps, '_delivery_payload', lambda conv: {})
    monkeypatch.setattr(apps, 'safe_request_target', lambda url: (url, {'headers': {}, 'extensions': {}}))
    monkeypatch.setattr(apps, 'send_bounded', mock_post)
    monkeypatch.setattr(apps, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(apps, 'get_pinned_keepalive_client', lambda _host='': client)
    monkeypatch.setattr(apps, 'get_webhook_circuit_breaker', lambda url: cb)
    monkeypatch.setattr(apps, 'get_webhook_semaphore', lambda: slot)
    monkeypatch.setattr(apps, 'record_app_webhook_failure', failure)
    monkeypatch.setattr(apps, 'record_app_webhook_success', Mock())
    monkeypatch.setattr(apps.redis_db, 'is_app_delivery_settled', Mock(return_value=False))
    monkeypatch.setattr(apps.redis_db, 'mark_app_delivery_settled', settled)
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    monkeypatch.setattr(webhook_delivery, 'CHECK_AGAIN_SECONDS', 0)

    async def send(event, **options):
        if event == 'app_audio':
            return await apps.trigger_realtime_audio_bytes('uid', 16000, bytearray(b'ab'))
        if event == 'app_transcript':
            return await apps.trigger_realtime_integrations('uid', [], 'c', **options)
        return await apps.trigger_external_integrations(
            'uid', conversation, idempotency_key='key', on_refused=refused, **options
        )

    return SimpleNamespace(
        send=send,
        installed=installed,
        early=early,
        post=client.post,
        cb=cb,
        check=check,
        refused=refused,
        failure=failure,
        settled=settled,
        slot=slot,
    )


def _sample(event, result):
    return REGISTRY.get_sample_value('omi_webhook_delivery_checks_total', {'event_type': event, 'result': result}) or 0


@pytest.mark.asyncio
@pytest.mark.parametrize('event', ['app_conversation', 'app_audio', 'app_transcript'])
@pytest.mark.parametrize('result', ['allowed', 'blocked', 'unavailable', 'blocked_while_waiting'])
async def test_app_delivery_at_send(delivery, event, result, monkeypatch):
    d = delivery
    outcome = 'blocked' if result == 'blocked_while_waiting' else result
    before = _sample(event, outcome)
    if result == 'blocked_while_waiting':
        waiting = asyncio.Event()

        async def acquire():
            waiting.set()
            return await original()

        original = d.slot.acquire
        await original()
        monkeypatch.setattr(d.slot, 'acquire', acquire)
        task = asyncio.create_task(d.send(event))
        await asyncio.wait_for(waiting.wait(), timeout=3)
        d.check.assert_not_called()
        d.check.return_value = True
        d.slot.release()
        await task
    else:
        d.check.return_value = result == 'blocked'
        if result == 'unavailable':
            d.check.side_effect = OSError()
        await d.send(event)
    if outcome == 'allowed':
        d.post.assert_awaited_once()
        d.cb.record_success.assert_called_once()
    else:
        d.post.assert_not_awaited()
        d.cb.release_unused_probe.assert_called_once_with()
        d.cb.record_success.assert_not_called()
        d.settled.assert_not_called()
    d.cb.record_failure.assert_not_called()
    d.failure.assert_not_called()
    assert d.refused.called == (outcome == 'blocked' and event == 'app_conversation')
    # A conversation has no quick retry of its own, so a failed read is made once more.
    reads = 2 if result == 'unavailable' and event == 'app_conversation' else 1
    assert d.check.call_args_list == [call('uid', fresh=event == 'app_conversation')] * reads
    assert _sample(event, outcome) == before + 1


@pytest.mark.asyncio
async def test_durable_app_delivery_rechecks_on_replay(delivery):
    d = delivery
    d.check.side_effect = [OSError(), OSError(), False]
    with pytest.raises(apps.ExternalIntegrationFanoutError):
        await d.send('app_conversation', require_delivery=True)
    d.post.assert_not_awaited()
    d.settled.assert_not_called()
    d.refused.assert_not_called()
    d.failure.assert_not_called()
    d.cb.release_unused_probe.assert_called_once_with()
    await d.send('app_conversation', require_delivery=True)
    d.post.assert_awaited_once()
    d.settled.assert_called_once_with('key', 'app')


@pytest.mark.asyncio
@pytest.mark.parametrize('last', [False, True])
async def test_durable_app_refusal_ends_fanout(delivery, last):
    d = delivery
    d.check.return_value = True
    await d.send('app_conversation', require_delivery=True, last_delivery_attempt=last)
    d.refused.assert_called_once_with()
    d.post.assert_not_awaited()
    d.settled.assert_not_called()
    d.cb.release_unused_probe.assert_called_once_with()


@pytest.mark.asyncio
async def test_durable_app_check_respects_final_attempt(delivery):
    d = delivery
    d.check.side_effect = OSError()
    # The last attempt gives up without asking for another retry.
    await d.send('app_conversation', require_delivery=True, last_delivery_attempt=True)
    d.post.assert_not_awaited()
    d.failure.assert_not_called()
    d.refused.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('result', [True, OSError()], ids=['blocked', 'unavailable'])
async def test_claimed_transcript_closes_unused_effect(delivery, result):
    d = delivery
    owner = AsyncMock()
    d.check.side_effect = [result]
    await d.send('app_transcript', ownership=owner)
    assert owner.begin.await_args_list == owner.finish.await_args_list == [call('app:app:webhook')]
    d.post.assert_not_awaited()
    d.cb.release_unused_probe.assert_called_once_with()


@pytest.mark.asyncio
async def test_refusal_takes_precedence_over_sibling_retry(delivery):
    d = delivery
    d.installed.clear()
    for app_id in ('one', 'two'):
        app = Mock(id=app_id, uid='uid', enabled=True)
        app.external_integration.webhook_url = URL
        d.installed.append(app)
    d.check.side_effect = [OSError(), True]
    await d.send('app_conversation', require_delivery=True)
    d.refused.assert_called_once_with()
    d.post.assert_not_awaited()
    assert d.cb.release_unused_probe.call_count == 2


@pytest.mark.asyncio
async def test_early_refusal_settles_durable_fanout(delivery):
    delivery.early.return_value = True
    await delivery.send('app_conversation', require_delivery=True)
    delivery.refused.assert_called_once_with()
    delivery.post.assert_not_awaited()
    delivery.check.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('event', ['app_conversation', 'app_audio', 'app_transcript'])
@pytest.mark.parametrize('registered', [False, True])
async def test_oversized_delivery_uses_pinned_client(delivery, event, registered, monkeypatch):
    transport = Mock(
        capabilities=set(), delivery_headers=Mock(return_value={}), raw_delivery_headers=Mock(return_value={})
    )
    monkeypatch.setattr(apps, 'plugin_transport', lambda _: transport if registered else None)
    monkeypatch.setattr(apps, 'send_bounded', http_client.send_bounded)
    monkeypatch.setattr(apps, '_handle_webhook_health_action', Mock())
    monkeypatch.setattr(http_client, 'get_webhook_client', lambda: pytest.fail('pooled webhook client used'))

    cap = http_client.TOOL_BODY_CAP if event == 'app_transcript' else http_client.WEBHOOK_BODY_CAP

    async def chunks():
        yield b' ' * cap
        yield b'x'
        pytest.fail('consumed the tail')

    response = httpx.Response(200, content=chunks())
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
        pinned = Mock(return_value=client)
        if event == 'app_conversation':
            monkeypatch.setattr(apps, 'get_pinned_delivery_client', pinned)
        else:
            monkeypatch.setattr(apps, 'get_pinned_keepalive_client', pinned)
        await delivery.send(event)
    pinned.assert_called_once()
    assert response.is_closed
    delivery.cb.record_failure.assert_called_once()
    delivery.cb.record_success.assert_not_called()
    delivery.failure.assert_called_once_with('app', 0, 'ResponseTooLarge')
