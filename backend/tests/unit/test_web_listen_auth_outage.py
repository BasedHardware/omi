"""The browser drops held audio on a failed auth_response, so an outage must not send one."""

import pytest
from fastapi import FastAPI, WebSocketException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import transcribe


def _answer(monkeypatch, error):
    async def refuse(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(transcribe.auth, 'get_current_user_uid_from_ws_message', refuse)
    app = FastAPI()
    app.add_api_websocket_route('/v4/web/listen', transcribe.web_listen_handler)
    messages = []
    with TestClient(app).websocket_connect('/v4/web/listen') as socket:
        socket.send_json({'type': 'auth', 'token': 'invented'})
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                messages.append(socket.receive_json())
    return messages, closed.value.code


def test_retryable_outage_only_closes(monkeypatch):
    assert _answer(monkeypatch, WebSocketException(code=1013, reason='retry later')) == ([], 1013)


def test_real_refusal_still_says_so(monkeypatch):
    refused = [{'type': 'auth_response', 'success': False}]
    assert _answer(monkeypatch, WebSocketException(code=4003, reason='deleted')) == (refused, 4003)
