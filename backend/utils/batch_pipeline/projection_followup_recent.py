"""The follow-up scan split by age: a read of recently committed rows (rule ``batch_followup_recent_read``).

The follow-up discovery cursor pages every unfinished row (``persisted`` or ``ready``) in commit
order, on every serving process. Almost all of that stock is old: rows of uploads that cannot close
yet. Pacing the cursor (rule ``batch_scan_pace`` or its setting) makes that stock cheap to carry, but
the cursor is also the only thing that finds a follow-up a process lost (killed while it held the
reminder in memory), and a paced cursor finds it hours later.

This read is the other half. It looks only at rows committed between ``RECENT_MIN_AGE_SECONDS`` and
``RECENT_MAX_AGE_SECONDS`` ago, offers each one once and hands it to the ordinary follow-up attempt
(same slots, segment claim and receipt fences). The first 90 s are left to the push path (the walk
that wrote the text starts the follow-up itself); a row still unfinished after that is either waiting
for other units of its upload or lost, and one attempt tells which.

One process runs it: the serving maintenance leader, on its periodic pass. Every process running it
would put about as many visits on the recent rows as today's scan puts on the whole stock, so the
read is gated on a lease this process really holds (elected, unexpired), checked again right before
each read: a process whose lease has run out stops reading at once and does not wait for its next
pass to learn it. Where leases are switched off or the lease store is failing, nobody runs it and
the old-row cursor is the only finder, exactly as before. A new leader starts from the beginning of the window with an empty memory: a row offered
twice costs one attempt, a window never read would cost hours.

The read is a lap over the window, in commit order, ``RECENT_PAGES_PER_PASS`` pages per pass, and it
starts again at the window's old edge when it reaches the young edge. A lap, not a mark that only
moves forward: a row whose text is written late (its state was not ``persisted`` when a mark passed
its commit time) is still read by the next lap. What a lap has offered is remembered per row until
the row leaves the window.

Offered once: ``incomplete`` (other units outstanding), ``blocked``, ``completed`` and the rest are
final for this read. The sibling whose result arrives later starts the closing attempt itself, and
the old-row cursor remains the backstop. An attempt that broke (``retry``, ``timeout``) is offered
again on the next lap. ``claim_busy`` says another process holds the row's claim: that process is
either at work, and the row leaves the log, or was killed with the claim, which then outlives it by
up to the claim's lease. Such a row is offered again half a lease later, so the third offer falls
after the claim of a dead process has expired; ``RECENT_OFFERS_PER_ROW`` leaves one more after it.

The outcome that decides this is the outcome of the row's attempt, whichever queue of this process
ran it. A row the read meets while a wake, a walk, a retry or the old-row cursor holds it is not
queued a second time, and that attempt's end is settled here like one of the read's own: if it broke
or met a claim, the row is offered again. (Before, only the read's own attempts were settled, and a
row a pushed attempt held when the read met it was never offered again once that attempt had met a
dead process's claim.)

Offered rows start ahead of the rows the old-row cursor found, and only while no row a wake, a walk
or a retry of this process named is queued: a page of old rows mostly answers ``incomplete``, a lost
follow-up is among the recent ones, and a named row is never made to wait for either.

Nothing is durable and nothing new is queried: the page is ``projection_page`` as the cursor calls it
(same states, same order, same index), started at a commit time, with the young edge applied to the
rows read.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from prometheus_client import Counter, Histogram

from config import reliability_experiments
from config.batch_pipeline_leader import leader_lease_enabled
from config.policy import ProjectionPolicy
from database.batch_pipeline_projection_claim import LEASE_SECONDS
from database.batch_pipeline_store import PROJECTION_FINISH_STATES
from utils.batch_pipeline.projection_discovery import ProjectionDiscovery

logger = logging.getLogger(__name__)

# The scheduling source of a row this read offered (``..._outcomes_by_source_total``, ``text_to_closed``).
RECENT = 'recent'
# Rows committed between these two ages are read. Younger rows belong to the push path.
RECENT_MIN_AGE_SECONDS = 90.0
RECENT_MAX_AGE_SECONDS = 900.0
RECENT_PAGE_ROWS = 100
# Pages one pass reads. A lap over a full window (about 2,000 rows) then takes ten passes.
RECENT_PAGES_PER_PASS = 2
# Seconds between two reads of one process, whatever calls the scheduler in between.
RECENT_READ_SPACING_SECONDS = 10.0
# How long a pass's "this process leads" stays good for the read that follows it.
LEAD_FRESH_SECONDS = 60.0
# Offers of one row in all: the first, two more that carry a row whose attempt broke or met a claim
# past a dead holder's lease, and one spare in case the offer that falls after the lease breaks.
RECENT_OFFERS_PER_ROW = 4
REOFFER_OUTCOMES = frozenset({'retry', 'timeout'})
# A row whose attempt met another process's claim waits this long for its next offer: half the
# claim's lease, so the third offer comes a whole lease after the first.
CLAIM_BUSY_REOFFER_SECONDS = LEASE_SECONDS / 2
# A commit stamp this far ahead of the reading clock still leaves the row's memory in place.
OFFERED_SLACK_SECONDS = 120.0

READ_OUTCOMES = frozenset({'read', 'lap', 'follower', 'error'})
READS = Counter(
    'omi_batch_pipeline_followup_recent_reads_total',
    'Passes of the follow-up read of recently committed rows (rule batch_followup_recent_read), by what happened',
    ['outcome'],
)
ROW_OUTCOMES = frozenset({'offered', 'reoffered', 'known', 'young', 'unstamped', 'sync_owned', 'queued'})
ROWS = Counter(
    'omi_batch_pipeline_followup_recent_rows_total',
    'Rows the follow-up read of recently committed rows read, by what it did with them',
    ['outcome'],
)
OFFER_AGE_SECONDS = Histogram(
    'omi_batch_pipeline_followup_recent_offer_age_seconds',
    'Age since commit of a row when the follow-up read of recently committed rows first offered it',
    buckets=(60, 90, 120, 180, 240, 300, 450, 600, 900, 1200, 1800),
)
for _outcome in sorted(READ_OUTCOMES):
    READS.labels(_outcome)
for _outcome in sorted(ROW_OUTCOMES):
    ROWS.labels(_outcome)


def count_read(outcome: str) -> None:
    try:
        READS.labels(outcome if outcome in READ_OUTCOMES else 'error').inc()
    except Exception:
        pass


def count_rows(outcome: str, rows: int = 1) -> None:
    try:
        if rows > 0:
            ROWS.labels(outcome if outcome in ROW_OUTCOMES else 'known').inc(rows)
    except Exception:
        pass


def rule_on() -> bool:
    """Rule batch_followup_recent_read admits every account: one switch per process, like the scan pace."""
    return reliability_experiments.enabled_for_everyone(reliability_experiments.BATCH_FOLLOWUP_RECENT_READ_FLAG_KEY)


def elected(lease) -> bool:
    """This process really holds ``lease`` now. Unlike ``Serving._leads`` this fails closed: with
    leases switched off, no lease, or a lease the store could not confirm, every process "leads" its
    maintenance, and a read meant for one process must then run on none."""
    try:
        return lease is not None and leader_lease_enabled() and lease.is_current_holder() is True
    except Exception:
        return False


class RecentLead:
    """Whether this process's last periodic serving pass ran as the elected maintenance leader.

    Written by the pass on a worker thread, read by the follow-up scheduler on the event loop. The
    pass also hands over the lease it held, and ``current`` asks that lease again: the check is the
    lease's own local one (token and expiry, no store call), so a read never starts on a lease that
    ran out after the pass, when another process may already hold it."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic):
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._leads = False
        self._at: float | None = None
        self._lease: Any = None

    def note(self, leads: bool, lease: Any = None) -> None:
        with self._lock:
            self._leads, self._at = bool(leads), self._monotonic()
            self._lease = lease if leads else None

    def current(self) -> bool:
        with self._lock:
            fresh = self._leads and self._at is not None and self._monotonic() - self._at < LEAD_FRESH_SECONDS
            lease = self._lease
        if not fresh:
            return False
        if lease is None or elected(lease):
            return True
        with self._lock:
            if self._lease is lease:
                self._leads = False  # Lost between passes: nothing reads until a pass leads again.
        return False


