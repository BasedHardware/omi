"""Process-wide marker: this listen pod has begun draining (SIGTERM).

Set by the SIGTERM handler. Once set, uvicorn closes every client websocket with 1012 and tears down
live sessions; any provider leg that dies from then on died because of our
restart, not because the provider failed. ``LiveLegOutcome`` censors those
deaths so a rolling restart cannot feed the cost-gate burst detector.
The marker is one-way for the life of the process.
"""

from __future__ import annotations

import signal
import threading
import time
from typing import Any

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


def install_drain_signal_marker() -> None:
    """Chain the server's SIGTERM handler; set the marker first, change nothing else.

    Called while importing ``main``. uvicorn (0.30, ``Server.capture_signals``)
    installs its exit handler with ``signal.signal`` *before* ``config.load()``
    imports the app, so ``previous`` is uvicorn's handler and graceful
    shutdown is unchanged; the FSR loop-lease handler relies on the same order.
    """
    global _installed
    if _installed or threading.current_thread() is not threading.main_thread():
        return
    previous = signal.getsignal(signal.SIGTERM)

    def handle(signum: int, frame: Any) -> None:
        mark_draining()
        if callable(previous):
            previous(signum, frame)
        elif previous == signal.SIG_DFL:
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    signal.signal(signal.SIGTERM, handle)
    _installed = True
