"""Jittered drain for long-lived Listen and Pusher WebSockets.

A rolling update used to close every socket on a pod at SIGTERM, so all of its
clients reconnected in the same second. ``WsDrain`` spreads those closes out:

1. ``begin()`` marks the pod draining, so its readiness probe answers 503 and
   Kubernetes removes the endpoint from the Service and its NEG;
2. it waits ``DEREGISTER_SECONDS`` for the load balancer to stop routing new
   sockets here;
3. it closes each tracked socket at its own uniform random offset inside the
   jitter window. Callers close with 1012 (service restart), the code uvicorn
   already sends at SIGTERM, which both peers treat as a routine reconnect.

The window is read from an env var when the drain begins. ``0`` keeps the
preStop readiness-only behaviour. Listen still handshakes on SIGTERM.

The load balancer must keep a removed endpoint's connections for the whole
window (backend service ``connectionDraining.drainingTimeoutSec`` at least
``DEREGISTER_SECONDS`` + window + a close margin); otherwise it cuts them when
the endpoint leaves the NEG and the jitter has nothing left to spread.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import random
from typing import Awaitable, Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from utils.async_tasks import create_named_task, wait_for_event
from utils.executors import start_background_task

logger = logging.getLogger(__name__)

DEREGISTER_SECONDS = 20.0
CLOSE_TIMEOUT_SECONDS = 10.0
TERM_JITTER_SECONDS = 5.0
# A flag socket closes at its next frame; backend-listen heartbeats every 20 s.
ACK_TIMEOUT_SECONDS = 25.0
UNAVAILABLE_CLOSE_CODE = 1013  # try again later
# One session holds at most this much unread sound itself; the rest stays in the web server's own queue.
UNREAD_MESSAGES = 1024
UNREAD_BYTES = 1024 * 1024
# Before the close: read until nothing new has come for a moment, but never longer than a second.
CAUGHT_UP_SECONDS = 0.05
CATCH_UP_SECONDS = 1.0
DRAIN_CLOSE_CODE = 1012  # service restart: uvicorn's own SIGTERM close, reconnected by both peers

LISTEN_DRAIN_JITTER_ENV = 'LISTEN_DRAIN_JITTER_SECONDS'
PUSHER_DRAIN_JITTER_ENV = 'PUSHER_DRAIN_JITTER_SECONDS'

Close = Callable[[], Awaitable[None]]


def jitter_seconds(env_name: str, default: float) -> float:
    raw = os.environ.get(env_name, '').strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning('ws_drain invalid %s; using default %.0fs', env_name, default)
        return default
    if not math.isfinite(value):
        return default
    return max(0.0, value)


class WsDrain:
    def __init__(
        self,
        jitter_env: str,
        default_jitter: float,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.jitter_env = jitter_env
        self.default_jitter = default_jitter
        self._sleep = sleep
        self._uniform = uniform
        self._sockets: dict[object, Close] = {}
        self._acks: dict[object, asyncio.Event] = {}
        self._task: asyncio.Task[None] | None = None

    @property
    def draining(self) -> bool:
        return self._task is not None

    @property
    def open_sockets(self) -> int:
        return len(self._sockets)

    def register(self, close: Close) -> object:
        """Register one accepted socket; pass the key to ``unregister`` when it ends."""
        key = object()
        self._sockets[key] = close
        return key

    def register_flag(self) -> tuple[object, asyncio.Event]:
        """Register a socket whose own loop closes it once the returned event is set.

        The loop must call ``unregister`` as soon as it has sent its close: the
        drain waits for that acknowledgement before it lets SIGTERM through.
        """
        requested = asyncio.Event()

        async def request() -> None:
            requested.set()

        key = self.register(request)
        self._acks[key] = asyncio.Event()
        return key, requested

    def unregister(self, key: object) -> None:
        self._sockets.pop(key, None)
        if (ack := self._acks.pop(key, None)) is not None:
            ack.set()

    def begin(self) -> asyncio.Task[None]:
        """Start the drain once; later calls return the same task."""
        if self._task is None:
            self._task = start_background_task(self._run(), name=f'ws_drain:{self.jitter_env}')
        return self._task

    async def _run(self) -> None:
        jitter = jitter_seconds(self.jitter_env, self.default_jitter)
        await self._sleep(DEREGISTER_SECONDS)
        if jitter <= 0:
            return  # Legacy: uvicorn closes what is left at SIGTERM.
        plan = sorted((self._uniform(0.0, jitter), key) for key in self._sockets)
        logger.info('ws_drain closing sockets=%d window_s=%.0f env=%s', len(plan), jitter, self.jitter_env)
        elapsed = 0.0
        for offset, key in plan:
            if offset > elapsed:
                await self._sleep(offset - elapsed)
                elapsed = offset
            await self.close_registered(key)
        # A straggler accepted after the plan was drawn closes at the window end.
        for key in list(self._sockets):
            await self.close_registered(key)
        waits = [asyncio.ensure_future(ack.wait()) for ack in self._acks.values()]
        if waits:
            # Hold SIGTERM until flag sockets have sent their close, or one heartbeat passes.
            _, late = await asyncio.wait(waits, timeout=ACK_TIMEOUT_SECONDS)
            for wait in late:
                wait.cancel()

    async def close_registered(self, key: object) -> None:
        """Claim a registered socket once and bound its close handshake."""
        close = self._sockets.pop(key, None)
        if close is None:
            return  # The session already ended on its own.
        try:
            await asyncio.wait_for(close(), timeout=CLOSE_TIMEOUT_SECONDS)
        except Exception as error:
            logger.warning('ws_drain close failed type=%s', type(error).__name__)

    def reset_for_test(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self._sockets.clear()
        self._acks.clear()


class ListenDrain(WsDrain):
    """A slow close must not shift the next session's reconnect deadline."""

    def __init__(self) -> None:
        super().__init__(LISTEN_DRAIN_JITTER_ENV, 180.0)
        self._terminating = asyncio.Event()
        self.closing = False

    def terminate(self, exit_server: Callable[[], None]) -> None:
        """Called once on the server loop, after SIGTERM failed readiness."""
        self._terminating.set()
        # A zero-window preStop has already waited for deregistration.
        if self._task is not None and self._task.done() and self.open_sockets:
            self._task = start_background_task(self._close_all(0), name='listen:term')
        task = self.begin()
        # Reuse a running hook, including closes in flight. Bound it even
        # when an ASGI send is stuck handling cancellation.
        budget = DEREGISTER_SECONDS + TERM_JITTER_SECONDS + CLOSE_TIMEOUT_SECONDS
        timer = asyncio.get_running_loop().call_later(budget, task.cancel)

        def finished(_: asyncio.Task[None]) -> None:
            timer.cancel()
            exit_server()

        task.add_done_callback(finished)

    async def _run(self) -> None:
        await self._sleep(DEREGISTER_SECONDS)
        window = min(jitter_seconds(self.jitter_env, self.default_jitter), self.default_jitter)
        if window > 0 or self._terminating.is_set():
            await self._close_all(window)

    async def _close_all(self, window: float) -> None:
        self.closing = True
        loop = asyncio.get_running_loop()
        start = loop.time()
        logger.info('listen drain sockets=%d window_s=%.0f', self.open_sockets, window)

        async def at_offset(key: object, offset: float) -> None:
            try:
                async with asyncio.timeout_at(start + offset):
                    await self._terminating.wait()
                    # Compress the remaining jitter on TERM, never extend it.
                    await self._sleep(self._uniform(0, min(window, TERM_JITTER_SECONDS)))
            except TimeoutError:
                pass
            await self.close_registered(key)

        tasks = [
            create_named_task(at_offset(key, self._uniform(0, window)), name='listen:restart') for key in self._sockets
        ]
        if not tasks:
            return
        try:
            done, late = await asyncio.wait(tasks, timeout=max(0, start + window + CLOSE_TIMEOUT_SECONDS - loop.time()))
            for task in done:
                if not task.cancelled():
                    task.result()
            if late:
                logger.warning('listen drain timed out sockets=%d', len(late))
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()

    def reset_for_test(self) -> None:
        super().reset_for_test()
        self._terminating = asyncio.Event()
        self.closing = False


