"""One pending drain per WebSocket connection.

websockets 17.4 dropped the lock that 12.0 held around ``_drain`` in its legacy protocol, but ``_drain_helper``
still allows one waiter. When the peer reads slowly, a second writer or the automatic pong then raises
AssertionError and the connection is lost. Uvicorn's server and our dials share this protocol class.
"""

import asyncio
import functools

from websockets.legacy.protocol import WebSocketCommonProtocol

# Checked against this version. tests/unit/test_websocket_write_lock.py fails on another one: if it no longer
# needs the lock, delete this module and its callers.
CHECKED_VERSION = '17.4'


def serialize_websocket_drains() -> None:
    """Call once at process start, before the first connection."""
    drain = WebSocketCommonProtocol._drain  # pyright: ignore[reportPrivateUsage]  # the library has no public hook
    if hasattr(drain, '__wrapped__'):
        return

    @functools.wraps(drain)
    async def serialized(self: WebSocketCommonProtocol) -> None:
        # Not ``_drain_lock``: 12.0 already holds its own lock of that name here.
        async with vars(self).setdefault('_omi_drain_lock', asyncio.Lock()):
            await drain(self)

    WebSocketCommonProtocol._drain = serialized  # pyright: ignore[reportPrivateUsage]
