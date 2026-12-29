"""Real uvicorn signal path, without importing providers or storage."""

import asyncio
import os
from pathlib import Path
import signal
import socket
import sys

from fastapi import FastAPI, WebSocket
import httpx
import pytest
from websockets.legacy.client import connect

from routers import other
from utils import ws_drain
from utils.stt import pod_drain


def create_app():
    # Called on uvicorn's loop, after its signal handlers are installed.
    pod_drain.install_drain_signal_marker(ws_drain.LISTEN_DRAIN)
    ws_drain.DEREGISTER_SECONDS = 0.3
    app = FastAPI()
    app.include_router(other.router)
    app.add_middleware(ws_drain.ListenDrainMiddleware)

    if os.environ.get('TEST_HOLD_DRAIN') == '1':
        # Keep deregistration pending until the test has sent TERM, even on a busy runner.
        released = asyncio.Event()

        async def wait_for_release(seconds: float) -> None:
            await released.wait()

        ws_drain.LISTEN_DRAIN._sleep = wait_for_release

        @app.post('/release')
        async def release():
            released.set()

    @app.websocket('/v4/listen')
    async def listen(ws: WebSocket):
        await ws.accept()
        tail = await ws.receive_bytes()
        await ws.send_bytes(tail)
        end = await ws.receive()
        await asyncio.sleep(0.03)
        Path(os.environ['TEST_FLUSH']).write_text(f"{len(tail)} {end['code']}")

    return app


@pytest.mark.parametrize('hook', ['skipped', 'timeout', 'completed'])
async def test_term_flushes_before_exit(tmp_path, hook):
    flush = tmp_path / 'flush'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        port = listener.getsockname()[1]
        fd = listener.fileno()
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            '-m',
            'uvicorn',
            'test_listen_term:create_app',
            '--factory',
            '--app-dir',
            str(Path(__file__).parent),
            '--fd',
            str(fd),
            '--log-level',
            'warning',
            cwd=Path(__file__).resolve().parents[2],
            pass_fds=(fd,),
            env={
                **os.environ,
                'TEST_FLUSH': str(flush),
                'TEST_HOLD_DRAIN': '0' if hook == 'completed' else '1',
                'LISTEN_DRAIN_JITTER_SECONDS': '0.01',
            },
        )
        try:
            async with asyncio.timeout(6), httpx.AsyncClient(
                base_url=f'http://127.0.0.1:{port}', trust_env=False
            ) as http:
                async with connect(f'ws://127.0.0.1:{port}/v4/listen') as ws:
                    await ws.send(b'tail')
                    assert await ws.recv() == b'tail'
                    assert (await http.get('/v1/ready')).status_code == 200
                    if hook == 'timeout':
                        with pytest.raises(httpx.ReadTimeout):
                            await http.post('/__internal/drain?wait=true', timeout=httpx.Timeout(5, read=0.5))
                    elif hook == 'completed':
                        assert (await http.post('/__internal/drain?wait=true')).status_code == 200
                    if hook != 'skipped':
                        assert (await http.get('/v1/ready')).status_code == 503
                    proc.send_signal(signal.SIGTERM)
                    if hook == 'skipped':
                        assert (await http.get('/v1/ready')).status_code == 503
                        proc.send_signal(signal.SIGTERM)
                    if hook != 'completed':
                        assert (await http.post('/release')).status_code == 200
                    await ws.wait_closed()
                    assert (ws.close_code, ws.close_reason) == (1012, 'server restart')
                await proc.wait()
                assert flush.read_text() == '4 1012'
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
