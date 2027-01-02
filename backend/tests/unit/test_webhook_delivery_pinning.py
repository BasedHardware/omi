"""Hermetic developer webhook delivery checks: DNS pinning, rejection and safe logs."""

import asyncio
import json
import logging
import socket
import ssl
from unittest.mock import AsyncMock, MagicMock, call

import httpx
import pytest
from prometheus_client import REGISTRY

from database import webhook_health
from models.users import WebhookType
from testing.bounded_http import mock_post
from utils import http_client, webhook_delivery, webhooks

PUBLIC_IP = '8.8.8.8'
URL = 'https://receiver.example/hook?token=secret-query'


def _addresses(*ips):
    return [(socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0)) for ip in ips]


@pytest.fixture
def delivery(monkeypatch):
    dns = MagicMock(return_value=_addresses(PUBLIC_IP))
    monkeypatch.setattr(socket, 'getaddrinfo', dns)
    client = MagicMock()
    client.post = AsyncMock(return_value=httpx.Response(200))
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(webhooks, 'send_bounded', mock_post)
    monkeypatch.setattr(webhooks.asyncio, 'sleep', AsyncMock())
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', MagicMock())
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', MagicMock(return_value=True))
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', MagicMock(return_value=URL))
    monkeypatch.setattr(webhooks, 'record_dev_webhook_failure', MagicMock(return_value=True))
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', MagicMock())
    monkeypatch.setattr(webhooks, 'disable_user_webhook_db', MagicMock())
    monkeypatch.setattr(webhooks, 'send_notification', MagicMock())
    monkeypatch.setattr(webhooks, '_build_conversation_webhook_payload_sync', MagicMock(return_value={}))
    cb = MagicMock()
    cb.allow_request.return_value = True
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', lambda _: cb)
    return client, dns, cb


@pytest.mark.asyncio
async def test_target_that_turns_private_after_save_is_rejected(delivery):
    client, dns, _ = delivery
    dns.side_effect = [_addresses(PUBLIC_IP), _addresses('10.0.0.5')]
    # The setter validates, but stores the original URL instead of this pinned target.
    assert http_client.safe_request_target(URL)[0] == f'https://{PUBLIC_IP}/hook?token=secret-query'
    response = await webhooks._post_dev_webhook(
        'test', URL, dlq_uid='uid', retry_delays=(1, 5, 30), idempotency_key='event'
    )
    assert response.status_code == 400
    assert dns.call_count == 2
    client.post.assert_not_awaited()
    webhooks.asyncio.sleep.assert_not_awaited()
    assert webhooks.enqueue_dev_webhook_dlq.call_args.kwargs['status_code'] == 400
    assert webhooks.enqueue_dev_webhook_dlq.call_args.kwargs['idempotency_key'] == 'event'


@pytest.mark.asyncio
@pytest.mark.parametrize('ips', [(PUBLIC_IP, '169.254.169.254'), ('127.0.0.1', PUBLIC_IP)])
async def test_mixed_public_private_answers_are_rejected(delivery, ips):
    client, dns, _ = delivery
    dns.return_value = _addresses(*ips)
    response = await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=(1, 5))
    assert response.status_code == 400
    client.post.assert_not_awaited()
    webhooks.asyncio.sleep.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('first_result', [httpx.Response(503), httpx.ConnectError('connection failed')])
