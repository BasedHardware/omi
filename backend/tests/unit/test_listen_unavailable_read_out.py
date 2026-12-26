"""A 1013 close (the account check is unavailable) loses no sound the server had already received."""

import asyncio

import pytest
from fastapi import WebSocket, WebSocketException
from starlette.websockets import WebSocketDisconnect

from routers import transcribe
from routers.listen.contracts import ListenRequest
from utils import ws_drain
from utils.ws_drain import LISTEN_DRAIN, ListenDrainMiddleware

pytestmark = pytest.mark.asyncio
FRAMES = [bytes([index]) * 4 for index in range(1, 6)]


@pytest.fixture(autouse=True)
def _drain():
    LISTEN_DRAIN.reset_for_test()
    yield
    LISTEN_DRAIN.reset_for_test()


class Server:
    """The web server's side of one socket: once its close is done, it hands out a disconnect and nothing else."""

    def __init__(self, *, broken_after=None, gone=False):
        self.queue = asyncio.Queue()
        self.queue.put_nowait({'type': 'websocket.connect'})
        self.closed = asyncio.Event()
        self.sent = []
        self.broken_after = broken_after
        self.gone = gone  # The phone has hung up: its frames are still here, and a close is done at once.
        self.late = []
        self.reading = False

    async def receive(self):
        assert not self.reading, 'two reads at once: the web server refuses that'
        self.reading = True
        try:
            return await self._receive()
        finally:
            self.reading = False

    async def _receive(self):
        if self.closed.is_set():
            return {'type': 'websocket.disconnect', 'code': 1006}
        if self.broken_after is not None and self.queue.qsize() <= self.broken_after:
            raise RuntimeError('transport')
        if self.gone and self.queue.empty():
            return {'type': 'websocket.disconnect', 'code': 1000}
        item, closed = asyncio.ensure_future(self.queue.get()), asyncio.ensure_future(self.closed.wait())
        done, pending = await asyncio.wait({item, closed}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        return item.result() if item in done else {'type': 'websocket.disconnect', 'code': 1006}

    async def send(self, message):
        if self.gone and message['type'] == 'websocket.send':
            raise OSError('the phone is gone')
        self.sent.append(message)
        if message['type'] == 'websocket.close' and self.gone:
            self.closed.set()
        elif message['type'] == 'websocket.close':
            for _ in range(60):  # The phone's answer takes a trip there and back.
                await asyncio.sleep(0)
                if self.late:  # Sent before the phone saw the close.
                    self.queue.put_nowait({'type': 'websocket.receive', 'bytes': self.late.pop(0)})
            self.closed.set()

    @property
    def closes(self):
        return [message['code'] for message in self.sent if message['type'] == 'websocket.close']


class Session:
    """One listen session whose second frame waits for the archive while the account check answers."""

    def __init__(self, monkeypatch, error, *, server=None):
        self.server = server or Server()
        self.stored, self.ended = [], None
        self.waiting, self.archive = asyncio.Event(), asyncio.Event()
        self.write_after_close = False
        self.teardown_seconds = 0

        async def run_session(request):
            try:
                while True:
                    frame = await request.websocket.receive_bytes()
                    if frame == FRAMES[1]:
                        self.waiting.set()
                        await self.archive.wait()
                        if self.write_after_close:
                            await request.websocket.send_text('ping')
                    self.stored.append(frame)
            except WebSocketDisconnect:
                await asyncio.sleep(self.teardown_seconds)
                self.ended = 'disconnect'
            except asyncio.CancelledError:
                self.ended = 'cancelled'
                raise

        async def recheck():
            await self.waiting.wait()

        async def run_blocking(_executor, _function, *_args):
            raise error

        monkeypatch.setattr(transcribe, 'run_listen_session', run_session)
        monkeypatch.setattr(transcribe, '_wait_for_account_deletion_recheck', recheck)
        monkeypatch.setattr(transcribe, 'run_blocking', run_blocking)

    async def app(self, scope, receive, send):
        websocket = WebSocket(scope, receive, send)
        await websocket.accept()
        self.request = ListenRequest(uid='uid', websocket=websocket)
        await transcribe._run_listen_session_with_deletion_fence(self.request)

    async def run(self, *, release=True):
        for frame in FRAMES:
            self.server.queue.put_nowait({'type': 'websocket.receive', 'bytes': frame})
        scope = {'type': 'websocket', 'path': '/v4/listen'}
        task = asyncio.create_task(ListenDrainMiddleware(self.app)(scope, self.server.receive, self.server.send))
        await asyncio.wait_for(self.waiting.wait(), 2)
        if release:
            await asyncio.wait_for(self.server.closed.wait(), 2)
            for _ in range(20):
                await asyncio.sleep(0)
            self.archive.set()
        await asyncio.wait_for(task, 2)


UNAVAILABLE = WebSocketException(code=1013, reason='Account deletion state unavailable; retry later')


@pytest.mark.parametrize('error', [UNAVAILABLE, RuntimeError('no database')])
@pytest.mark.parametrize('write_after_close', [False, True])
async def test_frames_received_before_an_unavailable_close_are_stored(monkeypatch, error, write_after_close):
    session = Session(monkeypatch, error)
    session.write_after_close = write_after_close
    await session.run()
    assert session.server.closes == [1013]
    assert session.stored == FRAMES
    assert session.ended == 'disconnect'
    assert session.request.owner_check_unavailable.is_set()
    assert not session.request.owner_access_refused.is_set()


async def test_a_check_that_fails_while_the_loop_waits_for_sound(monkeypatch):
    session = Session(monkeypatch, UNAVAILABLE)
    session.archive.set()  # Nothing is waiting: the loop has read every frame and asks for the next one.

    async def idle():
        while len(session.stored) < len(FRAMES):
            await asyncio.sleep(0)
        for _ in range(5):
            await asyncio.sleep(0)

    monkeypatch.setattr(transcribe, '_wait_for_account_deletion_recheck', idle)
    session.server.late = [b'late', b'last']
    await session.run(release=False)
    assert session.server.closes == [1013]
    assert session.stored == [*FRAMES, b'late', b'last']
    assert session.ended == 'disconnect'


async def test_a_phone_that_is_already_gone_loses_nothing(monkeypatch):
    session = Session(monkeypatch, UNAVAILABLE, server=Server(gone=True))
    await session.run()
    assert session.stored == FRAMES
    assert session.ended == 'disconnect'


async def test_a_write_to_a_phone_that_is_gone_does_not_end_the_reading(monkeypatch):
    session = Session(monkeypatch, UNAVAILABLE, server=Server(gone=True))
    session.write_after_close = True
    task = asyncio.create_task(session.run(release=False))
    await asyncio.wait_for(session.waiting.wait(), 2)
    while not ws_drain.listen_read_out(session.request.websocket).started:
        await asyncio.sleep(0)
    session.archive.set()  # The session writes before the close is sent.
    await task
    assert session.stored == FRAMES
    assert session.ended == 'disconnect'


@pytest.mark.parametrize('limit, value', [('UNREAD_MESSAGES', 2), ('UNREAD_BYTES', 8)])
async def test_the_server_holds_only_so_much_unread_sound(monkeypatch, limit, value):
    monkeypatch.setattr(ws_drain, limit, value)
    session = Session(monkeypatch, UNAVAILABLE, server=Server(gone=True))
    task = asyncio.create_task(session.run(release=False))
    await asyncio.wait_for(session.waiting.wait(), 2)
    await asyncio.sleep(0.1)
    # Two frames are held here, one waits for room, none is behind them; the close waits as well.
    assert ws_drain.listen_read_out(session.request.websocket)._unread.qsize() == 2
    assert session.server.closes == []
    session.archive.set()
    await task
    assert session.stored == FRAMES
    assert session.ended == 'disconnect'


async def test_a_phone_that_keeps_talking_is_closed_within_the_limit(monkeypatch):
    monkeypatch.setattr(ws_drain, 'CATCH_UP_SECONDS', 0.1)
    session = Session(monkeypatch, UNAVAILABLE)

    async def talk():
        while not session.server.closed.is_set():
            session.server.queue.put_nowait({'type': 'websocket.receive', 'bytes': b'more'})
            await asyncio.sleep(0.01)

    talking = asyncio.create_task(talk())
    await session.run()
    await talking
    assert session.server.closes == [1013]
    assert session.stored[:5] == FRAMES
    assert session.ended == 'disconnect'


async def test_a_session_that_has_read_everything_may_take_its_time_to_end(monkeypatch):
    monkeypatch.setattr(transcribe, '_READ_OUT_SECONDS', 0.1)
    session = Session(monkeypatch, UNAVAILABLE)
    session.teardown_seconds = 0.3
    await session.run()
    assert session.stored == FRAMES
    assert session.ended == 'disconnect'


async def test_a_refused_account_ends_at_once(monkeypatch):
    session = Session(monkeypatch, WebSocketException(code=4005, reason='Account deletion in progress'))
    await session.run(release=False)
    assert session.server.closes == [4005]
    assert not session.request.owner_check_unavailable.is_set()
    assert session.stored == FRAMES[:1]
    assert session.ended == 'cancelled'


async def test_a_session_that_stays_stuck_is_ended(monkeypatch):
    monkeypatch.setattr(transcribe, '_READ_OUT_SECONDS', 0.01)
    session = Session(monkeypatch, UNAVAILABLE)
    await session.run(release=False)
    assert session.ended == 'cancelled'


async def test_a_broken_transport_ends_the_read_out(monkeypatch):
    session = Session(monkeypatch, UNAVAILABLE, server=Server(broken_after=1))
    await session.run()
    assert session.stored == FRAMES[:4]
    assert session.ended == 'disconnect'
