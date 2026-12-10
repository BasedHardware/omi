"""Use one already-reserved decode from a waiting lane during a dispatch RPC.

The calling thread is the exclusive model owner throughout. Only the VAD spans
of the very same prepared attempt can be consumed. At most one short unit's
spans survive between flights, and no waveform is fetched here.
"""

from __future__ import annotations

import threading
import weakref

MAX_LOOKAHEAD_AUDIO_SECONDS = 30


class DispatchVad:
    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = None
        self._spans = None
        self._valid = None

    def offer(self, prepared, valid):
        handle = prepared.handles[0]
        if handle.item.duration_seconds > MAX_LOOKAHEAD_AUDIO_SECONDS or handle.item.shadow:
            return
        with self._lock:
            previous = self._waiting() if self._waiting else None
            if previous is None or previous.cancelled:
                self._waiting = weakref.ref(prepared)
                self._spans = None
                self._valid = valid

    def consume(self, prepared):
        with self._lock:
            if self._waiting is None or self._waiting() is not prepared:
                return None
            spans = self._spans
            self._waiting = self._spans = self._valid = None
            return spans

    def candidate(self):
        with self._lock:
            if self._waiting is None or self._valid is None or self._spans is not None:
                return None
            prepared = self._waiting()
            if prepared is None or prepared.cancelled or not self._valid():
                return None
            ready = prepared.future
            return prepared if ready is not None and ready.done() and not ready.cancelled() else None

    def save(self, prepared, spans):
        with self._lock:
            if (
                not prepared.cancelled
                and self._waiting is not None
                and self._waiting() is prepared
                and self._valid is not None
                and self._valid()
            ):
                self._spans = spans
