"""Process-wide marker: this listen pod has begun draining (SIGTERM).

Set by the SIGTERM handler. Once set, Listen closes client websockets with 1012 and tears down
live sessions; any provider leg that dies from then on died because of our
restart, not because the provider failed. ``LiveLegOutcome`` censors those
deaths so a rolling restart cannot feed the cost-gate burst detector.
The marker is one-way for the life of the process.
"""

from __future__ import annotations

import asyncio
from functools import partial
import signal
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from utils.ws_drain import ListenDrain

_drain_started_at: float | None = None
_installed = False


def mark_draining() -> None:
    global _drain_started_at
    if _drain_started_at is None:
        _drain_started_at = time.monotonic()


def is_draining() -> bool:
    return _drain_started_at is not None


def drain_elapsed() -> float:
    return 0.0 if _drain_started_at is None else time.monotonic() - _drain_started_at


def install_drain_signal_marker(listen: ListenDrain | None = None) -> None:
    """Mark TERM immediately, giving accepted Listen sockets time to handshake.

    Uvicorn installs its exit handler before importing main. Its shutdown
    calls fail_connection and closes TCP without waiting for a peer echo.
    Keep the loop running until the application closes or the budget expires.
    """
    global _installed
    if _installed or threading.current_thread() is not threading.main_thread():
        return
    previous = signal.getsignal(signal.SIGTERM)

    scheduled = False

    def handle(signum: int, frame: Any) -> None:
        nonlocal scheduled
        mark_draining()
        if callable(previous):
            if scheduled:
                return
            if listen is not None and (listen.open_sockets or listen.draining):
                try:
                    loop = asyncio.get_running_loop()
                    scheduled = True
                    loop.call_soon_threadsafe(listen.terminate, partial(previous, signum, None))
                    return
                except RuntimeError:
                    # Still deliver TERM if the server loop has stopped.
                    pass
            previous(signum, frame)
        elif previous == signal.SIG_DFL:
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    signal.signal(signal.SIGTERM, handle)
    _installed = True
