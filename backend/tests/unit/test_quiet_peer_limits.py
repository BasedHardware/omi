"""A WebSocket peer that goes silent must not hold a live session (utils/peer_socket.py).

The peer is a real local TCP server that completes the WebSocket upgrade and then never reads again.
"""

import asyncio
import base64
import contextlib
import hashlib
import socket
import time
from types import SimpleNamespace

import pytest
import websockets

from routers import omni_relay
from tests.unit.test_managed_spend_ledger import _run_relay
from tests.unit.utils.test_listen_pusher_session import frame_type, make_session
from utils import listen_pusher_session, peer_socket
from utils.peer_socket import close_within, send_within
from utils.stt import soniox, streaming
from utils.stt.live_reason import LOCAL_DELIVERY_REPLAY_SEND_STALLED
from utils.stt.replay_delivery import abort_replay_socket

LIMIT = 0.3
SLACK = 1.5


async def _upgrade_then_go_silent(reader, writer):
    request = await reader.readuntil(b'\r\n\r\n')
    key = next(line.split(b': ')[1] for line in request.split(b'\r\n') if line.lower().startswith(b'sec-websocket-key'))
    accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
    writer.write(
        b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
        b'Sec-WebSocket-Accept: ' + accept + b'\r\n\r\n'
    )
    await writer.drain()
    writer.transport.pause_reading()


@contextlib.asynccontextmanager
async def silent_peer():
    """Yields ``connect()``. Small socket buffers make a stalled reader visible after a few frames."""
    listener = socket.create_server(('127.0.0.1', 0))
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    writers = []

    async def handle(reader, writer):
        writers.append(writer)
        await _upgrade_then_go_silent(reader, writer)

    server = await asyncio.start_server(handle, sock=listener)

    async def connect():
        ws = await websockets.connect(
            'ws://127.0.0.1:%d' % listener.getsockname()[1], ping_interval=0.1, ping_timeout=0.1, close_timeout=10
        )
        return ws

    try:
        yield connect
    finally:
        server.close()
        for writer in writers:
            writer.transport.abort()


async def fill(ws):
    """Send until the peer's stall blocks a send, then abandon it as a cancelled task would."""
    with contextlib.suppress(asyncio.TimeoutError):
        while True:
            await asyncio.wait_for(ws.send(b'\0' * 65536), 0.1)


async def timed(awaitable):
    started = time.monotonic()
    result = await asyncio.wait_for(awaitable, 20)
    return result, time.monotonic() - started


@pytest.mark.asyncio
async def test_keepalive_never_ends_a_send_to_a_peer_that_stopped_reading():
    """The library behaviour the limit exists for: 0.1s pings, and the send is still blocked much later."""
    async with silent_peer() as connect:
        ws = await connect()
        await fill(ws)
        blocked = asyncio.create_task(ws.send(b'x'))
        done, _ = await asyncio.wait({blocked}, timeout=1)
        assert not done and ws.open
        peer_socket.drop(ws)
        with pytest.raises(websockets.exceptions.ConnectionClosed):
            await asyncio.wait_for(blocked, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize('full', [False, True])
async def test_close_within_keeps_its_limit(full):
    async with silent_peer() as connect:
        ws = await connect()
        if full:
            await fill(ws)
        closed, took = await timed(close_within(ws, LIMIT))
        assert closed is False and took < SLACK
        await asyncio.wait_for(ws.wait_closed(), 1)


@pytest.mark.asyncio
async def test_a_cancelled_close_still_drops_the_connection():
    async with silent_peer() as connect:
        ws = await connect()
        closing = asyncio.create_task(close_within(ws, 30))
        await asyncio.sleep(0.05)
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(closing, 1)
        await asyncio.wait_for(ws.wait_closed(), 1)


@pytest.mark.asyncio
async def test_close_within_reports_a_healthy_close():
    async def handler(ws):
        await ws.wait_closed()

    async with websockets.serve(handler, '127.0.0.1', 0) as server:
        ws = await websockets.connect('ws://127.0.0.1:%d' % server.sockets[0].getsockname()[1])
        assert await close_within(ws, 5, 1001) is True
        assert ws.close_sent.code == 1001


@pytest.mark.asyncio
async def test_send_within_raises_connection_closed_at_the_limit():
    async with silent_peer() as connect:
        ws = await connect()
        await fill(ws)
        started = time.monotonic()
        with pytest.raises(websockets.exceptions.ConnectionClosed):
            await asyncio.wait_for(send_within(ws, b'x', LIMIT), 20)
        assert time.monotonic() - started < SLACK


@pytest.mark.asyncio
async def test_failover_abort_keeps_its_limit_against_a_silent_supplier():
    """`asyncio.timeout` around the library's close() returned after 22s here, on every failover."""
    async with silent_peer() as connect:
        ws = await connect()
        _, took = await timed(abort_replay_socket(SimpleNamespace(_ws=ws, finish=lambda: None), timeout=LIMIT))
        assert took < SLACK


def _supplier(kind, ws, words):
    socket_class = {'soniox': soniox.SafeSonioxSocket, 'modulate': streaming.SafeModulateSocket}[kind]
    return socket_class(ws, words.extend, asyncio.get_running_loop())


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['soniox', 'modulate'])
async def test_supplier_drain_ends_and_reports_the_unsent_audio(kind, monkeypatch):
    """Audio that never left must read as an undelivered leg, never as a finished transcript."""
    for module in (soniox, streaming):
        monkeypatch.setattr(module, 'PROVIDER_SEND_DRAIN_SECONDS', LIMIT)
        monkeypatch.setattr(module, 'PROVIDER_CLOSE_SECONDS', LIMIT)
    async with silent_peer() as connect:
        ws = await connect()
        await fill(ws)
        supplier = _supplier(kind, ws, [])
        assert supplier.send(b'\1\0' * 1600)
        await asyncio.sleep(0.05)
        _, took = await timed(supplier.drain_and_close())
        assert took < 3
        assert supplier.is_connection_dead
        assert supplier.typed_death_reason == LOCAL_DELIVERY_REPLAY_SEND_STALLED


