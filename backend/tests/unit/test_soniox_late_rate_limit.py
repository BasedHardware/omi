"""Soniox's "too many connections" can arrive about a second after a connection opens.

With the key in the handshake header, Soniox counts a connection about one second after it opens, then answers
429 and closes: https://docs.soniox.com/guides/authentication/migrate-websocket-authentication
By then it has accepted speech. These run the real client, receiver and failover against a loopback server.
"""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from websockets.legacy.server import serve

from routers.listen import receiver as listen_receiver
from tests.unit.test_live_cost_router import controls  # noqa: F401
from tests.unit.test_live_replay_provider_pairs import setup_receiver, stop, until
from tests.unit.test_parakeet_window_live import runtime  # noqa: F401
from utils.audio_timeline import CaptureTimeline
from utils.metrics import OMI_FALLBACK_TOTAL, OMI_STT_STREAM_CLOSE_TOTAL
from utils.stt import provider_resilience, soniox, streaming as st
from utils.stt.live_reason import normalize_live_stt_reason
from utils.stt.recovery_state import LiveRecoveryController
from utils.stt.replay_delivery import raw_transport
from utils.stt.resilient_stream import ResilientAudio

LIMITED = {
    'error_code': 429,
    'error_type': 'limit_exceeded',
    'error_message': 'Too many concurrent connections.',
}
REFUSAL_SECONDS = 1.0
RATE = 16000
FRAME = 640  # 40 ms


def word(text, end_ms):
    return {'tokens': [{'text': text, 'is_final': True, 'start_ms': 0, 'end_ms': end_ms}]}


class Server:
    """Accepts every connection; refuses the ones listed about a second later."""

    def __init__(self, refused, text=None, error=None):
        self.refused, self.text, self.error = refused, text, error or LIMITED
        self.audio = []
        self.controls = []
        self.refusals = 0

    async def handle(self, ws):
        index = len(self.audio)
        self.audio.append(b'')
        await ws.recv()
        refusal = asyncio.create_task(self.refuse(ws)) if index in self.refused else None
        try:
            async for message in ws:
                if isinstance(message, bytes):
                    self.audio[index] += message
                elif message:
                    self.controls.append(json.loads(message)['type'])
                elif refusal is None:
                    await ws.send(json.dumps({'finished': True}))
                    return
        finally:
            if refusal is not None:
                await asyncio.gather(refusal, return_exceptions=True)

    async def refuse(self, ws):
        await asyncio.sleep(REFUSAL_SECONDS)
        if self.text is not None:
            await ws.send(json.dumps(self.text))
        self.refusals += 1
        await ws.send(json.dumps(self.error))
        await ws.close()


def pcm(index):
    return (index + 1).to_bytes(2, 'little') * FRAME


def frames(audio):
    """The spoken frames in ``audio``, in the order a provider received them."""
    found = [int.from_bytes(audio[at : at + 2], 'little') - 1 for at in range(0, len(audio), FRAME * 2)]
    return [index for index in found if index >= 0]


def close_count(reason):
    return OMI_STT_STREAM_CLOSE_TOTAL.labels(provider='soniox', reason=reason)._value.get()


def hop_count(outcome):
    return sum(
        sample.value
        for metric in OMI_FALLBACK_TOTAL.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
        and sample.labels.get('component') == 'stt_live_session'
        and sample.labels.get('from_mode') == 'soniox'
        and sample.labels.get('to_mode') == 'modulate'
        and sample.labels.get('reason') == 'provider_rate_limited'
        and sample.labels.get('outcome') == outcome
    )


