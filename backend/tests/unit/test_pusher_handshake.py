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
    monkeypatch.delenv('PUSHER_SHARED_SECRET_REQUIRED', raising=False)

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


def _outcome_count(outcome):
    return pusher.PUSHER_TRIGGER_AUTH_TOTAL.labels(outcome=outcome)._value.get()


def _refused(session, headers):
    with pytest.raises(WebSocketDisconnect) as refused:
        with session.websocket_connect('/v1/trigger/listen?uid=test', headers=headers):
            pytest.fail('socket was accepted')
    return refused.value.code


@pytest.mark.parametrize('headers', [{'X-Pusher-Secret': 'wrong'}, {'X-Pusher-Secret': ''}])
def test_configured_server_refuses_a_wrong_header_before_accept(app, monkeypatch, headers):
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test-value')
    before = _outcome_count('rejected_mismatch')
    with TestClient(app) as session:
        assert _refused(session, headers) == 1008
    assert _outcome_count('rejected_mismatch') == before + 1


def test_flag_off_admits_a_sender_that_predates_the_mount(app, monkeypatch):
    # Rolling deploy: pusher already has the secret, an older listen pod does not send it.
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test-value')
    before = _outcome_count('unverified_no_header')
    with TestClient(app) as session:
        with session.websocket_connect('/v1/trigger/listen?uid=test'):
            pass
    assert _outcome_count('unverified_no_header') == before + 1


@pytest.mark.parametrize('value', ['false', '0', 'off', 'unexpected'])
def test_flag_values_other_than_true_keep_the_permissive_default(app, monkeypatch, value):
    monkeypatch.setenv('PUSHER_SHARED_SECRET_REQUIRED', value)
    monkeypatch.delenv('PUSHER_SHARED_SECRET', raising=False)
    with TestClient(app) as session:
        with session.websocket_connect('/v1/trigger/listen?uid=test'):
            pass


def test_required_flag_accepts_matching_header(app, monkeypatch):
    monkeypatch.setenv('PUSHER_SHARED_SECRET_REQUIRED', 'true')
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test-value')
    before = _outcome_count('verified')
    with TestClient(app) as session:
        with session.websocket_connect('/v1/trigger/listen?uid=test', headers={'X-Pusher-Secret': 'test-value'}):
            pass
    assert _outcome_count('verified') == before + 1


@pytest.mark.parametrize(
    ('headers', 'outcome'),
    [({}, 'rejected_no_header'), ({'X-Pusher-Secret': 'wrong'}, 'rejected_mismatch')],
)
def test_required_flag_refuses_missing_or_wrong_header(app, monkeypatch, headers, outcome):
    monkeypatch.setenv('PUSHER_SHARED_SECRET_REQUIRED', 'true')
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'test-value')
    before = _outcome_count(outcome)
    with TestClient(app) as session:
        assert _refused(session, headers) == 1008
    assert _outcome_count(outcome) == before + 1


@pytest.mark.parametrize('secret', [None, ''])
def test_required_flag_without_a_secret_fails_closed(app, monkeypatch, caplog, secret):
    monkeypatch.setenv('PUSHER_SHARED_SECRET_REQUIRED', 'true')
    if secret is None:
        monkeypatch.delenv('PUSHER_SHARED_SECRET', raising=False)
    else:
        monkeypatch.setenv('PUSHER_SHARED_SECRET', secret)
    before = _outcome_count('rejected_no_secret')
    with TestClient(app) as session:
        assert 'every trigger stream will be refused' in caplog.text
        for headers in ({}, {'X-Pusher-Secret': 'anything'}):
            assert _refused(session, headers) == 1008
    assert _outcome_count('rejected_no_secret') == before + 2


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
