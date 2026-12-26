"""Paged, concurrent daily-summary tick (SCA-6618).

The legacy tick re-read each partition's whole recipient list every 15 minutes and served
it in barrier batches of eight, one cohort at a time. A 22.9k-recipient New York partition
then spent its tick on ~46k reads (user docs plus deletion markers) and served almost nobody.

This engine reads one uid-ordered page from the saved frontier, keeps ``CONCURRENCY``
recaps in flight with no barrier, and takes each dispatch round-robin across due cohorts,
so an old backlog gets an equal share of the slots and every slot once newer cohorts drain.
Reads run in the background, one per cohort at most: a cohort whose page or retry lookup is
slow yields its turn, and ready cohorts keep dispatching until the tick's deadline.

The cursor schema is unchanged: ``part.uid`` stays the inclusive lower bound of unfinished
rows, so the kill switch and an image rollback read what this engine saves.

Crash replay. Completions finish out of order, but the schema has one frontier per partition,
so it can only be the smallest unfinished uid. If recipient A is still in flight when B through
H finish, every save holds the frontier at A. A process that dies then restarts at A and
re-dispatches B through H, and any later rows it had finished, up to the page cached when it
died: about one page and the in-flight rows at most. Those replays send nothing twice. The
per-day recap lock declines a day another worker owns. If Redis lost the lock, the by-date
guard returns the stored recap without generating, and a normal (not retry) row only pushes a
recap it created. Owed retries are saved with every checkpoint and survive the restart; a
replayed row that is owed a retry is served once, as a retry.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from utils.executors import db_executor, run_blocking
from utils.other import daily_summary_metrics
from utils.other import daily_summary_budget as summary_budget

logger = logging.getLogger(__name__)

# Default on; false/0/off/no restores the legacy full-read, batch-barrier tick.
DAILY_SUMMARY_PAGED_COHORTS_ENV = 'DAILY_SUMMARY_PAGED_COHORTS_ENABLED'
PAGE_SIZE = 200
# The legacy batch size. Eight in flight plus the twelve abandoned workers the job tolerates
# (DAILY_SUMMARY_MAX_ABANDONED_USERS) still fit the 24-thread postprocess pool.
CONCURRENCY = 8
_OFF = frozenset({'false', '0', 'off', 'no'})


def enabled() -> bool:
    return (os.getenv(DAILY_SUMMARY_PAGED_COHORTS_ENV) or '').strip().lower() not in _OFF


def eligible(cohorts: List[summary_budget.DueCohort]) -> bool:
    """A legacy rotated cursor keeps the legacy engine for its tick."""
    return enabled() and not any(c.legacy for c in cohorts)


@dataclass
class _Lane:
    """One cohort's active partition this tick. Only unfinished work reaches the checkpoint."""

    cohort: summary_budget.DueCohort
    stats: Any
    remaining: int = 0
    loaded: bool = False
    failed: bool = False
    next_uid: Optional[str] = None  # first uid of the next page; None once walked
    rows: Deque[tuple] = field(default_factory=deque)
    retries: Deque[tuple] = field(default_factory=deque)
    in_flight: Dict[str, bool] = field(default_factory=dict)  # uid -> normal row
    reading: bool = False  # a page or retry read is running; the lane yields its turn
    dispatched_new: int = 0  # page rows sent this tick; each uid at most once a tick
    dispatched_retry: int = 0
    reads_deferred: int = 0  # reads the tick's deadline cut off

    def __post_init__(self) -> None:
        self.remaining = len(self.cohort.parts)

    @property
    def part(self) -> summary_budget.RecipientPartition:
        return self.cohort.parts[0]

    def sync(self) -> None:
        """Write the frontier: the smallest unfinished normal uid, else the next page."""
        if not self.loaded:
            return
        part = self.part
        pending = [uid for uid, normal in self.in_flight.items() if normal] + [str(r[0]) for r in self.rows]
        if pending:
            part.uid, part.retry_only = min(pending), False
        elif self.next_uid is not None:
            part.uid, part.retry_only = self.next_uid, False
        else:
            part.uid, part.retry_only = '', True

    def drained(self) -> bool:
        return (
            self.loaded
            and not self.in_flight
            and (self.failed or (not self.rows and not self.retries and self.next_uid is None))
        )

    def finish(self) -> None:
        """Legacy partition exit: a failed read keeps its place at the back; owed retries follow."""
        self.sync()
        part = self.cohort.parts.pop(0)
        self.remaining -= 1
        failed, self.loaded, self.failed = self.failed, False, False
        self.rows.clear()
        self.retries.clear()
        if failed:
            self.cohort.parts.append(part)
        elif part.retry_recipients:
            part.retry_only, part.uid = True, ''
            self.cohort.parts.append(part)