async def test_retry_resolves_and_pins_again_with_stable_idempotency(delivery, first_result):
    client, dns, _ = delivery
    dns.side_effect = [_addresses(PUBLIC_IP), _addresses('1.1.1.1')]
    client.post.side_effect = [first_result, httpx.Response(200)]
    response = await webhooks._post_dev_webhook(
        'test', URL, dlq_uid='uid', json={'event': 1}, retry_delays=(1,), idempotency_key='stable-event'
    )
    assert response.status_code == 200
    assert dns.call_count == 2
    calls = client.post.await_args_list
    assert [call.args[0] for call in calls] == [
        f'https://{PUBLIC_IP}/hook?token=secret-query',
        'https://1.1.1.1/hook?token=secret-query',
    ]
    assert [call.kwargs['headers']['Idempotency-Key'] for call in calls] == ['stable-event', 'stable-event']
    assert all(call.kwargs['headers']['Host'] == 'receiver.example' for call in calls)
    assert all(call.kwargs['extensions']['sni_hostname'] == 'receiver.example' for call in calls)
    webhooks.asyncio.sleep.assert_awaited_once_with(1)
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
async def test_retry_that_turns_private_stops_and_discards_previous_response(delivery):
    client, dns, _ = delivery
    dns.side_effect = [_addresses(PUBLIC_IP), _addresses('192.168.1.10')]
    client.post.return_value = httpx.Response(503)
    response = await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=(1, 5, 30))
    assert response.status_code == 400
    assert client.post.await_count == 1
    assert dns.call_count == 2
    webhooks.asyncio.sleep.assert_awaited_once_with(1)
    assert webhooks.enqueue_dev_webhook_dlq.call_args.kwargs['status_code'] == 400


@pytest.mark.asyncio
async def test_host_port_and_sni_override_untrusted_kwargs_without_mutating_them(delivery):
    client, _, _ = delivery
    headers = {'host': 'wrong.example', 'Content-Type': 'application/json', 'Idempotency-Key': 'supplied'}
    extensions = {'sni_hostname': 'wrong.example', 'custom': 'value'}
    await webhooks._post_dev_webhook(
        'test',
        'https://receiver.example:8443/hook',
        dlq_uid='uid',
        headers=headers,
        extensions=extensions,
        retry_delays=(),
    )
    call = client.post.await_args
    assert call.args[0] == f'https://{PUBLIC_IP}:8443/hook'
    assert call.kwargs['headers'] == {
        'Host': 'receiver.example:8443',
        'Content-Type': 'application/json',
        'Idempotency-Key': 'supplied',
    }
    assert call.kwargs['extensions'] == {'sni_hostname': 'receiver.example', 'custom': 'value'}
    assert headers['host'] == 'wrong.example'
    assert extensions['sni_hostname'] == 'wrong.example'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'url',
    [
        'http://localhost/hook',
        'ftp://receiver.example/hook',
        'http://[bad-ipv6/x',
        'https://receiver.example:bad/hook',
        'https://receiver.example:70000/hook',
    ],
)
async def test_legacy_invalid_stored_url_returns_rejection(delivery, url):
    client, dns, _ = delivery
    dns.return_value = _addresses('127.0.0.1' if 'localhost' in url else PUBLIC_IP)
    response = await webhooks._post_dev_webhook('test', url, dlq_uid='uid', retry_delays=(1, 5, 30))
    assert response.status_code == 400
    client.post.assert_not_awaited()
    webhooks.asyncio.sleep.assert_not_awaited()
    webhooks.enqueue_dev_webhook_dlq.assert_called_once()


@pytest.mark.asyncio
async def test_unresolvable_stored_host_is_non_retryable(delivery):
    client, dns, _ = delivery
    dns.side_effect = socket.gaierror('no records')
    response = await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=(1, 5))
    assert response.status_code == 400
    assert dns.call_count == 1
    client.post.assert_not_awaited()
    webhooks.asyncio.sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_redirect_is_not_followed_even_if_client_or_caller_enables_it(delivery, monkeypatch):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(302, headers={'Location': 'http://127.0.0.1/private'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=True) as client:
        monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: client)
        response = await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=(), follow_redirects=True)
    assert response.status_code == 302
    assert len(seen) == 1
    assert seen[0].url.host == PUBLIC_IP
    assert seen[0].headers['Host'] == 'receiver.example'
    assert seen[0].extensions['sni_hostname'] == 'receiver.example'


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [200, 400])
async def test_success_and_failure_logs_redact_userinfo_query_and_fragment(delivery, caplog, status):
    client, _, _ = delivery
    client.post.return_value = httpx.Response(status)
    with caplog.at_level(logging.DEBUG, logger=webhooks.__name__):
        await webhooks._post_dev_webhook(
            'test',
            'https://secret-user:secret-password@receiver.example/hook?token=secret-query#secret-fragment',
            dlq_uid='uid',
            retry_delays=(),
        )
    assert 'url=https://receiver.example/hook' in caplog.text
    for secret in ('secret-user', 'secret-password', 'secret-query', 'secret-fragment'):
        assert secret not in caplog.text
    success_at_info = [
        record
        for record in caplog.records
        if record.levelno == logging.INFO and 'delivery succeeded' in record.getMessage()
    ]
    if status == 200:
        assert success_at_info == []
        assert any(
            record.levelno == logging.DEBUG and 'delivery succeeded' in record.getMessage() for record in caplog.records
        )
    else:
        assert success_at_info == []
        assert any(
            record.levelno >= logging.ERROR and 'url=https://receiver.example/hook' in record.getMessage()
            for record in caplog.records
        )