# One coordinator per process; each image serves exactly one of these sockets.
# The SIGTERM-only pod_drain marker is left alone: sessions still open during the
# window keep their finalization and STT recovery. listen_rollout counts our own
# 1012 closes as planned from LISTEN_DRAIN.draining instead.
LISTEN_DRAIN = ListenDrain()
PUSHER_DRAIN = WsDrain(PUSHER_DRAIN_JITTER_ENV, 180.0)


def listen_restart_started(websocket: object) -> bool:
    """The ASGI drain bypasses Starlette's application_state transition."""
    scope: Scope | None = getattr(websocket, 'scope', None)
    return isinstance(scope, dict) and scope.get('state', {}).get('listen_restart_started') is True


def _size(message: Message) -> int:
    return len(message.get('bytes') or message.get('text') or '')


class ReadOut:
    """Closes a listen socket as unavailable (1013) without losing sound the server has already received.

    The web server hands out nothing more once its close is done, so frames still in its queue would be lost while
    the receive loop is busy with an earlier one. This takes every message off the socket, first what is already there
    and only then sends the close: to a phone that has gone, that close is done at once. The receive loop reads the
    messages here, up to the phone's disconnect.
    """

    def __init__(self, receive: Receive, close: Callable[[str], Awaitable[None]]):
        self._receive = receive
        self._close = close
        self._loop_reads = asyncio.Lock()
        self._unread: asyncio.Queue[Message] | None = None
        self._unread_bytes = 0
        self._arrived, self._read = asyncio.Event(), asyncio.Event()
        self._collector: asyncio.Task[None] | None = None
        self._finished = asyncio.Event()

    @property
    def started(self) -> bool:
        return self._unread is not None

    async def next(self) -> Message:
        if self._unread is None:
            async with self._loop_reads:
                message = await self._receive()
        else:
            message = await self._unread.get()
            self._unread_bytes -= _size(message)
            self._read.set()
        if message['type'] == 'websocket.disconnect':
            self._finished.set()
        return message

    async def close(self, reason: str) -> None:
        if self._unread is None:
            self._unread = asyncio.Queue()
            self._collector = create_named_task(self._collect(self._unread), name='listen:read_out')
            await self._catch_up(self._collector)
        await self._close(reason)

    def _full(self, unread: asyncio.Queue[Message]) -> bool:
        return unread.qsize() >= UNREAD_MESSAGES or self._unread_bytes >= UNREAD_BYTES

    async def _catch_up(self, collector: asyncio.Task[None]) -> None:
        loop = asyncio.get_running_loop()
        ends = loop.time() + CATCH_UP_SECONDS
        while not collector.done() and (left := ends - loop.time()) > 0:
            self._arrived.clear()
            if not await wait_for_event(self._arrived, min(left, CAUGHT_UP_SECONDS)):
                if self._unread is None or not self._full(self._unread):
                    return

    async def _collect(self, unread: asyncio.Queue[Message]) -> None:
        async with self._loop_reads:  # A read the loop has already begun ends first.
            while True:
                try:
                    message = await self._receive()
                except Exception:
                    message = {'type': 'websocket.disconnect', 'code': 1006}
                while self._full(unread):
                    self._read.clear()
                    await self._read.wait()
                self._unread_bytes += _size(message)
                unread.put_nowait(message)
                self._arrived.set()
                if message['type'] == 'websocket.disconnect':
                    return

    async def wait(self, session: asyncio.Task[None], *, timeout: float) -> bool:
        """True once the receive loop has read everything, so the session ends as after a hang-up."""
        finished = asyncio.ensure_future(self._finished.wait())
        try:
            await asyncio.wait({session, finished}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            finished.cancel()
        return self._finished.is_set()

    def stop(self) -> None:
        if self._collector is not None:
            self._collector.cancel()


def listen_read_out(websocket: object) -> ReadOut | None:
    scope: Scope | None = getattr(websocket, 'scope', None)
    return scope.get('state', {}).get('listen_read_out') if isinstance(scope, dict) else None


class ListenDrainMiddleware:
    """Serialize the restart with session writes, from accept through teardown."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'websocket' or scope['path'] not in ('/v4/listen', '/v4/web/listen'):
            await self.app(scope, receive, send)
            return

        writer = asyncio.Lock()
        closed = False
        key = None

        async def restart() -> None:
            await write({'type': 'websocket.close', 'code': DRAIN_CLOSE_CODE, 'reason': 'server restart'})

        async def write(message: Message) -> None:
            nonlocal closed, key
            async with writer:
                if closed:
                    if read_out.started:
                        return  # The phone is gone. Raising would end the session before it has read everything.
                    if message['type'] == 'websocket.close':
                        return
                    raise OSError('listen socket closed')
                if message['type'] == 'websocket.close':
                    closed = True
                    if message.get('code') == DRAIN_CLOSE_CODE:
                        # Only this socket has stopped serving. The peer echo can take seconds.
                        scope.setdefault('state', {})['listen_restart_started'] = True
                try:
                    await send(message)
                except OSError:
                    if not read_out.started:
                        raise
                if message['type'] == 'websocket.accept':
                    key = LISTEN_DRAIN.register(restart)
            if message['type'] == 'websocket.accept' and LISTEN_DRAIN.closing:
                # An in-flight upgrade missed the snapshot. Claim its key
                # before yielding to TERM and use the same close deadline.
                await LISTEN_DRAIN.close_registered(key)

        async def close_unavailable(reason: str) -> None:
            await write({'type': 'websocket.close', 'code': UNAVAILABLE_CLOSE_CODE, 'reason': reason})

        read_out = ReadOut(receive, close_unavailable)
        scope.setdefault('state', {})['listen_read_out'] = read_out
        try:
            await self.app(scope, read_out.next, write)
        finally:
            read_out.stop()
            if key is not None:
                LISTEN_DRAIN.unregister(key)
