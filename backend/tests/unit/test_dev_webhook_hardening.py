"""Developer webhooks: bounded replies, notification limits and replayable open-circuit skips."""

import json
import socket
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from database import webhook_health
from utils import webhooks
from utils.http_client import WEBHOOK_BODY_CAP

HTTPS = 'https://receiver.example/hook'
EVENT = dict(button_event='single_tap', device_id='omi-1', event_id='event-1', timestamp='2027-01-01T00:00:00Z')


class _Receiver:
    """A client whose stream() answers every post with one prepared reply."""

    def __init__(self):
        self.status, self.body, self.keys = 200, b'', []

    @asynccontextmanager
    async def stream(self, method, url, **kwargs):
        self.keys.append(kwargs['headers']['Idempotency-Key'])
        yield httpx.Response(self.status, content=self.body, request=httpx.Request(method, url))


@pytest.fixture
def env(monkeypatch):
    receiver = _Receiver()
    breaker = MagicMock()
    breaker.allow_request.return_value = True
    address = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 0))]
    monkeypatch.setattr(socket, 'getaddrinfo', MagicMock(return_value=address))
    monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: receiver)
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', lambda url: breaker)
    monkeypatch.setattr(webhooks, 'check_delivery', AsyncMock())
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', MagicMock(return_value=True))
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', MagicMock(return_value=HTTPS))
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', MagicMock())
    monkeypatch.setattr(webhooks, 'record_dev_webhook_failure', MagicMock(return_value=False))
    monkeypatch.setattr(webhooks, 'enqueue_dev_webhook_dlq', MagicMock())
    monkeypatch.setattr(webhooks, 'send_notification', MagicMock())
    monkeypatch.setattr(webhooks, '_check_summary_source', MagicMock())
    monkeypatch.setattr(webhooks, '_build_conversation_webhook_payload_sync', MagicMock(return_value={'id': 'c1'}))
    monkeypatch.setattr(webhooks.asyncio, 'sleep', AsyncMock())
    env = MagicMock()
    env.receiver, env.breaker = receiver, breaker
    env.dlq, env.notify = webhooks.enqueue_dev_webhook_dlq, webhooks.send_notification
    return env


def _reply(message):
    return json.dumps({'message': message}).encode()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'url,body,notified',
    [
        (HTTPS, _reply('123456'), True),
        (HTTPS, _reply('x' * 240), True),
        (HTTPS, _reply('12345'), False),
        (HTTPS, _reply('x' * 241), False),
        (HTTPS, _reply(['a'] * 6), False),
        ('http://receiver.example/hook', _reply('123456'), False),
        (HTTPS, b'{"message": "123456"}' + b' ' * WEBHOOK_BODY_CAP, False),
    ],
)
async def test_only_a_short_https_reply_notifies(env, monkeypatch, url, body, notified):
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', MagicMock(return_value=url))
    env.receiver.body = body
    await webhooks.realtime_transcript_webhook('uid', [])
    assert env.notify.called is notified
    webhooks.record_dev_webhook_success.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [200, 400, 503])
async def test_oversized_reply_keeps_its_status_and_drops_the_body(env, status):
    env.receiver.status, env.receiver.body = status, b'x' * (WEBHOOK_BODY_CAP + 1)
    response = await webhooks._post_dev_webhook('test', HTTPS, dlq_uid='uid', retry_delays=())
    assert (response.status_code, response.content) == (status, b'')
    assert env.dlq.called is (status != 200)