async def _deliver(kind):
    if kind == WebhookType.memory_created:
        await webhooks.conversation_created_webhook('uid', MagicMock(is_locked=False, client_platform='mobile_ios'))
    elif kind == WebhookType.day_summary:
        await webhooks.day_summary_webhook('uid', 'summary')
    elif kind == WebhookType.realtime_transcript:
        await webhooks.realtime_transcript_webhook('uid', [{'text': 'hello'}])
    elif kind == WebhookType.audio_bytes:
        await webhooks.send_audio_bytes_developer_webhook('uid', 8000, bytearray(b'\x00\x00'))
    else:
        await webhooks.button_event_webhook(
            'uid', button_event='single', device_id='device', event_id='event', timestamp='2026-10-03T00:00:00Z'
        )


WEBHOOK_TYPES = [
    WebhookType.memory_created,
    WebhookType.day_summary,
    WebhookType.realtime_transcript,
    WebhookType.audio_bytes,
    WebhookType.button_event,
]


@pytest.fixture
def delivery_check(monkeypatch):
    check = MagicMock(return_value=False)
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    monkeypatch.setattr(webhooks, '_get_dev_webhook_retry_delays', lambda: (1, 5))
    return check


def _assert_no_outcome(cb):
    cb.release_unused_probe.assert_called_once_with()
    cb.record_failure.assert_not_called()
    cb.record_success.assert_not_called()
    webhooks.record_dev_webhook_failure.assert_not_called()
    webhooks.record_dev_webhook_success.assert_not_called()
    webhooks.disable_user_webhook_db.assert_not_called()
    webhooks.send_notification.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', WEBHOOK_TYPES)
@pytest.mark.parametrize(
    'decisions, posts, delays',
    [
        ([True], 0, []),
        ([False, True], 1, [1]),
    ],
    ids=['blocked', 'blocked-on-retry'],
)
async def test_delivery_stops_without_an_endpoint_outcome(delivery, delivery_check, kind, decisions, posts, delays):
    client, _, cb = delivery
    delivery_check.side_effect = decisions
    client.post.return_value = httpx.Response(503)
    await _deliver(kind)
    assert client.post.await_count == posts
    fresh = kind not in (WebhookType.realtime_transcript, WebhookType.audio_bytes)
    assert delivery_check.call_args_list == [call('uid', fresh=fresh)] * len(decisions)
    expected_delays = [call(delay) for delay in delays] if fresh else [call(min(delay, 0.25)) for delay in delays[:1]]
    assert webhooks.asyncio.sleep.await_args_list == expected_delays
    _assert_no_outcome(cb)
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', WEBHOOK_TYPES)
async def test_unavailable_check_queues_after_retries_without_endpoint_failure(delivery, delivery_check, kind):
    client, _, cb = delivery
    delivery_check.side_effect = OSError()
    await _deliver(kind)
    client.post.assert_not_awaited()
    fresh = kind not in (WebhookType.realtime_transcript, WebhookType.audio_bytes)
    attempts = 3 if fresh else 2
    assert delivery_check.call_args_list == [call('uid', fresh=fresh)] * attempts + [call('uid', fresh=True)]
    assert webhooks.asyncio.sleep.await_args_list == ([call(1), call(5)] if fresh else [call(0.25)])
    _assert_no_outcome(cb)
    webhooks.enqueue_dev_webhook_dlq.assert_called_once()
    assert webhooks.enqueue_dev_webhook_dlq.call_args.kwargs['error'] == 'DeliveryCheckUnavailable'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'outcome, status, error', [(httpx.Response(503), 503, 'HTTP 503'), (httpx.ConnectError('down'), 0, 'ConnectError')]
)
@pytest.mark.parametrize('fallback', [False, True])
async def test_unavailable_check_keeps_last_endpoint_result(delivery, delivery_check, outcome, status, error, fallback):
    client, dns, cb = delivery
    if fallback:
        dns.return_value = _addresses(PUBLIC_IP, '1.1.1.1')
    delivery_check.side_effect = [False] + [OSError()] * (4 if fallback else 3)
    client.post.side_effect = [outcome]
    await _deliver(WebhookType.memory_created)
    client.post.assert_awaited_once()
    cb.record_failure.assert_called_once_with()
    webhooks.record_dev_webhook_failure.assert_called_once_with('uid', WebhookType.memory_created, status, error)
    assert webhooks.enqueue_dev_webhook_dlq.call_args.kwargs['error'] == error