class PagedTick:
    def __init__(
        self,
        now: datetime,
        cohorts: List[summary_budget.DueCohort],
        *,
        deadline: float,
        clock: Callable[[], float],
        checkpoint: bool,
        send: Callable[..., Any],
        read_page: Callable[..., Tuple[List[tuple], Optional[str]]],
        read_retries: Callable[..., List[tuple]],
        new_stats: Callable[[], Any],
        max_abandoned: int,
        fallback: Callable[..., None],
        outcome: Callable[..., Any],
    ) -> None:
        self.now = now
        self.lanes = [_Lane(cohort, new_stats()) for cohort in cohorts]
        self.rotation: Deque[_Lane] = deque(self.lanes)
        self.deadline = deadline
        self.clock = clock
        self.checkpoint = checkpoint
        self.send = send
        self.read_page = read_page
        self.read_retries = read_retries
        self.max_abandoned = max_abandoned
        self.fallback = fallback
        self.outcome = outcome
        self.errors: List[str] = []
        self.tasks: Dict['asyncio.Future[bool]', Tuple[_Lane, tuple, bool]] = {}
        self.reads: Dict['asyncio.Future[bool]', _Lane] = {}
        self.completions = 0

    async def save(self) -> None:
        if not self.checkpoint:
            return
        for lane in self.lanes:
            lane.sync()
        # As in the legacy tick, the lane whose turn is next leads after a restart; visited ones follow.
        order = [lane for lane in self.rotation if lane.remaining] + [
            lane for lane in self.rotation if not lane.remaining
        ]
        cursor = summary_budget.schedule_cursor(self.now, [lane.cohort for lane in order])
        await run_blocking(db_executor, summary_budget.write_job_cursor, summary_budget.job_cursor_key(), cursor)

    def _abandoned(self) -> int:
        return sum(lane.stats.timed_out for lane in self.lanes)

    async def _query(self, lane: _Lane, fn: Callable[..., Any], *args: Any) -> Any:
        lane.stats.recipient_queries += 1
        try:
            return await asyncio.wait_for(
                run_blocking(db_executor, fn, *args), timeout=max(0, self.deadline - self.clock())
            )
        except Exception as exc:
            if isinstance(exc, (asyncio.TimeoutError, TimeoutError)) and self.clock() >= self.deadline:
                # The tick ran out, not the query: keep the frontier and resume it next tick.
                lane.reads_deferred += 1
                logger.warning(
                    'daily_summary_recipient_read_deferred hour=%s reason=budget cohort_utc=%s',
                    lane.part.hour,
                    lane.cohort.at.isoformat(),
                )
                return None
            lane.stats.groups_failed += 1
            lane.failed = True
            self.errors.append(str(exc) or type(exc).__name__)
            logger.error('daily_summary_group_failed hour=%s reason=user_query error=%s', lane.part.hour, exc)
            return None

    async def _load(self, lane: _Lane) -> bool:
        part = lane.part
        lane.loaded = True
        lane.stats.groups_attempted += 1
        lane.next_uid = None if part.retry_only else part.uid
        prior = sorted(part.retry_recipients)
        if prior:
            rows = await self._query(lane, self.read_retries, prior, part.zones, part.hour)
            if rows is None:
                return False
            found = {str(row[0]) for row in rows}
            # Recipients who opted out or moved out of the partition are no longer due.
            part.retry_recipients = {uid: flag for uid, flag in part.retry_recipients.items() if uid in found}
            lane.retries.extend(rows)
            lane.stats.recipient_docs_selected += len(rows)
            daily_summary_metrics.RECIPIENTS.labels(outcome='selected').inc(len(rows))
        lane.stats.retry_recipients = part.retry_recipients
        lane.stats.prior_retry_uids = frozenset(part.retry_recipients)
        return False

    async def _page(self, lane: _Lane) -> bool:
        """Read the next page. True when the frontier moved, so the caller saves it."""
        part = lane.part
        result = await self._query(lane, self.read_page, part.zones, part.hour, lane.next_uid or None, PAGE_SIZE)
        if result is None:
            return False
        rows, lane.next_uid = result
        lane.stats.recipient_docs_selected += len(rows)
        # Owed retries come from the by-id read, never twice.
        rows = [row for row in rows if str(row[0]) not in part.retry_recipients]
        lane.rows.extend(rows)
        daily_summary_metrics.RECIPIENTS.labels(outcome='selected').inc(len(rows))
        return True

    def _read(self, lane: _Lane, read: Any) -> None:
        lane.reading = True
        self.reads[asyncio.ensure_future(read)] = lane

    def _next(self, lane: _Lane) -> Optional[Tuple[tuple, bool]]:
        """The lane's next recipient; None while it reads, waits on in-flight work, or is done.

        Never awaits: a lane that needs a read starts it in the background and yields its turn,
        so a slow page or retry lookup in one cohort cannot hold another cohort's dispatches.
        """
        while lane.remaining and not lane.reading:
            if not lane.loaded:
                self._read(lane, self._load(lane))
            elif lane.drained():
                lane.finish()
            elif lane.failed or lane.in_flight and not lane.rows and not lane.retries and lane.next_uid is None:
                return None
            elif lane.retries:
                return lane.retries.popleft(), False
            elif lane.rows:
                return lane.rows.popleft(), True
            elif self.clock() >= self.deadline:
                return None
            else:
                self._read(lane, self._page(lane))
        return None

    def _pick(self) -> Optional[Tuple[_Lane, tuple, bool]]:
        rotation = self.rotation
        for _ in range(len(rotation)):
            lane = rotation[0]
            rotation.rotate(-1)
            picked = self._next(lane)
            if picked is not None:
                return (lane, *picked)
        return None

    def _dispatch(self, lane: _Lane, row: tuple, normal: bool) -> None:
        uid = str(row[0])
        part = lane.part
        user = (*row, lane.cohort.at, part.retry_recipients.get(uid, False), uid in lane.stats.prior_retry_uids)
        task = asyncio.ensure_future(self.send([user], deadline=self.deadline, stats=lane.stats, target_hour=part.hour))
        self.tasks[task] = (lane, row, normal)
        lane.in_flight[uid] = normal
        if normal:
            lane.dispatched_new += 1
        else:
            lane.dispatched_retry += 1

    async def _settle(self, *, every: bool = False) -> None:
        done, _ = await asyncio.wait(
            [*self.tasks, *self.reads], return_when=asyncio.ALL_COMPLETED if every else asyncio.FIRST_COMPLETED
        )
        for task in done:
            if task in self.reads:
                # Reads finish by the deadline (``_query``); saves stay on this one coroutine, in order.
                self.reads.pop(task).reading = False
                if task.result():
                    await self.save()
                continue
            lane, row, normal = self.tasks.pop(task)
            lane.in_flight.pop(str(row[0]), None)
            try:
                served = task.result() or lane.stats.timed_out >= self.max_abandoned
            except Exception as exc:
                # Keep the row on the frontier and isolate the partition, as the legacy turn does.
                logger.error('daily_summary_paged_send_raised hour=%s error=%s', lane.part.hour, exc)
                self.errors.append(str(exc) or type(exc).__name__)
                served, lane.failed = False, True
            if not served:
                # The deadline passed before the send began; the row stays owed.
                (lane.rows if normal else lane.retries).appendleft(row)
            self.completions += 1
            if self.completions % CONCURRENCY == 0:
                await self.save()

    async def run(self) -> None:
        while self.clock() < self.deadline and self._abandoned() < self.max_abandoned:
            if len(self.tasks) >= CONCURRENCY:
                await self._settle()
                continue
            picked = self._pick()
            if picked is not None:
                self._dispatch(*picked)
            elif self.tasks or self.reads:
                await self._settle()
            else:
                break
        if self.tasks or self.reads:
            await self._settle(every=True)
        for lane in self.lanes:
            # Retire a partition the last completions drained; never start a read past the budget.
            if lane.remaining and lane.drained():
                lane.finish()
        await self.save()

    async def serve(self) -> Any:
        await self.run()
        errors, complete = _report(self, self.fallback)
        return self.outcome(ok=not errors, error_text='; '.join(errors) or None, complete=complete)