@pytest.mark.asyncio
async def test_open_circuit_keeps_a_button_event(env):
    env.breaker.allow_request.return_value = False
    await webhooks.button_event_webhook('uid', **EVENT)
    assert env.receiver.keys == []
    sent = env.dlq.call_args.kwargs
    assert (sent['error'], sent['idempotency_key'], sent['source_kind'], sent['source_id']) == (
        'circuit_open',
        'event-1',
        'button_event',
        'event-1',
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'summary_json,day',
    [
        ({'date': '2026-12-31', 'created_at': '2027-01-01T03:00:00+00:00'}, '2026-12-31'),
        ({'created_at': '2027-01-01T03:00:00+00:00'}, '2027-01-01'),
        (None, datetime.now(timezone.utc).date().isoformat()),
    ],
)
async def test_day_summary_key_is_stable_and_survives_an_open_circuit(env, summary_json, day):
    await webhooks.day_summary_webhook('uid', 'summary', summary_json)
    assert env.receiver.keys == [f'uid:day_summary:{day}']
    env.breaker.allow_request.return_value = False
    await webhooks.day_summary_webhook('uid', 'summary', summary_json)
    sent = env.dlq.call_args.kwargs
    assert (sent['error'], sent['idempotency_key'], sent['source_kind'], sent['source_id']) == (
        'circuit_open',
        f'uid:day_summary:{day}',
        'day_summary',
        day,
    )
    assert 'payload' not in sent


@pytest.mark.asyncio
@pytest.mark.parametrize('send', ['day_summary', 'button_event'])
async def test_open_circuit_queues_nothing_once_delivery_is_blocked(env, send):
    env.breaker.allow_request.return_value = False
    webhooks.check_delivery.side_effect = webhooks.DeliveryBlocked('deleted')
    if send == 'day_summary':
        await webhooks.day_summary_webhook('uid', 'summary', {'date': '2026-12-31'})
    else:
        await webhooks.button_event_webhook('uid', **EVENT)
    env.dlq.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('send', ['day_summary', 'button_event'])
async def test_open_circuit_queues_nothing_when_dispatch_authorization_is_blocked(env, send, monkeypatch):
    env.breaker.allow_request.return_value = False
    monkeypatch.setattr(webhooks, '_authorize_unsent_dispatch', AsyncMock(side_effect=RuntimeError('privacy blocked')))
    if send == 'day_summary':
        await webhooks.day_summary_webhook('uid', 'summary', {'date': '2026-12-31'})
    else:
        await webhooks.button_event_webhook('uid', **EVENT)
    env.dlq.assert_not_called()


@pytest.mark.asyncio
async def test_open_circuit_day_summary_of_a_removed_source_is_not_queued(env):
    env.breaker.allow_request.return_value = False
    webhooks._check_summary_source.side_effect = webhooks._SourceRemoved()
    await webhooks.day_summary_webhook('uid', 'summary', {'date': '2026-12-31'})
    env.dlq.assert_not_called()


@pytest.mark.asyncio
async def test_conversation_key_is_the_conversation_id(env):
    conversation = MagicMock(id='c1', is_locked=False, v3_quiet_repair=False, client_platform=None)
    await webhooks.conversation_created_webhook('uid', conversation)
    assert env.receiver.keys == ['c1']
    env.breaker.allow_request.return_value = False
    await webhooks.conversation_created_webhook('uid', conversation)
    sent = env.dlq.call_args.kwargs
    assert (sent['idempotency_key'], sent['source_kind'], sent['source_id']) == ('c1', 'conversation', 'c1')


@pytest.mark.asyncio
async def test_open_circuit_live_streams_are_not_queued(env):
    env.breaker.allow_request.return_value = False
    await webhooks.realtime_transcript_webhook('uid', [])
    await webhooks.send_audio_bytes_developer_webhook('uid', 8000, bytearray(16))
    assert env.receiver.keys == []
    env.dlq.assert_not_called()


def test_dead_letter_source_id_falls_back_to_the_event_id(monkeypatch):
    redis = MagicMock()
    monkeypatch.setattr(webhook_health, 'r', redis)
    webhook_health.enqueue_dev_webhook_dlq(
        webhook_name='button_event_webhook',
        webhook_url=HTTPS,
        status_code=500,
        error='HTTP 500',
        payload={'event_id': 'event-1'},
    )
    entry = json.loads(redis.lpush.call_args.args[1])
    assert entry['source_id'] == 'event-1'
    assert 'source_kind' not in entry