@pytest.mark.asyncio
async def test_marker_timeout_releases_slot_without_post(delivery, monkeypatch):
    client, _, _ = delivery
    slot = asyncio.Semaphore(1)
    monkeypatch.setattr(webhooks, 'get_webhook_semaphore', lambda: slot)

    slots = []

    async def stalled(*args, **kwargs):
        slots.append(slot.locked())
        await asyncio.Event().wait()

    monkeypatch.setattr(webhook_delivery, 'run_blocking', stalled)
    with pytest.raises(webhook_delivery.DeliveryCheckUnavailable):
        async with asyncio.timeout(3):
            await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=())
    assert slots == [True, False]  # Last check before POST inside the slot, queue check outside.
    assert not slot.locked()
    client.post.assert_not_awaited()
    webhooks.enqueue_dev_webhook_dlq.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', WEBHOOK_TYPES)
@pytest.mark.parametrize('recover', [False, True])
async def test_delivery_when_allowed(delivery, delivery_check, kind, recover):
    client, _, cb = delivery
    delivery_check.side_effect = [OSError(), False] if recover else [False]
    await _deliver(kind)
    fresh = kind not in (WebhookType.realtime_transcript, WebhookType.audio_bytes)
    assert delivery_check.call_args_list == [call('uid', fresh=fresh)] * (2 if recover else 1)
    assert webhooks.asyncio.sleep.await_args_list == ([call(1 if fresh else 0.25)] if recover else [])
    client.post.assert_awaited_once()
    cb.record_success.assert_called_once_with()
    cb.record_failure.assert_not_called()
    webhooks.record_dev_webhook_success.assert_called_once_with('uid', kind)
    webhooks.record_dev_webhook_failure.assert_not_called()
    webhooks.disable_user_webhook_db.assert_not_called()
    webhooks.send_notification.assert_not_called()
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
async def test_delivery_checks_each_address(delivery, delivery_check):
    client, dns, cb = delivery
    dns.return_value = _addresses(PUBLIC_IP, '1.1.1.1')
    delivery_check.side_effect = [False, True]
    client.post.side_effect = httpx.ConnectError('unreachable')
    await _deliver(WebhookType.button_event)
    client.post.assert_awaited_once()
    assert delivery_check.call_args_list == [call('uid', fresh=True)] * 2
    webhooks.asyncio.sleep.assert_not_awaited()
    _assert_no_outcome(cb)
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
async def test_delivery_checks_each_chunk(delivery, delivery_check):
    client, _, cb = delivery
    delivery_check.side_effect = [False, True]
    await webhooks.send_audio_bytes_developer_webhook('uid', 8000, bytearray(48000))
    client.post.assert_awaited_once()
    assert delivery_check.call_args_list == [call('uid', fresh=False)] * 2
    assert len(client.post.await_args.kwargs['content']) == 16000
    webhooks.asyncio.sleep.assert_not_awaited()
    _assert_no_outcome(cb)
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('circuit_open', [False, True])
@pytest.mark.parametrize('decision', [True, OSError()])
async def test_delivery_checks_before_queueing(delivery, delivery_check, decision, circuit_open, monkeypatch):
    client, _, cb = delivery
    cb.allow_request.return_value = not circuit_open
    client.post.return_value = httpx.Response(400)
    delivery_check.side_effect = [decision] if circuit_open else [False, decision]
    redis = MagicMock()
    monkeypatch.setattr(webhook_health, 'r', redis)
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', webhook_health.enqueue_dev_webhook_dlq)
    monkeypatch.setattr(
        webhooks, '_build_conversation_webhook_payload_sync', lambda *_: {'id': 'card', 'text': 'private'}
    )
    await webhooks.conversation_created_webhook('uid', MagicMock(id='card', is_locked=False))
    assert client.post.await_count == (0 if circuit_open else 1)
    delivery_check.assert_called_with('uid', fresh=True)
    if decision is True:
        redis.lpush.assert_not_called()
        webhooks.record_dev_webhook_failure.assert_not_called()
        webhooks.send_notification.assert_not_called()
        return
    redis.lpush.assert_called_once()
    entry = json.loads(redis.lpush.call_args.args[1])
    assert entry['source_id'] == 'card' and 'private' not in str(entry)
    if circuit_open:
        assert entry['error'] == 'circuit_open'
        cb.record_failure.assert_not_called()
    else:
        cb.record_failure.assert_called_once_with()
        webhooks.record_dev_webhook_failure.assert_called_once_with('uid', WebhookType.memory_created, 400, 'HTTP 400')

    # Resubmitting the queued reference through the sender requires a new decision.
    delivery_check.reset_mock()
    delivery_check.side_effect = [True]
    client.post.reset_mock()
    with pytest.raises(webhook_delivery.DeliveryBlocked):
        await webhooks._post_dev_webhook(
            entry['webhook_name'],
            entry['webhook_url'],
            dlq_uid='uid',
            source_id=entry['source_id'],
            build_json=lambda: {'id': entry['source_id']},
            idempotency_key=entry['idempotency_key'],
        )
    delivery_check.assert_called_once_with('uid', fresh=True)
    client.post.assert_not_awaited()
    redis.lpush.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', [WebhookType.realtime_transcript, WebhookType.audio_bytes])