def _report(tick: PagedTick, fallback: Callable[..., None]) -> Tuple[List[str], bool]:
    """Legacy job-end accounting. Returns ``(errors, every cohort finished)``."""
    errors = list(tick.errors)
    unvisited = [lane for lane in tick.lanes if lane.remaining]
    if unvisited:
        errors.append('daily summary budget exhausted')
        fallback(from_mode='full_run', to_mode='resumable_tail', reason='timeout', outcome='degraded')
    for lane in unvisited:
        skipped = len(lane.rows) + len(lane.retries)
        lane.stats.skipped_for_budget += skipped
        daily_summary_metrics.RECIPIENTS.labels(outcome='skipped_budget').inc(skipped)
        logger.warning(
            'daily_summary_group_budget_exhausted hour=%s served=%d deferred=%d more_pages=%s resume_uid=%s '
            'cohort_utc=%s',
            lane.part.hour,
            lane.stats.attempted,
            skipped,
            lane.next_uid is not None,
            lane.part.uid,
            lane.cohort.at.isoformat(),
        )
    for lane in tick.lanes:
        if lane.stats.retry_pending:
            errors.append(f'{lane.stats.retry_pending} user send(s) failed cohort_utc={lane.cohort.at.isoformat()}')
        cohort = lane.cohort
        complete = not cohort.parts
        lane.stats.retry_recipients = {uid: flag for p in cohort.parts for uid, flag in p.retry_recipients.items()}
        daily_summary_metrics.COHORT_COMPLETE.labels(outcome='complete' if complete else 'incomplete').inc()
        logger.info(
            'daily_summary_job_summary complete=%s %s cohort_utc=%s cursor_age_seconds=%s resumed=%s engine=paged '
            'dispatched_new=%d dispatched_retry=%d reads_deferred=%d',
            complete,
            lane.stats.as_log(),
            cohort.at.isoformat(),
            (tick.now - cohort.at).total_seconds(),
            cohort.resumed,
            lane.dispatched_new,
            lane.dispatched_retry,
            lane.reads_deferred,
        )
    return errors, all(not lane.cohort.parts for lane in tick.lanes)