@asynccontextmanager
async def session(monkeypatch, path, *, refused=(0,), ring=False, idle=False, text=None, error=None):
    """A live session on Soniox with Modulate next. ``path`` is the provider chain or the older BYOK path."""
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', 'true')
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '30' if idle else '0')
    real_soniox = st.process_audio_soniox
    actual, base, raws, legs, _ = await setup_receiver(monkeypatch, ['soniox', 'modulate-velma-2'], source='soniox')
    actual.stt_socket.finish()
    await stop(raws)
    raws.clear()
    legs.clear()
    monkeypatch.setattr(st, 'process_audio_soniox', real_soniox)
    monkeypatch.setattr(actual, '_capture', lambda *args, **kwargs: None)
    monkeypatch.setattr(provider_resilience, 'STT_FALLBACK_LIVENESS_GRACE_SECONDS', 0.3)  # Production value.
    if path == 'older':
        monkeypatch.setattr('utils.byok.get_byok_keys', lambda: {'synthetic': 'key'})
        monkeypatch.setattr(listen_receiver, 'process_audio_modulate', lambda *a, **k: st.process_audio_modulate(*a))
        monkeypatch.setattr(listen_receiver, 'modulate_is_configured_fallback', lambda _language: True)
        actual.host.request.vad_gate_override = None
        actual.host.session_id = 'synthetic'
        actual.vad_gate = None  # The harness adopted the provider chain's gate.
    # The harness starts with a full replay ring; this session has heard nothing yet.
    actual.recovery = LiveRecoveryController(actual.host)
    actual.capture_timeline = CaptureTimeline(sample_rate=RATE)
    actual._window_replay_audio = ResilientAudio(RATE, ring_seconds=90, strict_replay=True, recovery_enabled=True)
    actual._window_replay_started = ring
    server = Server(set(refused), text, error)
    quiet = logging.getLogger('synthetic-soniox-peer')
    quiet.setLevel(logging.CRITICAL)
    async with serve(server.handle, '127.0.0.1', 0, logger=quiet) as listener:
        port = listener.sockets[0].getsockname()[1]
        monkeypatch.setattr(soniox, 'SONIOX_WS_URL', f'ws://127.0.0.1:{port}/transcribe-websocket')
        try:
            assert await actual.initialize_stt()
            assert actual.host.stt_service == st.STTService.soniox
            yield SimpleNamespace(
                receiver=actual, server=server, raws=raws, emitted=base.emitted, spoken=0, modulate=lambda: raws[0]._ws
            )
        finally:
            if actual.stt_socket is not None:
                actual.stt_socket.finish()
            for leg in legs:
                leg.finish()
            await stop(raws)


async def speak(live, count):
    for _ in range(count):
        index = live.spoken
        live.spoken += 1
        live.receiver.capture_timeline.accept(pcm(index), 1000 + index * 0.04, index * 0.04)
        live.receiver._stt_buffer_start_sample = index * FRAME
        await live.receiver._flush_stt_buffer(bytearray(pcm(index)), force=True)
        await asyncio.sleep(0.04)


async def speak_past_refusal(live):
    async with asyncio.timeout(10):
        while not live.raws:
            await speak(live, 1)
    await speak(live, 5)


async def heard_by_modulate(live, last):
    async with asyncio.timeout(10):
        while last not in frames(live.modulate().pcm):
            await asyncio.sleep(0.02)
    return frames(live.modulate().pcm)


def assert_temporary_limit(live, closes_before):
    """A limit for now: the session continues and nothing marks the account or provider as failed."""
    circuit = st._soniox_circuit
    assert (circuit.state, circuit._account_cooldown) == ('closed', None)
    assert close_count('provider_rate_limited') == closes_before + 1
    assert live.receiver._stt_failed_reasons == {'soniox': 'provider_rate_limited'}
    assert live.receiver.host.stt_service == st.STTService.modulate
    assert not live.receiver.host.state.stt_terminal_failure
    live.receiver.host.request.websocket.close.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('path,ring', [('chain', False), ('chain', True), ('older', False)])
async def test_first_connection_refused_late_loses_and_repeats_no_speech(monkeypatch, path, ring):
    before = close_count('provider_rate_limited')
    async with session(monkeypatch, path, ring=ring) as live:
        await speak_past_refusal(live)
        heard = await heard_by_modulate(live, live.spoken - 1)
        assert len(frames(live.server.audio[0])) > 10  # Soniox did accept speech before refusing it.
        assert heard == list(range(live.spoken))
        assert_temporary_limit(live, before)

        recovered = hop_count('recovered')
        live.raws[0]._stream_transcript([{'text': 'hello', 'start': 0.0, 'end': 0.4, 'speaker': 'SPEAKER_00'}])
        assert [segment['text'] for segment in live.emitted] == ['hello']
        # The resent words keep the time they were spoken, not the time Modulate took over.
        assert live.emitted[0]['start'] == pytest.approx(0.0, abs=0.05)
        assert hop_count('recovered') == recovered + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('path,ring', [('chain', False), ('chain', True), ('older', False)])