async def test_delivery_checks_live_queue_write_fresh(delivery, delivery_check, kind):
    client, _, cb = delivery
    client.post.return_value = httpx.Response(400)
    delivery_check.side_effect = [False, True]
    await _deliver(kind)
    assert delivery_check.call_args_list == [call('uid', fresh=False), call('uid', fresh=True)]
    _assert_no_outcome(cb)
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('decision', [True, OSError('sensitive')])
async def test_delivery_checks_before_forwarding_reply(delivery, delivery_check, decision, caplog):
    client, _, cb = delivery
    delivery_check.side_effect = [False, decision]
    client.post.return_value = httpx.Response(200, json={'message': 'Synthetic reply'})
    with caplog.at_level(logging.INFO, logger=webhooks.__name__):
        await _deliver(WebhookType.realtime_transcript)
    client.post.assert_awaited_once()
    cb.record_success.assert_called_once_with()
    cb.record_failure.assert_not_called()
    assert delivery_check.call_args_list == [call('uid', fresh=False)] * 2
    webhooks.send_notification.assert_not_called()
    assert 'realtime_transcript_webhook: skipped reply' in caplog.messages
    assert 'Synthetic reply' not in caplog.text and 'sensitive' not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', WEBHOOK_TYPES)
async def test_invalid_destination_uses_existing_health_disable_and_notification_path(delivery, kind):
    client, dns, cb = delivery
    dns.return_value = _addresses('10.0.0.5')
    await _deliver(kind)
    client.post.assert_not_awaited()
    webhooks.asyncio.sleep.assert_not_awaited()
    cb.record_failure.assert_called_once_with()
    cb.record_success.assert_not_called()
    webhooks.record_dev_webhook_failure.assert_called_once_with('uid', kind, 400, 'HTTP 400')
    webhooks.record_dev_webhook_success.assert_not_called()
    webhooks.disable_user_webhook_db.assert_called_once_with('uid', kind)
    webhooks.send_notification.assert_called_once()
    webhooks.enqueue_dev_webhook_dlq.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', WEBHOOK_TYPES)