def commit_stamp(snapshot: Any) -> float | None:
    try:
        value = (snapshot.to_dict() or {}).get('committed_at')
    except Exception:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class RecentRead:
    """The lap and its memory. Event-loop only; ``fetch`` and ``async_rows`` are its two blocking steps."""

    def __init__(
        self,
        projector,
        *,
        lead: RecentLead | None,
        outbox_coverage: Callable[[], bool] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.projector = projector
        # Its own page reader: the cursor's discovery state is never touched.
        self.pages = ProjectionDiscovery(
            projector.store.store, states=PROJECTION_FINISH_STATES, outbox_coverage=outbox_coverage
        )
        self.lead = lead
        self._monotonic = monotonic
        # Keyset position inside the current lap; None starts a lap at the window's old edge.
        self.cursor: tuple[float, str] | None = None
        # row -> its commit time, for every row a lap has offered and that is still in the window.
        self.offered: dict[str, float] = {}
        # row -> offers made, and row -> the instant from which a row whose last offered attempt
        # broke or met a claim may be offered again.
        self.offers: dict[str, int] = {}
        self.broken: dict[str, float] = {}
        self.last_read: float | None = None
        self.led = False

    def due(self) -> bool:
        """The rule is on, this process leads, and its last read is long enough ago."""
        if not rule_on():
            self.reset()
            return False
        if self.lead is None or not self.lead.current():
            if self.led:
                # Leadership went elsewhere. Whoever leads next starts a fresh lap; so does this
                # process if it leads again, because it cannot know what the other one offered.
                self.reset()
            count_read('follower')
            return False
        now = self._monotonic()
        if self.last_read is not None and now - self.last_read < RECENT_READ_SPACING_SECONDS:
            return False
        self.led = True
        self.last_read = now
        return True

    def reset(self) -> None:
        self.cursor, self.led, self.last_read = None, False, None
        self.offered.clear()
        self.offers.clear()
        self.broken.clear()

    def fetch(self, after: tuple[float, str]):
        """Worker thread: one page from ``after`` and the commit time of each of its rows.

        The stamp comes from the snapshot the page query returned. A store whose page carries no
        snapshots (the Postgres job store) is asked for the row itself, one read per row, so the
        read works the same on every store and never has to guess a row's age."""
        scope: dict[str, Any] = {'states': PROJECTION_FINISH_STATES}
        coverage = self.pages.outbox_coverage
        if coverage is not None and coverage() is True:
            scope['include_outbox'] = True
        snapshots: dict[str, Any] = {}
        page, cursor, _ = self.pages.read_page(limit=RECENT_PAGE_ROWS, after=after, snapshots=snapshots, **scope)
        stamps = {row: commit_stamp(snapshots[row]) for row in page if row in snapshots}
        for row in page:
            if row not in stamps:
                stamps[row] = self.stored_stamp(row)
        return page, cursor, stamps

    def stored_stamp(self, row: str) -> float | None:
        """Worker thread: a row's commit time from the row itself; None (``unstamped``) if it cannot be read."""
        try:
            return commit_stamp(self.projector.store.ref('results', row).get())
        except Exception:
            return None

    def async_rows(self, rows: list[str]) -> set[str]:
        """Worker thread: the rows whose pinned policy leaves the follow-up to this scheduler.

        The same one job read per row the cursor's page filter makes; a row the synchronous sweep
        owns is never handed over. A row whose job cannot be read is left out and offered by a later
        lap (``unoffer``)."""
        kept = set()
        store = self.projector.store
        for row in rows:
            job = store.ref('jobs', row).get().to_dict() or {}
            raw = (job.get('policy_parts') or {}).get('projection')
            if raw is None:
                raw = store.read(row)[0]['policy_parts']['projection']
            if ProjectionPolicy.from_dict(raw).async_projection:
                kept.add(row)
        return kept

    async def read(self, blocking) -> list[str]:
        """Up to ``RECENT_PAGES_PER_PASS`` pages of the lap; the rows to hand to the follow-up attempt."""
        now = float(self.projector.clock())
        floor, ceiling = now - RECENT_MAX_AGE_SECONDS, now - RECENT_MIN_AGE_SECONDS
        for row in [row for row, stamp in self.offered.items() if stamp < floor - OFFERED_SLACK_SECONDS]:
            self.forget(row)
        rows: list[str] = []
        for _ in range(RECENT_PAGES_PER_PASS):
            after = self.cursor
            if after is None or after[0] < floor:
                after = (floor, '')  # A lap starts, or the window has moved past where the lap stood.
            page, cursor, stamps = await blocking(self.fetch, after)
            count_read('read')
            # The page is in commit order, so its last row's stamp bounds every row on it.
            page_bound = float(cursor[0]) if cursor is not None else None
            young = False
            for row in page:
                stamp = stamps.get(row)
                if stamp is None and page_bound is not None and page_bound <= ceiling:
                    stamp = page_bound  # Its row could not be read: the page as a whole is old enough.
                if stamp is None:
                    count_rows('unstamped')
                    continue
                if stamp > ceiling:
                    young = True
                    count_rows('young')
                    continue
                if row in self.offered:
                    again = self.broken.get(row)
                    if again is None or again > self._monotonic() or self.offers[row] >= RECENT_OFFERS_PER_ROW:
                        count_rows('known')
                        continue
                    self.broken.pop(row)
                    count_rows('reoffered')
                else:
                    count_rows('offered')
                    try:
                        OFFER_AGE_SECONDS.observe(max(0.0, now - stamp))
                    except Exception:
                        pass
                self.offered[row] = stamp
                self.offers[row] = self.offers.get(row, 0) + 1
                rows.append(row)
            if cursor is None or young or (page_bound is not None and page_bound > ceiling):
                # The young edge, or the end of the log: the lap is over and the next pass starts one.
                self.cursor = None
                count_read('lap')
                break
            self.cursor = (float(cursor[0]), str(cursor[-1]))
        if not rows:
            return rows
        try:
            kept = await blocking(self.async_rows, rows)
        except Exception:
            self.unoffer(rows)
            raise
        count_rows('sync_owned', len(rows) - len(kept))  # They stay known: no further job read.
        return [row for row in rows if row in kept]

    def forget(self, row: str) -> None:
        self.offered.pop(row, None)
        self.offers.pop(row, None)
        self.broken.pop(row, None)

    def unoffer(self, rows) -> None:
        """Rows read but not handed over (the read broke after them): the next lap offers them."""
        for row in rows:
            self.forget(row)

    def settle(self, row: str, outcome: str) -> None:
        """An attempt on a row this read knows ended, from whichever queue of this process.

        A broken one, or one that met a claim, earns another offer; any other outcome is final here."""
        if row not in self.offered:
            return
        if outcome in REOFFER_OUTCOMES:
            self.broken[row] = self._monotonic()
        elif outcome == 'claim_busy':
            self.broken[row] = self._monotonic() + CLAIM_BUSY_REOFFER_SECONDS
        else:
            self.broken.pop(row, None)
