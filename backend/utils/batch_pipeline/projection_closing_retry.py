"""A closing attempt that failed is tried again by the process that made it (rule ``commit_wake``).

A row's follow-up attempt finishes its parts and then closes the upload (``complete``): that step
publishes the End checkpoint's batch receipt and stamps the mark the conversation builder waits on.
An attempt a walk asked for (``owed``, ``targeted``) that ends ``retry``, ``claim_busy`` or ``timeout``
used to be left to a later follow-up discovery read, which rule batch_scan_pace makes rarer.

With the rule on for the row's owner the scheduler tries the row again itself: after each of
``RETRY_DELAYS`` (stretched by up to ``RETRY_JITTER``), through its ordinary queue, so every try takes
the same slots, segment claim and receipt fences as any attempt. At most ``MAX_RETRY_ROWS`` rows wait
at once. Nothing is durable: the row stays in the result log, so a retry lost to a restart, a full
table or its last try is found by the discovery read exactly as before. Nothing starts once the
scheduler has closed.

A ``timeout`` gets one further try only, after the longest delay: the step the attempt gave up on may
still be running on its worker thread (the deadline cancels the wait, not the thread), and a
dependency that stalled for the whole deadline rarely answers two seconds later. The receipt
transactions fence the overlap, as they do when a discovery read repeats such a row.

The rule is read by the retry's own timer before it sleeps, never by the attempt, so a failed attempt
ends and frees its slot exactly as it did before, whatever the rule says.

Not retried: ``blocked`` (a fence that refuses again until something else changes) and ``incomplete``
(other units of the upload are outstanding; the last unit's own attempt closes it). A discovered
row's failure stays the discovery read's to repeat.

The owner is never read for this. A walk names the owner of the rows it hands over
(``OwnerHints``), and an attempt that got as far as its own read knows it from the row.
"""

from __future__ import annotations

import asyncio
import logging
import random
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from dataclasses import dataclass
from typing import Any

from prometheus_client import Counter

from config import reliability_experiments

logger = logging.getLogger(__name__)

RETRIED = 'retried'
RETRY_OUTCOMES = frozenset({'retry', 'claim_busy', 'timeout'})
# What started the failed attempt. A retried attempt that fails again is retried until the delays run out.
RETRY_SOURCES = frozenset({'owed', 'targeted', RETRIED})
# Seconds before each further try of one row; after the last one the row is left to the discovery read.
RETRY_DELAYS = (2.0, 6.0, 15.0)
# Each delay is stretched by a random share of itself up to this, so rows that failed together
# (one contended transaction, one busy claim) do not come back in the same instant.
RETRY_JITTER = 0.5
# Rows waiting for a retry in one process. Past it a failed row is left to the discovery read.
MAX_RETRY_ROWS = 256
# Rows whose owner a walk has named and whose attempt has not ended yet. Oldest leave first.
MAX_OWNER_HINTS = 4096
# The rule read at the start of a retry's timer. A flag store slower than this reads as off, so no
# timer waits on it for long.
ADMIT_TIMEOUT_SECONDS = 2.0
TASK_NAME = 'batch_projection_closing_retry'

RETRY_EVENTS = frozenset({'scheduled', 'fired', 'superseded', 'exhausted', 'dropped_full', 'owner_unknown', 'rule_off'})
RETRIES = Counter(
    'omi_batch_pipeline_projection_closing_retry_total',
    'In-process retries of failed owed or targeted closing attempts (rule commit_wake), by what happened',
    ['outcome'],
)


def count(event: str) -> None:
    try:
        RETRIES.labels(event if event in RETRY_EVENTS else 'other').inc()
    except Exception:
        pass


async def admitted(owner_id: str) -> bool:
    """Rule commit_wake admits the owner. Learned off the loop first, so a first check is not a miss."""
    key = reliability_experiments.COMMIT_WAKE_FLAG_KEY
    await reliability_experiments.warm(owner_id, key)
    return reliability_experiments.enabled(key, owner_id)


class OwnerHints:
    """Row -> owner, as told by the walk that handed the row to the follow-up scheduler.

    Walks run on worker threads and the scheduler on the event loop, hence the lock. Memory only:
    a row with no hint is simply not retried unless its attempt read the owner itself."""

    def __init__(self, limit: int = MAX_OWNER_HINTS):
        self._limit = limit
        self._lock = threading.Lock()
        self._owners: OrderedDict[str, str] = OrderedDict()

    def __len__(self) -> int:
        return len(self._owners)

    def note(self, owner_id: str, segments: Iterable[str]) -> None:
        if not owner_id:
            return
        with self._lock:
            for segment in segments:
                self._owners[segment] = owner_id
                self._owners.move_to_end(segment)
            while len(self._owners) > self._limit:
                self._owners.popitem(last=False)

    def get(self, segment: str) -> str | None:
        with self._lock:
            return self._owners.get(segment)

    def forget(self, segment: str) -> None:
        with self._lock:
            self._owners.pop(segment, None)

    def clear(self) -> None:
        with self._lock:
            self._owners.clear()


