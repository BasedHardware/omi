"""Per-flight lease-grant receipts for the GPU worker's submit recheck (SCA-5987 PR C).

A unit's lease-time admission backs its GPU launch only while it is at most the
window old on this process's monotonic clock, measured from just before its
admission request was sent (an upper bound on the age of the server's decision),
and while the lease is not known lost. The worker enforces that at the model
handoff and before every downstream GPU launch; anything else takes the
synchronous recheck. Process-local and per flight: nothing here is persisted.

PR B's speculative receipts, which this file used to hold, were deleted after the
grant window's readback (SCA-5987).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from utils.batch_pipeline import worker_metrics

ALLOWED = 'allowed'


class ReceiptRefused(Exception):
    """The handoff gate found a grant-backed row past the bound or lost. Nothing was launched."""

    def __init__(self, segments: Iterable[str], *, lost: Iterable[str] = ()):
        self.segments = frozenset(segments)
        self.lost = frozenset(lost)
        super().__init__(f'{len(self.segments)} grant-backed rows past the bound')


class GrantReceipts:
    """SCA-5987 PR C: this flight's lease-time admission grants as the receipt source.

    A grant backs a unit's GPU launch only while it is at most ``max_age`` seconds old on this
    process's monotonic clock, measured from just before its admission request was sent (an upper
    bound on the age of the server's decision), and while the lease is not known lost. The worker
    enforces that at the model handoff and again before downstream GPU work; anything else takes
    the synchronous recheck. Nothing is requested: the grants already exist.
    """

    _COUNTED = {
        'used': 'skipped',
        'expired': 'too_old',
        'missing': 'unknown',
        'lost': 'lost',  # at assembly: outside the age histogram, inside the coverage denominator
        'lost_at_launch': 'launch_lost',  # sampled at assembly, then lost: already in the histogram
        'converted': 'converted',
        'left_context_sync': 'left_context_sync',
        'fallback': 'fallback',
    }

    def __init__(
        self,
        granted: dict[str, float],
        max_age: float,
        *,
        lost: Callable[[str], bool] = lambda segment: False,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not max_age > 0:
            raise ValueError('grant window must be positive')
        self._granted = dict(granted)
        self.max_age = float(max_age)
        self._lost = lost
        self.clock = clock
        self.enabled = True
        self.closed = False
        self.used: set[str] = set()

    def answer(self, segment: str) -> tuple[str, float | None]:
        if self._lost(segment):
            return 'lost', None
        sent = self._granted.get(segment)
        if sent is None:
            return 'missing', None
        return ALLOWED, sent

    def is_lost(self, segment: str) -> bool:
        return self._lost(segment)

    def age(self, sent_at: float) -> float:
        return self.clock() - sent_at

    def disable(self) -> None:
        self.enabled = False

    def close(self) -> None:
        self.closed = True
        self.enabled = False

    def count(self, outcome: str, amount: int = 1) -> None:
        label = self._COUNTED.get(outcome)
        if label is not None:
            worker_metrics.dispatch_grant_window(label, amount)

    @staticmethod
    def assembly(outcome: str, age: float) -> None:
        worker_metrics.dispatch_grant_age(age)

    def downstream(self, segments: Iterable[str]) -> set[str]:
        """Units whose grant no longer backs downstream GPU work: past the window, unknown or lost."""
        now = self.clock()
        late = set()
        for segment in segments:
            sent = self._granted.get(segment)
            if sent is None or self._lost(segment) or not 0 <= now - sent <= self.max_age:
                late.add(segment)
        return late
