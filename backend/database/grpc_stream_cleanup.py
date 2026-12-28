"""Cancel abandoned gRPC streams on their own thread, never inside a garbage collection.

gRPC starts a thread to fetch call credentials while it holds the channel lock, and waits for that thread to
start. A collection inside the new thread can finalize an abandoned stream, and the finalizer cancels the call,
which needs the same channel lock. Neither side can continue, and every later call on the channel waits behind
them (SCA-11400). grpcio 1.86.1 still does this, so an upgrade is not a fix.
"""

import logging
import os
import threading
from contextlib import suppress
from queue import SimpleQueue
from types import SimpleNamespace
from typing import Any

from grpc import _channel  # type: ignore[reportPrivateUsage]

logger = logging.getLogger(__name__)

_installed = False


def install_stream_cleanup() -> None:
    """Replace the stream finalizer for every channel in this process, including channels made later.

    Importing starts no thread: the first stream opened in a process starts it, so a process that forks first
    gets its own.
    """
    global _installed
    if _installed:
        return
    _installed = True
    stream_type: Any = getattr(_channel, '_MultiThreadedRendezvous')
    open_stream = stream_type.__init__
    cancel_stream = stream_type.__del__
    # SimpleQueue.put is reentrant and takes no Python lock, so a finalizer may call it anywhere.
    abandoned: SimpleQueue[Any] = SimpleQueue()
    worker_pid = 0

    def cancel_abandoned() -> None:
        while True:
            try:
                cancel_stream(abandoned.get())
            except Exception as error:
                logger.warning('grpc_stream_cleanup failed exception_type=%s', type(error).__name__)

    def initialize(stream: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal worker_pid
        open_stream(stream, *args, **kwargs)
        # gRPC builds the stream after it releases the channel lock, so starting a thread here is safe.
        if worker_pid != os.getpid():
            with suppress(RuntimeError):  # no thread to spare: the next stream tries again
                threading.Thread(target=cancel_abandoned, name='grpc-stream-cleanup', daemon=True).start()
                worker_pid = os.getpid()

    def finalize(stream: Any) -> None:
        # A finished stream has a status code and nothing to cancel. Queue its parts, not the dying object.
        if stream._state.code is None:
            abandoned.put(SimpleNamespace(_state=stream._state, _call=stream._call))

    stream_type.__init__ = initialize
    stream_type.__del__ = finalize
