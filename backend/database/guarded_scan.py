"""Bounded maintenance scans that one bad row cannot stop (SCA-7909).

A bounded loop reads the oldest due rows a page at a time and hands each to its handler. Before this
helper, one row that raised, or a page of rows the handler left due, sat at the head and every later
pass stopped there (BasedHardware/omi#27881; the staging reaper and artifact cleanup from 2026-12-02).

``GuardedScan.run`` gives every loop the same contract:

- Each row's handler runs in its own ``try``. A raising row is counted as ``error``, logged with the
  loop name and exception type only (never an id), and the scan moves on to the next row. Exception
  types in ``propagate`` (a caller's read or time budget) still end the pass.
- The handler says what happened to the row: ``PROGRESSED`` (it left the scan predicate), ``STAYED``
  (still due), or ``HELD`` (still due and must be offered first on the next pass, e.g. a unit waiting
  for a vendor slot, so oldest-first holds).
- ``min_interval_seconds`` paces a loop that is called more often than it needs to run (per process).
- A pass reads past rows that stayed: while a page was full it reads the next page after the last
  row's ``key`` until ``progress_budget`` rows progressed, ``max_pages`` pages were read, the deadline
  passed or ``stop()`` is true. A pass whose rows progress reads one page, as before.
- Across passes a process-local cursor resumes where the last pass ended (just before its first held
  row, if any, unless that row is where the pass started and the pass read every page it may or
  reached the end); a short page means the scan reached the end of the due rows and the next pass starts at
  the head again. So rows that stay never block the rows behind them on later passes either. The cursor
  is only a starting point: it is lost on restart (the next pass starts at the head), each replica keeps
  its own, and every handler re-reads and re-checks its row before writing.

Kill switch: ``OMI_GUARDED_SCAN_LEGACY`` lists loop names (or ``all``) that go back to the previous scan
shape: one page from the head per pass, no cursor. The per-row ``try`` stays; without it the previous
behaviour is the outage this module exists for.

Progress is exported per loop: ``omi_scan_loop_rows_total{loop,outcome}`` (``progressed|stayed|error``),
``omi_scan_loop_last_pass_timestamp_seconds{loop}``, ``omi_scan_loop_last_progress_timestamp_seconds{loop}`` and
``omi_scan_loop_saturated_passes_total{loop}`` (a paging pass that left due rows unread).
The two gauges only move forward, so ``max by (loop)`` across replicas is the freshest value even while a
former leader keeps exporting its last one. One ``event=scan_loop_pass`` line per pass carries the counts.
"""

from __future__ import annotations

from collections import Counter as Tally
from dataclasses import dataclass, field
import enum
import logging
import os
import threading
import time
import weakref
from typing import Any, Callable, Generic, Hashable, Iterable, TypeVar

from prometheus_client import Counter, Gauge

logger = logging.getLogger(__name__)

LEGACY_ENV = 'OMI_GUARDED_SCAN_LEGACY'
# Row errors logged one line each per pass; the pass line carries every error by type.
MAX_ERROR_LINES_PER_PASS = 5

ROWS = Counter('omi_scan_loop_rows_total', 'Rows handled by a bounded scan loop, by outcome', ['loop', 'outcome'])
LAST_PASS = Gauge(
    'omi_scan_loop_last_pass_timestamp_seconds',
    'Unix time a bounded scan loop last finished a pass',
    ['loop'],
    multiprocess_mode='livemax',
)
LAST_PROGRESS = Gauge(
    'omi_scan_loop_last_progress_timestamp_seconds',
    'Unix time a bounded scan loop last moved a row out of its scan',
    ['loop'],
    multiprocess_mode='livemax',
)

# A paging pass that ended with due rows it did not read: it read every page it may, or hit its deadline,
# stop condition or a propagated budget. No progress on a saturated pass means rows are stuck, not idle.
SATURATED = Counter(
    'omi_scan_loop_saturated_passes_total', 'Bounded scan passes that ended with due rows left unread', ['loop']
)

# For services that serve a private registry (the GKE batch worker and record-seal worker).
COLLECTORS = (ROWS, LAST_PASS, LAST_PROGRESS, SATURATED)

Row = TypeVar('Row')


class Outcome(enum.Enum):
    PROGRESSED = 'progressed'
    STAYED = 'stayed'
    HELD = 'held'  # Stayed, and the next pass starts no later than this row.


# Every scan in this process, so tests can start each one at the head (cursors are process-local).
_SCANS: 'weakref.WeakSet[GuardedScan]' = weakref.WeakSet()
# Other process-local scan cursors (a loop that pages outside ``GuardedScan.run``) register their reset here.
_OTHER_RESETS: list[Callable[[], None]] = []


def on_reset_all(reset: Callable[[], None]) -> None:
    _OTHER_RESETS.append(reset)


