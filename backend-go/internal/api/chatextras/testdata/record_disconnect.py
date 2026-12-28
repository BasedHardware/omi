"""Drive the desktop router with ASGI disconnects and a gated upstream stream."""

import asyncio
import json
from unittest.mock import AsyncMock, patch


async def charges(chat, body, wire):
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(chat.router)
    app.dependency_overrides[chat.auth.get_current_user_uid] = lambda: 'uid-test-w1'
    left = asyncio.Event()
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': json.dumps(body).encode()}
        await left.wait()
        return {'type': 'http.disconnect'}

    async def send(message):
        if message.get('body'):
            left.set()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield wire.encode()
            # Only cancellation can finish this request after the prefix.
            await asyncio.Event().wait()

    async def gateway(request):
        if body.get('stream'):
            return httpx.Response(200, stream=Stream())
        left.set()  # The client is gone before the gateway answers.
        await asyncio.sleep(0)
        return httpx.Response(200, content=wire.encode())

    scope = dict(
        type='http', asgi={'version': '3.0', 'spec_version': '2.3'}, http_version='1.1', method='POST',
        path='/v2/chat/completions', query_string=b'', headers=[(b'content-type', b'application/json')],
    )
    questions, tokens = AsyncMock(), AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(gateway)) as upstream:
        with patch.multiple(
            chat,
            get_llm_gateway_client=lambda: upstream,
            enforce_desktop_chat_quota=lambda *a, **kw: None,
            _meter_server_request=AsyncMock(),
            _record_chat_quota_question=questions,
            _record_usage=tokens,
        ):
            await asyncio.wait_for(app(scope, receive, send), timeout=5)
    assert left.is_set() and questions.await_count
    return dict(questions=questions.await_count, tokens=tokens.await_count)
