"""Developer webhook route and delivery coverage."""

import asyncio
import json

import httpx
import pytest

import database.webhook_health as webhook_health


def _configure_realtime_webhook(client, auth_headers, url="https://webhook.test/realtime"):
    configured = client.post(
        "/v1/users/developer/webhook/realtime_transcript",
        json={"url": url},
        headers=auth_headers,
    )
    assert configured.status_code == 200, configured.text


def _enable_realtime_webhook(client, auth_headers):
    enabled = client.post("/v1/users/developer/webhook/realtime_transcript/enable", headers=auth_headers)
    assert enabled.status_code == 200, enabled.text


def _disable_realtime_webhook(client, auth_headers):
    disabled = client.post("/v1/users/developer/webhook/realtime_transcript/disable", headers=auth_headers)
    assert disabled.status_code == 200, disabled.text


def _health(fake_redis, uid="123", wtype="realtime_transcript"):
    return {k.decode(): v.decode() for k, v in fake_redis.hgetall(f"dev_webhook_health:{uid}:{wtype}").items()}


def _run_realtime_delivery(monkeypatch, handler):
    import utils.webhooks as webhooks
    from fakes.firestore import get_mock_firestore, seed_conversation

    get_mock_firestore().collection('users').document('123').set({'uid': '123'}, merge=True)
    seed_conversation('123', {'id': 'realtime', 'status': 'in_progress'})

    async def exercise_webhook():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as fake_client:
            monkeypatch.setattr(webhooks, "get_pinned_delivery_client", lambda: fake_client)
            await webhooks.realtime_transcript_webhook(
                "123",
                [{"text": "Hermetic realtime transcript", "speaker": "SPEAKER_00", "start": 0.0, "end": 1.0}],
                conversation_id="realtime",
            )

    asyncio.run(exercise_webhook())


def test_realtime_webhook_config_roundtrip_and_delivery_capture(client, auth_headers, monkeypatch, fake_redis):
    _configure_realtime_webhook(client, auth_headers)

    read_back = client.get("/v1/users/developer/webhook/realtime_transcript", headers=auth_headers)
    assert read_back.status_code == 200, read_back.text
    assert read_back.json() == {"url": "https://webhook.test/realtime"}

    _enable_realtime_webhook(client, auth_headers)

    status = client.get("/v1/users/developer/webhooks/status", headers=auth_headers)
    assert status.status_code == 200, status.text
    assert "realtime_transcript" in status.json()

    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    _run_realtime_delivery(monkeypatch, handler)

    assert len(requests) == 1
    # Delivery connects to the pinned resolved address (.test resolves to
    # 8.8.8.8 hermetically) while preserving the original Host and query.
    assert str(requests[0].url) == "https://8.8.8.8/realtime?uid=123"
    assert requests[0].headers["host"] == "webhook.test"
    payload = requests[0].read()
    assert b"Hermetic realtime transcript" in payload
    assert _health(fake_redis)["failure_count"] == "0"
    assert _health(fake_redis)["last_status"] == "200"

    disabled = client.post("/v1/users/developer/webhook/realtime_transcript/disable", headers=auth_headers)
    assert disabled.status_code == 200, disabled.text


def test_realtime_webhook_does_not_call_provider_when_disabled(client, auth_headers, monkeypatch, fake_redis):
    _configure_realtime_webhook(client, auth_headers)
    _disable_realtime_webhook(client, auth_headers)
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    _run_realtime_delivery(monkeypatch, handler)

    assert requests == []
    assert _health(fake_redis)["disabled"] == "0"
    assert _health(fake_redis)["last_status"] == "200"


@pytest.mark.parametrize(
    ("status_code", "last_error"),
    [(500, "HTTP 500"), (429, "HTTP 429")],
)
def test_realtime_webhook_records_non_2xx_failures(
    client, auth_headers, monkeypatch, fake_redis, status_code, last_error
):
    _configure_realtime_webhook(client, auth_headers)
    _enable_realtime_webhook(client, auth_headers)

    async def handler(request):
        return httpx.Response(status_code, json={"ok": False})

    _run_realtime_delivery(monkeypatch, handler)

    health = _health(fake_redis)
    assert health["failure_count"] == "1"
    assert health["last_status"] == str(status_code)
    assert health["last_error"] == last_error
    assert health["disabled"] == "0"


