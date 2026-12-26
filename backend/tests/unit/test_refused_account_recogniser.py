"""Once the account is refused, sound that was waiting starts no new send to a recogniser."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from routers.listen import legacy_recovery, receiver as receiver_module, watched_stream
from routers.listen.receiver import ListenReceiver
from tests.unit.test_watched_stream_reopen_cancel import FIRST, SECOND, VISIBLE, Session, transport
from utils.stt.resilient_stream import ResilientAudio
from utils.stt.soniox_idle import IdleSonioxSocket

pytestmark = pytest.mark.asyncio


def live(monkeypatch):
    """The ordinary lane: the server's recogniser hears each frame. Returns the session and what was handed over."""
    session = Session(monkeypatch)
    receiver, host = session.receiver, session.host
    host.request.owner_access_refused = asyncio.Event()
    host.server_batch_only = False
    host.batch_record_capture = None
    host.stt_service = SimpleNamespace(value='soniox')
    host.client_device_context = SimpleNamespace(platform='ios')
    host.state.fair_use_dg_budget_exhausted = host.state.fair_use_track_dg_usage = False
    host.state.audio_ring_buffer = None
    host.state.stt_terminal_failure = False
    host.state.dg_usage_ms_pending = 0
    receiver.capture_timeline_v2 = receiver.capture_timeline_spans = False
    receiver.cloud_live_suppressed = False
    receiver.recovery = None
    receiver.live_hold = None
    receiver.stt_socket = SimpleNamespace(is_connection_dead=False)
    monkeypatch.setattr(receiver_module, 'stt_buffer_flush_size', lambda _rate: 1)
    handed_over = []

    async def flush(*_args, buffer, **_kwargs):
        handed_over.append(bytes(buffer))
        buffer.clear()
        return True

    async def send(*_args, audio, **_kwargs):
        handed_over.append(audio)
        return True

    monkeypatch.setattr(receiver_module, 'flush_live_stt_buffer', flush)
    monkeypatch.setattr(receiver_module, 'send_live_stt_audio', send)
    return session, handed_over


def refusing(session, refuse, on_call=1):
    calls = iter(range(1, 100))

    async def wait(*_args, **_kwargs):
        if refuse and next(calls) == on_call:
            session.host.request.owner_access_refused.set()

    return wait


@pytest.mark.parametrize('timeline', [True, False])
@pytest.mark.parametrize('refuse', [True, False])
async def test_a_frame_waiting_for_the_archive_is_not_recognised(monkeypatch, timeline, refuse):
    session, handed_over = live(monkeypatch)
    if not timeline:
        session.receiver.capture_timeline = None
    session.receiver.raw_archive.append = refusing(session, refuse, on_call=2)
    for message in ({'bytes': FIRST}, {'bytes': SECOND}, {'type': 'websocket.disconnect', 'code': 1000}):
        session.messages.put_nowait(message)
    await asyncio.wait_for(session.receiver.receive_data(), timeout=2)
    assert b''.join(handed_over) == (FIRST if refuse else FIRST + SECOND)


@pytest.mark.parametrize('refuse', [True, False])
async def test_the_last_flush_sends_no_leftover_sound(monkeypatch, refuse):
    session, handed_over = live(monkeypatch)
    monkeypatch.setattr(receiver_module, 'stt_buffer_flush_size', lambda _rate: 10 * len(FIRST))
    receiver = session.receiver
    del receiver._teardown_body  # The real one does the last flush.
    receiver._replay_recovery_task = receiver._replay_delivery = receiver.vad_gate = None
    receiver._drain_stt_sockets = AsyncMock()
    receiver._emit_realtime_demand = receiver._record_cloud_live_saved_seconds = Mock()
    monkeypatch.setattr(receiver_module, 'emit_product_event', Mock())
    session.receiver.raw_archive.append = refusing(session, refuse, on_call=2)
    for message in ({'bytes': FIRST}, {'bytes': SECOND}, {'type': 'websocket.disconnect', 'code': 1000}):
        session.messages.put_nowait(message)
    await asyncio.wait_for(session.receiver.receive_data(), timeout=2)
    assert b''.join(handed_over) == (b'' if refuse else FIRST + SECOND)


