# LIFECYCLE: permanent
"""A display stream that is closed while it reopens does not end the recording it belongs to.

The receive loop waits for an idle-closed display stream to reopen. The stream's own once-a-second check
can close it during that wait, which cancels the reopen. These tests run the real receive loop, the real
check and the real idle socket; only storage and the provider's transport are replaced.
"""

import asyncio
import json
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis import FakeAsyncRedis

from fastapi import WebSocketException

from config import reliability_experiments
from routers import transcribe
from routers.listen import live_words
from routers.listen import receiver as receiver_module
from routers.listen import watched_stream as module
from routers.listen.receiver import ListenReceiver
from tests.unit.test_listen_preview_batch_custody import receiving
from utils.listen_pusher_session import ListenPusherSession, ListenPusherSessionConfig, ListenPusherSessionDeps
from utils.stt.soniox_idle import IdleSonioxSocket

FIRST, SECOND = b'\x01\x00' * 160, b'\x02\x00' * 160
VISIBLE = {'foreground': True, 'transcript_visible': True}


def transport():
    return SimpleNamespace(
        recovery_enabled=False,
        is_connection_dead=False,
        death_reason=None,
        typed_death_reason=None,
        send=Mock(return_value=True),
        finish=Mock(),
        finalize=Mock(),
        drain_and_close=AsyncMock(),
        set_wire_ledger=Mock(),
    )


class Session:
    """A batch-only phone session whose page is open and whose display stream has gone idle."""

    def __init__(self, monkeypatch):
        monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
        self.reopening = asyncio.Event()
        self.reopened = asyncio.Event()
        self.successor = transport()

        async def connect(callback):
            self.reopening.set()
            await self.reopened.wait()
            return self.successor

        self.socket = IdleSonioxSocket(transport(), connect, Mock(), 16000, 20)
        monkeypatch.setattr(module, 'process_audio_soniox', AsyncMock(return_value=self.socket))
        self.receiver: ListenReceiver = receiving(FIRST)
        host = self.host = self.receiver.host
        self.messages: asyncio.Queue = asyncio.Queue()
        host.request.websocket.receive = self.messages.get
        host.request.websocket.send_json = AsyncMock()
        host.request.websocket.headers = {'x-app-platform': 'ios', 'x-device-id-hash': 'phone'}
        host.private_cloud_sync_enabled = True
        monkeypatch.setattr(live_words, 'get_async_redis_client', AsyncMock(return_value=FakeAsyncRedis()))
        monkeypatch.setattr(module, 'live_words_uses_omi_recognizer', lambda uid: True)
        host.server_batch_only = True
        host.batch_record_capture = {'record_lane_owner': 'batch_live_v1', 'server_batch_only': True}
        host.local_preview_batch = False
        host.stt_language = 'en'
        self.receiver.speech_clock = Mock()
        host.transcripts = None
        host.spawn = lambda coro, **kwargs: asyncio.create_task(coro)
        host.wait = self.tick
        host.task_supervisor = SimpleNamespace(create_lifetime_task=self.keep)
        self.archived: list[bytes] = []

        async def append(data, *args, **kwargs):
            self.archived.append(data)

        self.receiver.raw_archive = SimpleNamespace(append=append, leave=AsyncMock(), hand_over=Mock())

    def keep(self, coro, **kwargs):
        self.check = asyncio.create_task(coro)

    async def tick(self, seconds):
        await asyncio.sleep(0.005)
        return False

    async def open(self):
        module.attach_watched_stream(self.receiver)
        self.watched = self.receiver.watched_stream
        module.observe_client_state(self.receiver, VISIBLE)
        await self.watched.opening
        assert self.watched.socket is self.socket

    async def reopen(self):
        await self.open()
        self.socket._idle_since = 1.0  # The provider connection was closed during a quiet stretch.
        self.receive = asyncio.create_task(self.receiver.receive_data())
        self.messages.put_nowait({'bytes': FIRST})
        await asyncio.wait_for(self.reopening.wait(), timeout=2)

    async def start(self):
        await self.reopen()
        self.messages.put_nowait({'bytes': SECOND})
        self.messages.put_nowait({'type': 'websocket.disconnect', 'code': 1000})

    async def finish(self):
        self.host.state.active = False
        self.reopened.set()
        for task in (self.receive, self.check):
            task.cancel()
        await asyncio.gather(self.receive, self.check, return_exceptions=True)