def test_realtime_webhook_records_timeout_exception_without_real_network(client, auth_headers, monkeypatch, fake_redis):
    _configure_realtime_webhook(client, auth_headers)
    _enable_realtime_webhook(client, auth_headers)

    async def handler(request):
        raise httpx.ConnectTimeout("deterministic timeout")

    _run_realtime_delivery(monkeypatch, handler)

    health = _health(fake_redis)
    assert health["failure_count"] == "1"
    assert health["last_status"] == "0"
    assert health["last_error"] == "ConnectTimeout"
    assert health["disabled"] == "0"


def test_realtime_webhook_auto_disables_after_failure_threshold(client, auth_headers, monkeypatch, fake_redis):
    _configure_realtime_webhook(client, auth_headers)
    _enable_realtime_webhook(client, auth_headers)

    async def handler(request):
        return httpx.Response(500, json={"ok": False})

    import database.webhook_health as webhook_health

    monkeypatch.setattr(webhook_health, "_DEV_FAILURE_THRESHOLD", 2)

    _run_realtime_delivery(monkeypatch, handler)
    _run_realtime_delivery(monkeypatch, handler)

    health = _health(fake_redis)
    assert health["failure_count"] == "2"
    assert health["disabled"] == "1"

    status = client.get("/v1/users/developer/webhooks/status", headers=auth_headers)
    assert status.status_code == 200, status.text
    assert status.json()["realtime_transcript"] is False


def test_dev_webhook_failure_fallback_only_reports_disable_transition(monkeypatch, fake_redis):
    """The non-Lua fallback should match the Lua script's one-shot disable semantics."""

    monkeypatch.setattr(webhook_health, "_DEV_FAILURE_THRESHOLD", 2)
    monkeypatch.setattr(webhook_health, "r", fake_redis)

    assert webhook_health.record_dev_webhook_failure("123", "realtime_transcript", 500, "HTTP 500") is False
    assert webhook_health.record_dev_webhook_failure("123", "realtime_transcript", 500, "HTTP 500") is True
    assert webhook_health.record_dev_webhook_failure("123", "realtime_transcript", 500, "HTTP 500") is False

    health = _health(fake_redis)
    assert health["failure_count"] == "2"
    assert health["disabled"] == "1"


