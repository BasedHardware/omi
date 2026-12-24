"""Real Listen ingress, capture clocks, denied dispatch, group writer and capacity consumption."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from statistics import median
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import transcribe
from routers.listen import receiver as ingress
from routers.listen.contracts import CustomSttMode, ListenRequest, ListenSessionState
from routers.listen.receiver import ListenReceiver
from routers.listen.runtime import ListenSessionRuntime
from tests.unit.test_cap_hold_durability import fragment_sink  # noqa: F401
from utils.observability import held_content
from utils.sync import live_cap_hold as live
from utils.sync import live_cap_capture, live_cap_tail
from utils.sync.live_cap_codec import encode

SILENCE = bytes(320)
IDLE = '{"type":"listen_idle_v1"}'
START = 1_700_000_000


@pytest.fixture
def stream(fragment_sink, monkeypatch):
    monkeypatch.setenv('LISTEN_IDLE_HEARTBEAT_ENABLED', 'true')
    hold, _, sealed = fragment_sink
    host = hold.host
    socket = host.request.websocket
    socket.headers = {'x-listen-idle': 'v1'}
    host.request = ListenRequest(socket, 'synthetic', source='desktop', codec='pcm16', sample_rate=16000)
    host.state = ListenSessionState(current_conversation_id='first')
    host.client_device_context = SimpleNamespace(platform='windows')
    host.limits = SimpleNamespace(ws_receive_timeout=1)
    host.is_multi_channel = host.use_custom_stt = False
    host.stt_service = host.stt_service_selected = 'soniox'
    host.spawn = lambda coro, name: asyncio.create_task(coro, name=name)
    host.audio_bytes_send = Mock()
    host.conversations = Mock()
    host.transcripts = None
    host.start_live_transcription = Mock()
    monkeypatch.setattr(ingress, 'stt_cap_dispatch_configured', lambda: False)
    clock = SimpleNamespace(time=lambda: START + now, monotonic=lambda: now)
    now = 0
    for module in (ingress, live, live_cap_capture, live_cap_tail):
        monkeypatch.setattr(module, 'time', clock)
    receiver = host.receiver = ListenReceiver(host, [], {})
    receiver.live_hold = hold
    receiver.cap_admission = Mock(funded_paused=True)
    receiver.cap_admission.packet_allowed.return_value = False
    receiver.raw_archive = AsyncMock()

    async def run(events):
        ready = ListenSessionRuntime._ready_event(host).to_json()
        assert (ready.get('idle_heartbeat') == 'v1') == (host.state.idle_heartbeat_mode == 'text')
        pending = iter(events)

        async def receive():
            nonlocal now
            event = next(pending, None)
            if event is None:
                return {'type': 'websocket.disconnect', 'code': 1000}
            now, value = event
            if callable(value):
                value = value()
            return {'type': 'websocket.receive', 'bytes' if isinstance(value, bytes) else 'text': value}

        socket.receive = receive
        await receiver.receive_data()
        receiver.raw_archive.leave.assert_awaited_once()
        return [sum(seconds for _, seconds in parts) for _, parts in sealed]

    return SimpleNamespace(host=host, run=run, sealed=sealed)


@pytest.mark.parametrize('idle', [SILENCE, IDLE], ids=['legacy', 'text'])
async def test_mixed_capture(stream, idle, monkeypatch):
    # Real service ticks at 15s. Last feed at 6s, first eligible tick at 45s.
    audio = [(i / 10, b'\x01\x00' * 1600) for i in range(1, 61)]
    beats = [(t, idle) for t in range(45, 180, 15)]
    mode = 'control' if idle == SILENCE else 'text'
    monkeypatch.setenv('LISTEN_IDLE_HEARTBEAT_ENABLED', str(idle == IDLE))
    histogram = held_content.LIVE_SLOT_SECONDS.labels(mode)

    def slot_count():
        return next(sample.value for sample in histogram.collect()[0].samples if sample.name.endswith('_count'))

    initial_count = slot_count()
    before = histogram._sum.get()
    controls = held_content.IDLE_HEARTBEATS._value.get()
    encoded = []

    def measure(path, pcm, rate, **kwargs):
        encode(path, pcm, rate, **kwargs)
        if pcm == SILENCE:
            encoded.append(Path(path).stat().st_size)

    monkeypatch.setattr(live.live_cap_codec, 'encode', measure)
    groups = await stream.run(audio + beats + [(180 + t, frame) for t, frame in audio])
    assert stream.host.state.close_code == 1000
    slots = live.live_cap_capacity.release.call_args.args[0].used
    print(f'groups={groups} encoded={encoded} slots/h={3600 * slots / sum(groups):.2f}')
    assert stream.host.state.idle_heartbeat_mode == mode
    assert slots == len(groups) == slot_count() - initial_count
    assert histogram._sum.get() - before == pytest.approx(sum(groups))
    assert held_content.IDLE_HEARTBEATS._value.get() - controls == (9 if idle == IDLE else 0)
    assert [c.args[0] for c in stream.host.audio_bytes_send.call_args_list] == [
        frame for _, frame in audio + beats + audio if isinstance(frame, bytes)
    ]
    if idle == SILENCE:
        assert groups == [6] + [0.01] * 9 + [6]
        assert len(encoded) == 9
        assert [parts[0][0]['source_frames'] for _, parts in stream.sealed[1:-1]] == [160] * 9
        assert [parts[0][0]['timestamp'] - START for _, parts in stream.sealed[1:-1]] == pytest.approx(
            [t - 0.01 for t, _ in beats]
        )
    else:
        assert groups == [6, 6]
    assert median(groups) == (0.01 if idle == SILENCE else 6)


@pytest.mark.parametrize(
    'params',
    [
        {'uid': ''},
        {'source': 'phone'},
        {'codec': 'opus'},
        {'channels': 2},
        {'sample_rate': 8000},
        {'custom_stt_mode': CustomSttMode.enabled},
    ],
)
def test_unsupported_socket_has_no_grant(stream, params):
    host = stream.host
    host.request = replace(host.request, **params)
    host.use_custom_stt = host.request.custom_stt_mode == CustomSttMode.enabled
    assert 'idle_heartbeat' not in ListenSessionRuntime._ready_event(host).to_json()
    assert host.state.idle_heartbeat_mode == 'other'


def test_capability_requires_desktop_live_opt_in_and_switch(stream, monkeypatch):
    host = stream.host

    def mode():
        assert 'idle_heartbeat' not in ListenSessionRuntime._ready_event(host).to_json()
        return host.state.idle_heartbeat_mode

    for platform in ('ios', 'android', 'macos'):
        host.client_device_context.platform = platform
        assert mode() == 'other'
    host.client_device_context.platform = 'windows'
    host.server_batch_only = True
    assert mode() == 'other'
    host.server_batch_only = False
    host.request.websocket.headers.clear()
    assert mode() == 'legacy'
    host.request.websocket.headers['x-listen-idle'] = 'v1'
    monkeypatch.setenv('LISTEN_IDLE_HEARTBEAT_ENABLED', 'false')
    assert mode() == 'control'
    monkeypatch.delenv('LISTEN_IDLE_HEARTBEAT_ENABLED')
    assert ListenSessionRuntime._ready_event(host).to_json()['idle_heartbeat'] == 'v1'


def test_upgrade_still_requires_auth():
    app = FastAPI()
    app.include_router(transcribe.router)
    with TestClient(app) as client, pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            '/v4/listen?source=desktop&codec=pcm16&sample_rate=16000',
            headers={'X-Listen-Idle': 'v1', 'X-App-Platform': 'windows'},
        ):
            pytest.fail('anonymous socket opened')
    assert error.value.code == 1008


async def test_only_activity_advances_on_idle(stream):
    host = stream.host
    before = held_content.IDLE_HEARTBEATS._value.get()

    def tick():
        assert host.state.last_activity_time == START + 30
        return IDLE

    assert await stream.run([(30, IDLE), (45, tick), (60, '{"type":"listen_idle_v1","extra":true}')]) == []
    assert held_content.IDLE_HEARTBEATS._value.get() - before == 2
    assert host.state.last_audio_received_time == START
    assert host.state.first_audio_byte_timestamp is None
    assert host.state.last_usage_record_timestamp is None
    assert host.state.capture_timeline.next_sample == 0
    assert not host.state.active and host.state.ws_close_code == 1000
    host.receiver.raw_archive.append.assert_not_awaited()
    host.conversations.note_audio_activity.assert_not_called()
    # Only the existing empty teardown flush reaches admission.
    host.receiver.cap_admission.packet_allowed.assert_called_once_with(bytearray(), 'soniox', 16000)
    live.live_cap_capacity.release.assert_not_called()
    host.audio_bytes_send.assert_not_called()


@pytest.mark.parametrize('edge', [False, True])
async def test_claim_and_real_silence_survive_idle(stream, edge):
    host = stream.host
    host.request = replace(host.request, listen_edge=edge)
    claim = json.dumps(
        dict(
            type='capture_evidence_frame',
            version=1,
            byte_length=320,
            capture_root='00000000-0000-0000-0000-000000000001',
            clock_epoch=1,
            source_frame=7,
        )
    )
    audio = [b'\x01' + bytes(319), SILENCE, SILENCE]
    if edge:
        # LEP1 folds the evidence claim into its frame after forwarding the text barrier.
        header = struct.pack('<4sBBIHI', b'LEP1', 1, 0, 0, 3, 16000)
        entries = b''.join(
            struct.pack('<qHIH', (START + 45) * 10**9 + i * 10**7, 320, 320, len(claim) if i == 1 else 0)
            for i in range(3)
        )
        batch = header + entries + b''.join(audio) + claim.encode() + b''.join(audio)
        events = [(30, IDLE), (45, batch)]
    else:
        events = [(1, audio[0]), (1, claim), (1, IDLE), (1.01, SILENCE), (1.02, SILENCE)]
    groups = await stream.run(events)
    assert host.state.idle_heartbeat_mode == 'text'
    assert groups == [0.03]
    assert host.state.close_code == 1000
    calls = host.receiver.raw_archive.append.await_args_list
    assert [c.args[0] for c in calls] == audio
    assert calls[1].kwargs['source_frame']['source_frame'] == 7
    assert calls[2].kwargs['source_frame'] is None
    assert host.state.source_position_map.runs[0]['decoded_sample_start'] == 160
    assert host.state.capture_timeline.next_sample == 480
    assert host.conversations.note_audio_activity.call_count == 3


async def test_real_gaps_at_heartbeat_cadence_and_owner_boundaries_still_charge(stream):
    host = stream.host

    def rollover():
        host.state.current_conversation_id = 'second'
        return IDLE

    groups = await stream.run([(30, SILENCE), (45, SILENCE), (45, rollover), (45.01, SILENCE)])
    assert groups == [0.01] * 3
    assert [parts[0][0]['target_conversation_id'] for _, parts in stream.sealed] == ['first', 'first', 'second']
    assert [call.args[1] for call in host.receiver.raw_archive.append.await_args_list] == ['first', 'first', 'second']
    assert live.live_cap_capacity.release.call_args.args[0].used == 3


async def test_quota_still_closes_on_real_capture(stream, monkeypatch):
    acquire = Mock(side_effect=live.StorageQuotaExceeded('synthetic'))
    monkeypatch.setattr(live.live_cap_capacity, 'acquire', acquire)
    assert await stream.run([(30, IDLE), (45, SILENCE)]) == []
    acquire.assert_called_once()
    assert stream.host.state.close_code == 1011
    assert stream.host.receiver.raw_archive.append.await_args.args[0] == SILENCE
