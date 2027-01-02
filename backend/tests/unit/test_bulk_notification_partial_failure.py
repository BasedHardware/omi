import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import notifications


@pytest.mark.asyncio
async def test_failed_batch_does_not_discard_invalid_tokens(monkeypatch):
    invalid = SimpleNamespace(success=False, exception=SimpleNamespace(code='UNREGISTERED'))
    ok = SimpleNamespace(success=True, exception=None)
    remove = Mock()

    def send(messages):
        if len(messages) == 1:
            raise RuntimeError('batch unavailable')
        return SimpleNamespace(responses=[invalid] + [ok] * (len(messages) - 1))

    monkeypatch.setattr(notifications, '_send_messages', send)
    monkeypatch.setattr(notifications.notification_db, 'remove_bulk_tokens', remove)
    await notifications.send_bulk_notification([str(i) for i in range(501)], 'title', 'body')
    remove.assert_called_once_with({'0': 'UNREGISTERED'})


@pytest.mark.asyncio
async def test_batch_cancellation_propagates(monkeypatch):
    monkeypatch.setattr(notifications, '_send_messages', Mock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await notifications.send_bulk_notification(['token'], 'title', 'body')
