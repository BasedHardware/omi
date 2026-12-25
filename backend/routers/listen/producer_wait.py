"""A returning phone waits for its old connection to let go of the recording (SCA-9435).

Until the claim succeeds nothing is stored and nothing is confirmed to the phone. ``EarlyPackets`` takes what the
phone sends meanwhile off the socket with its arrival time; the ordinary receive loop then reads it first.
"""

from __future__ import annotations

import asyncio
from collections import deque
import logging
import time
from typing import Any, Awaitable, Callable

from config import listen_producer_wait as config
from utils.account_cutover.control import parse_client_build
from utils.observability.listen_producer_wait import record_wait
from utils.stt.pod_drain import is_draining

logger = logging.getLogger(__name__)

ARRIVAL = 'omi.arrival'
# What Python keeps around one packet: its dict, the bytes header and the two times.
_MESSAGE_OVERHEAD = 400
_waiting = 0
_total_bytes = 0


def may_wait(host: Any) -> bool:
    """Only while the connection is set up: a wait inside a session would stop its lifecycle checks."""
    build = parse_client_build(getattr(host.client_device_context, 'app_version', None))
    return (
        config.enabled()
        and not getattr(host, '_receive_scheduled', True)
        and config.sends_each_packet_once(host.request.websocket.headers.get('user-agent'))
        and build is not None
        and build >= config.MIN_APP_BUILD
    )


class EarlyPackets:
    """The socket's only reader until everything it holds has been handed over, in order.

    It replaces the ASGI ``receive`` under Starlette, so a hang-up it has already read changes the socket's
    state only when the receive loop reaches it, after the sound that came before it.
    """

    def __init__(self, websocket: Any):
        self._websocket = websocket
        self._read = websocket._receive
        self._held: deque[tuple[int, Any]] = deque()
        self._bytes = 0
        self._handing_over = False
        self._error: BaseException | None = None
        self._changed = asyncio.Event()
        self.left = asyncio.Event()
        websocket._receive = self._next
        self._reader = asyncio.create_task(self._collect(), name='listen_early_packets')

    @property
    def pending(self) -> bool:
        """Something the phone sent has not reached the receive loop yet."""
        return bool(self._held)

    async def _collect(self) -> None:
        global _total_bytes
        try:
            # At the limit it stops reading and drops nothing: the rest waits in the socket.
            while not self._handing_over and self._bytes < config.MAX_BYTES and _total_bytes < config.MAX_TOTAL_BYTES:
                message = await self._read()
                size = len(message.get('bytes') or message.get('text') or '') + _MESSAGE_OVERHEAD
                self._bytes += size
                _total_bytes += size
                self._held.append((size, {**message, ARRIVAL: (time.time(), time.monotonic())}))
                self._changed.set()
                if message.get('type') == 'websocket.disconnect':
                    self.left.set()
                    return
        except Exception as error:
            self._error = error
            self.left.set()
        finally:
            self._changed.set()

    async def _next(self) -> Any:
        self._handing_over = True
        while not self._held:
            if self._reader.done():
                if self._error is not None:
                    error, self._error = self._error, None
                    raise error
                return await self._read()
            self._changed.clear()
            await self._changed.wait()
        return self._take()

    def _take(self) -> Any:
        global _total_bytes
        size, message = self._held.popleft()
        _total_bytes -= size
        return message

    async def close(self) -> None:
        """The session is over: whatever was not stored is dropped, and the phone was told nothing about it."""
        self._reader.cancel()
        await asyncio.gather(self._reader, return_exceptions=True)
        while self._held:
            self._take()


def early_packets_pending(host: Any) -> bool:
    early = getattr(host, 'early_packets', None)
    return early is not None and early.pending


async def _pause(early: EarlyPackets, seconds: float) -> None:
    if seconds > 0:
        try:
            await asyncio.wait_for(early.left.wait(), seconds)
        except asyncio.TimeoutError:
            pass


async def wait_for_recording(
    host: Any, claim: Callable[[], Awaitable[str]], *, clock: Callable[[], float] = time.monotonic, pause=_pause
) -> str:
    """Repeat ``claim`` until the recording is free, its holder is using it, or time is up.

    Returns the claim's own outcome, or ``busy`` when the connection must be refused.
    """
    global _waiting
    started = clock()
    if _waiting >= config.MAX_WAITING or _total_bytes >= config.MAX_TOTAL_BYTES:
        record_wait('full', 0)
        return 'busy'
    early = getattr(host, 'early_packets', None)
    if early is None:
        early = host.early_packets = EarlyPackets(host.request.websocket)
    _waiting += 1
    outcome, result = 'error', 'busy'
    try:
        for at in config.TRY_AT:
            if at > config.WAIT_SECONDS and result != 'closing':
                break
            await pause(early, started + at - clock())
            if early.left.is_set():
                outcome = 'phone_left'
                return 'busy'
            if is_draining():
                outcome = 'draining'
                return 'busy'
            result = await claim()
            if result in {'claimed', 'released'}:
                outcome = 'claimed' if result == 'claimed' else 'new_recording'
                return result
            if result not in {'busy', 'closing'}:
                outcome = result if result in {'in_use', 'overlap'} else 'error'
                return 'busy'
        outcome = 'still_storing' if result == 'closing' else 'no_answer'
        return 'busy'
    finally:
        _waiting -= 1
        record_wait(outcome, clock() - started)
        logger.info('event=listen_producer_wait outcome=%s seconds=%.1f', outcome, clock() - started)
