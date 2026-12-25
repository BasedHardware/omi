"""A mobile Stop must interrupt a silent SSE producer through HTTP middleware."""

import asyncio
import socket

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from utils.closing_streaming_response import ClosingStreamingResponse
from utils.other.response_gzip import GatedGZipMiddleware


@pytest.mark.parametrize('http', ['h11', 'httptools'])
def test_socket_disconnect_closes_idle_chat_producer(http):
    async def exercise():
        closed = asyncio.Event()
        finish = asyncio.Event()
        app = FastAPI()
        app.add_middleware(GatedGZipMiddleware)

        @app.middleware('http')
        async def pass_through(request, call_next):
            return await call_next(request)

        @app.post('/v2/messages')
        async def messages():
            async def frames():
                try:
                    yield 'data: first\n\n'
                    await finish.wait()  # No subsequent write to reveal the closed socket.
                finally:
                    closed.set()

            return ClosingStreamingResponse(frames(), media_type='text/event-stream')

        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            host, port = listener.getsockname()
            server = uvicorn.Server(uvicorn.Config(app, http=http, lifespan='off', ws='none', log_level='error'))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            await task
                        await asyncio.sleep(0.01)
                    async with httpx.AsyncClient(trust_env=False) as client:
                        async with client.stream('POST', f'http://{host}:{port}/v2/messages') as response:
                            assert response.status_code == 200
                            assert 'content-encoding' not in response.headers
                            assert await anext(response.aiter_lines()) == 'data: first'
                    await closed.wait()
            finally:
                finish.set()
                server.should_exit = True
                await asyncio.wait_for(task, timeout=5)

    asyncio.run(exercise())


def test_failed_body_send_closes_suspended_generator_in_iteration_task():
    async def exercise():
        owner = asyncio.current_task()
        closed = []

        async def frames():
            try:
                yield 'first'
            finally:
                closed.append(asyncio.current_task())

        async def send(message):
            if message['type'] == 'http.response.body':
                raise OSError('peer closed during send')

        response = ClosingStreamingResponse(frames())
        with pytest.raises(OSError):
            await response.stream_response(send)
        assert closed == [owner]

    asyncio.run(exercise())