@dataclass
class Waiting:
    """One row in a retry series: who owns it and how many further tries have been set."""

    owner: str
    tries: int = 0


class ClosingRetries:
    """The rows of one follow-up scheduler that wait for another try. Event-loop only."""

    def __init__(
        self,
        relaunch: Callable[[str], bool],
        closed: Callable[[], bool],
        on_cancel: Callable[[], None],
        spawn: Callable[[Coroutine[Any, Any, None]], asyncio.Task],
        *,
        delays: tuple[float, ...] = RETRY_DELAYS,
        max_rows: int = MAX_RETRY_ROWS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] = lambda: random.uniform(0.0, RETRY_JITTER),
        admits: Callable[[str], Awaitable[bool]] = admitted,
    ):
        self._relaunch = relaunch
        self._closed = closed
        self._on_cancel = on_cancel
        # Starts a tracked background task (the scheduler's ``start_background_task``): process
        # shutdown cancels a sleeping timer like any follow-up, and its reads carry their own origin.
        self._spawn = spawn
        self._delays = delays
        self._max_rows = max_rows
        self._sleep = sleep
        self._jitter = jitter
        self._admits = admits
        # Row -> its series. A row stays here from its first failure until an attempt settles it.
        self.rows: dict[str, Waiting] = {}
        # Row -> its timer (reading the rule, then asleep); at most one per row.
        self.timers: dict[str, asyncio.Task] = {}
        self._closing = False

    def __len__(self) -> int:
        return len(self.rows)

    def forget(self, segment: str) -> None:
        """The row needs no further try. A timer still asleep for it wakes, finds this and does nothing."""
        self.rows.pop(segment, None)

    def settle(self, segment: str, outcome: str, source: str, owner_id: str | None) -> bool:
        """An attempt for ``segment`` ended. True when a timer for another try is set or already waiting.

        Never awaits: the attempt that calls this ends as it always did. The timer reads the rule."""
        if outcome not in RETRY_OUTCOMES:
            self.forget(segment)
            return False
        row = self.rows.get(segment)
        if row is None and source not in RETRY_SOURCES:
            # A discovered row that fails is repeated by the discovery read, as before. A copy that
            # took over a row already in a series (below) continues that series instead.
            return False
        if self._closing or self._closed():
            self.forget(segment)
            return False
        owner = owner_id or (row.owner if row is not None else None)
        if not owner:
            count('owner_unknown')
            self.forget(segment)
            return False
        if segment in self.timers:
            # A second copy of the row failed while a timer already waits: that timer is its retry.
            if row is None:
                self.rows[segment] = Waiting(owner, 1)
            return True
        made = row.tries if row is not None else 0
        if outcome == 'timeout':
            # One further try, after the longest delay (module docstring).
            made = max(made, len(self._delays) - 1)
        if made >= len(self._delays):
            count('exhausted')
            self.forget(segment)
            logger.info('event=batch_projection_closing_retry outcome=exhausted tries=%d last=%s', made, outcome)
            return False
        if row is None and max(len(self.rows), len(self.timers)) >= self._max_rows:
            count('dropped_full')
            return False
        delay = self._delays[made] * (1.0 + max(0.0, self._jitter()))
        self.rows[segment] = Waiting(owner, made + 1)
        self.timers[segment] = self._spawn(self._wait(segment, owner, delay))
        return True

    async def _wait(self, segment: str, owner: str, delay: float) -> None:
        try:
            try:
                # ``asyncio.timeout``, not ``wait_for``: on Python 3.11 ``wait_for`` can swallow a
                # cancellation that lands as its inner call finishes, and this timer must end on one.
                async with asyncio.timeout(ADMIT_TIMEOUT_SECONDS):
                    on = await self._admits(owner)
            except Exception:
                on = False  # A switch never fails the path it guards; a slow one reads as off.
            if not on:
                count('rule_off')
                self.timers.pop(segment, None)
                self.forget(segment)
                return
            count('scheduled')
            await self._sleep(delay)
        except asyncio.CancelledError:
            self.timers.pop(segment, None)
            if not self._closing:
                # Background tasks are being cancelled (shutdown): nothing may start after it.
                self._on_cancel()
            raise
        self.timers.pop(segment, None)
        if self._closing or self._closed() or segment not in self.rows:
            return
        if self._relaunch(segment):
            count('fired')
        else:
            # Another attempt for the row is queued or running. Its result continues the series
            # (a further failure takes the next delay) or ends it.
            count('superseded')

    def close(self) -> None:
        """Cancel every timer. None is durable, so nothing else needs undoing."""
        self._closing = True
        timers, self.timers = list(self.timers.values()), {}
        self.rows.clear()
        for task in timers:
            task.cancel()
