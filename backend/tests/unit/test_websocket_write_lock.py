"""Concurrent writes to a peer that stopped reading, on loopback with the installed websockets."""

import asyncio
import contextlib
import re
from importlib.metadata import version
from pathlib import Path

import pytest
import uvicorn
from websockets.exceptions import ConnectionClosed
from websockets.frames import Opcode
from websockets.legacy.client import connect
from websockets.legacy.protocol import WebSocketCommonProtocol
from websockets.legacy.server import serve

from utils.websocket_write_lock import CHECKED_VERSION, serialize_websocket_drains

BACKEND = Path(__file__).resolve().parents[2]
CHUNK = 256 * 1024
COUNT = 120  # 30 MiB per writer: more than the loopback socket buffers hold.
EXPECTED = {writer: list(range(COUNT)) for writer in (b'a', b'b')}


async def write(send, writer):
    for index in range(COUNT):
        await send(writer + index.to_bytes(2, 'big') + bytes(CHUNK))


async def until(ready):
    async with asyncio.timeout(10):
        while not ready():
            await asyncio.sleep(0.01)


async def stall_then_read(ws, pongs, paused):
    """Stop reading, ping the blocked writer, then read everything it sent."""
    ws.transport.pause_reading()
    await until(paused)
    pong = await ws.ping()
    await until(lambda: pongs)
    ws.transport.resume_reading()
    seen = {b'a': [], b'b': []}
    with contextlib.suppress(ConnectionClosed):
        async with asyncio.timeout(30):
            while seen != EXPECTED:
                message = await ws.recv()
                seen[message[:1]].append(int.from_bytes(message[1:3], 'big'))
            await pong
    return seen, pong.done() and not pong.cancelled() and pong.exception() is None


async def outbound(pongs):
    result = asyncio.get_running_loop().create_future()
    dialed = []

    async def peer(ws):
        try:
            result.set_result(await stall_then_read(ws, pongs, lambda: dialed and dialed[0]._paused))
        except Exception as error:
            result.set_exception(error)

    async with serve(peer, '127.0.0.1', 0) as server:
        async with connect(f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}', compression=None) as ws:
            dialed.append(ws)
            errors = await asyncio.gather(write(ws.send, b'a'), write(ws.send, b'b'), return_exceptions=True)
            return await result, errors


async def served(pongs):
    errors = []

    async def app(scope, receive, send):
        await receive()
        await send({'type': 'websocket.accept'})
        writers = (write(lambda data: send({'type': 'websocket.send', 'bytes': data}), name) for name in EXPECTED)
        errors.extend(await asyncio.gather(*writers, return_exceptions=True))
        await receive()

    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0, lifespan='off', log_level='critical'))
    server.install_signal_handlers = lambda: None
    task = asyncio.create_task(server.serve())
    await until(lambda: server.started)
    try:
        async with connect(f'ws://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}', compression=None) as ws:
            paused = lambda: any(connection._paused for connection in server.server_state.connections)
            seen = await stall_then_read(ws, pongs, paused)
        await until(lambda: errors)
        return seen, errors
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)


@pytest.fixture
def pongs(monkeypatch):
    monkeypatch.setattr(WebSocketCommonProtocol, '_drain', WebSocketCommonProtocol._drain)  # Restored afterwards.
    written = []
    write_frame_sync = WebSocketCommonProtocol.write_frame_sync

    def record(self, fin, opcode, data):
        if opcode == Opcode.PONG:
            written.append(data)
        write_frame_sync(self, fin, opcode, data)

    monkeypatch.setattr(WebSocketCommonProtocol, 'write_frame_sync', record)
    return written


@pytest.mark.asyncio
@pytest.mark.parametrize('end', [outbound, served])
async def test_two_writers_and_a_pong_survive_a_peer_that_stops_reading(pongs, end):
    serialize_websocket_drains()
    serialize_websocket_drains()  # A second call changes nothing.
    assert not hasattr(WebSocketCommonProtocol._drain.__wrapped__, '__wrapped__')

    (seen, answered), errors = await end(pongs)

    assert errors == [None, None]
    assert seen == EXPECTED and answered


@pytest.mark.asyncio
@pytest.mark.parametrize('end', [outbound, served])
async def test_the_installed_websockets_still_needs_the_lock(monkeypatch, pongs, end):
    remove = 'websockets changed: if it serializes drains itself, delete utils/websocket_write_lock.py and its calls'
    assert version('websockets') == CHECKED_VERSION, remove
    drain = WebSocketCommonProtocol._drain
    monkeypatch.setattr(WebSocketCommonProtocol, '_drain', getattr(drain, '__wrapped__', drain))

    (seen, _), errors = await end(pongs)

    assert any(isinstance(error, AssertionError) for error in errors), remove
    assert seen != EXPECTED


def test_every_process_that_opens_or_serves_sockets_installs_the_lock():
    call = re.compile(r'^serialize_websocket_drains\(\)$', re.MULTILINE)
    for entry in (
        'main.py',
        'desktop_backend.py',
        'pusher/main.py',
        'diarizer/batch_pipeline_runtime.py',
        'parakeet/main.py',
    ):
        assert call.search((BACKEND / entry).read_text()), entry

    # The other Python images neither serve nor dial a WebSocket. One that starts to must install the lock too.
    sockets = re.compile(r'\.(websocket|add_api_websocket_route)\(|WebSocketRoute|websockets\.(legacy|connect|serve)')
    without = ('diarizer', 'jobs', 'llm_gateway', 'modal', 'paging', '../plugins')
    files = [BACKEND / 'support_api.py', *(path for folder in without for path in (BACKEND / folder).rglob('*.py'))]
    assert [str(path) for path in files if sockets.search(path.read_text())] == []


def test_parakeet_images_pin_the_checked_version_and_carry_the_module():
    for name in ('Dockerfile', 'Dockerfile.nim'):
        text = (BACKEND / 'parakeet' / name).read_text()
        assert f'websockets=={CHECKED_VERSION}' in text
        assert 'COPY backend/utils/websocket_write_lock.py ./omi_websocket_write_lock.py' in text
    # The GPU image leaves Uvicorn unpinned, and 0.58 no longer picks the legacy server by itself.
    assert '"--ws", "websockets"]' in (BACKEND / 'parakeet/Dockerfile').read_text()
