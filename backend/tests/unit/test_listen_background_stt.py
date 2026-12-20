"""Exercise background socket transitions and the receiver's archive and relay outputs."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from prometheus_client import REGISTRY

from config import listen_background_stt
from database import record_pause_custody as custody
from routers.listen import receiver as receiver_module
from routers.listen.contracts import ListenSessionState
from routers.listen.receiver import ListenReceiver
from utils.other import audio_outbox_metrics
from utils.pusher_protocol import AudioBackpressure
from utils.stt import live_session
from utils.stt.live_session import LiveLegSocket
from utils.stt.replay_delivery import raw_transport
from utils.stt import streaming
from utils.stt.streaming import STTService

REAL_SUBMIT = custody._submit
FLAG = 'LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT'
BACKGROUND = (False, False)
FOREGROUND = (True, False)
VISIBLE = (False, True)
RECORDING = 'synthetic-recording'


class ProviderSocket:
    is_connection_dead = False

    def __init__(self):
        self.audio = []
        self.closed = 0

    def send(self, audio, **_kwargs):
        self.audio.append(audio)
        return True

    def finish(self):
        self.closed += 1

    async def drain_and_close(self):
        self.finish()


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture
def make_receiver(monkeypatch):
    monkeypatch.setattr(custody, '_submit', Mock())
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv('AUDIO_ARCHIVE_READ_ENABLED', 'true')
    monkeypatch.setattr(receiver_module, 'session_recovery_enabled', lambda _: False)
    monkeypatch.setattr(receiver_module, 'stt_cap_dispatch_configured', lambda: False)
    monkeypatch.setattr(receiver_module, 'should_initialize_vad_gate', lambda **_: False)
    monkeypatch.setattr(receiver_module, 'managed_chain_enabled', lambda _: False)
    monkeypatch.setattr(receiver_module, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    monkeypatch.setattr(receiver_module, 'record_live_connection', Mock())
    monkeypatch.setattr(receiver_module, 'emit_product_event', Mock())

    def make(percent='100'):
        if percent is not None:
            monkeypatch.setenv(FLAG, percent)
        state = ListenSessionState(current_conversation_id=RECORDING)
        request = SimpleNamespace(
            uid='synthetic-owner', websocket=SimpleNamespace(), sample_rate=16000, codec='pcm16', vad_gate_override=None
        )
        tasks = []

        def spawn(coro, *, name):
            task = asyncio.create_task(coro, name=name)
            tasks.append(task)
            return task

        host = SimpleNamespace(
            state=state,
            request=request,
            session_id='synthetic-session',
            stt_service=STTService.soniox,
            stt_language='en',
            stt_model='soniox',
            is_multi_channel=False,
            use_custom_stt=False,
            private_cloud_sync_enabled=True,
            audio_bytes_send=Mock(),
            onboarding_handler=None,
            transcripts=SimpleNamespace(enqueue=Mock()),
            client_device_context=SimpleNamespace(platform='ios'),
            limits=SimpleNamespace(ws_receive_timeout=1),
            spawn=spawn,
        )
        receiver = ListenReceiver(host, [], {})
        receiver.stt_socket = ProviderSocket()
        receiver.raw_archive.append = AsyncMock()
        receiver.raw_archive.close = AsyncMock()
        receiver.raw_archive.durable = True
        receiver._create_stt_socket = AsyncMock(side_effect=lambda *_args, **_kwargs: ProviderSocket())
        if receiver.background_stt:
            receiver.background_stt.note_coverage(
                RECORDING,
                {
                    'status': 'in_progress',
                    'private_cloud_sync_enabled': True,
                    'record_lane_owner': 'batch_live_v1',
                    'has_content': True,
                    'audio_files': [{'id': 'committed-audio'}],
                },
            )
        return receiver, tasks

    return make


def state_message(state):
    return json.dumps({'type': 'client_state', 'foreground': state[0], 'transcript_visible': state[1]})


async def report(receiver, state):
    await receiver._handle_text(state_message(state))


async def settle(receiver):
    task = receiver.background_stt.task
    if task is not None:
        await asyncio.wait_for(asyncio.shield(task), timeout=3)


@pytest.mark.anyio
@pytest.mark.parametrize('percent', [None, '0', 'nan', '101'])
async def test_default_and_invalid_flag_keep_the_background_stream(make_receiver, percent):
    receiver, tasks = make_receiver(percent)
    live = receiver.stt_socket
    await report(receiver, BACKGROUND)
    assert receiver.host.state.realtime_demand.in_background
    assert receiver.background_stt is None
    assert receiver.stt_socket is live and not live.closed
    assert not tasks


@pytest.mark.anyio
@pytest.mark.parametrize('state', [None, FOREGROUND, VISIBLE])
async def test_unreported_foreground_and_visible_keep_the_stream(make_receiver, state):
    receiver, tasks = make_receiver()
    live = receiver.stt_socket
    if state is not None:
        await report(receiver, state)
    assert receiver.stt_socket is live and not live.closed
    assert not tasks


@pytest.mark.anyio
async def test_background_requires_existing_batch_and_audio_evidence(make_receiver):
    receiver, tasks = make_receiver()
    live = receiver.stt_socket
    receiver.background_stt.note_coverage(RECORDING, {'status': 'in_progress', 'record_lane_owner': 'batch_live_v1'})
    await report(receiver, BACKGROUND)
    assert receiver.stt_socket is live and not live.closed
    assert not tasks


@pytest.mark.anyio
@pytest.mark.parametrize('resume_state', [FOREGROUND, VISIBLE])
async def test_background_closes_and_captures_background_audio_until_resume(make_receiver, resume_state):
    receiver, tasks = make_receiver()
    original = receiver.stt_socket
    resumed = ProviderSocket()
    receiver._create_stt_socket.return_value = resumed
    receiver._create_stt_socket.side_effect = None
    background = b'\x01\x00' * 4000
    foreground = b'\x02\x00' * 4000
    closes = REGISTRY.get_sample_value('omi_listen_background_stt_socket_closes_total')
    suppressed = REGISTRY.get_sample_value('omi_listen_background_stt_redials_suppressed_total')
    resumed_labels = {'reason': 'foreground', 'outcome': 'opened'}
    resumes = REGISTRY.get_sample_value('omi_listen_background_stt_resumes_total', resumed_labels)

    async def frames():
        yield {'text': state_message(BACKGROUND)}
        await settle(receiver)
        assert original.closed == 1 and receiver.stt_socket is None
        assert await receiver._failover_stt_socket()
        assert await receiver.initialize_stt()
        receiver._create_stt_socket.assert_not_awaited()
        yield {'bytes': background}
        yield {'text': state_message(resume_state)}
        await settle(receiver)
        assert receiver.stt_socket is not None
        yield {'bytes': foreground}
        callback = receiver._create_stt_socket.await_args.kwargs['modulate_callback']
        callback([{'start': 0.0, 'end': 0.1, 'text': 'synthetic word', 'speaker': 'SPEAKER_00'}])
        yield {'type': 'websocket.disconnect', 'code': 1000}

    source = frames()
    receiver.host.request.websocket.receive = lambda: anext(source)
    await receiver.receive_data()

    assert original.audio == []
    assert resumed.audio == [foreground]
    segments = receiver.host.transcripts.enqueue.call_args.args[0]
    assert segments[0]['start'] == pytest.approx(len(background) / (2 * 16000))
    assert [call.args[0] for call in receiver.raw_archive.append.await_args_list] == [background, foreground]
    assert [call.args[0] for call in receiver.host.audio_bytes_send.call_args_list] == [background, foreground]
    receiver._create_stt_socket.assert_awaited_once()
    assert REGISTRY.get_sample_value('omi_listen_background_stt_socket_closes_total') == closes + 1
    assert REGISTRY.get_sample_value('omi_listen_background_stt_redials_suppressed_total') == suppressed + 2
    assert REGISTRY.get_sample_value('omi_listen_background_stt_resumes_total', resumed_labels) == resumes + 1
    assert all(task.done() for task in tasks)


@pytest.mark.anyio
async def test_background_during_inflight_resume_discards_candidate(make_receiver):
    receiver, tasks = make_receiver()
    candidate, replacement = ProviderSocket(), ProviderSocket()
    release = asyncio.Event()
    dialing = asyncio.Event()

    async def dial(*args, **kwargs):
        if not dialing.is_set():
            dialing.set()
            await release.wait()
            return candidate
        return replacement

    receiver._create_stt_socket.side_effect = dial
    await report(receiver, BACKGROUND)
    await settle(receiver)
    await report(receiver, FOREGROUND)
    await asyncio.wait_for(dialing.wait(), timeout=1)
    await report(receiver, BACKGROUND)
    await report(receiver, BACKGROUND)
    release.set()
    await settle(receiver)
    assert candidate.closed == 1
    assert receiver.stt_socket is None and receiver.background_stt.paused
    await report(receiver, VISIBLE)
    await settle(receiver)
    assert raw_transport(receiver.stt_socket) is replacement
    assert receiver._create_stt_socket.await_count == 2
    assert all(task.done() for task in tasks)


@pytest.mark.anyio
async def test_rotation_restores_live_until_successor_is_covered(make_receiver):
    receiver, _ = make_receiver()
    await report(receiver, BACKGROUND)
    await settle(receiver)
    receiver.host.state.current_conversation_id = 'successor'
    audio = bytearray(b'\x01\x00' * 4000)
    await receiver._flush_stt_buffer(audio)
    await settle(receiver)
    assert receiver.stt_socket is not None
    await receiver._flush_stt_buffer(audio, force=True)
    assert receiver.stt_socket.audio


def test_stable_uid_cohort_and_zero_rollback(monkeypatch):
    monkeypatch.setenv(FLAG, '5')
    owners = [f'test-owner-{index}' for index in range(1000)]
    five = {owner for owner in owners if listen_background_stt.selected(owner)}
    monkeypatch.setenv(FLAG, '25')
    twenty_five = {owner for owner in owners if listen_background_stt.selected(owner)}
    assert five and five < twenty_five
    monkeypatch.setenv(FLAG, '0')
    assert not any(listen_background_stt.selected(owner) for owner in owners)


@pytest.mark.anyio
async def test_resume_cancellation_closes_legacy_candidate_in_serving_check(monkeypatch):
    entered = asyncio.Event()
    candidate = ProviderSocket()

    async def probe(_provider, _socket):
        entered.set()
        await asyncio.Event().wait()

    circuit = Mock()
    circuit.state = 'closed'
    monkeypatch.setattr(streaming, '_primary_is_serving', probe)
    monkeypatch.setattr(streaming, '_circuit_for_primary', lambda _provider: circuit)
    dial = asyncio.create_task(
        streaming.connect_stt_socket_with_fallback(
            primary_service=STTService.modulate,
            connect_primary=AsyncMock(return_value=candidate),
            use_config=False,
            close_on_cancel=True,
        )
    )
    await asyncio.wait_for(entered.wait(), timeout=1)
    dial.cancel()
    with pytest.raises(asyncio.CancelledError):
        await dial
    assert candidate.closed == 1
    circuit.release_probe.assert_called_once()


def test_exported_background_metrics_are_declared_for_gmp():
    inventory = json.loads(
        (Path(__file__).resolve().parents[2] / 'charts/monitoring/metric-inventory.prod.json').read_text()
    )
    declared = {name for name in inventory['declared_metrics'] if name.startswith('omi_listen_background_stt_')}
    exported = {
        sample.name
        for metric in REGISTRY.collect()
        for sample in metric.samples
        if sample.name.startswith('omi_listen_background_stt_') and not sample.name.endswith('_created')
    }
    assert exported == declared and len(declared) == 12


def test_managed_pause_does_not_record_provider_no_text(make_receiver, monkeypatch):
    receiver, _ = make_receiver()
    receiver.background_stt.paused = True
    health = Mock()
    monkeypatch.setattr(live_session, 'health', health)
    leg = object.__new__(LiveLegSocket)
    leg.session = SimpleNamespace(receiver=receiver)
    leg._transcript_outcome = None
    leg._first_speech_at = 1.0
    leg._speech_ms_for_health = 1000
    leg._rescue_timer = None
    leg._routing_active = True
    leg._health_close = Mock()
    leg._release_open_gauge = Mock()
    leg.raw = ProviderSocket()
    leg._finish_transport()
    health.record.assert_not_called()
    leg._health_close.assert_called_once()
    assert leg.raw.closed == 1


@pytest.mark.anyio
@pytest.mark.parametrize('legacy', [False, True])
async def test_mid_flush_pause_overlap_never_terminates_session(make_receiver, monkeypatch, legacy):
    from routers.listen import receiver as receiver_mod
    from utils.stt.recovery_state import LiveRecoveryController

    receiver, _ = make_receiver()
    receiver.recovery = None if legacy else LiveRecoveryController(receiver.host)
    buf = bytearray(b'\x01\x00' * 4000)
    receiver._stt_buffer_start_sample = 0
    calls = 0

    async def overlap_flush(websocket, state, *, stt_socket, buffer, **kwargs):
        nonlocal calls
        calls += 1
        assert stt_socket is not None, 'retry must not invoke flush_live_stt_buffer with stt_socket=None after pause'
        # Simulate pause() winning the race while send_live_stt_audio is suspended.
        receiver.host.state.realtime_demand.observe({'foreground': False, 'transcript_visible': False})
        await receiver.background_stt.pause()
        return False

    monkeypatch.setattr(receiver_mod, 'flush_live_stt_buffer', overlap_flush)
    await receiver._flush_stt_buffer(buf, force=True)

    assert calls == 1
    assert receiver.background_stt.paused is True
    assert receiver.stt_socket is None
    assert receiver.host.state.stt_terminal_failure is False
    assert len(buf) == 0


@pytest.mark.anyio
async def test_cancelled_deepgram_dial_closes_late_connection(monkeypatch):
    import threading
    from utils.stt import streaming

    entered = threading.Event()
    release = threading.Event()

    class LateDeepgramSocket:
        def __init__(self):
            self.finished = 0

        def finish(self):
            self.finished += 1

    late_socket = LateDeepgramSocket()

    def slow_connect(*args, **kwargs):
        entered.set()
        release.wait(timeout=5)
        return late_socket

    monkeypatch.setattr(streaming, 'connect_to_deepgram', slow_connect)
    task = asyncio.create_task(
        streaming.connect_to_deepgram_with_backoff(
            lambda *a: None, lambda *a: None, 'en', 16000, 1, 'nova-3', retries=1
        )
    )
    assert await asyncio.to_thread(entered.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    for _ in range(50):
        if late_socket.finished:
            break
        await asyncio.sleep(0.02)
    assert late_socket.finished == 1


@pytest.mark.anyio
async def test_ramp_risk_requires_real_exposure_and_survives_resume(make_receiver, monkeypatch):
    fleet, exposed = Mock(), Mock()
    monkeypatch.setattr(audio_outbox_metrics.LAST_RISK, 'set', fleet)
    monkeypatch.setattr(audio_outbox_metrics.BACKGROUND_STT_LAST_RISK, 'set', exposed)
    for percent in ('0', '100'):
        control, _ = make_receiver(percent)
        control.raw_archive._disable('upload_failed')
    assert fleet.called
    exposed.assert_not_called()

    receiver, _ = make_receiver()
    await report(receiver, BACKGROUND)
    await settle(receiver)
    assert receiver.background_stt.paused
    await report(receiver, FOREGROUND)
    await settle(receiver)
    assert not receiver.background_stt.paused
    # The upload dispatched while paused can fail after foreground returns.
    receiver.raw_archive._write = AsyncMock(side_effect=RuntimeError('synthetic'))
    with pytest.raises(RuntimeError):
        await receiver.raw_archive._commit(object(), 0)
    exposed.assert_called_once()
    assert exposed.call_args.args[0] > 0
    other, _ = make_receiver()
    other.raw_archive._disable('upload_failed')
    exposed.assert_called_once()


@pytest.mark.anyio
async def test_relay_backpressure_while_paused_trips_ramp_guard(make_receiver, monkeypatch):
    exposed = Mock()
    monkeypatch.setattr(audio_outbox_metrics.BACKGROUND_STT_LAST_RISK, 'set', exposed)
    receiver, _ = make_receiver()
    await report(receiver, BACKGROUND)
    await settle(receiver)
    receiver.host.request.websocket.receive = AsyncMock(
        side_effect=[{'bytes': b'\x01\x00' * 4000}, {'type': 'websocket.disconnect', 'code': 1000}]
    )

    def raise_pressure(*_args, **_kwargs):
        raise AudioBackpressure('listen_budget')

    receiver.host.audio_bytes_send.side_effect = raise_pressure
    await receiver.receive_data()
    exposed.assert_called_once()


@pytest.mark.anyio
async def test_admission_counts_selected_sessions_once_without_weakening_coverage(make_receiver):
    def counts():
        return [
            REGISTRY.get_sample_value('omi_listen_background_stt_sessions_total', {'stage': stage})
            for stage in ('selected', 'background', 'batch_owner', 'covered', 'eligible')
        ]

    before = counts()
    make_receiver('0')
    assert counts() == before
    receiver, _ = make_receiver()
    # The fixture supplies one covered row before this incomplete replacement.
    for _ in range(2):
        receiver.background_stt.note_coverage(RECORDING, {'record_lane_owner': 'batch_live_v1'})
        await report(receiver, BACKGROUND)
    assert [a - b for a, b in zip(counts(), before)] == [1, 1, 1, 1, 0]
    assert not receiver.background_stt.paused


@pytest.mark.anyio
async def test_pause_freezes_binding_and_resumes_without_waiting_for_exposure(make_receiver, monkeypatch):
    from concurrent.futures import Future
    from utils import executors

    future = Future()
    submit = Mock(return_value=future)
    monkeypatch.setattr(executors, 'submit_with_context', submit)
    # Use the real dispatcher without performing any cloud I/O.
    monkeypatch.setattr(custody, '_submit', REAL_SUBMIT)
    receiver, _ = make_receiver()
    assert not submit.called
    await report(receiver, BACKGROUND)
    await settle(receiver)
    assert receiver.stt_socket is None
    assert submit.call_args.args[2:] == ('synthetic-owner', RECORDING)
    await report(receiver, FOREGROUND)
    await settle(receiver)
    assert receiver.stt_socket and not future.done()
    await report(receiver, BACKGROUND)
    await settle(receiver)
    assert submit.call_count == 1
    assert future.cancel()
    receiver.host.state.current_conversation_id = 'successor'
    await report(receiver, FOREGROUND)
    await settle(receiver)
    assert receiver.stt_socket and submit.call_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize('failure', [TimeoutError(), asyncio.CancelledError()])
async def test_custody_failure_never_prevents_close_or_resume(make_receiver, monkeypatch, failure):
    from utils import executors

    monkeypatch.setattr(custody, '_submit', REAL_SUBMIT)
    monkeypatch.setattr(executors, 'submit_with_context', Mock(side_effect=failure))
    receiver, _ = make_receiver()
    original = receiver.stt_socket
    await report(receiver, BACKGROUND)
    await settle(receiver)
    assert original.closed == 1
    await report(receiver, FOREGROUND)
    await settle(receiver)
    assert receiver.stt_socket is not None
