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
