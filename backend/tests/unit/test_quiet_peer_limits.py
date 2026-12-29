"""Closing speech suppliers that went silent, and waiting for peers that are only slow.

The silent peer is a real local TCP server that completes the WebSocket upgrade and then never reads again.
Slow peers run on a loop that skips idle time, so they take their full time without the test waiting for it.
"""

import asyncio
import base64
import contextlib
import hashlib
import selectors
import socket
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import websockets.legacy.client as websockets
from websockets.exceptions import ConnectionClosedError
from google.api_core import exceptions, gapic_v1, retry as retries
from starlette.websockets import WebSocketState

from database import conversation_merge_jobs
from routers.listen import runtime as runtime_module
from routers.listen.contracts import ListenRequest
from routers.listen.persistence import ListenPersistence
from tests.unit import test_managed_spend_ledger as relay_harness
from tests.unit.test_listen_runtime_regressions import _deletion_teardown_runtime
from tests.unit.utils.test_listen_pusher_session import frame_type, make_session
from utils.stt import socket as stt_socket
from utils.stt import soniox, streaming

LIMIT = 0.3
SLACK = 1.5


async def _upgrade_then_go_silent(reader, writer):
    request = await reader.readuntil(b'\r\n\r\n')
    key = next(line.split(b': ')[1] for line in request.split(b'\r\n') if line.lower().startswith(b'sec-websocket-key'))
    accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
    writer.write(
        b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
        b'Sec-WebSocket-Accept: ' + accept + b'\r\n\r\n'
    )
    await writer.drain()
    writer.transport.pause_reading()


@contextlib.asynccontextmanager
async def silent_peer():
    """Yields ``connect()``. Small socket buffers make a stalled reader visible after a few frames."""
    listener = socket.create_server(('127.0.0.1', 0))
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    writers = []

    async def handle(reader, writer):
        writers.append(writer)
        await _upgrade_then_go_silent(reader, writer)

    server = await asyncio.start_server(handle, sock=listener)

    async def connect():
        ws = await websockets.connect(
            'ws://127.0.0.1:%d' % listener.getsockname()[1], ping_interval=0.1, ping_timeout=0.5, close_timeout=10
        )
        return ws

    try:
        yield connect
    finally:
        server.close()
        for writer in writers:
            writer.transport.abort()


async def fill(ws):
    """Send until the peer's stall blocks a send, then abandon it as a cancelled task would."""
    with contextlib.suppress(asyncio.TimeoutError):
        while True:
            await asyncio.wait_for(ws.send(b'\0' * 65536), 0.1)


def _supplier(kind, ws, words):
    socket_class = {'soniox': soniox.SafeSonioxSocket, 'modulate': streaming.SafeModulateSocket}[kind]
    return socket_class(ws, words.extend, asyncio.get_running_loop())


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['soniox', 'modulate'])
@pytest.mark.parametrize('waiting_for', ['send', 'done'])
async def test_a_cancelled_supplier_drain_raises_and_leaves_nothing_running(kind, waiting_for, monkeypatch):
    """It returned as a finished drain while waiting for the last words, and kept a blocked send alive."""
    monkeypatch.setattr(stt_socket, 'SUPPLIER_CLOSE_SECONDS', LIMIT)
    async with silent_peer() as connect:
        ws = await connect()
        if waiting_for == 'send':
            await fill(ws)
        supplier = _supplier(kind, ws, [])
        assert supplier.send(b'\1\0' * 1600)
        await asyncio.sleep(0.05)
        drain = asyncio.create_task(supplier.drain_and_close())
        await asyncio.sleep(0.1)
        assert supplier._send_task.done() is (waiting_for == 'done') and not drain.done()
        drain.cancel()
        done, _ = await asyncio.wait({drain}, timeout=LIMIT + SLACK)
        assert done and drain.cancelled()
        assert supplier._send_task.done() and not ws.open
        await asyncio.wait_for(ws.wait_closed(), 1)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['soniox', 'modulate'])
async def test_a_finished_drain_does_not_wait_for_a_supplier_that_never_answers_the_close(kind, monkeypatch):
    monkeypatch.setattr(stt_socket, 'SUPPLIER_CLOSE_SECONDS', LIMIT)
    async with silent_peer() as connect:
        ws = await connect()
        supplier = _supplier(kind, ws, [])
        assert supplier.send(b'\1\0' * 1600)
        supplier._done_event.set()
        started = time.monotonic()
        await asyncio.wait_for(supplier.drain_and_close(), 20)
        assert time.monotonic() - started < SLACK
        assert not supplier.is_connection_dead and not supplier._done_timed_out
        await asyncio.wait_for(ws.wait_closed(), 1)


def run_skipping_idle_time(main):
    """Run ``main()`` on a loop whose clock jumps to the next timer. For peers without real I/O or threads."""
    skipped = 0.0

    class Selector(selectors.DefaultSelector):
        def select(self, timeout=None):
            nonlocal skipped
            if timeout and timeout > 0:
                skipped += timeout
                timeout = 0
            return super().select(timeout)

    loop = asyncio.SelectorEventLoop(Selector())
    loop.time = lambda: time.monotonic() + skipped
    try:
        return loop.run_until_complete(asyncio.wait_for(main(), 600))
    finally:
        loop.close()