@pytest.fixture
async def session(monkeypatch):
    built = Session(monkeypatch)
    await built.start()
    yield built
    await built.finish()


async def test_a_reopen_that_succeeds_archives_both_frames(session):
    session.reopened.set()
    await asyncio.wait_for(session.receive, timeout=2)
    assert session.archived == [FIRST, SECOND]
    assert [call.args[0] for call in session.successor.send.call_args_list] == [FIRST, SECOND]


@pytest.mark.parametrize('reason', ['page_report_expired', 'switch_off'])
async def test_a_stream_closed_while_it_reopens_does_not_end_the_recording(session, monkeypatch, reason):
    if reason == 'page_report_expired':
        session.watched.reported_at -= module.STALE_REPORT_SECONDS + 1
    else:
        monkeypatch.delenv(reliability_experiments.ENV)
    await asyncio.wait_for(session.receive, timeout=2)  # Ends on the phone's own close, not on a cancellation.
    assert session.archived == [FIRST, SECOND]
    assert session.host.state.close_code == 1000
    session.successor.send.assert_not_called()
    assert session.watched.failures == 1  # The cancelled send is not counted as delivered.


async def test_ending_the_receiver_while_the_stream_reopens_still_ends_it(session):
    session.receive.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(session.receive, timeout=2)
    assert session.archived == [FIRST]
    assert session.host.state.active is False


async def test_ending_the_receiver_wins_over_a_stream_closed_in_the_same_moment(session):
    session.watched.close()
    session.receive.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(session.receive, timeout=2)
    assert session.archived == [FIRST]


@pytest.mark.parametrize('reason', ['page_report_expired', 'account_blocked'])
async def test_a_session_that_ends_while_the_stream_is_closing_still_closes_the_connection(monkeypatch, reason):
    """Closing waits for the provider's writer to stop. The session can cancel the check during that wait."""
    session = Session(monkeypatch)
    blocked = session.host.request.owner_persistence_blocked = asyncio.Event()
    await session.open()

    async def write():
        try:
            await asyncio.Event().wait()
        finally:
            session.check.cancel()

    provider = session.socket._transport
    provider._send_task = asyncio.create_task(write())
    provider._ws = SimpleNamespace(close=AsyncMock())
    await asyncio.sleep(0)
    if reason == 'account_blocked':
        blocked.set()
    else:
        session.watched.reported_at -= module.STALE_REPORT_SECONDS + 1
    await asyncio.wait_for(asyncio.gather(session.check, return_exceptions=True), timeout=5)
    assert session.check.cancelled()
    provider._ws.close.assert_awaited_once()
    assert session.watched.retired == []


async def test_streams_are_closed_one_at_a_time_and_an_interrupted_one_again(monkeypatch):
    monkeypatch.setattr(module, 'WatchedSlot', Mock())
    watched = module.WatchedStream(Mock())
    entered, calls = asyncio.Event(), []

    async def abort(socket, timeout):
        calls.append(socket)
        if len(calls) == 1:
            entered.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(module, 'abort_replay_socket', abort)
    watched.retired.append('first')
    interrupted = asyncio.create_task(watched.drain())
    await asyncio.wait_for(entered.wait(), timeout=2)
    watched.retired.append('second')
    waiting = asyncio.create_task(watched.drain())
    await asyncio.sleep(0.01)
    assert calls == ['first']
    interrupted.cancel()
    await asyncio.wait_for(asyncio.gather(interrupted, waiting, return_exceptions=True), timeout=2)
    assert interrupted.cancelled() and not watched.retired
    assert sorted(calls) == ['first', 'first', 'second']


