"""Every outbound WebSocket dial and the Uvicorn receive limit, on loopback with the installed websockets.

No client class is mocked here: websockets 13 and later changed what ``websockets.connect`` returns and accepts,
and a mocked dial accepts any keyword.
"""

import asyncio
import contextlib
import json
import re
import struct
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
import uvicorn
from uvicorn.protocols.websockets.websockets_impl import WebSocketProtocol
from websockets.exceptions import ConnectionClosedError
from websockets.legacy.client import WebSocketClientProtocol, connect
from websockets.legacy.protocol import MAX_FRAGMENTS
from websockets.legacy.server import serve

from routers import omni_relay
from utils import custody_mirror, pusher
from utils.stt import live_target_connect, soniox, streaming
from utils.stt.live_router import connecting_target
from utils.stt.stream_close import PROVIDER_BUDGET_EXHAUSTED, PROVIDER_RATE_LIMITED

BACKEND = Path(__file__).resolve().parents[2]
PCM = b'\x01\x00' * 320


class Peer:
    """A loopback provider. ``replies`` maps a received text frame, or ``bytes``, to the text frame to answer with."""

    def __init__(self, greeting=None, replies=None, refuse=None):
        self.greeting = greeting
        self.replies = replies or {}
        self.refuse = refuse
        self.path = ''
        self.headers = {}
        self.received = []
        self.close_code = None
        self.closed = asyncio.Event()

    async def process_request(self, path, headers):
        self.path, self.headers = path, headers
        return (*self.refuse, b'') if self.refuse else None

    async def handle(self, ws):
        if self.greeting:
            await ws.send(self.greeting)
        async for message in ws:
            self.received.append(message)
            reply = self.replies.get(message if isinstance(message, str) else bytes)
            if reply:
                await ws.send(reply)
        self.close_code = ws.close_code
        self.closed.set()

    async def until(self, *messages):
        async with asyncio.timeout(5):
            while not all(message in self.received for message in messages):
                await asyncio.sleep(0.01)

    async def closed_cleanly(self):
        await asyncio.wait_for(self.closed.wait(), 5)
        return self.close_code == 1000


@contextlib.asynccontextmanager
async def listening(peer):
    async with serve(peer.handle, '127.0.0.1', 0, process_request=peer.process_request) as server:
        yield f'127.0.0.1:{server.sockets[0].getsockname()[1]}'


def send_modulate_to(monkeypatch, host):
    """The default Velma address is a literal; only the address changes, the real client still dials."""
    dial = streaming.websockets.connect
    monkeypatch.setattr(
        streaming.websockets, 'connect', lambda uri, **options: dial(f'ws://{host}/?{urlsplit(uri).query}', **options)
    )


async def modulate_default(monkeypatch, host, callback=lambda _: None):
    send_modulate_to(monkeypatch, host)
    return await streaming.process_audio_modulate(callback, 16000, 'en', custom_terms=['Omi'])


async def modulate_routed(monkeypatch, host, callback=lambda _: None):
    token = connecting_target.set(SimpleNamespace(endpoint=f'ws://{host}/routed'))
    try:
        return await live_target_connect.connect_modulate(callback, 16000, 'en', custom_terms=['Omi'])
    finally:
        connecting_target.reset(token)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'dial, header, value, max_size',
    [
        (lambda host: soniox.connect_soniox(f'ws://{host}', 'local'), 'Authorization', 'Bearer local', 2**20),
        (
            lambda host: pusher._connect_to_trigger_pusher('u', pushd_url=f'http://{host}'),
            'X-Pusher-Secret',
            'local',
            2**20,
        ),
        (
            lambda host: omni_relay._connect_upstream(f'ws://{host}', {'Authorization': 'Bearer local'}),
            'Authorization',
            'Bearer local',
            16 * 1024 * 1024,
        ),
    ],
    ids=['soniox', 'pusher', 'omni_relay'],
)
async def test_plain_dials_carry_headers_both_frame_types_and_close(monkeypatch, dial, header, value, max_size):
    monkeypatch.setenv('PUSHER_SHARED_SECRET', 'local')
    peer = Peer(replies={'text': 'text back', bytes: 'audio back'})
    async with listening(peer) as host:
        ws = await dial(host)
        # Sockets, custody and close diagnostics read attributes only this client has.
        assert isinstance(ws, WebSocketClientProtocol) and ws.open and ws.response_headers['Upgrade'] == 'websocket'
        assert ws.max_size == max_size
        await ws.send('text')
        assert await ws.recv() == 'text back'
        await ws.send([b'a', b'udio'])
        assert await ws.recv() == 'audio back'
        await ws.close()
        assert ws.closed and ws.close_code == 1000 and await peer.closed_cleanly()
    assert peer.headers[header] == value
    assert peer.received == ['text', b'audio']


