"""The internal trigger stream authenticates before accepting a WebSocket."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import pusher
from utils import pusher as client


@pytest.fixture
def app(monkeypatch):
    async def accept(websocket, *args):
        await websocket.accept()
        await websocket.close()

    monkeypatch.setattr(pusher, '_websocket_util_trigger', accept)
    app = FastAPI()
    app.include_router(pusher.router)
    return app


@pytest.mark.parametrize('secret', [None, ''])
def test_unconfigured_server_warns_once_and_accepts_both_client_versions(app, monkeypatch, caplog, secret):
    if secret is None:
        monkeypatch.delenv('PUSHER_SHARED_SECRET', raising=False)
    else:
        monkeypatch.setenv('PUSHER_SHARED_SECRET', secret)

    with TestClient(app) as session:
        assert 'PUSHER_SHARED_SECRET' in caplog.text
        for headers in ({}, {'X-Pusher-Secret': 'new-client'}):
            with session.websocket_connect('/v1/trigger/listen?uid=test', headers=headers):
                pass
    assert caplog.text.count('PUSHER_SHARED_SECRET') == 1


def test_configured_server_accepts_matching_header(app, monkeypatch, caplog):
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test-value')
    with TestClient(app) as session:
        with session.websocket_connect('/v1/trigger/listen?uid=test', headers={'X-Pusher-Secret': 'test-value'}):
            pass
    assert 'PUSHER_SHARED_SECRET' not in caplog.text


@pytest.mark.parametrize('headers', [{}, {'X-Pusher-Secret': 'wrong'}])
def test_configured_server_refuses_before_accept(app, monkeypatch, headers):
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test-value')
    with TestClient(app) as session:
        with pytest.raises(WebSocketDisconnect) as refused:
            with session.websocket_connect('/v1/trigger/listen?uid=test', headers=headers):
                pytest.fail('socket was accepted')
    assert refused.value.code == 1008


@pytest.mark.asyncio
@pytest.mark.parametrize('pushd_url', [None, 'https://pushd.example'])
@pytest.mark.parametrize('secret', ['', 'test-value'])
async def test_client_sends_configured_secret_only_in_handshake(monkeypatch, pushd_url, secret):
    monkeypatch.setenv('PUSHER_SHARED_SECRET', secret)
    monkeypatch.setattr(client, 'PusherAPI', 'https://pusher.example')
    connect = AsyncMock()
    monkeypatch.setattr(client.websockets, 'connect', connect)
    await client._connect_to_trigger_pusher('test', pushd_url=pushd_url)

    assert connect.await_args.kwargs.get('extra_headers') == ({'X-Pusher-Secret': secret} if secret else None)
    assert 'test-value' not in connect.await_args.args[0]