class Relay:
    """The real session relay in front of a pusher socket that keeps what it gets."""

    def __init__(self, session):
        sent = self.sent = []

        async def send(data):
            sent.append(bytes(data))

        self.session = ListenPusherSession(
            ListenPusherSessionConfig('synthetic-owner', 'synthetic', 16000, False, 'en', True, 256, 2**20, 10, 10),
            ListenPusherSessionDeps(
                lambda: 'synthetic-conversation',
                lambda: True,
                asyncio.Event(),
                dict,
                lambda _: None,
                AsyncMock(),
            ),
        )
        self.session.pusher_ws, self.session.pusher_connected = SimpleNamespace(send=send), True
        session.host.audio_bytes_send = self.session.audio_bytes_send

    async def pcm(self):
        await self.session._audio_bytes_flush()
        return b''.join(data[12:] for data in self.sent if data[0] == 101)


@pytest.mark.parametrize('timeline', [True, False])
@pytest.mark.parametrize('page_report_expired', [True, False])
@pytest.mark.parametrize('code, recording_goes_on', [(4005, False), (1013, True)])
async def test_a_refused_account_passes_nothing_on_while_the_phone_has_not_closed_yet(
    monkeypatch, timeline, page_report_expired, code, recording_goes_on
):
    """1013: the check is unavailable. That is no refusal, and the sound that still arrives is kept."""
    session = Session(monkeypatch)
    relay = Relay(session)
    request, recheck = session.host.request, asyncio.Event()
    request.owner_persistence_blocked, request.owner_access_refused = asyncio.Event(), asyncio.Event()
    session.receiver.capture_timeline_v2 = session.receiver.capture_timeline_spans = False
    closing, phone_answers = asyncio.Event(), asyncio.Event()
    if not timeline:
        session.receiver.capture_timeline = None
        session.host.state.audio_ring_buffer = None

    async def close(**_):
        closing.set()
        await phone_answers.wait()
        session.messages.put_nowait({'type': 'websocket.disconnect', 'code': code})

    async def refuse(*_):
        raise WebSocketException(code=code)

    request.websocket.close = close
    monkeypatch.setattr(transcribe, '_wait_for_account_deletion_recheck', recheck.wait)
    monkeypatch.setattr(transcribe, 'run_blocking', refuse)
    await session.reopen()  # FIRST is archived and waits for the display stream.
    watcher = asyncio.create_task(transcribe._watch_account_deletion(request))
    if page_report_expired:
        session.watched.reported_at -= module.STALE_REPORT_SECONDS + 1
    recheck.set()
    await asyncio.wait_for(closing.wait(), timeout=2)
    for _ in range(20):
        session.messages.put_nowait({'bytes': SECOND})
    while not session.messages.empty() and not session.receive.done():
        await asyncio.sleep(0.005)
    assert not session.receive.done()
    phone_answers.set()
    await asyncio.wait_for(asyncio.gather(session.receive, watcher), timeout=2)
    assert session.host.state.close_code == code
    kept = [FIRST] + [SECOND] * 20
    assert session.archived == (kept if recording_goes_on else [FIRST])
    assert await relay.pcm() == (b''.join(kept) if recording_goes_on else b'')
    session.successor.send.assert_not_called()
    await session.finish()


async def test_a_frame_that_waited_for_its_conversation_is_not_archived_once_the_account_is_refused(monkeypatch):
    session = Session(monkeypatch)
    state, request = session.host.state, session.host.request
    request.owner_access_refused = asyncio.Event()

    async def successor(**_):
        state.current_conversation_id = 'synthetic-successor'
        request.owner_access_refused.set()

    session.receiver._end_checkpoint_owner = state.current_conversation_id = 'synthetic-ended'
    session.host.conversations = SimpleNamespace(create_new_in_progress_conversation=successor)
    session.messages.put_nowait({'bytes': FIRST})
    session.messages.put_nowait({'type': 'websocket.disconnect', 'code': 4005})
    await asyncio.wait_for(session.receiver.receive_data(), timeout=2)
    assert state.current_conversation_id == 'synthetic-successor'
    assert session.archived == []