class SlowPeer:
    """Reads one frame every ``seconds`` and answers the close as slowly. ``abort`` ends both, as on a real one."""

    def __init__(self, seconds):
        self.seconds, self.frames = seconds, []
        self.open, self.closed, self.aborted = True, False, False
        self.transport = self
        self._gone = asyncio.Event()

    def abort(self):
        self.aborted, self.open, self.closed = True, False, True
        self._gone.set()

    async def _take(self):
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._gone.wait(), self.seconds)
        if self.aborted:
            raise ConnectionClosedError(None, None)

    async def send(self, data):
        await self._take()
        self.frames.append(data)

    async def close(self, code=1000, reason=''):
        await self._take()
        self.open, self.closed = False, True

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self._gone.wait()
        raise StopAsyncIteration


def test_soniox_gets_all_the_audio_however_slowly_it_reads():
    async def main():
        ws = SlowPeer(30)
        supplier = _supplier('soniox', ws, [])
        for index in range(3):
            assert supplier.send(bytes([index, 0]) * 160)
        drain = asyncio.create_task(supplier.drain_and_close())
        await asyncio.wait({supplier._send_task})
        assert not supplier.is_connection_dead
        supplier._done_event.set()
        ws.seconds = 0
        await drain
        assert [data for data in ws.frames if isinstance(data, bytes)] == [bytes([i, 0]) * 160 for i in range(3)]
        assert ws.frames[-1] == ''

    run_skipping_idle_time(main)


def test_a_slow_pusher_gets_the_last_words_and_an_ordinary_close():
    async def main():
        ws = SlowPeer(30)
        session = make_session(
            ws=ws,
            active_ref={'active': True},
            config_overrides={'max_audio_buffer_size': 1 << 20, 'max_segment_buffer_size': 100},
        )
        await session.connect()
        session.audio_bytes_send(b'\1\0' * 100, received_at=1.0)
        session.transcript_send([{'id': 'last', 'text': 'the end'}])
        await session.close()
        sent = {frame_type(frame): frame for frame in ws.frames}
        assert b'"id": "last"' in sent[102] and sent[101].endswith(b'\1\0' * 100)
        assert ws.closed and not ws.aborted

    run_skipping_idle_time(main)


def test_a_voice_relay_keeps_a_provider_that_reads_slowly(monkeypatch):
    upstreams = []

    class SlowUpstream(SlowPeer):
        def __init__(self, frames, drained):
            super().__init__(30)
            self.drained = drained
            upstreams.append(self)

        async def send(self, data):
            await super().send(data)
            if len(self.frames) == 2:
                self.drained.set()

    monkeypatch.setattr(relay_harness, '_FakeUpstream', SlowUpstream)
    frames = [b'\1' * 10, b'\2' * 10]
    run_skipping_idle_time(
        lambda: relay_harness._run_relay(
            monkeypatch, provider='openai', model='gpt-realtime-2', client_frames=list(frames), upstream_frames=[]
        )
    )
    assert upstreams[0].frames == frames


@pytest.fixture
def clock(monkeypatch):
    """``clock(90)`` moves the monotonic clock 90 seconds on, as a slow call would."""
    real, passed = time.monotonic, [0.0]
    monkeypatch.setattr(time, 'monotonic', lambda: real() + passed[0])

    def advance(seconds):
        passed[0] += seconds

    return advance


@pytest.mark.asyncio
async def test_slow_storage_does_not_skip_the_final_saves_of_a_session(clock, monkeypatch):
    def wipe_status(uid):
        clock(90)

    monkeypatch.setattr(runtime_module.user_db, 'get_user_deletion_wipe_status', wipe_status)
    monkeypatch.setattr(runtime_module.redis_db, 'get_in_progress_conversation_id', lambda uid: None)
    row = {'id': 'conv-1', 'source': 'desktop', 'transcript_segments': [{'text': 'stored'}]}
    monkeypatch.setattr(runtime_module.conversations_db, 'get_conversation', lambda *args, **kwargs: row)
    request = ListenRequest(websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='synthetic')
    runtime = _deletion_teardown_runtime(request, None)
    runtime.persistence = ListenPersistence()
    runtime.state.close_code = 1000
    runtime._record_session_transcript_outcome = lambda: None
    runtime.pusher_close = AsyncMock()
    await runtime._teardown()
    runtime._flush_usage.assert_awaited_once()
    runtime.conversations.process_conversation.assert_awaited_once()
    runtime.parity_capture.persist.assert_called_once()


def test_late_audio_still_gets_its_answer_when_storage_recovers_after_the_first_limit(clock):
    outcomes = [exceptions.ServiceUnavailable('slow'), SimpleNamespace(exists=True, to_dict=lambda: {})]

    def rpc(request, timeout=None, **_):
        clock(12)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    sdk_retry = retries.Retry(initial=0.01, predicate=retries.if_exception_type(exceptions.ServiceUnavailable))
    call = gapic_v1.method.wrap_method(rpc, default_retry=sdk_retry)
    document = Mock()
    document.collection.return_value.document.return_value = document
    document.get.side_effect = lambda field_paths=None, transaction=None, **options: call(None, **options)
    client = Mock(collection=Mock(return_value=Mock(document=Mock(return_value=document))))
    outcomes += [SimpleNamespace(exists=True, to_dict=lambda: {}) for _ in range(3)]
    assert conversation_merge_jobs.merged_away('uid', 'one', firestore_client=client) is False
    assert len(outcomes) < 4
