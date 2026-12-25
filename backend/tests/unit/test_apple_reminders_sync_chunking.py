"""Apple Reminders sync pushes stay under FCM's 4 KB data payload limit.

One FCM data message carried every item; past ~4 KB FCM rejects it with
INVALID_ARGUMENT and the whole batch silently delivers nothing.
"""

import asyncio
import json
from datetime import datetime, timezone

from utils import notifications

FCM_DATA_LIMIT = 4096


def _items(n, description_len=120):
    return [
        {
            'id': f'item-{i:03d}',
            'description': f'{i:03d} ' + 'é' * description_len,
            'due_at': datetime(2027, 1, 15, 9, 0, tzinfo=timezone.utc) if i % 2 else None,
        }
        for i in range(n)
    ]


def _data_bytes(data):
    # FCM counts the data map's keys and values.
    return sum(len(k.encode('utf-8')) + len(v.encode('utf-8')) for k, v in data.items())


def test_small_batch_is_one_backwards_compatible_message():
    messages = notifications._build_apple_reminders_sync_messages('u', _items(2, 10))
    assert len(messages) == 1
    _tag, data = messages[0]
    assert data['type'] == 'apple_reminders_sync'
    assert [i['id'] for i in json.loads(data['items'])] == ['item-000', 'item-001']
    assert data['action_item_id'] == 'item-000'
    assert data['description'] == '000 ' + 'é' * 10
    assert data['due_at'] == ''
    assert json.loads(data['items'])[1]['due_at'] == '2027-01-15T09:00:00+00:00'


def test_large_batch_splits_under_fcm_limit_preserving_every_item_in_order():
    items = _items(60)
    messages = notifications._build_apple_reminders_sync_messages('u', items)
    assert len(messages) > 1
    sent = []
    for _tag, data in messages:
        assert _data_bytes(data) < FCM_DATA_LIMIT
        chunk = json.loads(data['items'])
        assert data['action_item_id'] == chunk[0]['id']
        sent.extend(i['id'] for i in chunk)
    assert sent == [i['id'] for i in items]
    assert len({tag for tag, _ in messages}) == len(messages)


def test_oversized_single_item_still_gets_its_own_message():
    messages = notifications._build_apple_reminders_sync_messages('u', _items(1, 5000) + _items(1, 10))
    assert len(messages) == 2
    assert all(len(json.loads(data['items'])) == 1 for _, data in messages)


def test_empty_batch_sends_nothing(monkeypatch):
    monkeypatch.setattr(notifications, '_send_to_user_async', lambda *a, **k: 1 / 0)
    assert asyncio.run(notifications.send_apple_reminders_sync_push_async('u', [])) is False


def test_sync_push_sends_every_chunk_and_succeeds_if_any_delivers(monkeypatch):
    sent = []

    async def fake_send(user_id, tag, **kwargs):
        sent.append(kwargs['data'])
        return 0 if len(sent) == 1 else 1

    monkeypatch.setattr(notifications, '_send_to_user_async', fake_send)
    items = _items(60)
    assert asyncio.run(notifications.send_apple_reminders_sync_push_async('u', items)) is True
    assert len(sent) == len(notifications._build_apple_reminders_sync_messages('u', items))
    assert all(_data_bytes(data) < FCM_DATA_LIMIT for data in sent)


def test_async_push_chunks_and_reports_failure_when_nothing_delivers(monkeypatch):
    sent = []

    async def fake_send(user_id, tag, **kwargs):
        sent.append(kwargs)
        return 0

    monkeypatch.setattr(notifications, '_send_to_user_async', fake_send)
    assert asyncio.run(notifications.send_apple_reminders_sync_push_async('u', _items(60))) is False
    assert len(sent) > 1
    assert all(k['is_background'] and k['priority'] == 'high' for k in sent)
