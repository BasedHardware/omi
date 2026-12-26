# LIFECYCLE: permanent
"""A display stream that is closed while it reopens never ends the recording it belongs to.

The receive loop waits for an idle-closed display stream to reopen. The stream's own once-a-second check
can close it during that wait, which cancels the reopen. These tests run the real receive loop, the real
check and the real idle socket; only storage and the provider's transport are replaced.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import reliability_experiments
from routers.listen import watched_stream as module
from routers.listen.receiver import ListenReceiver
from tests.unit.test_listen_preview_batch_custody import receiving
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

    async def start(self):
        await self.open()
        self.socket._idle_since = 1.0  # The provider connection was closed during a quiet stretch.
        self.receive = asyncio.create_task(self.receiver.receive_data())
        self.messages.put_nowait({'bytes': FIRST})
        await asyncio.wait_for(self.reopening.wait(), timeout=2)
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