def reset_all_cursors() -> None:
    """Start every scan in this process at the head. For tests that run one loop against several stores."""
    for scan in list(_SCANS):
        scan.reset()
    for reset in _OTHER_RESETS:
        reset()


def legacy(loop: str) -> bool:
    """True when the kill switch returns ``loop`` to one page from the head; read on every pass."""
    names = {name.strip() for name in os.getenv(LEGACY_ENV, '').split(',') if name.strip()}
    return 'all' in names or loop in names


@dataclass
class ScanPass:
    loop: str
    read: int = 0  # Rows the page queries returned (the Firestore read count of the scan itself).
    scanned: int = 0  # Rows handed to the handler.
    progressed: int = 0
    stayed: int = 0
    error: int = 0
    pages: int = 0
    complete: bool = False  # The pass reached a short page: no due rows were left unread.
    mode: str = 'guarded'
    errors: Tally = field(default_factory=Tally)
    extra: Tally = field(default_factory=Tally)

    def log_fields(self) -> str:
        fields = [
            f'loop={self.loop}',
            f'mode={self.mode}',
            f'read={self.read}',
            f'scanned={self.scanned}',
            f'progressed={self.progressed}',
            f'stayed={self.stayed}',
            f'error={self.error}',
            f'pages={self.pages}',
            f'complete={str(self.complete).lower()}',
        ]
        fields.extend(f'{name}={count}' for name, count in sorted(self.extra.items()))
        if self.errors:
            fields.append('error_types=' + ','.join(f'{name}:{count}' for name, count in sorted(self.errors.items())))
        return ' '.join(fields)


