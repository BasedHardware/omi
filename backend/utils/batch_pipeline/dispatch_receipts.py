"""Per-flight speculative dispatch receipts for the GPU worker (SCA-5987 PR B).

A receipt is a write-free authorize-compute answer requested ahead of the ASR
handoff, so the recheck overlaps GPU work instead of blocking it. It is used
only when the server explicitly acknowledged the speculative route and only
while it is at most ``RECEIPT_MAX_AGE_SECONDS`` old on this process's monotonic
clock, measured from just before the request was sent (an upper bound on the
age since the server issued it). Anything else takes the synchronous recheck.

Process-local and per flight: nothing here is persisted, and a closed flight
drops every late answer.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from typing import Any

from utils.batch_pipeline import worker_metrics

# David 2026-12-15: a cancel or erase may take up to 2 s longer to stop GPU work.
RECEIPT_MAX_AGE_SECONDS = 2.0
# A receipt older than this when its microbatch is assembled is not offered to the
# handoff gate; the unit takes the synchronous recheck instead (outcome ``stale``).
# Keeps gate refusals, which end receipts for the whole flight, rare.
RECEIPT_USE_SECONDS = 1.0
LEASES_PER_CALL = 4

ALLOWED = 'allowed'
SYNC_REQUIRED = 'sync_required'
UNACKNOWLEDGED = 'unacknowledged'
ERROR = 'error'


class ReceiptRefused(Exception):
    """The handoff gate found a receipt-backed row past the bound. Nothing was launched."""

    def __init__(self, segments: Iterable[str], *, lost: Iterable[str] = ()):
        self.segments = frozenset(segments)
        self.lost = frozenset(lost)
        super().__init__(f'{len(self.segments)} receipt-backed rows past the bound')


class DispatchReceipts:
    """Speculative receipts for one flight's leases.

    ``send(leases)`` is the compute client's ``speculative`` call: a dict with
    ``allowed``/``sync_required`` when acknowledged, None when not. ``submit(fn)``
    runs it off the model thread and returns a Future.
    """

    max_age = RECEIPT_MAX_AGE_SECONDS
    use_age = RECEIPT_USE_SECONDS

    def __init__(
        self,
        leases: dict[str, Any],
        send: Callable[[list[Any]], dict | None],
        submit: Callable[[Callable[[], None]], Future],
        *,
        lost: Callable[[str], bool] = lambda segment: False,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._leases = dict(leases)
        self._lost = lost
        self._send = send
        self._submit = submit
        self.clock = clock
        self._lock = threading.Lock()
        self._seq = 0
        # segment -> latest request seq; segment -> (seq, sent_at, outcome)
        self._latest: dict[str, int] = {}
        self._answers: dict[str, tuple[int, float, str]] = {}
        self._futures: dict[int, Future] = {}
        self.enabled = True
        self.closed = False
        # Segments whose ASR launched on a receipt: each needs the synchronous
        # post-ASR pass before any downstream GPU work, even after disable().
        self.used: set[str] = set()
        self.requests = 0

    def request(self, segments: Iterable[str]) -> None:
        """Ask for fresh receipts; at most one outstanding request per segment."""
        with self._lock:
            if not self.enabled or self.closed:
                return
            wanted = []
            for segment in segments:
                if segment not in self._leases or segment in wanted:
                    continue
                seq = self._latest.get(segment)
                if seq is not None and seq in self._futures and not self._futures[seq].done():
                    continue
                wanted.append(segment)
            calls = [wanted[i : i + LEASES_PER_CALL] for i in range(0, len(wanted), LEASES_PER_CALL)]
            planned = []
            for call in calls:
                self._seq += 1
                for segment in call:
                    self._latest[segment] = self._seq
                planned.append((self._seq, call))
        for seq, call in planned:
            leases = [self._leases[segment] for segment in call]
            future = self._submit(lambda seq=seq, call=call, leases=leases: self._run(seq, call, leases))
            with self._lock:
                self.requests += 1
                self._futures[seq] = future

    def _run(self, seq: int, call: list[str], leases: list[Any]) -> None:
        sent_at = self.clock()
        try:
            answer = self._send(leases)
        except Exception:
            answer = ERROR
        # Every completion, even after the flight stopped waiting or closed: the coverage curve.
        worker_metrics.dispatch_receipt_rtt(self.clock() - sent_at)
        with self._lock:
            if self.closed:
                return
            if answer is None:
                # A server without the route (rollback or skew) ran no policy. Stop asking.
                self.enabled = False
            for segment in call:
                if self._latest.get(segment) != seq:
                    continue  # superseded by a newer request
                if answer is None:
                    outcome = UNACKNOWLEDGED
                elif answer == ERROR:
                    outcome = ERROR
                elif segment in answer.get('allowed', ()):
                    outcome = ALLOWED
                else:
                    outcome = SYNC_REQUIRED
                self._answers[segment] = (seq, sent_at, outcome)

    def wait(self, segments: Iterable[str], timeout: float) -> None:
        """Block until the outstanding requests for these segments answer, up to timeout."""
        deadline = self.clock() + max(0.0, timeout)
        with self._lock:
            futures = [
                self._futures[self._latest[segment]]
                for segment in segments
                if segment in self._latest and self._latest[segment] in self._futures
            ]
        for future in futures:
            remaining = deadline - self.clock()
            if remaining <= 0:
                return
            try:
                future.result(timeout=remaining)
            except Exception:
                pass

    def answer(self, segment: str) -> tuple[str, float | None]:
        """(outcome, sent_at) of the latest request, or ('missing', None)."""
        if self._lost(segment):
            return 'missing', None
        with self._lock:
            seq = self._latest.get(segment)
            entry = self._answers.get(segment)
            if seq is None or entry is None or entry[0] != seq:
                return 'missing', None
            return entry[2], entry[1]

    def is_lost(self, segment: str) -> bool:
        """The live lease-loss state, read at the handoff."""
        return self._lost(segment)

    def age(self, sent_at: float) -> float:
        return self.clock() - sent_at

    def disable(self) -> None:
        with self._lock:
            self.enabled = False

    # Telemetry and the downstream fence, shared with GrantReceipts (SCA-5987 PR C).
    @staticmethod
    def count(outcome: str, amount: int = 1) -> None:
        worker_metrics.dispatch_receipt('lost' if outcome == 'lost_at_launch' else outcome, amount)

    @staticmethod
    def handoff(age: float) -> None:
        worker_metrics.dispatch_receipt_age(age)

    @staticmethod
    def assembly(outcome: str, age: float) -> None:
        worker_metrics.dispatch_receipt_assembly_age(outcome, age)

    def downstream(self, segments: Iterable[str]) -> set[str]:
        """Receipt-backed units that need a synchronous check before downstream GPU work: all of them."""
        return set(segments)

    def close(self) -> None:
        """End of flight: late answers are dropped; queued requests are cancelled."""
        with self._lock:
            self.closed = True
            self.enabled = False
            futures = list(self._futures.values())
        for future in futures:
            future.cancel()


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
        'stale': 'too_old',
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
        self.max_age = self.use_age = float(max_age)
        self._lost = lost
        self.clock = clock
        self.enabled = True
        self.closed = False
        self.used: set[str] = set()

    def request(self, segments: Iterable[str]) -> None:
        """Nothing to ask: the lease-time grants are the receipts."""

    def wait(self, segments: Iterable[str], timeout: float) -> None:
        """Nothing outstanding."""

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
    def handoff(age: float) -> None:
        """Grant ages are observed at assembly, once per submit decision."""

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