async def test_circuit_open_logs_redact_url(delivery, caplog, kind):
    client, _, cb = delivery
    cb.allow_request.return_value = False
    with caplog.at_level(logging.INFO, logger=webhooks.__name__):
        await _deliver(kind)
    assert 'https://receiver.example/hook' in caplog.text
    assert 'secret-query' not in caplog.text
    assert '?uid=' not in caplog.text
    client.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_exception_logs_do_not_echo_a_url_from_the_transport(delivery, caplog, monkeypatch):
    client, _, _ = delivery
    client.post.side_effect = httpx.ConnectError(f'failed to reach {URL}')
    monkeypatch.setattr(webhooks, '_get_dev_webhook_retry_delays', lambda: ())
    with caplog.at_level(logging.INFO, logger=webhooks.__name__):
        await webhooks.day_summary_webhook('uid', 'summary')
    assert 'secret-query' not in caplog.text
    assert 'ConnectError' in caplog.text


class _Network:
    """Fake httpcore network: run actual HTTPX request construction without sockets."""

    def __init__(self):
        self.connects = []
        self.tls_names = []

    async def connect_tcp(self, **kwargs):
        self.connects.append((kwargs['host'], kwargs['port']))
        return _Stream(self)


class _Stream:
    def __init__(self, network):
        self.network = network

    async def read(self, max_bytes, timeout=None):
        return b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n'

    async def write(self, buffer, timeout=None):
        pass

    async def aclose(self):
        pass

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        assert ssl_context.check_hostname is True
        assert ssl_context.verify_mode == ssl.CERT_REQUIRED
        self.network.tls_names.append(server_hostname)
        return self

    def get_extra_info(self, info):
        return None


@pytest.fixture
async def pinned_client(delivery, monkeypatch):
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:8080')
    monkeypatch.setattr(http_client, '_get_client', lambda name, factory: factory())
    network = _Network()
    async with http_client.get_pinned_delivery_client() as client:
        client._transport._pool._network_backend = network
        monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: client)
        yield client, network


@pytest.mark.asyncio
async def test_pinned_ip_connects_and_each_hostname_gets_tls_verification(pinned_client):
    client, network = pinned_client
    # No environment proxy may replace the pinned direct connection.
    assert client._mounts == {}
    for host in ('first.example', 'second.example'):
        response = await webhooks._post_dev_webhook('test', f'https://{host}/hook', dlq_uid='uid', retry_delays=())
        assert response.status_code == 200
    assert network.connects == [(PUBLIC_IP, 443), (PUBLIC_IP, 443)]
    assert network.tls_names == ['first.example', 'second.example']


@pytest.mark.asyncio
async def test_pinning_preserves_legacy_url_basic_auth(delivery, monkeypatch):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: client)
        response = await webhooks._post_dev_webhook(
            'test', 'https://user:pass@receiver.example/hook', dlq_uid='uid', retry_delays=()
        )
    assert response.status_code == 200
    assert seen[0].url.host == PUBLIC_IP
    assert seen[0].headers['Authorization'] == 'Basic dXNlcjpwYXNz'
    assert seen[0].headers['Host'] == 'receiver.example'