class GuardedScan(Generic[Row]):
    """One loop's scan shape and its process-local resume cursor; thread-safe."""

    def __init__(
        self,
        loop: str,
        *,
        page_size: int,
        max_pages: int,
        progress_budget: int | None = None,
        deadline_seconds: float | None = None,
        min_interval_seconds: float = 0.0,
    ):
        if page_size < 1 or max_pages < 1:
            raise ValueError('page_size and max_pages must be positive')
        self.loop = loop
        SATURATED.labels(loop=loop)  # Exported at zero from the first scrape, so increase() sees the first pass.
        # Panel F4: the no-progress rule joins on this series, so a loop that never progresses after a start
        # must still export it. Starting at construction gives a fresh process one alert window of grace.
        LAST_PROGRESS.labels(loop=loop).set(time.time())
        self.page_size = page_size
        self.max_pages = max_pages
        # None: one page of progressed rows ends a pass (the page actually fetched, see ``run``).
        self.progress_budget = None if progress_budget is None else max(1, progress_budget)
        self.deadline_seconds = deadline_seconds
        self.min_interval_seconds = min_interval_seconds
        self._cursor: Any = None
        self._last_started: float | None = None
        self._lock = threading.Lock()
        _SCANS.add(self)

    def reset(self) -> None:
        with self._lock:
            self._cursor = None

    def resume(self, cursor: Any) -> None:
        """Start the next pass after ``cursor``, for a loop that keeps its cursor outside the process."""
        with self._lock:
            self._cursor = cursor

    @property
    def cursor(self) -> Any:
        with self._lock:
            return self._cursor

    def run(
        self,
        fetch: Callable[[Any, int], Iterable[Row]],
        handle: Callable[[Row], Outcome | bool | None],
        key: Callable[[Row], Hashable],
        *,
        stop: Callable[[], bool] | None = None,
        propagate: tuple[type[BaseException], ...] = (),
        catch: tuple[type[BaseException], ...] = (Exception,),
        extra: Tally | None = None,
        clock: Callable[[], float] = time.monotonic,
        log: bool = True,
        log_cursor: bool = False,
        page_size: int | None = None,
        max_pages: int | None = None,
        progress_budget: int | None = None,
    ) -> ScanPass:
        """Run one pass. ``fetch(after, limit)`` returns due rows after ``after`` (``None``: the head),
        oldest first; ``key(row)`` is the value the next page starts after. A handler that returns a
        bool means progressed (True) or stayed (False/None). A row error of a ``catch`` type is counted
        and the scan moves on; ``propagate`` types, anything outside ``catch`` and errors from ``fetch``
        (a failed page read is the caller's existing retry path) end the pass. ``page_size`` overrides the
        configured page for this pass; a caller whose fetch returns fewer rows than the configured page
        must pass it, or a full short fetch reads as the end of the due rows. ``max_pages`` and
        ``progress_budget`` override the configured bounds for this pass, for a caller that reads its
        bounds at pass time."""
        size = self.page_size if page_size is None else max(1, page_size)
        pages_cap = self.max_pages if max_pages is None else max(1, max_pages)
        if progress_budget is not None:
            budget = max(1, progress_budget)
        else:
            budget = size if self.progress_budget is None else self.progress_budget
        result = ScanPass(self.loop, extra=extra if extra is not None else Tally())
        is_legacy = legacy(self.loop)
        started = clock()
        with self._lock:
            if (
                not is_legacy
                and self._last_started is not None
                and started - self._last_started < self.min_interval_seconds
            ):
                result.mode = 'paced'  # Too soon after this process's last pass: no reads, no export.
                return result
            self._last_started = started
            if is_legacy:
                result.mode = 'legacy'
                self._cursor = None
            start = self._cursor
        after = start
        hold: Any = None  # The key just before the first held row (None: the head).
        held = False
        prev = start
        ended_early = False
        try:
            while result.pages < (1 if is_legacy else pages_cap):
                rows = list(fetch(after, size))
                result.pages += 1
                result.read += len(rows)
                for row in rows:
                    if (stop is not None and stop()) or self._past_deadline(started, clock):
                        ended_early = True
                        break
                    result.scanned += 1
                    outcome = self._handle(handle, row, result, propagate, catch)
                    if outcome is Outcome.HELD and not held:
                        held, hold = True, prev
                    prev = key(row)
                if ended_early:
                    break
                if len(rows) < size:
                    result.complete = True
                    break
                if result.progressed >= budget:
                    break
                after = prev
        finally:
            end = start
            if not is_legacy:
                with self._lock:
                    if held and (hold != start or (result.pages < pages_cap and not result.complete)):
                        # Held rows go first next pass: at a row past this pass's start (the scan still
                        # advances), or at the start when the pass stopped early. When the first held row
                        # is this pass's start and the pass read every page it may, or reached the end,
                        # resuming there would re-read the same rows forever: move on or wrap instead.
                        self._cursor = hold
                    elif result.complete and not ended_early:
                        self._cursor = None
                    else:
                        self._cursor = prev
                    end = self._cursor
            if log_cursor:
                # Use this pass's decision, before another pass can replace the shared cursor.
                if is_legacy:
                    movement = 'unchanged'
                elif result.complete and end is None:
                    movement = 'wrapped'
                else:
                    movement = 'unchanged' if end == start else 'advanced'
                result.extra[movement] = 1
            self._export(result, log)
        return result

    def run_rows(
        self,
        rows: Iterable[Row],
        handle: Callable[[Row], Outcome | bool | None],
        *,
        propagate: tuple[type[BaseException], ...] = (),
        catch: tuple[type[BaseException], ...] = (Exception,),
        extra: Tally | None = None,
        log: bool = True,
    ) -> ScanPass:
        """Guard and export one pass over rows a caller already chose (a hint list); no paging or cursor."""
        result = ScanPass(self.loop, extra=extra if extra is not None else Tally(), mode='rows')
        try:
            for row in rows:
                result.read += 1
                result.scanned += 1
                self._handle(handle, row, result, propagate, catch)
            result.complete = True
        finally:
            self._export(result, log)
        return result

    def export(self, result: ScanPass, *, log: bool = True) -> None:
        """Export a pass a caller drove itself (its own paging or fan-out) as this loop's pass."""
        self._export(result, log)

    def _past_deadline(self, started: float, clock: Callable[[], float]) -> bool:
        return self.deadline_seconds is not None and clock() - started >= self.deadline_seconds

    def _handle(self, handle, row, result: ScanPass, propagate, catch) -> Outcome:
        try:
            raw = handle(row)
        except propagate:
            raise
        except catch as error:
            result.error += 1
            result.errors[type(error).__name__] += 1
            if result.error <= MAX_ERROR_LINES_PER_PASS:
                logger.warning(
                    'event=scan_loop_row loop=%s outcome=error exception_type=%s', self.loop, type(error).__name__
                )
            return Outcome.STAYED
        outcome = raw if isinstance(raw, Outcome) else (Outcome.PROGRESSED if raw else Outcome.STAYED)
        if outcome is Outcome.PROGRESSED:
            result.progressed += 1
        else:
            result.stayed += 1
        return outcome

    def _export(self, result: ScanPass, log: bool) -> None:
        try:
            now = time.time()
            if result.progressed:
                ROWS.labels(loop=self.loop, outcome='progressed').inc(result.progressed)
            if result.stayed:
                ROWS.labels(loop=self.loop, outcome='stayed').inc(result.stayed)
            if result.error:
                ROWS.labels(loop=self.loop, outcome='error').inc(result.error)
            LAST_PASS.labels(loop=self.loop).set(now)
            if result.progressed:
                LAST_PROGRESS.labels(loop=self.loop).set(now)
            if result.mode in ('guarded', 'legacy') and not result.complete:
                SATURATED.labels(loop=self.loop).inc()
        except Exception:  # Telemetry never changes the scan's outcome.
            pass
        if log:
            logger.info('event=scan_loop_pass %s', result.log_fields())