async def test_reopened_connection_refused_late_loses_and_repeats_no_speech(monkeypatch, path, ring):
    before = close_count('provider_rate_limited')
    async with session(monkeypatch, path, refused=(1,), ring=ring, idle=True) as live:
        await speak(live, 10)
        idle = raw_transport(live.receiver.stt_socket)
        idle._begin_idle_close(time.monotonic(), 'vad')
        await speak_past_refusal(live)  # Speech is already waiting when the connection reopens.
        heard = await heard_by_modulate(live, live.spoken - 1)
        assert frames(live.server.audio[0]) == list(range(10))
        assert frames(live.server.audio[1])[0] == 10 and len(frames(live.server.audio[1])) > 10
        # The first connection transcribed its own speech; only the replay ring still owes it to a successor.
        assert heard == list(range(0 if ring else 10, live.spoken))
        assert_temporary_limit(live, before)


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['chain', 'older'])
async def test_refusal_after_finalize_still_gets_the_last_words(monkeypatch, path):
    """The recording is still connected but silent: the death monitor, not the next chunk, moves it on."""
    before = close_count('provider_rate_limited')
    async with session(monkeypatch, path) as live:
        await speak(live, 8)
        live.receiver.stt_socket.finalize()

        async def wait(_seconds):
            await asyncio.sleep(0.02)
            return False

        live.receiver.host.wait = wait
        monitor = asyncio.create_task(live.receiver._monitor_stt_death())
        try:
            async with asyncio.timeout(10):
                while not live.raws:
                    await asyncio.sleep(0.02)
            assert await heard_by_modulate(live, 7) == list(range(8))
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        assert live.server.controls == ['finalize']
        assert_temporary_limit(live, before)


@pytest.mark.asyncio
async def test_refusal_while_the_client_leaves_ends_cleanly_without_a_new_provider(monkeypatch):
    """Known limit: teardown never dials, so a recording that ends inside the first second has no live text."""
    before = close_count('provider_rate_limited')
    async with session(monkeypatch, 'chain') as live:
        await speak(live, 8)
        socket = live.receiver.stt_socket
        socket.finalize()
        live.receiver.recovery.mark_client_leaving()
        async with asyncio.timeout(5):  # The refusal ends the wait; the 60 s drain bound must not.
            await live.receiver._drain_stt_sockets()
        assert live.server.refusals == 1
        assert live.raws == [] and live.emitted == []
        assert close_count('provider_rate_limited') == before + 1
        assert normalize_live_stt_reason(socket.typed_death_reason) == 'provider_rate_limited'
        assert (st._soniox_circuit.state, st._soniox_circuit._account_cooldown) == ('closed', None)
        assert not live.receiver.host.state.stt_terminal_failure


@pytest.mark.asyncio
async def test_speech_that_already_became_text_is_not_sent_again(monkeypatch):
    async with session(monkeypatch, 'chain', text=word('hello ', 400)) as live:
        await speak_past_refusal(live)
        heard = await heard_by_modulate(live, live.spoken - 1)
        assert [segment['text'] for segment in live.emitted] == ['hello']
        assert heard[0] >= len(frames(live.server.audio[0]))


@pytest.mark.asyncio
async def test_resent_speech_is_counted_once(monkeypatch):
    async with session(monkeypatch, 'chain') as live:
        await speak_past_refusal(live)
        await heard_by_modulate(live, live.spoken - 1)
        chain = live.receiver._managed_live_chain
        # One frame can be mid-write when the connection dies, and an uncertain write is counted again.
        assert chain.audio_seconds == pytest.approx(live.spoken * 0.04, abs=0.05)


@pytest.mark.asyncio
async def test_audio_is_held_only_while_a_connection_can_still_be_refused(monkeypatch):
    monkeypatch.setattr('utils.stt.replay_delivery.LATE_REFUSAL_SECONDS', 0.2)
    async with session(monkeypatch, 'chain', refused=()) as live:
        await speak(live, 3)
        assert live.receiver.stt_socket._refusable
        await speak(live, 6)
        await until(lambda: frames(live.server.audio[0]) == list(range(9)))
        assert not live.receiver.stt_socket._refusable