@pytest.mark.parametrize('refuse', [True, False])
async def test_sound_is_not_sent_when_the_refusal_comes_while_the_stream_opens(monkeypatch, refuse):
    session, handed_over = live(monkeypatch)
    session.receiver.cloud_live_suppressed = True

    async def open_stream():
        await refusing(session, refuse)()
        return True

    session.receiver._open_deferred_stream = open_stream
    buffer = bytearray(FIRST)
    await session.receiver._flush_stt_buffer(buffer)
    assert handed_over == ([] if refuse else [FIRST])
    assert not buffer


async def test_no_stream_opens_for_a_refused_account(monkeypatch):
    session, handed_over = live(monkeypatch)
    session.receiver.cloud_live_suppressed = True
    session.receiver._open_deferred_stream = AsyncMock(return_value=True)
    session.host.request.owner_access_refused.set()
    buffer = bytearray(FIRST)
    await session.receiver._flush_stt_buffer(buffer, force=True)
    session.receiver._open_deferred_stream.assert_not_awaited()
    assert not buffer and not handed_over


@pytest.mark.parametrize('waits_for', ['archive', 'allowance'])
@pytest.mark.parametrize('refuse', [True, False])
async def test_a_two_channel_frame_that_waited_is_not_recognised(monkeypatch, waits_for, refuse):
    session, handed_over = live(monkeypatch)
    receiver, host = session.receiver, session.host
    host.is_multi_channel = True
    host.audio_bytes_send = None
    host.state.last_audio_received_time = 0.0
    receiver.channel_id_to_index = {1: 0, 2: 1}
    receiver.channel_mix_buffers = [bytearray(), bytearray()]
    receiver.multi_opus_decoders = [None, None]
    receiver.stt_sockets_multi = [receiver.stt_socket, receiver.stt_socket]
    await receiver._handle_multi_channel_audio(b'\x01' + FIRST)
    assert handed_over == [FIRST]
    if waits_for == 'archive':
        receiver.raw_archive.append = refusing(session, refuse)
    else:
        receiver.live_hold = SimpleNamespace(paused=True, flush=refusing(session, refuse), notice=AsyncMock())
    await receiver._handle_multi_channel_audio(b'\x02' + SECOND)
    assert handed_over == ([FIRST] if refuse else [FIRST, SECOND])


@pytest.mark.parametrize('recovery', [None, SimpleNamespace(client_has_left=lambda: False)])
@pytest.mark.parametrize('refuse', [True, False])
async def test_sound_is_not_sent_again_when_the_refusal_comes_while_a_replacement_is_dialed(
    monkeypatch, recovery, refuse
):
    session, _ = live(monkeypatch)
    session.receiver.recovery = recovery
    session.receiver._emit_stt_cap_live_held = AsyncMock()
    session.receiver._window_ring = lambda: None
    dial, tries = refusing(session, refuse), []

    async def flush(*_args, buffer, **_kwargs):
        tries.append(bytes(buffer))
        if len(tries) == 1:
            await dial()
            return False
        buffer.clear()
        return True

    monkeypatch.setattr(receiver_module, 'flush_live_stt_buffer', flush)
    buffer = bytearray(FIRST)
    await session.receiver._flush_stt_buffer(buffer)
    assert tries == ([FIRST] if refuse else [FIRST, FIRST])
    assert not buffer


@pytest.mark.parametrize('refuse', [True, False])
async def test_a_paused_recogniser_does_not_keep_the_sound_for_later(monkeypatch, refuse):
    session, handed_over = live(monkeypatch)
    session.receiver.cloud_live_suppressed = True
    dial, kept = refusing(session, refuse), []

    async def open_stream():
        await dial()
        return True

    def keep(buffer):
        kept.append(bytes(buffer))
        buffer.clear()
        return True

    session.receiver._open_deferred_stream = open_stream
    session.receiver.background_stt = SimpleNamespace(kick=Mock(), handle_paused_flush=keep)
    await session.receiver._flush_stt_buffer(bytearray(FIRST))
    assert kept == ([] if refuse else [FIRST])
    assert not handed_over