@pytest.mark.asyncio
async def test_unreachable_first_address_falls_back_to_next_safe_answer(delivery):
    client, dns, _ = delivery
    dns.return_value = _addresses(PUBLIC_IP, '1.1.1.1')
    client.post.side_effect = [httpx.ConnectError('first address down'), httpx.Response(200)]
    response = await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=(1, 5))
    assert response.status_code == 200
    calls = client.post.await_args_list
    assert [call.args[0] for call in calls] == [
        f'https://{PUBLIC_IP}/hook?token=secret-query',
        'https://1.1.1.1/hook?token=secret-query',
    ]
    assert all(call.kwargs['headers']['Host'] == 'receiver.example' for call in calls)
    webhooks.asyncio.sleep.assert_not_awaited()
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()


@pytest.mark.asyncio
async def test_all_safe_addresses_unreachable_fails_the_attempt(delivery):
    client, dns, _ = delivery
    dns.return_value = _addresses(PUBLIC_IP, '1.1.1.1')
    client.post.side_effect = httpx.ConnectError('all addresses down')
    with pytest.raises(httpx.ConnectError):
        await webhooks._post_dev_webhook('test', URL, dlq_uid='uid', retry_delays=())
    assert client.post.await_count == 2


def test_safe_request_targets_preserves_all_answers_in_order(monkeypatch):
    monkeypatch.setattr(socket, 'getaddrinfo', MagicMock(return_value=_addresses(PUBLIC_IP, '1.1.1.1')))
    targets = http_client.safe_request_targets('https://receiver.example:8443/hook')
    assert [url for url, _extra in targets] == [
        f'https://{PUBLIC_IP}:8443/hook',
        'https://1.1.1.1:8443/hook',
    ]
    assert all(extra['headers']['Host'] == 'receiver.example:8443' for _url, extra in targets)


def test_safe_request_targets_deduplicates_repeated_answers(monkeypatch):
    monkeypatch.setattr(socket, 'getaddrinfo', MagicMock(return_value=_addresses(PUBLIC_IP, PUBLIC_IP, '1.1.1.1')))
    targets = http_client.safe_request_targets(URL)
    assert [url for url, _extra in targets] == [
        f'https://{PUBLIC_IP}/hook?token=secret-query',
        'https://1.1.1.1/hook?token=secret-query',
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('circuit_open', [False, True])
async def test_source_removed_before_retry_or_queue_is_never_delivered(delivery, monkeypatch, circuit_open):
    client, _, cb = delivery
    cb.allow_request.return_value = not circuit_open
    client.post.return_value = httpx.Response(503)
    monkeypatch.setattr(webhooks, '_get_dev_webhook_retry_delays', lambda: (0.0,))
    checks = []

    def build(uid, conversation):
        checks.append((uid, conversation.id))
        if circuit_open or len(checks) > 1:
            raise webhooks._SourceRemoved()
        return {}

    monkeypatch.setattr(webhooks, '_build_conversation_webhook_payload_sync', build)
    await webhooks.conversation_created_webhook('owner', MagicMock(id='card', is_locked=False))
    assert checks == [('owner', 'card')] * (1 if circuit_open else 2)
    assert client.post.await_count == (0 if circuit_open else 1)
    webhooks.enqueue_dev_webhook_dlq.assert_not_called()
    webhooks.record_dev_webhook_failure.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'kind,event',
    [
        (WebhookType.memory_created, 'dev_conversation'),
        (WebhookType.day_summary, 'dev_day_summary'),
        (WebhookType.realtime_transcript, 'dev_transcript'),
        (WebhookType.audio_bytes, 'dev_audio'),
        (WebhookType.button_event, 'dev_button'),
    ],
)
async def test_delivery_check_event(delivery, delivery_check, kind, event):
    labels = {'event_type': event, 'result': 'blocked'}
    name = 'omi_webhook_delivery_checks_total'
    before = REGISTRY.get_sample_value(name, labels) or 0
    delivery_check.return_value = True
    await _deliver(kind)
    assert REGISTRY.get_sample_value(name, labels) == before + 1


