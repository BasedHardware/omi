"""Soniox's key travels in the handshake header, and a 401 never costs spoken audio.

Soniox refuses a connection without the header from 2027-01-15:
https://docs.soniox.com/guides/authentication/migrate-websocket-authentication
These run the real client against a loopback WebSocket server.
"""

import asyncio
import json
import logging
import traceback
from contextlib import asynccontextmanager
from http import HTTPStatus

import pytest
from websockets.legacy.server import serve

from tests.unit.test_live_cost_router import controls  # noqa: F401
from tests.unit.test_live_replay_provider_pairs import setup_receiver, stop, until
from tests.unit.test_parakeet_window_live import runtime  # noqa: F401
from utils.stt import provider_resilience, soniox, streaming as st
from utils.stt.recovery_state import LiveRecoveryController
from utils.stt.resilient_stream import ResilientAudio
from utils.stt.streaming import SafeModulateSocket

KEY = 'synthetic-soniox-key-0123456789'
REFUSED = {
    'error_code': 401,
    'error_type': 'unauthenticated',
    'error_message': 'Missing API key. Send it with the connection.',
}
SECOND = 16000


@pytest.fixture(autouse=True)
def soniox_env(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', f' {KEY}\n')  # A stray newline would corrupt the header.
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '0')
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', 'true')


class Server:
    def __init__(self, refuse):
        self.refuse = refuse
        self.headers = []
        self.starts = []
        self.audio = b''

    async def process_request(self, _path, headers):
        self.headers.append(headers.get('Authorization'))
        if self.refuse == 'handshake':
            return HTTPStatus.UNAUTHORIZED, [], b'refused'
        return None

    async def handle(self, ws):
        self.starts.append(json.loads(await ws.recv()))
        if self.refuse == 'frame':
            await asyncio.sleep(0.1)  # Real refusals took 30-160 ms on 2026-12-25.
            await ws.send(json.dumps(REFUSED))
            return
        async for message in ws:
            if message == '':
                await ws.send(json.dumps({'finished': True}))
                return
            if isinstance(message, bytes):
                self.audio += message


@asynccontextmanager
async def soniox_server(monkeypatch, refuse=None):
    server = Server(refuse)
    quiet = logging.getLogger('synthetic-soniox-peer')  # The peer's own DEBUG log prints headers it received.
    quiet.setLevel(logging.CRITICAL)
    async with serve(server.handle, '127.0.0.1', 0, process_request=server.process_request, logger=quiet) as listener:
        port = listener.sockets[0].getsockname()[1]
        monkeypatch.setattr(soniox, 'SONIOX_WS_URL', f'ws://127.0.0.1:{port}/transcribe-websocket')
        yield server


def logged(caplog):
    return '\n'.join(record.getMessage() + (record.exc_text or '') for record in caplog.records)


@pytest.mark.asyncio
async def test_key_is_sent_in_the_header_only_and_again_on_an_idle_reopen(monkeypatch, caplog):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '30')
    caplog.set_level(logging.DEBUG)
    async with soniox_server(monkeypatch) as server:
        socket = await soniox.process_audio_soniox(lambda _: None, SECOND, 'en')
        reopened = await socket._connect(lambda _: None)
        assert socket.send(b'\x01\x00' * SECOND)
        await socket.drain_and_close()
        await reopened.drain_and_close()
    assert server.headers == [f'Bearer {KEY}'] * 2
    assert len(server.starts) == 2 and all('api_key' not in start for start in server.starts)
    assert server.audio == b'\x01\x00' * SECOND
    assert KEY not in logged(caplog)


@pytest.mark.asyncio
async def test_refused_connections_never_show_the_key(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    async with soniox_server(monkeypatch, 'handshake'):
        with pytest.raises(Exception) as refused:
            await soniox.process_audio_soniox(lambda _: None, SECOND, 'en')
    assert soniox._websocket_status(refused.value) == 401
    assert KEY not in ''.join(traceback.format_exception(refused.value)) + repr(refused.value)
    async with soniox_server(monkeypatch, 'frame'):
        socket = await soniox.process_audio_soniox(lambda _: None, SECOND, 'en')
        await until(lambda: socket.is_connection_dead)
        await socket.drain_and_close()
    assert socket.typed_death_reason == 'provider_auth_rejected'
    assert KEY not in logged(caplog) + str(socket.death_reason)


@pytest.mark.asyncio
@pytest.mark.parametrize('refuse', ['handshake', 'frame'])
async def test_refused_replacement_hands_every_spoken_byte_to_the_next_provider(monkeypatch, refuse):
    real_soniox = st.process_audio_soniox
    actual, _, raws, legs, _ = await setup_receiver(monkeypatch, ['parakeet-window', 'soniox', 'modulate-velma-2'])
    monkeypatch.setattr(st, 'process_audio_soniox', real_soniox)
    ring = ResilientAudio(SECOND, ring_seconds=90, strict_replay=True)
    spoken = b''.join((n + 1).to_bytes(2, 'little') * 480 for n in range(100))
    ring.append(spoken, 0)
    actual._window_replay_audio = ring
    actual.stt_socket.raw.fail('first_text_deadline')
    try:
        async with soniox_server(monkeypatch, refuse) as server:
            async with asyncio.timeout(10):
                assert await actual._failover_stt_socket()
        assert server.headers == [f'Bearer {KEY}']
        assert [type(raw) for raw in raws] == [SafeModulateSocket]
        await until(lambda: raws[-1]._ws.byte_count >= len(spoken))
        assert raws[-1]._ws.pcm == spoken
        assert not actual.host.state.stt_terminal_failure
    finally:
        actual.stt_socket.finish()
        for leg in legs:
            leg.finish()
        await stop(raws)


@pytest.mark.asyncio
@pytest.mark.parametrize('refuse', ['handshake', 'frame'])
async def test_refusal_at_session_start_sends_all_audio_to_the_next_provider(monkeypatch, refuse):
    real_soniox = st.process_audio_soniox
    actual, _, raws, legs, _ = await setup_receiver(monkeypatch, ['soniox', 'modulate-velma-2'], source='soniox')
    monkeypatch.setattr(st, 'process_audio_soniox', real_soniox)
    monkeypatch.setattr(actual, '_capture', lambda *args, **kwargs: None)
    actual.recovery = LiveRecoveryController(actual.host)  # A new session has not dialled Soniox yet.
    monkeypatch.setattr(provider_resilience, 'STT_FALLBACK_LIVENESS_GRACE_SECONDS', 0.3)  # Production value.
    actual._window_replay_audio = None  # The serving check alone must protect the audio here.
    try:
        async with soniox_server(monkeypatch, refuse) as server:
            assert await actual.initialize_stt()
        assert server.headers == [f'Bearer {KEY}']
        assert isinstance(raws[-1], SafeModulateSocket)
        spoken = [(n + 1).to_bytes(2, 'little') * 640 for n in range(10)]
        for n, chunk in enumerate(spoken):
            actual._stt_buffer_start_sample = n * 640
            await actual._flush_stt_buffer(bytearray(chunk), force=True)
        await until(lambda: raws[-1]._ws.byte_count >= 10 * 1280)
        assert raws[-1]._ws.pcm == b''.join(spoken)
        assert server.audio == b''
        assert not actual.host.state.stt_terminal_failure
    finally:
        actual.stt_socket.finish()
        for leg in legs:
            leg.finish()
        await stop(raws)
