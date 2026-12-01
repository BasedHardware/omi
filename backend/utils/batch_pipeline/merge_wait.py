"""The ordered merge's head wait: a retry when it ends, and counters for the two rules that shorten it.

Rule ``merge_wait_timer``. A ready result behind an earlier unit with no result commits once it has
been ready for the head wait, but nothing used to try again at that moment: the commit waited for
another unit of the owner to finish or for a discovery pass to reach the owner. ``WaitTimers`` holds
one timer per owner and drains that owner when its wait ends. The timer is a hint held in memory.
The merge transaction still decides every commit, so a duplicate or early timer commits nothing it
should not, and a lost one (restart, full table) leaves the owner to ready discovery, as before.

Rule ``merge_gone_head_skip`` lives in ``utils.batch_pipeline.merge``; its counter is here so the
worker exports both through one collector list.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from prometheus_client import Counter

from utils.executors import start_background_task

logger = logging.getLogger(__name__)

TASK_NAME = 'batch_merge_wait_timer'
# Owners with a timer set. Past it a refused owner is left to ready discovery.
MAX_OWNERS = 4096
# After the wait ends: clock difference between the process that stamped ready_at and this one.
MARGIN_SECONDS = 1.0
# A timer never sleeps longer than this, whatever instant it was given.
MAX_SLEEP_SECONDS = 3600.0

TIMER_OUTCOMES = frozenset({'armed', 'dropped_full', 'fired', 'error'})
GONE_REASONS = frozenset({'dead', 'not_due', 'aged'})
SOURCES = frozenset({'gpu_pump', 'ordered_merge'})

TIMERS = Counter(
    'omi_batch_pipeline_merge_wait_timer_total',
    'Ordered-merge head-wait timers by outcome (rule merge_wait_timer)',
    ['outcome'],
)
GONE_SKIPS = Counter(
    'omi_batch_pipeline_merge_gone_head_skips_total',
    'Commits that skipped the head wait behind units that cannot arrive within it (rule merge_gone_head_skip)',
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
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._drain = drain
        self._max_owners = max_owners
        self._margin = margin
        self._clock = clock
        self._sleep = sleep
        self._tasks: dict[str, asyncio.Task] = {}
        self._closed = False

    def __len__(self) -> int:
        return len(self._tasks)

    def arm(self, owner_id: str, due_at: float) -> bool:
        """Drain ``owner_id`` once ``due_at`` (epoch seconds) has passed. False when no timer was added."""
        if self._closed or not owner_id:
            return False
        if owner_id in self._tasks:
            # The first timer is for the owner's longest-waiting row; its drain re-arms for the next.
            return False
        if len(self._tasks) >= self._max_owners:
            timer('dropped_full')
            return False
        delay = min(MAX_SLEEP_SECONDS, max(0.0, due_at - self._clock()) + self._margin)
        # Tracked, and its reads carry their own Firestore origin (task:batch_merge_wait_timer).
        task = start_background_task(self._run(owner_id, delay), name=TASK_NAME)
        self._tasks[owner_id] = task
        timer('armed')
        return True

    async def _run(self, owner_id: str, delay: float) -> None:
        try:
            await self._sleep(delay)
        finally:
            # Out of the table before the drain, so the drain's own refusal can set the next timer.
            self._tasks.pop(owner_id, None)
        try:
            timer('fired')
            await self._drain(owner_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # The rows stay result_ready; ready discovery or the owner's next unit commits them.
            timer('error')
            logger.warning('event=batch_merge_wait_timer outcome=retry exception_type=%s', type(error).__name__)

    async def close(self) -> None:
        """Cancel every pending timer; none is durable, so nothing else needs undoing."""
        self._closed = True
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