@pytest.mark.parametrize('timeline', [True, False])
@pytest.mark.parametrize('waits_for', ['archive', 'recogniser'])
async def test_a_frame_that_waited_is_not_passed_on_once_the_account_is_refused(monkeypatch, timeline, waits_for):
    session = Session(monkeypatch)
    relay = Relay(session)
    refused = session.host.request.owner_access_refused = asyncio.Event()
    session.receiver.capture_timeline_v2 = session.receiver.capture_timeline_spans = False
    session.host.state.audio_ring_buffer = None
    if not timeline:
        session.receiver.capture_timeline = None

    async def wait(*_, **__):
        refused.set()

    if waits_for == 'archive':
        session.host.use_custom_stt = True  # The phone transcribes: no recogniser is asked in between.
        session.receiver.raw_archive.append = wait
    else:
        monkeypatch.setattr(session.receiver, '_flush_stt_buffer', wait)
    session.messages.put_nowait({'bytes': FIRST})
    session.messages.put_nowait({'type': 'websocket.disconnect', 'code': 4005})
    await asyncio.wait_for(session.receiver.receive_data(), timeout=2)
    assert refused.is_set()
    assert await relay.pcm() == b''


@pytest.mark.parametrize('refuse', [True, False])
async def test_a_two_channel_frame_that_waited_is_not_mixed_once_the_account_is_refused(monkeypatch, refuse):
    session = Session(monkeypatch)
    relay = Relay(session)
    receiver, host = session.receiver, session.host
    refused = host.request.owner_access_refused = asyncio.Event()
    host.is_multi_channel = host.use_custom_stt = True
    receiver.channel_id_to_index = {1: 0, 2: 1}
    receiver.channel_mix_buffers = [bytearray(), bytearray()]
    receiver.multi_opus_decoders = [None, None]
    host.state.last_audio_received_time = 0.0

    async def wait(*_, **__):
        if refuse:
            refused.set()

    await receiver._handle_multi_channel_audio(b'\x01' + FIRST)
    assert await relay.pcm() == b''  # One channel alone is not mixed yet.
    receiver.raw_archive.append = wait
    await receiver._handle_multi_channel_audio(b'\x02' + SECOND)
    assert bool(await relay.pcm()) is not refuse


@pytest.mark.parametrize('refused_when', ['behind the reopen', 'while the phone is told', None])
async def test_no_photo_is_described_once_the_account_is_refused(monkeypatch, refused_when):
    session = Session(monkeypatch)
    refused = session.host.request.owner_access_refused = asyncio.Event()
    session.host.transcripts = SimpleNamespace(photo_buffer=[])
    limits = {'image_chunk_cleanup_interval': 60, 'image_chunk_ttl': 60, 'max_image_chunks': 2}
    session.host.limits = SimpleNamespace(**vars(session.host.limits), **limits)
    session.receiver.last_image_chunk_cleanup = 0.0
    session.receiver.image_chunks = OrderedDict()
    told, describe = asyncio.Event(), AsyncMock(return_value='synthetic')
    monkeypatch.setattr(receiver_module, 'describe_image', describe)

    async def tell(_event):
        told.set()
        if refused_when == 'while the phone is told':
            refused.set()

    session.host.asend_event = tell
    await session.reopen()
    photo = {'type': 'image_chunk', 'id': 'synthetic', 'index': 0, 'total': 1, 'data': 'c3ludGhldGlj'}
    session.messages.put_nowait({'text': json.dumps(photo)})
    session.messages.put_nowait({'type': 'websocket.disconnect', 'code': 1000})
    if refused_when == 'behind the reopen':
        refused.set()
    session.watched.reported_at -= module.STALE_REPORT_SECONDS + 1  # The recording goes on and reads the photo.
    await asyncio.wait_for(session.receive, timeout=2)
    await asyncio.sleep(0.01)
    assert told.is_set() is (refused_when != 'behind the reopen')
    assert describe.await_count == len(session.host.transcripts.photo_buffer) == (0 if refused_when else 1)
    await session.finish()