@pytest.mark.asyncio
async def test_soniox_drain_waits_for_a_backlog_that_is_still_moving(monkeypatch):
    """The limit is on silence. A supplier that keeps taking audio gets all of it."""
    monkeypatch.setattr(soniox, 'PROVIDER_SEND_DRAIN_SECONDS', 0.2)
    sent = []

    class Slow:
        closed = True

        async def send(self, data):
            await asyncio.sleep(0.08)
            sent.append(data)

        async def close(self):
            return None

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.Event().wait()

    supplier = _supplier('soniox', Slow(), [])
    for index in range(8):
        assert supplier.send(bytes([index, 0]) * 160)
    drain = asyncio.create_task(supplier.drain_and_close())
    await asyncio.wait({supplier._send_task}, timeout=5)
    supplier._done_event.set()
    await asyncio.wait_for(drain, 5)
    assert [data for data in sent if isinstance(data, bytes)] == [bytes([i, 0]) * 160 for i in range(8)]
    assert sent[-1] == '' and not supplier.is_connection_dead


@pytest.fixture
def quick_pusher(monkeypatch):
    monkeypatch.setattr(listen_pusher_session, 'PUSHER_SEND_SECONDS', LIMIT)
    monkeypatch.setattr(listen_pusher_session, 'PUSHER_CLOSE_SECONDS', LIMIT)


def _pusher_session(ws, active, **deps):
    return make_session(
        ws=ws,
        active_ref=active,
        config_overrides={'max_audio_buffer_size': 1 << 20, 'max_segment_buffer_size': 100},
        deps_overrides=deps,
    )


@pytest.mark.asyncio
async def test_session_end_with_a_stalled_pusher_is_bounded_and_keeps_what_it_could_not_send(quick_pusher, caplog):
    async with silent_peer() as connect:
        ws = await connect()
        active = {'active': True}
        session = _pusher_session(ws, active)
        await session.connect()
        await fill(ws)
        session.audio_bytes_send(b'\1\0' * 100, received_at=1.0)
        session.transcript_send([{'id': 'one', 'text': 'kept'}])
        active['active'] = False
        accepted, took = await timed(session.request_conversation_processing('conv-1'))
        assert accepted is False and 'conv-1' in session.pending_conversation_requests and took < SLACK
        _, took = await timed(session.close())
        assert took < SLACK
        assert b''.join(run.data for run in session.audio_runs) == b'\1\0' * 100
        assert [segment['id'] for segment in session.segment_buffers] == ['one']
        assert 'audio_bytes=200 segments=1 not relayed' in caplog.text


@pytest.mark.asyncio
async def test_a_pusher_that_stalls_mid_session_is_replaced_and_gets_the_retained_words_and_audio(quick_pusher):
    """Before the limit the stalled socket stayed 'connected' for the rest of the recording."""
    received = []

    async def healthy(ws):
        async for frame in ws:
            received.append(frame)

    async with silent_peer() as connect, websockets.serve(healthy, '127.0.0.1', 0) as server:
        stalled = await connect()
        replacement = await websockets.connect('ws://127.0.0.1:%d' % server.sockets[0].getsockname()[1])
        sockets = [stalled, replacement]

        async def connect_to_pusher(*args, **kwargs):
            return sockets.pop(0)

        active = {'active': True}
        session = _pusher_session(None, active, connect_to_pusher=connect_to_pusher)
        await session.connect()
        await fill(stalled)
        session.transcript_send([{'id': 'one', 'text': 'kept'}])
        await timed(session._transcript_flush())
        assert not session.pusher_connected
        # Accepted while disconnected, so it was never on the stalled socket.
        session.audio_bytes_send(b'\2\0' * 100, received_at=2.0)
        await asyncio.wait_for(session.reconnect_task, 5)
        assert session.pusher_ws is replacement
        await session._flush()
        active['active'] = False
        await session.close()
        by_type = {frame_type(frame): frame for frame in received}
        assert b'"id": "one"' in by_type[102]
        assert by_type[101][12:] == b'\2\0' * 100


@pytest.mark.asyncio
async def test_a_voice_relay_ends_when_the_provider_stops_reading(monkeypatch):
    """The blocked send also hid the client's hang-up, so the user's relay slot stayed taken."""
    monkeypatch.setattr(omni_relay, 'UPSTREAM_SEND_SECONDS', LIMIT)
    monkeypatch.setattr(omni_relay, 'PROVIDER_CLOSE_SECONDS', LIMIT)
    async with silent_peer() as connect:
        upstream = await connect()
        await fill(upstream)
        (client, _), took = await timed(
            _run_relay(
                monkeypatch,
                provider='openai',
                model='gpt-realtime-2',
                client_frames=[b'\0' * 65536],
                upstream_frames=[],
                upstream=upstream,
            )
        )
        assert took < 2 * LIMIT + SLACK
        assert client.closed == {}
        await asyncio.wait_for(upstream.wait_closed(), 1)