@pytest.mark.parametrize(
    'change',
    [
        'visible',
        'recording',
        'retry_success',
        'first_read',
        'delayed',
        'no_status',
        'partial',
        'cut_pending',
        'claimed',
        'session',
        'card',
        'account',
        'slot',
        'pending',
        'retry',
        'reply',
        'reject',
        'transport',
    ],
)
def test_queued_conversation_delivery(client, auth_headers, fake_firestore, fake_redis, monkeypatch, change):
    from unittest.mock import AsyncMock, MagicMock

    from utils import app_integrations as apps, webhooks, live_delivery_metrics
    from collections import Counter

    def counts():
        return Counter(
            {
                (s.labels['destination'], s.labels['outcome']): s.value
                for m in live_delivery_metrics._fragments.collect()
                for s in m.samples
                if s.name.endswith('_total')
            }
        )

    before = counts()
    from utils.batch_pipeline import realtime_webhooks as batch

    _configure_realtime_webhook(client, auth_headers)
    _enable_realtime_webhook(client, auth_headers)
    owner = fake_firestore.collection('users').document('123')
    owner.set({'uid': '123'}, merge=True)
    card = owner.collection('conversations').document('card')
    card.set({'status': 'completed', 'external_data': {'from_segments_client_session_id': 'session'}})
    marker = fake_firestore.collection('account_deletions').document('123')
    if change == 'recording':
        card.update({'recording': True, 'status': 'in_progress'})
    if change == 'cut_pending':
        card.update({'send_blocked_spans': [{'start': 4, 'end': 5}]})
    if change == 'claimed':
        card.update({'claims': [{'conversation_id': 'child'}]})
        owner.collection('deleted_conversations').document('child').set({'deleted': True})
    if change == 'partial':
        card.update({'recording': True, 'status': 'in_progress', 'deleted_spans': [{'start': 4, 'end': 5}]})
    first = True
    # fake-firestore filters only top-level fields. The only nested value
    # on this synthetic card is the session ID requested by the reader.
    get = type(card).get

    def read(ref, field_paths=None, **kwargs):
        nonlocal first
        if field_paths and 'external_data.from_segments_client_session_id' in field_paths:
            if first:
                first = False
                if change == 'first_read':
                    raise TimeoutError
                if change == 'delayed':
                    return get(owner.collection('conversations').document('not-yet'), **kwargs)
                if change == 'no_status':
                    return get(ref, field_paths=['external_data'], **kwargs)
            field_paths = [*field_paths, 'external_data']
        return get(ref, field_paths=field_paths, **kwargs)

    monkeypatch.setattr(type(card), 'get', read)
    app = MagicMock(id='app', uid='123', enabled=True)
    app.external_integration.webhook_url = 'https://app.test/hook'
    app.triggers_realtime.return_value = True
    app.has_capability.return_value = False
    monkeypatch.setattr(apps, 'get_available_apps', lambda *a, **kw: [app])
    monkeypatch.setattr(apps, 'plugin_transport', lambda *_: None)
    monkeypatch.setattr(batch, '_realtime_app_count', lambda *_: True)
    monkeypatch.setattr(webhooks, '_get_dev_webhook_retry_delays', lambda: (0.0,))
    monkeypatch.setattr(webhooks, 'send_webhook_notification', MagicMock())
    monkeypatch.setattr(apps, 'send_app_notification_async', AsyncMock())
    # Only the middle segment overlaps [4, 5). A cut still suppresses the whole batch.
    size = 3 if change in ('recording', 'retry_success', 'partial', 'cut_pending') else 1
    segments = [{'id': f'seg-{i}', 'text': 'synthetic', 'start': i, 'end': i + 1} for i in range(3, 3 + size)]
    requests = []
    batch_sizes = []

    class Slot:
        async def __aenter__(self):
            if change == 'pending':
                marker.set({'wipe_status': 'pending_deletion'})
            else:
                card.update({'is_locked': True})

        async def __aexit__(self, *args):
            pass

    if change in ('slot', 'pending'):
        for module in (apps, webhooks):
            monkeypatch.setattr(module, 'get_webhook_semaphore', Slot)

    both_sent = asyncio.Event()

    async def respond(request):
        requests.append(request.headers['host'])
        batch_sizes.append(len(json.loads(request.content)['segments']))
        if change == 'retry_success' and requests[-1] == 'webhook.test' and requests.count('webhook.test') == 1:
            return httpx.Response(503)
        if change == 'retry' and request.headers['host'] == 'webhook.test':
            card.update({'deleted': True})
            return httpx.Response(503)
        if change in ('reply', 'reject', 'transport'):
            if len(requests) == 2:
                marker.set({'wipe_status': 'pending_deletion'})
                both_sent.set()
            await asyncio.wait_for(both_sent.wait(), timeout=3)
            if change == 'transport':
                raise httpx.ReadError('interrupted')
            if change == 'reject':
                return httpx.Response(403)
            return httpx.Response(200, json={'message': 'synthetic response'})
        return httpx.Response(200, json={})

    async def dispatch():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: http)
            monkeypatch.setattr(apps, 'get_webhook_client', lambda: http)
            pending = batch._deliver(
                uid='123',
                conversation_id='card',
                session_id='session',
                segments=segments,
                segment_id='segment',
                part_index=0,
                source='omi',
                client_kind='unknown',
                has_dev_webhook=True,
                has_enabled_apps=True,
            )
            if change in ('session', 'card'):
                owner.collection('deleted_conversations').document(change).set({'deleted': True})
            if change == 'account':
                owner.delete()
            outcome = await pending
            if change not in ('session', 'card', 'account', 'partial', 'cut_pending', 'claimed'):
                assert outcome == 'dispatched'

    writes = []

    def record(*_args, **_kwargs):
        writes.append('write')

    if change in ('reply', 'reject', 'transport', 'pending'):
        for module, name in (
            (apps, 'record_app_webhook_success'),
            (apps, 'record_app_webhook_failure'),
            (apps, 'add_app_message'),
            (apps, 'record_app_usage'),
            (webhooks, 'record_dev_webhook_success'),
            (webhooks, 'record_dev_webhook_failure'),
            (webhooks, 'enqueue_dev_webhook_dlq'),
        ):
            monkeypatch.setattr(module, name, record)
    try:
        asyncio.run(dispatch())
    finally:
        marker.delete()
    assert writes == []
    assert batch_sizes == [size] * len(requests)
    if change in (
        'visible',
        'recording',
        'retry_success',
        'delayed',
        'first_read',
        'partial',
        'cut_pending',
        'claimed',
    ):
        outcome = {'partial': 'hidden', 'cut_pending': 'hidden', 'claimed': 'deleted'}.get(change, 'delivered')
        assert counts() - before == {('app', outcome): size, ('developer', outcome): size}
    if change in ('visible', 'recording', 'first_read', 'delayed', 'no_status'):
        assert sorted(requests) == ['app.test', 'webhook.test']
    elif change == 'retry_success':
        assert sorted(requests) == ['app.test', 'webhook.test', 'webhook.test']
    elif change == 'retry':
        assert requests.count('webhook.test') == 1
    elif change in ('reply', 'reject', 'transport'):
        assert sorted(requests) == ['app.test', 'webhook.test']
        assert both_sent.is_set()
    else:
        assert requests == []
    assert _health(fake_redis).get('failure_count', '0') == '0'
    apps.send_app_notification_async.assert_not_awaited()
    webhooks.send_webhook_notification.assert_not_called()