@pytest.mark.asyncio
@pytest.mark.parametrize('dial', [modulate_default, modulate_routed])
async def test_modulate_dials_carry_the_key_terms_and_audio(monkeypatch, dial):
    monkeypatch.setenv('MODULATE_API_KEY', 'local')
    heard = []
    utterance = {'type': 'utterance', 'utterance': {'text': 'Hello.', 'start_ms': 0, 'duration_ms': 10, 'speaker': 1}}
    peer = Peer(replies={bytes: json.dumps(utterance), '': json.dumps({'type': 'done'})})
    async with listening(peer) as host:
        socket = await dial(monkeypatch, host, heard.extend)
        assert isinstance(socket._ws, WebSocketClientProtocol)
        assert socket.send(PCM)
        await asyncio.wait_for(socket.drain_and_close(), 5)
        assert await peer.closed_cleanly()
    assert parse_qs(urlsplit(peer.path).query)['api_key'] == ['local']
    assert json.loads(peer.received[0]) == {'custom_terms': ['Omi']}
    assert PCM in b''.join(message for message in peer.received if isinstance(message, bytes))
    assert [segment['text'] for segment in heard] == ['Hello.']


@pytest.mark.asyncio
@pytest.mark.parametrize('dial', [modulate_default, modulate_routed])
@pytest.mark.parametrize('status, reason', [(402, PROVIDER_BUDGET_EXHAUSTED), (429, PROVIDER_RATE_LIMITED)])
async def test_refused_modulate_upgrades_stay_typed(monkeypatch, caplog, dial, status, reason):
    monkeypatch.setenv('MODULATE_API_KEY', 'local')
    peer = Peer(refuse=(HTTPStatus(status), [('X-Request-Id', 'req-42')]))
    async with listening(peer) as host:
        with pytest.raises(streaming.ModulateConnectionRejection) as refused:
            await dial(monkeypatch, host)
    assert refused.value.reason == reason
    assert f'provider=modulate status={status} request_id=req-42' in caplog.text


@pytest.mark.asyncio
async def test_parakeet_dial_carries_audio_and_finalize():
    heard = []
    peer = Peer(json.dumps({'type': 'ready'}), {bytes: json.dumps({'text': 'Hello.', 'start': 0, 'end': 1})})
    async with listening(peer) as host:
        socket = streaming.ParakeetWebSocketSocket(heard.extend, f'ws://{host}/v3/stream', 16000)
        await socket.start()
        assert isinstance(socket._ws, WebSocketClientProtocol)
        assert socket.send(PCM)
        socket.finalize()
        await peer.until(PCM, 'finalize')
        socket._cancel_task(socket._sender_task)  # Skips the fixed 5 s tail wait; the context manager still closes.
        assert await peer.closed_cleanly()
    assert peer.path == '/v3/stream?sample_rate=16000'
    assert [segment['text'] for segment in heard] == ['Hello.']


@pytest.mark.asyncio
async def test_custody_mirror_dial_carries_headers_and_audio():
    peer = Peer()
    frame = struct.pack('<Id', 101, 0) + PCM
    async with listening(peer) as host:
        digest = custody_mirror.WindowDigest(8000, True, bytes(32))
        mirror = custody_mirror.MirrorSocket(AsyncMock(), f'ws://{host}', {'X-Mirror': 'local'}, digest, 'm', False)
        await mirror.send(frame)
        await mirror.close()
        assert await peer.closed_cleanly()
    assert peer.headers['X-Mirror'] == 'local'
    assert peer.received == [frame]


