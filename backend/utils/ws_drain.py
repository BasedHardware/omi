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
legacy behaviour: readiness flips, nothing is closed here, and uvicorn closes
the remaining sockets with 1012 at SIGTERM.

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
from contextlib import contextmanager
from typing import Awaitable, Callable, Iterator

from utils.executors import start_background_task

logger = logging.getLogger(__name__)

DEREGISTER_SECONDS = 20.0
CLOSE_TIMEOUT_SECONDS = 10.0
# A flag socket closes at its next frame; backend-listen heartbeats every 20 s.
ACK_TIMEOUT_SECONDS = 25.0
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

    @contextmanager
    def track(self, close: Close) -> Iterator[None]:
        key = self.register(close)
        try:
            yield
        finally:
            self.unregister(key)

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
            await self._close(key)
        # A straggler accepted after the plan was drawn closes at the window end.
        for key in list(self._sockets):
            await self._close(key)
        if waits := [asyncio.ensure_future(ack.wait()) for ack in self._acks.values()]:
            # Hold SIGTERM until flag sockets have sent their close, or one heartbeat passes.
            _, late = await asyncio.wait(waits, timeout=ACK_TIMEOUT_SECONDS)
            for wait in late:
                wait.cancel()

    async def _close(self, key: object) -> None:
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


# One coordinator per process; each image serves exactly one of these sockets.
# The SIGTERM-only pod_drain marker is left alone: sessions still open during the
# window keep their finalization and STT recovery. listen_rollout counts our own
# 1012 closes as planned from LISTEN_DRAIN.draining instead.
LISTEN_DRAIN = WsDrain(LISTEN_DRAIN_JITTER_ENV, 240.0)
PUSHER_DRAIN = WsDrain(PUSHER_DRAIN_JITTER_ENV, 180.0)
