"""One batch-only phone session with its live page open, on in-memory sockets.

Real: the receive loop, the display stream and its once-a-second check, the idle Soniox wrapper, the Soniox
adapter and its connect, the session supervisor, the heartbeat and the restart-drain middleware. Replaced: the
phone, the provider's network connection, the archive's storage and the rest of the session.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

from starlette.websockets import WebSocket, WebSocketDisconnect

from config import reliability_experiments
from routers.listen import watched_stream as module
from routers.listen.receiver import ListenReceiver
from routers.listen.runtime import ListenSessionRuntime
from tests.unit.test_listen_preview_batch_custody import receiving
from utils.async_tasks import WebSocketTaskSupervisor
from utils.stt import soniox
from utils.ws_drain import LISTEN_DRAIN, ListenDrainMiddleware

VISIBLE = {'foreground': True, 'transcript_visible': True}
HIDDEN = {'foreground': True, 'transcript_visible': False}


def frame(number: int) -> bytes:
    return bytes([number, 0]) * 160


class ProviderConnection:
    """The network connection under one Soniox stream."""

    def __init__(self) -> None:
        self.audio: list[bytes] = []
        self.closes = 0
        self.closed = False
        self.ended = asyncio.Event()
        self.write_released = asyncio.Event()
        self.write_released.set()
        self.writing = asyncio.Event()

    async def send(self, data: bytes | str) -> None:
        self.writing.set()
        if isinstance(data, bytes):
            self.audio.append(data)  # On the wire from here; the await is the peer taking it.
        await self.write_released.wait()

    async def close(self) -> None:
        self.closes += 1
        self.closed = True
        self.ended.set()

    def __aiter__(self) -> ProviderConnection:
        return self

    async def __anext__(self) -> str:
        await self.ended.wait()
        raise StopAsyncIteration


class LivePageSession:
    """``check_every`` is the pause of the display stream's own check, one second in a real session."""

    def __init__(self, monkeypatch: Any, *, check_every: float = 0.005) -> None:
        monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
        monkeypatch.setenv('SONIOX_API_KEY', 'synthetic')
        monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '20')
        monkeypatch.setattr(soniox, 'connect_soniox', self._connect)
        self.check_every = check_every
        self.connections: list[ProviderConnection] = []
        self.connecting = asyncio.Event()
        self.connect_released = asyncio.Event()
        self.connect_released.set()
        self.before_connect_returns = lambda: None
        self.next_connection: Any = ProviderConnection
        self.beat = asyncio.Event()
        self.phone: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.to_phone: list[dict[str, Any]] = []
        self.phone_write_released = asyncio.Event()
        self.phone_write_released.set()
        self.archived: list[bytes] = []
        self.ready = asyncio.Event()
        self.app: asyncio.Task[Any] | None = None

    # --- the provider and the phone --------------------------------------------------------------

    async def _connect(self, *args: Any, **kwargs: Any) -> ProviderConnection:
        self.connecting.set()
        await self.connect_released.wait()
        connection = self.next_connection()
        self.connections.append(connection)
        self.before_connect_returns()
        return connection

    async def _phone_send(self, message: dict[str, Any]) -> None:
        self.to_phone.append(message)
        await self.phone_write_released.wait()
        if message['type'] == 'websocket.close':
            self.phone.put_nowait({'type': 'websocket.disconnect', 'code': message['code']})  # The peer's echo.

    def say(self, *numbers: int) -> None:
        for number in numbers:
            self.phone.put_nowait({'type': 'websocket.receive', 'bytes': frame(number)})

    def hang_up(self) -> None:
        self.phone.put_nowait({'type': 'websocket.disconnect', 'code': 1000})

    def lines(self) -> list[str]:
        sent = [json.loads(m['text']) for m in self.to_phone if m['type'] == 'websocket.send' and m['text'][0] == '[']
        return [line['text'] for lines in sent for line in lines]

    # --- the session -------------------------------------------------------------------------------

    async def _serve(self, scope: Any, receive: Any, send: Any) -> None:
        websocket = WebSocket(scope, receive, send)
        await websocket.accept()
        receiver: ListenReceiver = receiving(frame(1))
        self.receiver, self.host = receiver, receiver.host
        host = self.host
        host.request.websocket = websocket
        host.request.owner_persistence_blocked = asyncio.Event()
        host.server_batch_only = True
        host.batch_record_capture = {'record_lane_owner': 'batch_live_v1', 'server_batch_only': True}
        host.local_preview_batch = False
        host.stt_language = 'en'
        host.transcripts = None
        host._no_audio_observation = None
        host.receiver = receiver
        host.state.last_activity_time = time.time()
        host.state.first_audio_byte_timestamp = None
        host.state.last_audio_received_time = None
        host.task_supervisor = self.supervisor = WebSocketTaskSupervisor(uid='owner', label='listen')
        host.spawn = lambda coro, *, name: self.supervisor.create_task(coro, name=name)
        host.wait = self._wait
        host._send_ping = lambda: ListenSessionRuntime._send_ping(host)
        host._phone_gone = lambda: setattr(host.state, 'active', False)
        receiver.speech_clock = Mock()

        async def append(data: bytes, *args: Any, **kwargs: Any) -> None:
            self.archived.append(data)

        receiver.raw_archive = SimpleNamespace(append=append, leave=AsyncMock(), hand_over=Mock())
        self.receive = self.supervisor.create_task(receiver.receive_data(), name='receive')
        self.supervisor.create_lifetime_task(ListenSessionRuntime._heartbeat(host), name='heartbeat')
        module.attach_watched_stream(receiver)
        self.watched = receiver.watched_stream
        self.ready.set()
        # The session's own end, as ``ListenSessionRuntime._run`` and its teardown do it without recovery.
        self.result = await self.supervisor.supervise(receive_task=self.receive)
        host.state.active = False
        if not self.receive.done():
            self.receive.cancel()
        await asyncio.gather(self.receive, return_exceptions=True)
        self.stopped = True
        await self.supervisor.drain_monitored(timeout=0.5)
        await self.supervisor.drain_all(timeout=0.5, cancel=True)

    stopped = False

    async def _wait(self, seconds: float) -> bool:
        if seconds == 10:  # The heartbeat's interval: it beats when the test says so.
            await self.beat.wait()
            self.beat.clear()
        else:
            await asyncio.sleep(self.check_every)
        return False

    async def start(self, *, visible: bool = True, idle: bool = True) -> LivePageSession:
        """Starts the session, opens the page and lets the provider connection close after a quiet stretch."""
        self.phone.put_nowait({'type': 'websocket.connect'})
        scope = {'type': 'websocket', 'path': '/v4/listen', 'headers': [], 'state': {}}
        self.app = asyncio.create_task(ListenDrainMiddleware(self._serve)(scope, self.phone.get, self._phone_send))
        await asyncio.wait_for(self.ready.wait(), 20)
        if visible:
            module.observe_client_state(self.receiver, VISIBLE)
            await self.watched.opening
            if idle:
                await self.go_idle()
        self.connecting.clear()
        return self

    async def go_idle(self) -> None:
        socket = self.watched.socket
        socket._begin_idle_close(time.monotonic(), 'no_frames')
        await socket._close_task

    async def restart_drain(self) -> None:
        for key in list(LISTEN_DRAIN._sockets):
            await LISTEN_DRAIN.close_registered(key)

    async def until(self, condition: Any, seconds: float = 10.0) -> bool:
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            await asyncio.sleep(0.002)
        return bool(condition())

    async def ended(self, seconds: float = 20.0) -> None:
        assert self.app is not None
        await asyncio.wait_for(asyncio.gather(self.app, return_exceptions=True), seconds)

    async def finish(self) -> None:
        if self.app is None or not self.ready.is_set():
            return
        self.connect_released.set()
        self.phone_write_released.set()
        for connection in self.connections:
            connection.write_released.set()
        if not self.app.done():
            self.hang_up()
            self.host.state.active = False
            self.beat.set()
        await self.ended()


__all__ = ['HIDDEN', 'VISIBLE', 'LivePageSession', 'ProviderConnection', 'WebSocketDisconnect', 'frame']
