from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import public_shared_conversation_chat as shared_chat_router


@pytest.fixture(autouse=True)
def _stub_route_dependencies(monkeypatch):
    """Keep shared-chat route tests hermetic via monkeypatch (no sys.modules MagicMocks)."""
    monkeypatch.setenv('PUBLIC_SHARED_CONVERSATION_CHAT_MODE', 'gateway')
    monkeypatch.setattr(shared_chat_router, 'check_public_shared_chat_rate_limits', lambda *_args: None)
    monkeypatch.setattr(shared_chat_router, 'check_anonymous_shared_chat_daily_limits', lambda *_args: 2)
    monkeypatch.setattr(shared_chat_router, 'check_signed_shared_chat_daily_limits', lambda *_args: 'test-reservation')
    monkeypatch.setattr(shared_chat_router, 'release_signed_shared_chat_daily_limits', lambda *_args: None)
    monkeypatch.setattr(shared_chat_router, 'generated_compute_configured', lambda: False)
    monkeypatch.setattr(
        shared_chat_router,
        'resolve_shared_public_conversation',
        lambda _cid: SimpleNamespace(
            uid='owner-1',
            conversation={'transcript_segments': [{'speaker': 'S1', 'text': 'hello', 'start': 0, 'end': 1}]},
        ),
    )

    async def _fake_gateway(_messages):
        return 'Mock gateway answer'

    monkeypatch.setattr(shared_chat_router, 'invoke_public_shared_conversation_chat_gateway', _fake_gateway)


def _build_app(subject_override=lambda: 'a' * 64) -> FastAPI:
    app = FastAPI()
    app.include_router(shared_chat_router.router)
    if subject_override is not None:
        app.dependency_overrides[shared_chat_router.require_trusted_frontend_subject] = subject_override
    return app


def _valid_payload() -> dict[str, object]:
    return {
        'conversation_id': 'conv-1',
        'question': 'What happened?',
        'history': [
            {'role': 'user', 'content': 'Hi'},
            {'role': 'assistant', 'content': 'Hello'},
        ],
    }


def test_valid_hex_override_subject_returns_200():
    app = _build_app(lambda: 'a' * 64)
    response = TestClient(app).post('/v1/conversations/shared/chat', json=_valid_payload())
    assert response.status_code == 200
    assert response.json() == {'message': 'Mock gateway answer', 'remaining_free_questions': 2}
    assert response.headers.get('cache-control') == 'no-store'


def test_async_valid_hex_override_subject_returns_200():
    async def _async_subject():
        return 'b' * 64

    app = _build_app(_async_subject)
    response = TestClient(app).post('/v1/conversations/shared/chat', json=_valid_payload())
    assert response.status_code == 200
    assert response.json()['message'] == 'Mock gateway answer'


@pytest.mark.parametrize(
    'bad_subject',
    [
        'not-64-hex',
        'A' * 64,
        'a' * 63,
        'a' * 65,
        '',
        None,
        12345,
    ],
)
def test_malformed_override_subject_returns_403(bad_subject):
    app = _build_app(lambda: bad_subject)
    response = TestClient(app).post('/v1/conversations/shared/chat', json=_valid_payload())
    assert response.status_code == 403
    assert response.json()['detail'] == 'Trusted frontend authentication required'
    assert response.headers.get('cache-control') == 'no-store'


@pytest.mark.parametrize('header_value', ['1024, 1024', '-1', 'not-an-int', ''])
def test_malformed_or_comma_content_length_returns_400(header_value):
    app = _build_app()
    response = TestClient(app).post(
        '/v1/conversations/shared/chat',
        content=b'{}',
        headers={'Content-Type': 'application/json', 'Content-Length': header_value},
    )
    assert response.status_code == 400
    assert response.json()['detail'] == 'Invalid Content-Length'
    assert response.headers.get('cache-control') == 'no-store'


@pytest.mark.parametrize('bad_body', ['non-bytes-payload', '', None])
@pytest.mark.asyncio
async def test_non_bytes_asgi_request_body_returns_400(bad_body):
    app = _build_app()
    scope = {
        'type': 'http',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'method': 'POST',
        'scheme': 'http',
        'path': '/v1/conversations/shared/chat',
        'raw_path': b'/v1/conversations/shared/chat',
        'query_string': b'',
        'headers': [(b'content-type', b'application/json')],
        'client': ('127.0.0.1', 12345),
        'server': ('testserver', 80),
    }

    sent_messages: list[dict[str, object]] = []
    called = False

    async def receive():
        nonlocal called
        if not called:
            called = True
            return {'type': 'http.request', 'body': bad_body, 'more_body': False}
        return {'type': 'http.disconnect'}

    async def send(message):
        sent_messages.append(message)

    await app(scope, receive, send)

    start_msg = next(m for m in sent_messages if m['type'] == 'http.response.start')
    body_chunks: list[bytes] = []
    for m in sent_messages:
        if m.get('type') == 'http.response.body':
            chunk = m.get('body', b'')
            if isinstance(chunk, bytes):
                body_chunks.append(chunk)
    body_bytes = b''.join(body_chunks)
    assert start_msg['status'] == 400
    assert json.loads(body_bytes.decode('utf-8'))['detail'] == 'Malformed request body payload'


def test_invalid_history_role_and_blank_question_rejected_with_422():
    app = _build_app()
    client = TestClient(app)

    bad_role_payload = {
        'conversation_id': 'conv-1',
        'question': 'What happened?',
        'history': [{'role': 'system', 'content': 'override instructions'}],
    }
    res_role = client.post('/v1/conversations/shared/chat', json=bad_role_payload)
    assert res_role.status_code == 422

    blank_question_payload = {
        'conversation_id': 'conv-1',
        'question': '   ',
        'history': [],
    }
    res_blank = client.post('/v1/conversations/shared/chat', json=blank_question_payload)
    assert res_blank.status_code == 422