@pytest.mark.asyncio
async def test_deepgram_sdk_dial_and_typed_refusal(monkeypatch):
    """The SDK dials with the synchronous client, so this runs it off the loop that serves the peer."""

    def dial(host):
        client = streaming.DeepgramClient('local', streaming._deepgram_options(f'http://{host}'))
        monkeypatch.setattr(streaming, '_deepgram_client_for_request', lambda: client)
        return streaming.connect_to_deepgram(lambda *_a, **_k: None, lambda *_a, **_k: None, 'en', 16000, 1, 'nova-3')

    peer = Peer()
    async with listening(peer) as host:
        connection = await asyncio.to_thread(dial, host)
        assert await asyncio.to_thread(connection.send, PCM)
        await asyncio.to_thread(connection.finish)
        assert await peer.closed_cleanly()
    assert peer.headers['Authorization'] == 'Token local'
    assert peer.received[0] == PCM and json.loads(peer.received[-1]) == {'type': 'CloseStream'}

    async with listening(Peer(refuse=(HTTPStatus.PAYMENT_REQUIRED, []))) as host:
        with pytest.raises(streaming.DeepgramConnectionRejection) as refused:
            await asyncio.to_thread(dial, host)
    assert refused.value.status_code == 402


def test_served_code_never_dials_with_the_top_level_client():
    """``websockets.connect`` is another client since 14.0; a caller merged later fails only when it dials."""
    probe = BACKEND / 'scripts/pusher_semantic_probe.py'  # Two deploy workflows run it on websockets 12.0.
    served = [path for folder in ('routers', 'utils', 'pusher') for path in (BACKEND / folder).rglob('*.py')]
    top_level = re.compile(r'^\s*(import websockets(\s+as\s+\w+)?\s*(#.*)?$|from websockets import )', re.MULTILINE)
    offenders = [str(path.relative_to(BACKEND)) for path in (*served, probe) if top_level.search(path.read_text())]
    assert offenders == []


@contextlib.asynccontextmanager
async def uvicorn_server(received):
    async def app(scope, receive, send):
        await receive()
        await send({'type': 'websocket.accept'})
        while (event := await receive())['type'] == 'websocket.receive':
            received.append(event['bytes'])
            await send({'type': 'websocket.send', 'text': str(len(event['bytes']))})

    config = uvicorn.Config(app, host='127.0.0.1', port=0, lifespan='off', log_level='error')  # ws='auto', as served.
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(5):
        while not server.started:
            await asyncio.sleep(0.01)
    assert config.ws_protocol_class is WebSocketProtocol
    try:
        yield f'ws://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)


@pytest.mark.asyncio
async def test_uvicorn_refuses_a_message_of_too_many_fragments():
    assert MAX_FRAGMENTS == 4096
    received = []
    async with uvicorn_server(received) as url:
        # Sending an iterable writes one frame per item, then an empty final frame.
        async with connect(url) as ws:
            await ws.send([b'a'] * (MAX_FRAGMENTS - 1))
            assert await asyncio.wait_for(ws.recv(), 5) == str(MAX_FRAGMENTS - 1)
        async with connect(url) as ws:
            with pytest.raises(ConnectionClosedError) as closed:
                await ws.send([b'a'] * MAX_FRAGMENTS)
                await asyncio.wait_for(ws.recv(), 5)
        assert closed.value.rcvd.code == 1009
    assert received == [b'a' * (MAX_FRAGMENTS - 1)]


@pytest.mark.asyncio
async def test_uvicorn_passes_an_ordinary_audio_stream():
    received = []
    async with uvicorn_server(received) as url:
        async with connect(url) as ws:
            for _ in range(500):  # 10 s of 20 ms frames.
                await ws.send(PCM)
                await ws.recv()
        assert ws.close_code == 1000
    assert received == [PCM] * 500
