"""The ordered merge's head wait: a retry when it ends, and counters for the two parts that shorten it.

Both parts are switched for an owner by rule ``commit_wake`` (``timer_on``, ``skip_on``): the same
rule that makes the worker send the commit wake, so an owner is on the push path as a whole or not
at all.

Head-wait timer. A ready result behind an earlier unit with no result commits once it has
been ready for the head wait, but nothing used to try again at that moment: the commit waited for
another unit of the owner to finish or for a discovery pass to reach the owner. ``WaitTimers`` holds
one timer per owner and drains that owner when its wait ends. The timer is a hint held in memory.
The merge transaction still decides every commit, so a duplicate or early timer commits nothing it
should not, and a lost one (restart, full table) leaves the owner to ready discovery, as before.

Units of many owners finish in one GPU flight, so their waits end in the same second. Timers are
therefore spread over ``SPREAD_SECONDS``, at most ``DRAIN_CONCURRENCY`` of their drains run at once,
and a drain that fails (transaction contention) is tried again after each of ``RETRY_DELAYS``.

The gone-head skip lives in ``utils.batch_pipeline.merge``; its counter is here so the worker
exports both through one collector list.
"""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable

from prometheus_client import Counter

from config import reliability_experiments
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.executors import start_background_task

logger = logging.getLogger(__name__)


def timer_on(owner_id: str) -> bool:
    """The head-wait timer is on for this owner (rule commit_wake)."""
    return reliability_experiments.enabled(reliability_experiments.COMMIT_WAKE_FLAG_KEY, owner_id)


def skip_on(owner_id: str) -> bool:
    """The gone-head skip is on for this owner (rule commit_wake). Named apart from ``timer_on`` so
    each part is tested alone; in a deployed process the two always answer the same."""
    return reliability_experiments.enabled(reliability_experiments.COMMIT_WAKE_FLAG_KEY, owner_id)


def retryable(error: BaseException) -> bool:
    """A failed drain worth one more try: contention and other passing faults. A privacy fence
    refuses the owner again every time until an account action lifts it, so it is not."""
    return not isinstance(error, BatchPrivacyBlocked)


TASK_NAME = 'batch_merge_wait_timer'
# Owners with a timer set. Past it a refused owner is left to ready discovery.
MAX_OWNERS = 4096
# After the wait ends: clock difference between the process that stamped ready_at and this one.
MARGIN_SECONDS = 1.0
# A timer never sleeps longer than this, whatever instant it was given.
MAX_SLEEP_SECONDS = 3600.0
# Timers whose waits end together fire over this long, not in the same instant.
SPREAD_SECONDS = 2.0
# Timer drains running at once in one process; the others wait their turn.
DRAIN_CONCURRENCY = 2
# A failed timer drain is tried again after each of these, then left to ready discovery.
RETRY_DELAYS = (2.0, 5.0)

TIMER_OUTCOMES = frozenset({'armed', 'dropped_full', 'fired', 'retried', 'error'})
GONE_REASONS = frozenset({'dead', 'not_due', 'aged'})
SOURCES = frozenset({'gpu_pump', 'ordered_merge'})

TIMERS = Counter(
    'omi_batch_pipeline_merge_wait_timer_total',
    'Ordered-merge head-wait timers by outcome (head-wait timer, rule commit_wake)',
    ['outcome'],
)
GONE_SKIPS = Counter(
    'omi_batch_pipeline_merge_gone_head_skips_total',
    'Commits that skipped the head wait behind units that cannot arrive within it (gone-head skip, rule commit_wake)',
    ['reason', 'source'],
)
COLLECTORS = (TIMERS, GONE_SKIPS)


def timer(outcome: str) -> None:
    try:
        TIMERS.labels(outcome if outcome in TIMER_OUTCOMES else 'error').inc()
    except Exception:
        pass


def gone_head_skip(reason: str, source: str) -> None:
    try:
        GONE_SKIPS.labels(reason if reason in GONE_REASONS else 'other', source if source in SOURCES else 'other').inc()
    except Exception:
        pass


class WaitTimers:
    """One pending retry per owner, on the running event loop."""

    def __init__(
        self,
        drain: Callable[[str], Awaitable[None]],
        *,
        max_owners: int = MAX_OWNERS,
        margin: float = MARGIN_SECONDS,
        retry_delays: tuple[float, ...] = RETRY_DELAYS,
        concurrency: int = DRAIN_CONCURRENCY,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        spread: Callable[[], float] = lambda: random.uniform(0.0, SPREAD_SECONDS),
    ):
        self._drain = drain
        self._max_owners = max_owners
        self._margin = margin
        self._retry_delays = retry_delays
        self._concurrency = concurrency
        self._clock = clock
        self._sleep = sleep
        self._spread = spread
        self._tasks: dict[str, asyncio.Task] = {}
        # Timers past their sleep: waiting for a drain slot or draining. Counted against the bound
        # and cancelled on close, like the sleeping ones.
        self._draining: set[asyncio.Task] = set()
        self._gate: asyncio.Semaphore | None = None
        self._closed = False

    def __len__(self) -> int:
        return len(self._tasks)

    def arm(self, owner_id: str, due_at: float) -> bool:
        """Drain ``owner_id`` once ``due_at`` (epoch seconds) has passed. False when no timer was added."""
        delay = min(MAX_SLEEP_SECONDS, max(0.0, due_at - self._clock()) + self._margin + self._spread())
        return self._start(owner_id, delay, 0)

    def _start(self, owner_id: str, delay: float, attempt: int) -> bool:
        if self._closed or not owner_id:
            return False
        if owner_id in self._tasks:
            # The first timer is for the owner's longest-waiting row; its drain re-arms for the next.
            return False
        if len(self._tasks) + len(self._draining) >= self._max_owners:
            timer('dropped_full')
            return False
        # Tracked, and its reads carry their own Firestore origin (task:batch_merge_wait_timer).
        task = start_background_task(self._run(owner_id, delay, attempt), name=TASK_NAME)
        self._tasks[owner_id] = task
        timer('retried' if attempt else 'armed')
        return True

    async def _run(self, owner_id: str, delay: float, attempt: int) -> None:
        try:
            await self._sleep(delay)
        finally:
            # Out of the table before the drain, so the drain's own refusal can set the next timer.
            self._tasks.pop(owner_id, None)
        if self._gate is None:
            self._gate = asyncio.Semaphore(self._concurrency)
        current = asyncio.current_task()
        if current is not None:
            self._draining.add(current)
        try:
            async with self._gate:
                timer('fired')
                await self._drain(owner_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # The rows stay result_ready. Try again a little later; after the last try, ready
            # discovery or the owner's next unit commits them, as before this rule. The retry takes
            # over this drain's own slot, so a full table cannot refuse it.
            if current is not None:
                self._draining.discard(current)
            retried = (
                retryable(error)
                and attempt < len(self._retry_delays)
                and self._start(owner_id, self._retry_delays[attempt] + self._spread(), attempt + 1)
            )
            if not retried:
                timer('error')
            logger.warning(
                'event=batch_merge_wait_timer outcome=%s attempt=%d exception_type=%s',
                'retry' if retried else 'gave_up',
                attempt + 1,
                type(error).__name__,
            )
        finally:
            if current is not None:
                self._draining.discard(current)

    async def close(self) -> None:
        """Cancel every timer, sleeping or draining; none is durable, so nothing else needs undoing.

        A drain cancelled here may have committed without sending its wake: the row is durable and the
        wake is a hint."""
        self._closed = True
        tasks = [*self._tasks.values(), *self._draining]
        self._tasks.clear()
        self._draining.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