@pytest.mark.parametrize(
    'kind', ['summary', 'button', 'audio', 'app_audio', 'app_cut', 'chunk_cut', 'audio_cut', 'app_live', 'audio_live']
)
def test_owner_change_while_waiting_for_http(client, fake_firestore, fake_redis, monkeypatch, kind):
    from unittest.mock import AsyncMock, MagicMock
    from utils import app_integrations as apps, webhooks

    owner = fake_firestore.collection('users').document('123')
    owner.set({'uid': '123'}, merge=True)
    marker = fake_firestore.collection('account_deletions').document('123')
    http = AsyncMock()
    probe = MagicMock()
    health = MagicMock()
    url = 'https://webhook.test/hook'

    card = owner.collection('conversations').document('card')
    card.set({'status': 'in_progress', 'recording': True})

    class Slot:
        async def __aenter__(self):
            if kind in ('audio_cut', 'app_cut') or (kind == 'chunk_cut' and http.post.await_count):
                card.update({'send_blocked_spans': [{'start': 1}]})
            elif kind in ('summary', 'button', 'audio', 'app_audio'):
                marker.set({'wipe_status': 'pending_deletion'})

        async def __aexit__(self, *args):
            pass

    http.post.return_value = httpx.Response(200)
    monkeypatch.setattr(apps, 'safe_request_target', lambda url: (url, {'headers': {}, 'extensions': {}}))
    monkeypatch.setattr(webhooks, 'safe_request_targets', lambda url: [(url, {'headers': {}, 'extensions': {}})])
    for module in (apps, webhooks):
        monkeypatch.setattr(module, 'get_webhook_semaphore', Slot)
        monkeypatch.setattr(module, 'get_webhook_circuit_breaker', lambda *_: probe)
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *_: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda *_: url)
    monkeypatch.setattr(webhooks, 'webhook_url_from_setting', lambda *_: url)
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: http)
    monkeypatch.setattr(webhooks, 'record_dev_webhook_failure', health)
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', health)
    monkeypatch.setattr(apps, 'record_app_webhook_failure', health)
    app = MagicMock(id='app', enabled=True)
    app.external_integration.webhook_url = url
    monkeypatch.setattr(apps, 'get_available_apps', lambda *a, **kw: [app])
    monkeypatch.setattr(apps, 'plugin_transport', lambda *_: None)
    monkeypatch.setattr(apps, 'get_webhook_client', lambda: http)
    try:
        if kind == 'summary':
            asyncio.run(webhooks.day_summary_webhook('123', 'synthetic', {}))
        elif kind == 'button':
            asyncio.run(
                webhooks.button_event_webhook('123', button_event='click', device_id='d', event_id='e', timestamp='t')
            )
        elif kind in ('audio', 'audio_cut', 'chunk_cut', 'audio_live'):
            size = 64000 if kind == 'chunk_cut' else 4
            asyncio.run(webhooks.send_audio_bytes_developer_webhook('123', 16000, bytearray(size), 'card'))
        else:
            asyncio.run(apps.trigger_realtime_audio_bytes('123', 16000, bytearray(4), 'card'))
        if kind in ('app_live', 'audio_live', 'chunk_cut'):
            http.post.assert_awaited_once()
        else:
            http.post.assert_not_awaited()
        if kind == 'chunk_cut':
            assert card.get().to_dict().get('send_blocked_spans')
        health.assert_not_called()
        if kind not in ('app_live', 'audio_live'):
            probe.release_unused_probe.assert_called_once()
    finally:
        marker.delete()
