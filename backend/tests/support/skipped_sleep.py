"""A stalled dependency that costs the test no wall time."""

from __future__ import annotations

import time

import pytest


class SkippedSleep:
    """Advance ``time.monotonic`` by the requested delay instead of waiting for it.

    Use it where a fake dependency blocks for a whole deadline and the code under
    test measures that with ``time.monotonic()``. Elapsed-time assertions keep
    their meaning because every reader sees the skipped seconds as spent.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch):
        self._skipped = 0.0
        real_monotonic = time.monotonic
        monkeypatch.setattr(time, 'monotonic', lambda: real_monotonic() + self._skipped)

    def sleep(self, seconds: float) -> None:
        self._skipped += max(0.0, seconds)
