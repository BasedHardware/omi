import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.asyncio
async def test_button_events_keep_stable_id_and_serialize_per_device(monkeypatch):
    from utils import webhooks

    monkeypatch.setattr(webhooks, 'user_webhook_status_db', MagicMock(return_value=True))
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', MagicMock(return_value='https://example.com/hook'))
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', MagicMock())
    circuit_breaker = MagicMock()
    circuit_breaker.allow_request.return_value = True
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', MagicMock(return_value=circuit_breaker))

    first_started = asyncio.Event()
    release_first = asyncio.Event()
    delivered: list[str] = []

    async def post_webhook(_name, _url, *, json, idempotency_key, **_kwargs):
        delivered.append(idempotency_key)
        if idempotency_key == 'event-1':
            first_started.set()
            await release_first.wait()
        return MagicMock(status_code=200)

    monkeypatch.setattr(webhooks, '_post_dev_webhook', post_webhook)

    first = asyncio.create_task(
        webhooks.button_event_webhook(
            'uid-1',
            button_event='single_tap',
            device_id='omi-1',
            event_id='event-1',
            timestamp='2026-08-21T04:15:00Z',
        )
    )
    await first_started.wait()
    second = asyncio.create_task(
        webhooks.button_event_webhook(
            'uid-1',
            button_event='double_tap',
            device_id='omi-1',
            event_id='event-2',
            timestamp='2026-08-21T04:15:01Z',
        )
    )
    await asyncio.sleep(0)

    assert delivered == ['event-1']
    release_first.set()
    await asyncio.gather(first, second)
    assert delivered == ['event-1', 'event-2']


@pytest.mark.asyncio
async def test_button_event_is_noop_when_not_configured(monkeypatch):
    from utils import webhooks

    monkeypatch.setattr(webhooks, 'user_webhook_status_db', MagicMock(return_value=False))
    post_webhook = AsyncMock()
    monkeypatch.setattr(webhooks, '_post_dev_webhook', post_webhook)

    await webhooks.button_event_webhook(
        'uid-1',
        button_event='long_tap',
        device_id='omi-1',
        event_id='event-1',
        timestamp='2026-08-21T04:15:00Z',
    )

    post_webhook.assert_not_awaited()
