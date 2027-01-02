"""Independent bounded discovery cursors for assignment and durable follow-ups."""

import logging
import random
import time
from typing import Any

from config.batch_pipeline import (
    PROJECTION_DISCOVERY_STRIPES,
    projection_discovery_stripe,
    projection_pagination_enabled,
    projection_recent_discovery_seconds,
    projection_striping_enabled,
)
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# A main cursor that has not wrapped for this long starts again at a new random point.
MAIN_PASS_SECONDS = 1800.0
RECENT_OFFERED_PRUNE = 4096
MAIN_RESTART_HEAD_SHARE = 0.125


class ProjectionDiscovery:
    def __init__(
        self, store, *, states: tuple[str, ...] | None = None, recent: bool = False, on_page=None, outbox_coverage=None
    ):
        self.store = store
        self.on_page = on_page
        self.outbox_coverage = outbox_coverage
        self.after = None
        # A random phase can interrupt the chronological scan without discarding its progress.
        self.head_after = None
        self.head_pass = False
        # Assignment discovery opts in to a second, stateless read of the newest commits.
        # It shares each page with the main cursor, so the page holds no more rows.
        self.recent = recent
        # segment -> time offered by the recent read; one offer per row per process.
        self.offered: dict[str, float] = {}
        # Rows of the last page that the newest-commits read offered (the rest came from the main
        # cursor). Observation only: the sweep labels what it writes with the read that found it.
        self.newest_rows: frozenset[str] = frozenset()
        # Diagnostics only (SCA-6814 sweep shadow): every row the page queries of the last ``next``/``newest``
        # call streamed, before the offered-row and outbox filters, as (segment, document or None, 'newest'|'main').
        # Collected only when the caller passes ``snapshots``; None otherwise. Never read by discovery.
        self.streamed: list[tuple[str, Any, str]] | None = None
        self.random = random.random
        self.pass_started = time.time()
        # None keeps the store's default drain states and its exact legacy call.
        self.states = states
        self.outbox_was_covered: bool | None = None
        self.stripe = projection_discovery_stripe()
        self.seeded = False
        # Clock-filtered pages use a different order and cursor shape.
        self.due_mode = False
        self.clock_mode = None
        self.recent_failed = False

    def next(
        self,
        limit: int = 100,
        due_before: float | None = None,
        *,
        exclude_async: bool = False,
        followup_due_before: float | None = None,
        snapshots: dict | None = None,
    ) -> list[str]:
        if due_before is not None and followup_due_before is not None:
            raise ValueError('finish and follow-up discovery clocks cannot be combined')
        clock_mode = 'followup' if followup_due_before is not None else 'finish' if due_before is not None else None
        due_mode = clock_mode is not None
        cutoff = followup_due_before if followup_due_before is not None else due_before
        # Whatever this call returns, no row of an earlier page is still "found by the newest read".
        self.newest_rows = frozenset()
        self.streamed = [] if snapshots is not None else None
        if clock_mode != self.clock_mode:
            # A cursor from one ordering is meaningless in the other.
            self.clock_mode, self.due_mode, self.after, self.seeded = clock_mode, due_mode, None, False
            self.head_after, self.head_pass = None, False
        scope: dict[str, Any] = {} if self.states is None else {'states': self.states}
        if due_mode:
            scope['followup_due_before' if clock_mode == 'followup' else 'due_before'] = cutoff
        if exclude_async:
            scope['exclude_async'] = True
        if not projection_pagination_enabled():
            self.after = None
            self.seeded = True
            self.head_after, self.head_pass = None, False
            if scope:
                return self.read_page(limit=limit, after=None, snapshots=snapshots, **scope)[0]
            options = {} if snapshots is None else {'snapshots': snapshots}
            rows = self.store.projection_pending(limit=limit, **options)
            self.observe(rows, scope)
            if self.streamed is not None and snapshots is not None:
                self.streamed.extend((sid, snapshots.get(sid), 'main') for sid in rows)
            return rows
        if self.outbox_coverage is not None:
            covered = self.outbox_coverage() is True
            coverage_lost = self.outbox_was_covered is True and not covered
            self.outbox_was_covered = covered
            if coverage_lost:
                # Covered rows are filtered after the raw page advances its
                # cursor. Once that filter is unavailable, restart at the head
                # so legacy discovery does not wait for a complete wrap.
                self.after, self.seeded, self.pass_started = None, True, time.time()
                self.head_after = None
            if covered:
                scope['include_outbox'] = True
        striped = projection_striping_enabled()
        recent_on = self.recent and not due_mode and projection_recent_discovery_seconds() > 0
        retain_head = recent_on and striped
        if not retain_head:
            self.head_after, self.head_pass = None, False
        after = self.after
        seeding = not self.seeded and after is None and striped
        head_pass = self.head_pass
        if after is None:
            head_pass = retain_head and (not seeding or self.stripe == 0)
        if head_pass and after is None and self.head_after is not None:
            after = self.head_after
        elif seeding:
            _, head, _ = self.read_page(limit=1, after=None, **scope)
            if head is not None:
                oldest = float(head[0])
                # A timestamp-only cursor includes every tie at the lower bound.
                ceiling = float(cutoff) if cutoff is not None else time.time()
                if clock_mode == 'finish':
                    ceiling = min(ceiling, time.time())
                offset = oldest + max(0.0, ceiling - oldest) * self.stripe / PROJECTION_DISCOVERY_STRIPES
                after = (offset,) if due_mode else (offset, '')
        if retain_head and self.seeded and time.time() - self.pass_started > MAIN_PASS_SECONDS:
            # The main cursor has not reached the newest row for a whole pass period: rows
            # arrive as fast as it reads. Rows before every process's start point would
            # then wait for a wrap that never comes, so start again at a new random point.
            # One restart in eight selects the chronological scan. Resume its cursor so an
            # old prefix that fills the entire pass cannot hide the rest of the log.
            # The others use a continuous point, not one of the 4096 buckets.
            head = self.random() < MAIN_RESTART_HEAD_SHARE
            self.stripe = 0 if head else self.random() * PROJECTION_DISCOVERY_STRIPES
            self.after, self.seeded, self.pass_started = None, False, time.time()
            return self.next(
                limit,
                due_before,
                exclude_async=exclude_async,
                followup_due_before=followup_due_before,
                snapshots=snapshots,
            )
        newest, read = self.recent_page(limit, scope, snapshots=snapshots) if recent_on else ([], 0)
        if read:
            limit = max(1, limit - read)
        segments, after, read = self.read_page(limit=limit, after=after, snapshots=snapshots, **scope)
        if not read and seeding:
            # Sparse/short collections or clock skew: do not waste a sweep tick.
            # An empty random phase falls back to the saved chronological pass. An
            # empty chronological page reached the end and can start a fresh pass.
            fallback = self.head_after if retain_head and not head_pass else None
            segments, after, _ = self.read_page(limit=limit, after=fallback, snapshots=snapshots, **scope)
            head_pass = retain_head
        # Commit the hint only after a successful query. Errors retry this page.
        self.after = after
        self.head_pass = head_pass
        if head_pass:
            self.head_after = after
        self.seeded = True
        if after is None or seeding:
            self.pass_started = time.time()
        self.newest_rows = frozenset(newest)
        if newest:
            now = time.time()
            for segment in newest:
                self.offered[segment] = now
            seen = set(newest)
            return newest + [segment for segment in segments if segment not in seen]
        return segments

    def newest(self, limit: int = 100, *, snapshots: dict | None = None) -> list[str] | None:
        """Only the newest-commits half of ``next``; the main cursor keeps its place.

        For a pass whose read of the old stock is paced
        (``push_pace.stock_interval_seconds``). ``None`` means that read is off
        here or has just failed, and the caller must read a whole page instead: a paced pass
        never reads nothing because of it."""
        if (
            limit < 2  # too small for a newest-commits half page: ``recent_page`` would read nothing
            or not self.recent
            or self.clock_mode is not None
            or not projection_pagination_enabled()
            or projection_recent_discovery_seconds() <= 0
        ):
            return None
        scope: dict[str, Any] = {} if self.states is None else {'states': self.states}
        if self.outbox_coverage is not None and self.outbox_coverage() is True:
            scope['include_outbox'] = True
        self.recent_failed = False
        self.streamed = [] if snapshots is not None else None
        rows, _ = self.recent_page(limit, scope, snapshots=snapshots)
        if self.recent_failed:
            return None
        now = time.time()
        for segment in rows:
            self.offered[segment] = now
        self.newest_rows = frozenset(rows)
        return rows

    def observe(self, rows: list[str], scope: dict) -> None:
        if self.on_page is not None:
            # This is diagnostic only. A failed observer cannot alter discovery or its cursor.
            try:
                self.on_page(rows, 'due' if 'followup_due_before' in scope else 'legacy')
            except Exception:
                logger.debug('Projection discovery observer failed; page and cursor unchanged')

    def read_page(self, *, snapshots: dict | None = None, read: str = 'main', **scope):
        options = {} if snapshots is None else {'snapshots': {}}
        if scope.pop('include_outbox', False):
            page = self.store.projection_page_with_outbox(**scope, **options)
        else:
            page = self.store.projection_page(**scope, **options)
        rows, cursor = page[:2]
        self.observe(rows, scope)
        if snapshots is not None and self.streamed is not None:
            # Every row this query read and billed, including rows filtered below or by the caller.
            self.streamed.extend((sid, options['snapshots'].get(sid), read) for sid in rows)
        visible = [sid for sid in rows if sid not in page[2]] if len(page) == 3 else rows
        if snapshots is not None:
            # A backend without Firestore snapshots leaves rows unhinted.
            snapshots.update((sid, options['snapshots'][sid]) for sid in visible if sid in options['snapshots'])
        return visible, cursor, len(rows)

    def recent_page(self, limit: int, scope: dict, *, snapshots: dict | None = None) -> tuple[list[str], int]:
        """Rows from the newest commits this process has not offered yet, and rows read.

        Each tick reads up to half a page, oldest first, from a random point in the last
        `projection_recent_discovery_seconds`. There is no cursor: replicas land on
        different points and a restarted process behaves like any other. A row is offered
        here once per process run: its entry outlives its time in the window. The memory
        is per process, so a restart can offer a row once more. A failed query costs only
        this half page."""
        window = projection_recent_discovery_seconds()
        if limit < 2:
            return [], 0
        now = time.time()
        if len(self.offered) > RECENT_OFFERED_PRUNE:
            self.offered = {name: at for name, at in self.offered.items() if now - at <= 2 * window}
        try:
            start = now - window + window * self.random()
            recent_snapshots = None if snapshots is None else {}
            segments, _, read = self.read_page(
                limit=limit // 2, after=(start, ''), snapshots=recent_snapshots, read='newest', **scope
            )
        except Exception:
            # The main cursor still reads this tick; record that the newest-commits read did not.
            self.recent_failed = True
            record_fallback(
                component='firestore_read',
                from_mode='recent_discovery',
                to_mode='main_cursor',
                reason='unavailable',
                outcome='degraded',
                log=logger,
            )
            return [], 0
        # Kept for two windows: a commit stamp up to one window ahead of this clock cannot
        # bring a row back after its entry has gone.
        offered = [name for name in segments if name not in self.offered or now - self.offered[name] > 2 * window]
        if snapshots is not None and recent_snapshots is not None:
            snapshots.update((sid, recent_snapshots[sid]) for sid in offered)
        return offered, read
