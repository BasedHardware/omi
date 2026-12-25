"""Limits for WebSocket peers that can go quiet (speech suppliers, pusher, realtime relays).

Two behaviours of the pinned ``websockets`` make an ordinary timeout insufficient:

- ``close()`` swallows cancellation and then waits up to three more ``close_timeout`` periods, so
  ``asyncio.timeout(2)`` around it returns after 22 seconds.
- ``send()`` waits for buffer space without a limit, and the keepalive ping waits behind it, so
  ``ping_timeout`` never fires for a peer that stopped reading.

Dropping the TCP connection ends both.
"""

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

# A speech supplier is closed after its drain, when nothing is owed in either direction.
PROVIDER_CLOSE_SECONDS = 2.0
# How long a supplier may accept no queued audio during a drain before that audio counts as undelivered.
PROVIDER_SEND_DRAIN_SECONDS = 10.0


def drop(ws: Any) -> None:
    """Drop the TCP connection now. A blocked ``send`` or ``recv`` then raises ``ConnectionClosed``."""
    abort = getattr(ws, 'abort', None)
    if not callable(abort):
        abort = getattr(getattr(ws, 'transport', None), 'abort', None)
    if callable(abort):
        try:
            abort()
        except Exception as error:
            logger.warning('peer connection abort failed: %s', type(error).__name__)


async def close_within(ws: Any, seconds: float, *args: Any) -> bool:
    """Close ``ws`` in at most ``seconds``, then drop it. True only when the close completed.

    Bytes that ``send`` accepted but the peer has not read are lost on a drop, so finish or requeue
    anything still owed before calling.
    """
    if seconds <= 0:
        drop(ws)
        return False
    closing = asyncio.ensure_future(ws.close(*args))
    closed = False
    try:
        await asyncio.wait({closing}, timeout=seconds)
        if closing.done() and not closing.cancelled():
            error = closing.exception()
            if error is not None:
                logger.warning('peer connection close failed: %s', type(error).__name__)
            closed = error is None and getattr(ws, 'closed', True) is not False
    finally:
        if not closed:
            drop(ws)
            closing.cancel()
    return closed


def peer_confirmed_close(ws: Any) -> bool:
    """True when the peer answered our close, so it has read every frame sent before it.

    A dropped or lost connection also reads as closed, and a peer that closed first may not have read our
    last frames. In both cases a ``send`` that returned only proves the bytes reached a local buffer.
    """
    return getattr(ws, 'close_rcvd', ws) is not None and not getattr(ws, 'close_rcvd_then_sent', False)


def will_write(ws: Any) -> bool:
    """True when the next ``send`` hands its frame to the transport before it can wait or fail.

    After that a failure or cancellation leaves delivery unknown. On a connection that already ended,
    ``send`` raises before writing, so the frame was certainly not delivered.
    """
    return getattr(ws, 'open', False) is True


async def send_within(ws: Any, data: Any, seconds: float) -> None:
    """``ws.send(data)``, dropping a peer that leaves no buffer space for ``seconds``.

    The blocked ``send`` raises ``ConnectionClosed``, so callers keep the unsent data through the
    same path as any other lost connection.
    """
    limit = asyncio.get_running_loop().call_later(seconds, drop, ws)
    try:
        await ws.send(data)
    finally:
        limit.cancel()