@pytest.mark.asyncio
async def test_delivery_check_labels_are_closed(delivery, delivery_check):
    await webhooks._post_dev_webhook('custom-name', URL, dlq_uid='uid', retry_delays=())
    samples = webhook_delivery.DELIVERY_CHECKS.collect()[0].samples
    events = {
        'dev_conversation',
        'dev_day_summary',
        'dev_button',
        'dev_transcript',
        'dev_audio',
        'voice_prompt',
        'conversation_ready',
        'app_conversation',
        'app_audio',
        'app_transcript',
        'app_tool',
        'app_setup',
        'mcp_oauth',
        'mcp_rpc',
        'mcp_verification',
        'page_read',
    }
    assert all(set(sample.labels) == {'event_type', 'result'} for sample in samples)
    assert {(sample.labels['event_type'], sample.labels['result']) for sample in samples} == {
        (event, result) for event in events for result in ('allowed', 'blocked', 'unavailable')
    }


async def _open_circuit_day_summary(delivery, monkeypatch, summary_json):
    client, _, cb = delivery
    cb.allow_request.return_value = False
    redis = MagicMock()
    monkeypatch.setattr(webhook_health, 'r', redis)
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', webhook_health.enqueue_dev_webhook_dlq)
    await webhooks.day_summary_webhook('uid', 'private', summary_json)
    client.post.assert_not_awaited()
    return redis


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'summary_json,expected_date',
    [({'id': 'sum-1', 'date': '2026-12-31', 'text': 'private'}, '2026-12-31'), (None, None)],
    ids=['date', 'none'],
)
async def test_open_circuit_day_summary_queues_only_the_id(
    delivery, delivery_check, monkeypatch, summary_json, expected_date
):
    enqueue = MagicMock(wraps=webhook_health.enqueue_dev_webhook_dlq)
    monkeypatch.setattr(webhook_health, 'enqueue_dev_webhook_dlq', enqueue)

    redis = await _open_circuit_day_summary(delivery, monkeypatch, summary_json)

    assert 'payload' not in enqueue.call_args.kwargs
    redis.lpush.assert_called_once()
    entry = json.loads(redis.lpush.call_args.args[1])
    assert entry['source_kind'] == 'day_summary'
    if expected_date is not None:
        assert entry['source_id'] == expected_date
    else:
        assert len(entry['source_id']) == 10
    assert entry['idempotency_key'] == f"uid:day_summary:{entry['source_id']}"
    assert entry['error'] == 'circuit_open'
    assert 'private' not in str(entry)


@pytest.mark.asyncio
async def test_open_circuit_day_summary_is_not_queued_when_delivery_is_blocked(delivery, delivery_check, monkeypatch):
    delivery_check.return_value = True

    redis = await _open_circuit_day_summary(delivery, monkeypatch, {'id': 'sum-1'})

    redis.lpush.assert_not_called()


@pytest.mark.asyncio
async def test_open_circuit_day_summary_is_not_queued_when_dispatch_is_privacy_blocked(delivery, monkeypatch):
    monkeypatch.setattr(webhooks, '_authorize_unsent_dispatch', AsyncMock(side_effect=webhooks._SourceRemoved()))

    redis = await _open_circuit_day_summary(delivery, monkeypatch, {'id': 'sum-1'})

    redis.lpush.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('exc', [webhooks._SourceRemoved(), webhooks.ConversationMarkersUnavailable()])
async def test_open_circuit_day_summary_is_not_queued_when_source_is_hidden_or_unavailable(delivery, monkeypatch, exc):
    monkeypatch.setattr(webhooks, '_check_summary_source', MagicMock(side_effect=exc))

    redis = await _open_circuit_day_summary(delivery, monkeypatch, {'id': 'sum-1'})

    redis.lpush.assert_not_called()


@pytest.mark.asyncio
async def test_closed_circuit_day_summary_success_is_not_queued(delivery):
    _, _, cb = delivery

    await webhooks.day_summary_webhook('uid', 'summary', {'id': 'sum-1'})

    webhooks.enqueue_dev_webhook_dlq.assert_not_called()
    cb.record_success.assert_called_once_with()