@pytest.mark.parametrize('refuse', [True, False])
async def test_a_replacement_gets_no_earlier_sound_of_a_refused_account(monkeypatch, refuse):
    session, _ = live(monkeypatch)
    receiver, host = session.receiver, session.host
    host.use_custom_stt = host.is_multi_channel = False
    host.stt_language = host.stt_model = 'en'
    ring = ResilientAudio(16000)
    ring.append(FIRST, 0)
    dial, sent = refusing(session, refuse), []

    def send(data, start_sample):
        sent.append(data)
        return True

    async def create(*_args, **_kwargs):
        await dial()
        return SimpleNamespace(send=send)

    receiver._stt_rebuild = (lambda: (None, None, None), 16000)
    receiver._create_stt_socket = create
    receiver._window_ring = lambda: ring
    receiver._telemetry_platform = lambda: 'ios'
    receiver._wrap_legacy_stt_socket = lambda raw, _epoch: raw
    for name in ('_settle_pending_live_failover_failure', '_record_selected_epoch', '_serving_provider'):
        setattr(receiver, name, Mock())
    receiver.stt_socket.finish = Mock()
    replacement = (SimpleNamespace(value='modulate'), 'en', 'modulate')
    monkeypatch.setattr(receiver_module, 'select_live_replacement', lambda *_args, **_kwargs: replacement)
    monkeypatch.setattr(receiver_module, 'fallback_socket_is_serving', AsyncMock(return_value=True))
    monkeypatch.setattr(receiver_module, 'record_live_connection', Mock())
    assert await legacy_recovery.rebuild_stt_socket_locked(receiver)
    assert sent == ([] if refuse else [FIRST])


@pytest.mark.parametrize('blocked', [None, 'refused', 'unavailable'])
@pytest.mark.parametrize('when', ['before the dial', 'during the dial'])
async def test_a_display_stream_that_reopens_sends_none_of_the_sound_that_waited(monkeypatch, blocked, when):
    session = Session(monkeypatch)
    request = session.host.request
    request.owner_persistence_blocked, request.owner_access_refused = asyncio.Event(), asyncio.Event()

    def block():
        if blocked:
            request.owner_persistence_blocked.set()
        if blocked == 'refused':
            request.owner_access_refused.set()

    watched_stream.attach_watched_stream(session.receiver)
    session.watched = session.receiver.watched_stream
    for _ in range(2):  # The last seconds before the page opened.
        await session.receiver._flush_stt_buffer(bytearray(SECOND))
    watched_stream.observe_client_state(session.receiver, VISIBLE)
    await session.watched.opening
    old, draining = session.socket._transport, asyncio.Event()
    session.socket._idle_since = 1.0
    if when == 'before the dial':
        session.socket._close_task = asyncio.create_task(draining.wait())
    sending = asyncio.create_task(session.receiver._flush_stt_buffer(bytearray(FIRST)))
    if when == 'during the dial':
        await asyncio.wait_for(session.reopening.wait(), 2)
    else:
        await asyncio.sleep(0.01)
    block()
    draining.set()
    session.reopened.set()
    await asyncio.wait_for(sending, 2)
    assert [call.args[0] for call in session.successor.send.call_args_list] == (
        [] if blocked else [SECOND, SECOND, FIRST]
    )
    assert not old.send.called and session.reopening.is_set() is (when == 'during the dial' or not blocked)
    if blocked:
        assert session.watched.socket is None and not session.watched.pending
    session.check.cancel()
    await asyncio.gather(session.check, return_exceptions=True)


@pytest.mark.parametrize('refuse', [None, 'before the dial', 'during the dial'])
async def test_the_ordinary_recogniser_that_reopens_sends_none_of_the_sound_that_waited(monkeypatch, refuse):
    session, _ = live(monkeypatch)
    host = session.host
    host.use_custom_stt = True  # Leaves out the plan, which this does not need.
    receiver = ListenReceiver(host, [], {})
    successor, dials = transport(), []

    async def connect(_callback):
        dials.append(1)
        if refuse:
            host.request.owner_access_refused.set()
        return successor

    socket = IdleSonioxSocket(transport(), connect, Mock(), 16000, 20, idle_budget=receiver.soniox_idle_budget)
    socket._idle_since = 1.0
    assert socket.send(FIRST)
    if refuse == 'before the dial':
        host.request.owner_access_refused.set()
    assert await socket.complete_send() is (refuse is None)
    assert len(dials) == (0 if refuse == 'before the dial' else 1)
    assert successor.send.called is (refuse is None)
    if refuse:
        assert socket.is_connection_dead and socket.take_unsent_audio() == b''
    socket.finish()
