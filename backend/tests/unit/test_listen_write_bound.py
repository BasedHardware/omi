"""A phone that stops reading cannot pin a listen session on a server write."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from starlette.websockets import WebSocketState

from routers.listen import contracts, receiver as ingress, runtime as runtime_module, transcripts as transcripts_module
from routers.listen.contracts import ListenRequest, ListenSessionState
from routers.listen.receiver import ListenReceiver
from routers.listen.runtime import ListenSessionRuntime
from routers.listen.transcripts import TranscriptProcessor
from utils.batch_pipeline.source_audio import fetch_decode_failure_reason
from utils.observability.reasons import FetchDecodeFailureReason

SHORT = 0.05


async def _stalled(*_args):
    await asyncio.Event().wait()


def _socket(**overrides):
    return SimpleNamespace(
        client_state=WebSocketState.CONNECTED, headers={}, send_text=_stalled, send_json=_stalled, **overrides
    )


def test_default_write_deadline_is_ten_seconds():
    assert contracts.WS_WRITE_TIMEOUT_SECONDS == 10.0


@pytest.mark.asyncio
async def test_heartbeat_ends_when_the_ping_cannot_be_written(monkeypatch):
    monkeypatch.setattr(runtime_module, 'WS_WRITE_TIMEOUT_SECONDS', SHORT)
    runtime = ListenSessionRuntime.__new__(ListenSessionRuntime)
    runtime.request = ListenRequest(_socket(), 'synthetic')
    runtime.state = ListenSessionState()

    async def uplink():
        while True:
            runtime.state.last_activity_time = time.time()
            await asyncio.sleep(0.01)

    audio = asyncio.create_task(uplink())
    try:
        await asyncio.wait_for(runtime._heartbeat(), timeout=2)
    finally:
        audio.cancel()

    assert runtime.state.active is False
    assert runtime.state.close_code != 1011


@pytest.mark.asyncio
async def test_segment_delivery_ends_when_the_phone_stops_reading(monkeypatch):
    monkeypatch.setattr(transcripts_module, 'WS_WRITE_TIMEOUT_SECONDS', SHORT)
    monkeypatch.setattr(transcripts_module, 'transcript_segment_for_client', lambda segment: segment)
    transcripts = TranscriptProcessor.__new__(TranscriptProcessor)
    state = ListenSessionState()
    transcripts.host = SimpleNamespace(state=state, request=SimpleNamespace(websocket=_socket()))

    assert await asyncio.wait_for(transcripts._deliver_segments([{'text': 'synthetic'}]), timeout=2) is False
    assert state.active is False
    assert state.close_code != 1011


@pytest.mark.asyncio
async def test_edge_control_write_cannot_hang_the_receive_loop(monkeypatch):
    monkeypatch.setattr(ingress, 'WS_WRITE_TIMEOUT_SECONDS', SHORT)
    receive = Mock()
    state = ListenSessionState()
    host = SimpleNamespace(
        request=ListenRequest(_socket(receive=receive), 'synthetic', listen_edge=True),
        state=state,
        is_multi_channel=False,
        use_custom_stt=False,
        server_batch_only=False,
    )
    receiver = ListenReceiver.__new__(ListenReceiver)
    receiver.host = host
    receiver.recovery = None
    receiver.live_hold = None
    receiver.stt_socket = None
    receiver.stt_drain_complete = asyncio.Event()
    teardown = []

    async def teardown_body(*_args):
        teardown.append(True)

    receiver._teardown_body = teardown_body

    await asyncio.wait_for(receiver.receive_data(), timeout=2)

    receive.assert_not_called()
    assert teardown == [True]
    assert state.close_code != 1011


@pytest.mark.asyncio
async def test_asend_event_times_out_without_pinning_early_packet_drain(monkeypatch):
    monkeypatch.setattr(runtime_module, 'WS_WRITE_TIMEOUT_SECONDS', SHORT)
    runtime = ListenSessionRuntime.__new__(ListenSessionRuntime)
    runtime.request = ListenRequest(_socket(), 'synthetic')
    runtime.state = ListenSessionState()
    runtime.early_packets = SimpleNamespace(pending=True)
    event = SimpleNamespace(to_json=lambda: {'type': 'capture_committed'})

    assert await asyncio.wait_for(runtime.asend_event(event), timeout=2) is False
    assert runtime.state.active is True
    runtime.early_packets.pending = False
    assert await asyncio.wait_for(runtime.asend_event(event), timeout=2) is False
    assert runtime.state.active is False
    assert runtime.state.close_code != 1011


@pytest.mark.asyncio
async def test_segment_delivery_timeout_preserves_pending_early_packets(monkeypatch):
    monkeypatch.setattr(transcripts_module, 'WS_WRITE_TIMEOUT_SECONDS', SHORT)
    monkeypatch.setattr(transcripts_module, 'transcript_segment_for_client', lambda segment: segment)
    transcripts = TranscriptProcessor.__new__(TranscriptProcessor)
    state = ListenSessionState()
    early = SimpleNamespace(pending=True)
    transcripts.host = SimpleNamespace(state=state, request=SimpleNamespace(websocket=_socket()), early_packets=early)

    assert await asyncio.wait_for(transcripts._deliver_segments([{'text': 'synthetic'}]), timeout=2) is False
    assert state.active is True
    early.pending = False
    assert await asyncio.wait_for(transcripts._deliver_segments([{'text': 'synthetic'}]), timeout=2) is False
    assert state.active is False
    assert state.close_code != 1011


@pytest.mark.parametrize(
    ('message', 'expected'),
    [
        ('Opus packet count 400000 exceeds 360000', FetchDecodeFailureReason.OPUS_PACKET_INVALID.value),
        ('Invalid PCM16 length in Opus header: 3', FetchDecodeFailureReason.OPUS_PACKET_INVALID.value),
        (
            'Opus header length 640 is too short for 100 packets',
            FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH.value,
        ),
        ('Opus header claims 2000 PCM bytes, decoded 640', FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH.value),
    ],
)
def test_audio_opus_header_errors_classify_in_fetch_decode_reasons(message, expected):
    assert fetch_decode_failure_reason(ValueError(message)) == expected
