"""Check the dispatch boundary of each integration fanout."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import app_integrations as integrations


@pytest.mark.parametrize('entitled', [False, True])
@pytest.mark.parametrize('fanout', ['conversation', 'audio', 'transcript'])
def test_paid_app_dispatch(monkeypatch, fanout, entitled):
    app = Mock(id='app', enabled=True, is_paid=True)
    monkeypatch.setattr(integrations, 'get_available_apps', lambda *args, **kwargs: [app])
    check = Mock(return_value=entitled)
    monkeypatch.setattr(integrations.apps_utils, 'get_is_user_paid_app', check)
    monkeypatch.setattr(integrations, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(integrations.historical_tier, 'is_historical', lambda conversation: False)
    dispatched = []

    async def dispatch(*jobs, label, **kwargs):
        for job in jobs:
            dispatched.append(label)
            job.close()
        return []

    monkeypatch.setattr(integrations, 'gather_safe', dispatch)
    if fanout == 'conversation':
        asyncio.run(
            integrations.trigger_external_integrations('buyer', SimpleNamespace(discarded=False, is_locked=False))
        )
    elif fanout == 'audio':
        asyncio.run(integrations._async_trigger_realtime_audio_bytes('buyer', 16000, bytearray()))
    else:
        asyncio.run(integrations._async_trigger_realtime_integrations('buyer', [], 'conversation'))
    check.assert_called_once_with('app', 'buyer')
    assert len(dispatched) == int(entitled)


def test_paid_lookup_failure_keeps_free_sibling(monkeypatch):
    free, paid = Mock(is_paid=False), Mock(is_paid=True)

    def unavailable(app_id, uid):
        raise ConnectionError()

    monkeypatch.setattr(integrations.apps_utils, 'get_is_user_paid_app', unavailable)
    assert asyncio.run(integrations._entitled_apps('buyer', [paid, free])) == [free]
