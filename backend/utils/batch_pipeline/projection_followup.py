"""Bounded async drain of persisted projection receipts, independent of assignment.

The result log is the durable outbox. Tasks are only wakeups: restart, failure or
flag rollback leaves the same persisted/ready rows for the next sweep. The
existing ready/enrichment transaction and content ledger own idempotency.
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import logging
import os
import socket
import time
from typing import TYPE_CHECKING, Any

from cachetools import TTLCache
from prometheus_client import Counter, Histogram

from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, matches_live_privacy_version
from database.batch_privacy_attempt import with_batch_privacy_attempt
from config.batch_pipeline import (
    projection_followup_backoff_seconds,
    projection_followup_claimed_sibling_skip_enabled,
    projection_followup_early_coalesce_enabled,
    projection_followup_page_enabled,
    projection_followup_sibling_precheck_enabled,
    projection_followup_slots,
    projection_pagination_enabled,
)
from config.firestore_read_levers import lever_enabled, lever_percent
from config.policy import ProjectionPolicy
from database.batch_pipeline_projection import ProjectionBlocked, ProjectionReplay
from database.batch_pipeline_projection_protocol import binding_from_hint
from database.batch_pipeline_store import FirestoreStore, PROJECTION_FINISH_STATES
from database.batch_pipeline_projection_claim import projection_claim
from database.batch_pipeline_projection_followup_clock import random_open_commit
from database.batch_pipeline_projection_hold import discovered_attempt_verdict
from database.batch_pipeline_projection_session import (
    ProjectionSession,
    FollowupPrivacyProof,
    ready_followup_privacy_ids,
)
from utils.observability.queue_flow import record_queue_rows
from utils.batch_pipeline import followup_push, push_pace
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem, text_written_at
from utils.batch_pipeline.projection import (
    error_site_field,
    error_type,
    fence_reason_field,
    PROJECTION_HEAD_RETRY_SECONDS,
    head_retry_bound_exceeded,
    projection_block_reason,
    projection_exception_transient,
    projection_phase,
)
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.assignment_errors import SyncAssignmentSuperseded
from utils.sync.merge_audio import retry_owed
from utils.executors import db_executor, postprocess_executor, run_blocking, start_background_task
from utils.batch_pipeline.projection_closing_retry import (
    RETRIED,
    RETRY_SOURCES,
    TASK_NAME,
    ClosingRetries,
    OwnerHints,
)
from utils.batch_pipeline.projection_discovery import ProjectionDiscovery
from utils.batch_pipeline.projection_followup_clock import FollowupClock
from utils.batch_pipeline.projection_followup_recent import RECENT, RecentLead, RecentRead, count_read, count_rows
from utils.batch_pipeline.projection_overlap import observer_for_store

if TYPE_CHECKING:
    from utils.batch_pipeline.projection import Projector

logger = logging.getLogger(__name__)
# Default slot count; BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS tunes it per process.
MAX_FOLLOWUPS = 4
# Desync (BATCH_PIPELINE_PROJECTION_FOLLOWUP_BACKOFF_SECONDS > 0): a process that
# saw a row blocked, failed, timed out or claimed elsewhere skips it in its own
# discovery for BACKOFF_BASE_SECONDS, doubling per repeat up to the configured
# ceiling. Process memory only: the durable row is never skipped by anyone else,
# targeted/owed wakes bypass it, and a restart forgets it.
BACKOFF_BASE_SECONDS = 60.0


def instance_fraction() -> float:
    """Stable per-process point in [0, 1) from host, pid and process start time."""
    key = f'{socket.gethostname()}:{os.getpid()}:{_STARTED_NS}'
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], 'big') / 2**64


_STARTED_NS = time.time_ns()
# Patchable: backoff is process-local monotonic time; the wall clock backs up the pass mark.
_monotonic = time.monotonic
_wall = time.time
MAX_BACKOFF_ROWS = 20_000
BACKOFF_OUTCOMES = frozenset({'blocked', 'retry', 'timeout', 'claim_busy', 'incomplete'})
OUTCOMES = Counter(
    'omi_batch_pipeline_projection_followup_outcomes_total',
    'Async projection follow-up attempts and discovery skips by outcome',
    ['outcome'],
)
OUTCOMES_BY_SOURCE = Counter(
    'omi_batch_pipeline_projection_followup_outcomes_by_source_total',
    'Async projection follow-up attempts by outcome and scheduling source',
    ['outcome', 'source'],
)
TARGETED_START_SECONDS = Histogram(
    'omi_batch_pipeline_projection_followup_targeted_start_seconds',
    'Targeted follow-up wake to actual attempt start (including slot wait), per serving process',
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800),
)
# A row's text written (its receipt's ``persisted_at``) to the attempt that closed its upload, by what
# started that attempt. ``discovered`` is the share the follow-up discovery read still closes, which
# rule batch_scan_pace makes rarer (a sibling requeued from a discovered page counts there);
# ``retried`` is what the in-process retry closed in its place; ``recent`` is what the leader's read of
# recently committed rows closed (rule batch_followup_recent_read); ``other`` is the projection outbox.
TEXT_TO_CLOSED_SOURCES = ('owed', 'targeted', 'discovered', RETRIED, RECENT, 'other')
TEXT_TO_CLOSED_SECONDS = Histogram(
    'omi_batch_pipeline_text_to_closed_seconds',
    'Batch result text written to its upload closed by a follow-up attempt, by what started the attempt',
    ['source'],
    buckets=(1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600),
)
for _source in TEXT_TO_CLOSED_SOURCES:
    TEXT_TO_CLOSED_SECONDS.labels(_source)
# What the attempt running in this task has read of its row: (owner, text written at). Per attempt,
# not per row: a projection-outbox delivery can run beside a scheduler attempt of the same row.
_SEEN: ContextVar[tuple[str, float | None] | None] = ContextVar('batch_projection_followup_seen', default=None)
# The attempt running in this task got past its row's own receipts: the row is ready now.
_READY: ContextVar[bool] = ContextVar('batch_projection_followup_ready', default=False)
# Whether the attempt running in this task came from periodic discovery (the only source that may precheck).
_PRECHECK: ContextVar[bool] = ContextVar('batch_projection_followup_precheck', default=False)
MAX_WAKE_MARKS = 20_000
# Walk-owed rows held between discovery passes. Dropped rows stay durable and
# are rediscovered; the bound only caps memory.
MAX_OWED = 256
FOLLOWUP_TIMEOUT_SECONDS = 120.0
CLAIM_RELEASE_TIMEOUT_SECONDS = 2.0


# How long a ready sibling waits for its same-page claimant's live privacy proof.
CLAIM_PROOF_WAIT_SECONDS = 5.0


@dataclass
class SiblingClaim:
    """The first ready sibling for a (page, binding) and the siblings skipped behind it.

    ``proof`` is the claimant's live privacy proof from its own session check,
    published before its completion attempt. A sibling may coalesce on it only
    through the existing C1 verification (covered ids, expiry, live token).
    """

    ready: asyncio.Event = field(default_factory=asyncio.Event)
    proof: FollowupPrivacyProof | None = None
    waiting: list = field(default_factory=list)
    # True once this claimant itself registered the completion attempt; only then
    # may its release leave skipped siblings coalesced.
    attempted: bool = False


@dataclass(frozen=True)
class PersistedFollowup:
    job: dict
    entry: dict
    binding: ProjectionBinding
    proof: FollowupPrivacyProof | None = None
    coalesced: bool = False
    policy: ProjectionPolicy | None = None


@dataclass(frozen=True)
class DiscoveryHint:
    job: dict
    entry: dict
    policy: ProjectionPolicy | None = None


def pinned_projection_policy(raw_job: dict) -> ProjectionPolicy | None:
    """Reuse only a policy pinned in a raw job, never a read's synthesized default."""
    if '_projection_privacy_deleted' in raw_job or '_projection_privacy_refusal' in raw_job:
        return None
    parts = raw_job.get('policy_parts')
    raw = parts.get('projection') if isinstance(parts, dict) else None
    return ProjectionPolicy.from_dict(raw) if isinstance(raw, dict) else None


class ProjectionFollowups:
    def __init__(self, projector: Projector):
        self.projector = projector
        self.tasks: dict[str, asyncio.Task] = {}
        self.after: str | None = None
        self.pending: deque[str] = deque()
        self.pending_sources: dict[str, str] = {}
        # Recovery requests may wake one owner's persisted receipts while a
        # periodic discovery page is already queued. Keep those wakeups apart
        # so a request cannot spend a slot on another owner's pending work.
        self.targeted_pending: deque[str] = deque()
        self.prioritized: set[str] = set()
        self.owed: dict[str, None] = {}
        self.closed = False
        store = projector.store.store
        # Only existing periodic Firestore discovery pages, before local backoff.
        # Targeted/owed repairs and simulated/Postgres stores are outside this measurement.
        self.discovery = ProjectionDiscovery(
            store, on_page=observer_for_store(store), outbox_coverage=getattr(projector, 'has_outbox_coverage', None)
        )
        self.due_clock = FollowupClock(projector)
        self.due_pass_before: float | None = None
        self.page = 0
        self.pages: dict[str, int] = {}
        self.hints: dict[str, DiscoveryHint] = {}
        self.completion_attempts: set[tuple[int, ProjectionBinding]] = set()
        # (page, binding) -> True when its completion attempt cannot progress or write (#27410).
        self.sibling_prechecks: dict[tuple[int, ProjectionBinding], bool] = {}
        # (page, binding) -> ready siblings that skipped behind the first claimant (SCA-3508).
        self.sibling_claims: dict[tuple[int, ProjectionBinding], SiblingClaim] = {}
        # Skipped siblings still finishing when their claimant gave up: re-queue on finish.
        self.sibling_requeue: set[str] = set()
        self.completed_probes: dict[int, dict[ProjectionBinding, FollowupPrivacyProof]] = {}
        # Targeted wake time per segment, for wake-to-attempt-start latency (SCA-3120).
        self.wake_marks: dict[str, float] = {}
        # Monotonic time of this process's last periodic discovery read (pacing only).
        self.last_discovery: float | None = None
        self.backoff_ceiling = projection_followup_backoff_seconds()
        # Desync needs the keyset cursor: with pagination off every page is the
        # head, so offset, backoff and pass bounds stay off (the legacy path).
        self.desync = self.backoff_ceiling > 0 and projection_pagination_enabled()
        self.backoff: dict[str, tuple[float, float]] = {}
        self.candidate_cooldown = TTLCache(maxsize=MAX_BACKOFF_ROWS, ttl=BACKOFF_BASE_SECONDS, timer=_monotonic)
        self.seeded = not self.desync
        # The current pass's mark (projector clock when it began); see begin_pass.
        self.wrap_at: float | None = None
        # Owners of the rows walks handed over, and failed owed/targeted rows waiting for another
        # try (rule commit_wake; ``projection_closing_retry``).
        hints = getattr(projector, 'followup_owners', None)
        self.owner_hints = hints if isinstance(hints, OwnerHints) else OwnerHints()
        self.retries = ClosingRetries(self.relaunch, lambda: self.closed, self.close, self.start_retry_timer)
        # Rule batch_followup_recent_read: rows the maintenance leader's read of recent commits
        # offered. A queue of its own, started ahead of the cursor's rows and only while no row a
        # wake, a walk or a retry named is queued (``recent_goes_first``).
        lead = getattr(projector, 'followup_recent_lead', None)
        self.recent = RecentRead(
            projector,
            lead=lead if isinstance(lead, RecentLead) else None,
            outbox_coverage=getattr(projector, 'has_outbox_coverage', None),
        )
        self.recent_pending: deque[str] = deque()
        self.recent_reading = False

    def seed_offset(self):
        """Start this process's first pass at a random open row.

        Every process otherwise pages the same global head in lockstep after a
        roll. A process rarely lives for a full cycle, so where passes start decides
        which rows are ever read: a point uniform in time all but skipped the rows of
        a day that committed 25 times the usual volume. Stores without the key-ordered
        read keep that hashed point between the oldest receipt and now. The cursor is
        a discovery hint only: one full cycle still visits every row.
        """
        self.seeded = True
        if self.discovery.after is not None:
            return  # Never move a cursor discovery already holds.
        store = self.discovery.store
        try:
            # committed_at is stamped with the projector's clock.
            now = float(self.projector.clock())
            row = random_open_commit(store.client, store.namespace) if isinstance(store, FirestoreStore) else None
            if row is not None:
                start = row
            else:
                _, head = store.projection_page(limit=1, states=PROJECTION_FINISH_STATES)
                oldest = float(head[0]) if head else now
                start = oldest + instance_fraction() * (now - oldest)
        except Exception as error:  # fail open: head-first discovery as before
            logger.warning(
                'event=batch_projection_followup action=seed outcome=error exception_type=%s', error_type(error)
            )
            return
        if not start < now:
            return
        self.discovery.after = (start, '')
        self.wrap_at = now
        OUTCOMES.labels('seeded').inc()

    def backed_off(self, segment) -> bool:
        entry = self.backoff.get(segment)
        if entry is None:
            return False
        if entry[0] <= _monotonic():
            return False
        OUTCOMES.labels('backoff_skipped').inc()
        return True

    def note(self, segment, outcome, *, retried=False):
        OUTCOMES.labels(outcome).inc()
        if not self.desync:
            return
        if outcome not in BACKOFF_OUTCOMES:
            self.backoff.pop(segment, None)
            return
        if retried and segment in self.backoff:
            # An in-process retry that fails again leaves the row's discovery backoff as the first
            # failure set it: the discovery read comes back for the row when it would have anyway.
            return
        previous = self.backoff.pop(segment, (0.0, 0.0))[1]
        # A row claimed by another process is progress elsewhere: never escalate it.
        delay = max(BACKOFF_BASE_SECONDS, previous if outcome == 'claim_busy' else previous * 2)
        delay = min(delay, self.backoff_ceiling)
        self.backoff[segment] = (_monotonic() + delay, delay)
        if len(self.backoff) > MAX_BACKOFF_ROWS:
            # Dropping an entry only retries that row sooner.
            now = _monotonic()
            self.backoff = {sid: e for sid, e in self.backoff.items() if e[0] > now}
            while len(self.backoff) > MAX_BACKOFF_ROWS:
                self.backoff.pop(next(iter(self.backoff)))

    def discovered(self, *, snapshots: dict[str, Any] | None = None):
        due = self.due_clock.before(self.desync and projection_followup_page_enabled())
        if due is not None:
            # Durable due selection replaces local sleeping. A row due elsewhere
            # (or reset by a state move) must not wait on this process's old cache.
            # Freeze eligibility for this pass. A stream of new due rows must
            # not extend the tail forever and starve rows behind the cursor.
            if self.discovery.clock_mode != 'followup' or self.due_pass_before is None:
                self.due_pass_before = due
            page = self.discovery.next(limit=100, followup_due_before=self.due_pass_before, snapshots=snapshots)
            if self.discovery.after is None:
                self.due_pass_before = None
            return page
        self.due_pass_before = None
        page = None
        if not self.seeded:
            held = self.discovery.after
            self.seed_offset()  # a seeded pass starts mid-backlog with its mark set
            if self.discovery.after is not None and held is None:
                page = self.discovery.next(limit=100, snapshots=snapshots)
                if not page:
                    # A seed past the newest row (clock skew): wrap to the head now, not a tick later.
                    page = None
        if page is None:
            self.begin_pass()
            page = self.discovery.next(limit=100, snapshots=snapshots)
        self.end_pass_past_mark()
        return [sid for sid in page if not self.backed_off(sid)]

    # Desync coverage invariant (backoff > 0): every row committed at or before
    # a pass's mark is offered within that pass, ties at the mark included.
    # A pass begins at the head (or at the seed) with mark = projector clock,
    # and ends at the keyset page's own wrap or once its cursor is strictly
    # past the mark. So a tail that keeps every page full cannot extend a pass,
    # and a row skipped in backoff is offered again by a later bounded pass.

    def begin_pass(self):
        """A page fetched from the head (or with no mark yet) starts a pass: mark it now."""
        if self.desync and (self.discovery.after is None or self.wrap_at is None):
            self.wrap_at = self.clock_now()

    def end_pass_past_mark(self):
        after = self.discovery.after
        if not self.desync or after is None or self.wrap_at is None:
            return
        if after[0] > self.wrap_at:
            # Strictly past: ties at the mark order by key and finish first.
            self.discovery.after = None

    def clock_now(self) -> float | None:
        try:
            return float(self.projector.clock())
        except Exception:
            # The bound must not depend on the projector clock staying healthy.
            return _wall()

    def candidates(self, hints: dict[str, DiscoveryHint] | None = None) -> list[str]:
        snapshots = (
            {}
            if hints is not None
            and isinstance(self.discovery.store, FirestoreStore)
            and lever_percent('projection_attempt_hint_reuse') > 0
            else None
        )
        paged = projection_followup_page_enabled()
        self.discovery.states = PROJECTION_FINISH_STATES if paged else None
        previous = self.discovery.after
        page = self.discovered(snapshots=snapshots)
        # Publish the next cursor only once every row has had its turn.
        next_after, self.discovery.after = self.discovery.after, previous
        candidates = []
        failed = []
        for sid in page:
            if sid in self.candidate_cooldown:
                OUTCOMES.labels('candidate_cooldown').inc()
                continue
            try:
                if self._candidate(sid, paged, snapshots, hints):
                    candidates.append(sid)
            except Exception:
                failed.append(sid)

        # One retry after the healthy rows. Never reuse a snapshot from the failed attempt.
        for sid in failed:
            OUTCOMES.labels('candidate_retried').inc()
            try:
                if self._candidate(sid, paged, None, None, retry=True):
                    candidates.append(sid)
            except Exception:
                self.candidate_cooldown[sid] = True
                OUTCOMES.labels('candidate_skipped').inc()
        if self.discovery.after == previous:
            self.discovery.after = next_after
        return candidates

    def _candidate(self, sid, paged, snapshots, hints, *, retry=False):
        store = self.projector.store
        if retry or not paged:
            entry = store.ref('results', sid).get().to_dict() or {}
            if not entry.get('projection') or (retry and entry.get('projection_state') not in PROJECTION_FINISH_STATES):
                return False
        if paged:
            # A pinned job needs only one read. Resolve unpinned policy with the usual privacy checks.
            job = store.ref('jobs', sid).get().to_dict() or {}
            raw = (job.get('policy_parts') or {}).get('projection')
            if raw is None:
                raw = store.read(sid)[0]['policy_parts']['projection']
        else:
            job, _, _ = store.read(sid)
            raw = job['policy_parts']['projection']
        if not ProjectionPolicy.from_dict(raw).async_projection:
            return False
        if (
            hints is not None
            and snapshots is not None
            and sid in snapshots
            and lever_enabled('projection_attempt_hint_reuse', job.get('owner_id'))
        ):
            # Legacy reads may synthesize policy. Only reuse a raw pinned policy.
            policy = pinned_projection_policy(job) if paged else None
            if not paged or policy is not None:
                hints[sid] = DiscoveryHint(job, snapshots[sid].to_dict() or {}, policy)
        return True

    async def schedule(self, priority=(), *, tail=(), discover=True, recent=False):
        # ``recent``: this is the serving process's periodic pass, the only caller that may make the
        # read of recently committed rows (rule batch_followup_recent_read). Request paths and walks
        # reach the scheduler too; none of them starts that read.
        # Rows a sweep's chain walk persisted, possibly behind the discovery
        # cursor. They wait for the next discovery pass and join behind its page,
        # so they never jump discovered work and never keep discovery from running.
        for segment in tail:
            self.forget_page(segment)  # Owed recovery work always probes completion.
            if segment in self.pending:
                self.pending_sources[segment] = 'owed'
            if segment in self.owed:
                continue
            if len(self.owed) < MAX_OWED:
                self.owed[segment] = None
            else:
                # Over the bound: restart discovery at the head once so the next
                # page rediscovers the durable rows we could not hold.
                self.discovery.after = None
        if self.recent_pending:
            self.leave_recent([*priority, *(segment for segment in tail if segment in self.owed)])
        if not discover:
            first = [segment for segment in dict.fromkeys(priority) if segment not in self.tasks]
            if first:
                for segment in first:
                    self.forget_page(segment)  # Targeted recovery wakes always probe completion.
                    self.pending_sources.pop(segment, None)
                selected = set(first)
                self.pending = deque(segment for segment in self.pending if segment not in selected)
                # They leave the ordinary queue for the targeted one, which never reads this mark.
                self.prioritized.difference_update(selected)
                queued = set(self.targeted_pending)
                self.targeted_pending.extend(segment for segment in first if segment not in queued)
                self.mark_wakes(first)
            self.launch_targeted()
            return
        if priority:
            # A targeted owner-chain wake goes ahead of discovered rows. Slots,
            # segment claims and receipt fences are unchanged; discovery resumes
            # once the queue drains.
            first = [segment for segment in dict.fromkeys(priority) if segment not in self.tasks]
            for segment in first:
                self.forget_page(segment)  # Targeted recovery wakes always probe completion.
                self.pending_sources[segment] = 'targeted'
            self.prioritized.update(first)
            self.pending = deque(first + [segment for segment in self.pending if segment not in first])
            self.mark_wakes(first)
            self.launch()
            if not discover or self.pending or not self.owed:
                return
        # Finish launching this bounded page before advancing discovery. Slow
        # tasks must not cause the next serving pass to discard queued rows.
        # Owed rows fall through to discovery once the queue has launched.
        elif self.pending or self.targeted_pending or self.recent_pending:
            self.launch()
            if (self.pending or not self.owed) and not self.only_owed_queued_and_discovery_due():
                await self.offer_recent(recent)
                return
        if not discover:
            return
        # Pace only the periodic sweep (SCA-3120). Targeted wakes and queued rows
        # were handled above. Owed rows are already known to this process, so a
        # paced pass launches them without the read instead of holding them for it.
        interval = push_pace.followup_interval_seconds()
        now = _monotonic()
        if interval > 0 and self.last_discovery is not None and now - self.last_discovery < interval:
            OUTCOMES.labels('discovery_paced').inc()
            self.launch_owed()
            await self.offer_recent(recent)
            return
        self.last_discovery = now
        # No await of slow follow-ups. Durable rows are rediscovered after restart.
        hints = {}
        segments = await run_blocking(db_executor, self.candidates, hints)
        if self.after in segments:
            offset = segments.index(self.after) + 1
            segments = segments[offset:] + segments[:offset]
        # A wake may have queued rows while this read was suspended; keep them
        # ahead of the discovered page instead of replacing the queue.
        queued = list(self.pending)
        discovered = [segment for segment in segments if segment not in self.tasks and segment not in queued]
        # Each discovered page gets fresh probes. Keep older page markers
        # until its queued/running tasks finish; they never suppress a new page.
        self.page += 1
        for segment in discovered:
            if segment not in self.owed:
                self.pages[segment] = self.page
                if segment in hints and segment not in self.targeted_pending:
                    self.hints[segment] = hints[segment]
            else:
                self.pending_sources[segment] = 'owed'
        owed = [
            segment
            for segment in self.owed
            if segment not in self.tasks and segment not in queued and segment not in discovered
        ]
        self.owed.clear()
        # Owed rows are out of discovery order: they must not move the rotation.
        self.prioritized.update(owed)
        self.pending_sources.update(dict.fromkeys(owed, 'owed'))
        self.pending = deque(queued + discovered + owed)
        self.launch()
        await self.offer_recent(recent)

    async def offer_recent(self, periodic=False):
        """Rule batch_followup_recent_read: the maintenance leader reads the recently committed rows.

        Only the serving process's periodic pass makes the read (``periodic``). Off, or on a
        process that does not hold the lease, this returns without reading or awaiting anything.
        The rows it offers wait in ``recent_pending``; the read is not made again until that queue
        has emptied, so a slow page is never overrun by the next one."""
        if self.recent_pending:
            # Rows of an earlier read still wait. A pass that queued nothing else has not called
            # ``launch``, and the tasks that held the slots may all have been targeted ones, whose
            # completion refills only the targeted queue: start what a free slot allows.
            self.launch()
            return
        if self.closed or not periodic or self.recent_reading or not self.recent.due():
            return
        self.recent_reading = True
        try:
            rows = await self.recent.read(lambda step, *args: run_blocking(db_executor, step, *args))
        except Exception as error:
            # The read is a second finder: a pass that cannot make it is the pass it was before.
            count_read('error')
            logger.warning(
                'event=batch_projection_followup action=recent_read outcome=error exception_type=%s', error_type(error)
            )
            return
        finally:
            self.recent_reading = False
        if self.closed:
            return
        held = set(self.pending) | set(self.targeted_pending) | set(self.owed)
        offered = [row for row in rows if row not in self.tasks and row not in held]
        count_rows('queued', len(rows) - len(offered))  # Another queue of this process has them.
        if not offered:
            return
        # One page marker for the batch, so ready siblings of one upload share one closing probe.
        self.page += 1
        for row in offered:
            self.pages[row] = self.page
        self.recent_pending.extend(offered)
        self.launch()

    def recent_goes_first(self) -> bool:
        """A recently committed row waits, and the ordinary queue holds nothing but discovered rows.

        Rows a wake, a walk or a retry of this process named (targeted, owed, retried) are never
        made to wait for a recent row, wherever they stand in the queue: while one is queued, the
        queue runs in its own order and the recent rows follow."""
        if not self.recent_pending:
            return False
        return all(self.pending_sources.get(segment, 'discovered') == 'discovered' for segment in self.pending)

    def leave_recent(self, segments):
        """Rows a wake, a walk or a retry named leave the recent queue: the named attempt is the row's attempt.

        Without this a row could be attempted twice, once from each queue. The read keeps the
        row as offered, exactly as for a row another queue already held when it was read."""
        if not self.recent_pending:
            return
        named = set(segments)
        kept = [segment for segment in self.recent_pending if segment not in named]
        if len(kept) != len(self.recent_pending):
            count_rows('queued', len(self.recent_pending) - len(kept))
            self.recent_pending = deque(kept)

    def launch_recent(self):
        """Start the next recently committed row, if one is not already running."""
        segment = self.recent_pending.popleft()
        if segment in self.tasks:
            return
        task = start_background_task(self.run(segment, source=RECENT), name='batch_projection_followup')
        self.tasks[segment] = task
        task.add_done_callback(lambda done, sid=segment: self.finished(sid, done, targeted=False))

    def launch_owed(self):
        """Queue the walk-owed rows behind whatever is queued, with no discovery read.

        Only a paced pass and, while the read is paced, the owner drain call this. With the
        interval at zero every pass reads, and owed rows join behind that page as before."""
        if not self.owed:
            return
        queued = list(self.pending)
        owed = [segment for segment in self.owed if segment not in self.tasks and segment not in queued]
        self.owed.clear()
        # Owed rows are out of discovery order: they must not move the rotation.
        self.prioritized.update(owed)
        self.pending_sources.update(dict.fromkeys(owed, 'owed'))
        self.pending = deque(queued + owed)
        self.launch()

    def start_retry_timer(self, timer):
        """A retry's timer as a tracked background task: shutdown cancels it like a follow-up."""
        return start_background_task(timer, name=TASK_NAME)

    def relaunch(self, segment) -> bool:
        """Queue a failed owed or targeted row for one more attempt, behind everything queued.

        The attempt takes a slot, the segment claim and every receipt fence like any other. False
        when a copy of the row is already queued or running: that copy owns the segment."""
        if self.closed or segment in self.tasks or segment in self.pending or segment in self.targeted_pending:
            return False
        self.leave_recent((segment,))
        self.forget_page(segment)  # A retry always probes completion, like the owed row it repeats.
        self.pending.append(segment)
        self.pending_sources[segment] = RETRIED
        # Out of discovery order: it must not move the rotation.
        self.prioritized.add(segment)
        self.launch()
        return True

    def close(self):
        """Background tasks are being cancelled (shutdown): start nothing more and drop what is held."""
        self.closed = True
        self.pending.clear()
        self.pending_sources.clear()
        self.targeted_pending.clear()
        self.recent_pending.clear()
        self.owed.clear()
        self.pages.clear()
        self.hints.clear()
        self.completion_attempts.clear()
        self.sibling_prechecks.clear()
        self.completed_probes.clear()
        self.sibling_claims.clear()
        self.sibling_requeue.clear()
        self.prioritized.clear()
        self.retries.close()

    def only_owed_queued_and_discovery_due(self) -> bool:
        """A paced discovery read is due and nothing it found earlier is still queued.

        Owed rows launched between reads must not keep the read from running: a queue that
        holds only owed or targeted rows does not postpone it. Discovered rows still queued
        do, as before, so a slow page is never overrun by the next one."""
        interval = push_pace.followup_interval_seconds()
        if interval <= 0 or self.last_discovery is None or _monotonic() - self.last_discovery < interval:
            return False
        return all(self.pending_sources.get(segment, 'discovered') != 'discovered' for segment in self.pending)

    def mark_wakes(self, segments):
        now = _monotonic()
        for segment in segments:
            self.wake_marks.setdefault(segment, now)
        while len(self.wake_marks) > MAX_WAKE_MARKS:
            self.wake_marks.pop(next(iter(self.wake_marks)))

    def observe_wake(self, segment):
        marked = self.wake_marks.pop(segment, None)
        if marked is not None:
            TARGETED_START_SECONDS.observe(max(0.0, _monotonic() - marked))

    def launch(self):
        self.launch_targeted()
        while len(self.tasks) < projection_followup_slots(MAX_FOLLOWUPS) and not self.closed:
            if self.recent_goes_first():
                self.launch_recent()
                continue
            if not self.pending:
                break
            segment = self.pending.popleft()
            source = self.pending_sources.pop(segment, 'discovered')
            if segment in self.tasks:
                # One task owns a segment's custody accounting; never overwrite it.
                self.prioritized.discard(segment)
                continue
            attempt = self.run(segment) if source == 'discovered' else self.run(segment, source=source)
            task = start_background_task(attempt, name='batch_projection_followup')
            self.tasks[segment] = task
            if segment in self.prioritized:
                # Out-of-order wake rows must not move the discovery rotation.
                self.prioritized.discard(segment)
            else:
                self.after = segment
            task.add_done_callback(lambda done, sid=segment: self.finished(sid, done, targeted=False))

    def launch_targeted(self):
        while self.targeted_pending and len(self.tasks) < projection_followup_slots(MAX_FOLLOWUPS) and not self.closed:
            segment = self.targeted_pending.popleft()
            if segment in self.tasks:
                continue
            task = start_background_task(self.run(segment, source='targeted'), name='batch_projection_followup')
            self.tasks[segment] = task
            task.add_done_callback(lambda done, sid=segment: self.finished(sid, done, targeted=True))

    def forget_page(self, segment):
        self.hints.pop(segment, None)
        page = self.pages.pop(segment, None)
        if page is not None and page not in self.pages.values():
            self.completion_attempts = {key for key in self.completion_attempts if key[0] != page}
            self.sibling_prechecks = {key: v for key, v in self.sibling_prechecks.items() if key[0] != page}
            self.completed_probes.pop(page, None)

    def finished(self, segment, task, *, targeted=False):
        self.tasks.pop(segment, None)
        self.wake_marks.pop(segment, None)  # a task cancelled before entry leaves no stale mark
        self.forget_page(segment)
        if segment in self.sibling_requeue and not task.cancelled():
            self.sibling_requeue.discard(segment)
            self.requeue_sibling(segment)
        if task.cancelled():
            # Global background-task shutdown must not replenish a cancelled
            # worker with another task after the shutdown snapshot was taken.
            self.close()
        if targeted:
            self.launch_targeted()
            if self.recent_pending:
                # Recent rows start only through ``launch``. If targeted tasks held every slot, no
                # other completion would call it, and the rows would wait for a later pass.
                self.launch()
        else:
            self.launch()  # Refill immediately, without another 20s serving sleep.

    @staticmethod
    def privacy_ids(segment, binding, job, entry):
        return ready_followup_privacy_ids(segment, binding, job, entry)

    @staticmethod
    def ready_sibling_key(page, hints):
        """The coalesce key for a hint that the existing path would coalesce, else None.

        Mirrors the legacy test exactly: async projection, the projection and every
        part ``ready``. Malformed hints return None and take the authoritative path.
        """
        try:
            job, entry, binding = hints
            if entry['projection']['state'] != 'ready' or not all(
                part.get('state') == 'ready' for part in (entry.get('projection_parts') or {}).values()
            ):
                return None
            if not ProjectionPolicy.from_dict(job['policy_parts']['projection']).async_projection:
                return None
            hash(binding)
            return (page, binding)
        except (TypeError, ValueError, KeyError, AttributeError):
            return None

    def release_sibling_claim(self, key):
        """End a claim. Siblings that skipped behind a claimant that never reached the
        completion attempt run again on the ordinary path, so none loses its probe."""
        claim = self.sibling_claims.pop(key, None)
        if claim is None:
            return
        claim.ready.set()
        waiting = claim.waiting
        if not waiting or (claim.attempted and key in self.completion_attempts) or self.closed:
            return
        for sibling in waiting:
            if sibling in self.tasks:
                # Its skip is still unwinding; finished() re-queues it.
                self.sibling_requeue.add(sibling)
            else:
                self.requeue_sibling(sibling)

    def requeue_sibling(self, sibling):
        # Already queued (ordinary or targeted recovery) or running: that copy owns
        # the segment's probe. A second queue entry would launch a duplicate task.
        if self.closed or sibling in self.pending or sibling in self.targeted_pending or sibling in self.tasks:
            return
        self.forget_page(sibling)
        self.pending.appendleft(sibling)
        self.prioritized.add(sibling)
        self.pending_sources[sibling] = 'requeued'
        OUTCOMES.labels('claimed_sibling_requeued').inc()

    def read_persisted(self, segment, *, prior=None, hints=None, discovery_hint=None):
        store = self.projector.store
        if discovery_hint is not None and not lever_enabled(
            'projection_attempt_hint_reuse', discovery_hint.job.get('owner_id')
        ):
            discovery_hint = None
        use_discovery_hint = False
        if hints is None and discovery_hint is not None and not projection_followup_claimed_sibling_skip_enabled():
            binding = binding_from_hint(discovery_hint.job, discovery_hint.entry)
            # A discovery hint must never authorize early coalescing.
            if prior is None or binding not in prior:
                hints = (discovery_hint.job, discovery_hint.entry, binding)
                use_discovery_hint = True
        job, entry, binding = hints if hints is not None else store.read(segment)
        ids = self.privacy_ids(segment, binding, job, entry) if prior is not None and not use_discovery_hint else None
        if prior is not None and ids is not None:
            proof = prior.get(binding)
            if (
                proof is not None
                and proof.client is store.client
                and ids <= proof.ids
                and time.monotonic() < proof.expires_at
                and matches_live_privacy_version(
                    store.client, binding.owner_id, binding.privacy_generation, proof.version
                )
            ):
                return PersistedFollowup(job, entry, binding, proof, coalesced=True)
        policy_options = {}
        if discovery_hint is not None and discovery_hint.policy is not None:
            if use_discovery_hint or pinned_projection_policy(job) is not None:
                policy_options['policy'] = discovery_hint.policy
        session = store.session(segment, binding, self.projector.clock(), **policy_options)
        reuse = isinstance(session, ProjectionSession) and lever_enabled(
            'projection_attempt_hint_reuse', binding.owner_id
        )
        if reuse:
            session.capture_followup_privacy_from_snapshot = prior is not None
        else:
            session.capture_followup_privacy = ids is not None
        try:
            store.check(session)
        except ProjectionReplay:
            # Use the validated transaction snapshot, never the initial fetch hint.
            if session.entry.get('projection'):
                proof = getattr(session, 'followup_privacy_proof', None)
                if proof is not None:
                    verified = self.privacy_ids(segment, binding, session.job, session.entry)
                    if verified is None or not verified <= proof.ids:
                        proof = None
                policy = pinned_projection_policy(session.job) if reuse else None
                return PersistedFollowup(session.job, session.entry, binding, proof, policy=policy)
        raise ProjectionBlocked('complete ordered assignment required before follow-up')

    async def sibling_precheck(self, segment, page, hint) -> bool:
        """True when this discovered attempt would end incomplete without a write (hints only, #27410).

        Only a ready async row (its ``finish_part`` steps are no-ops) qualifies. Same-page siblings
        share one verdict per binding; any doubt takes the full, transactional path.
        """
        receipts = [hint.entry.get('projection') or {}, *(hint.entry.get('projection_parts') or {}).values()]
        if (
            not (projection_followup_page_enabled() and projection_followup_sibling_precheck_enabled())
            # An active durable due clock defers this row from the validated snapshot instead: a
            # hint verdict must neither seed that clock nor leave the row due on every pass.
            or self.due_clock.active
            or hint.policy is None
            or not hint.policy.async_projection
            or any(receipt.get('state') != 'ready' for receipt in receipts)
        ):
            return False
        page_rows = {
            sid: (sibling.job, sibling.entry) for sid, sibling in self.hints.items() if self.pages.get(sid) == page
        }
        cached = {key[1]: verdict for key, verdict in self.sibling_prechecks.items() if key[0] == page}
        binding, verdict = await run_blocking(
            db_executor,
            discovered_attempt_verdict,
            self.projector.store,
            segment,
            (hint.job, hint.entry),
            page_rows,
            cached,
            float(self.projector.clock()),
        )
        if binding is not None and self.pages.get(segment) == page and not self.closed:
            self.sibling_prechecks[(page, binding)] = verdict  # A page that ended shares nothing.
        return verdict

    @with_batch_privacy_attempt
    async def run(self, segment, *, track_backoff=True, source=None):
        slots = getattr(self.projector, 'outbox_followup_slots', None)
        # During mixed discovery both queues share one process-wide effect
        # budget. Queueing for it does not spend the follow-up attempt clock.
        async with slots if isinstance(slots, asyncio.Semaphore) else nullcontext():
            # Attempt entry, after the shared slot: the targeted wake-to-start sample.
            self.observe_wake(segment)
            return await self.run_attempt(segment, track_backoff=track_backoff, source=source)

    async def run_attempt(self, segment, *, track_backoff, source=None):
        seen_token = _SEEN.set(None)
        ready_token = _READY.set(False)
        try:
            # Cancel this coordinator, not the drain. The persisted/ready outbox
            # row remains eligible for a later sweep, including a lost reply
            # after a side effect committed. Receipt transactions fence retries.
            async with asyncio.timeout(FOLLOWUP_TIMEOUT_SECONDS):
                # Only a discovered attempt may stop on hints (#27410); every wake keeps the full path.
                _PRECHECK.set((source or ('discovered' if track_backoff else 'targeted')) == 'discovered')
                outcome = await self._run(segment)
                # Hint persistence shares the attempt's original deadline. A
                # slow DB must not pin a follow-up slot after useful work ended.
                if track_backoff and outcome == 'incomplete' and segment in self.due_clock.entries:
                    deferred = await run_blocking(
                        db_executor, self.due_clock.settle, segment, outcome, projection_followup_backoff_seconds()
                    )
                    if deferred:
                        OUTCOMES.labels('durable_deferred').inc()
        except TimeoutError:
            logger.warning('event=batch_projection_followup outcome=timeout unit=%s', self.unit_key(segment))
            outcome = 'timeout'
        finally:
            self.due_clock.entries.pop(segment, None)
            seen = _SEEN.get()
            _SEEN.reset(seen_token)
            ready = _READY.get()
            _READY.reset(ready_token)
        label = source or ('discovered' if track_backoff else 'targeted')
        if track_backoff:
            self.note(segment, outcome, retried=label == RETRIED)
        else:
            OUTCOMES.labels(outcome).inc()
        if outcome in BACKOFF_OUTCOMES:
            record_queue_rows('batch_projection', 'noop')
        OUTCOMES_BY_SOURCE.labels(outcome, label).inc()
        if outcome == 'completed' and seen is not None:
            self.observe_closed(label, seen[1])
        # Rule commit_wake: a failed owed or targeted attempt gets another try from this process.
        # The walk's hint is for the attempt the walk asked for; a series remembers its owner itself.
        hinted = self.owner_hints.get(segment) if label in RETRY_SOURCES else None
        try:
            self.retries.settle(segment, outcome, label, seen[0] if seen is not None else hinted)
        except Exception as error:
            # The retry is a hint: failing to set one never changes the attempt's own outcome.
            logger.warning('event=batch_projection_closing_retry outcome=error exception_type=%s', error_type(error))
        if label in RETRY_SOURCES:
            self.owner_hints.forget(segment)
        # Whatever queue ran the attempt: the read may have met this row while another queue held it.
        self.recent.settle(segment, outcome)
        # Rule batch_followup_push: a source row a duplicate waits on is ready, or an upload closed.
        followup_push.attempt_ended(
            self.projector, segment, outcome, ready=ready, owner=seen[0] if seen is not None else None
        )
        return outcome

    def observe_closed(self, source, written_at):
        """Observation only: never fails the attempt it follows."""
        try:
            now = self.clock_now()
            if written_at is not None and now is not None:
                label = 'discovered' if source == 'requeued' else source
                label = label if label in TEXT_TO_CLOSED_SOURCES else 'other'
                TEXT_TO_CLOSED_SECONDS.labels(label).observe(max(0.0, float(now) - written_at))
        except Exception as error:
            logger.warning('event=batch_projection_followup action=observe_closed exception_type=%s', error_type(error))

    @staticmethod
    def unit_key(segment: str) -> str:
        """Correlate attempts without emitting arbitrary source IDs or content."""
        return hashlib.sha256(segment.encode()).hexdigest()[:16]

    async def _run(self, segment):
        # This is a segment claim, never the owner's assignment claim. Redis
        # remains advisory; identical side effects are replay-safe if unavailable.
        store = self.projector.store
        claim = await run_blocking(
            db_executor, projection_claim, store.store.namespace + ':followup', owner_key(segment)
        )
        entered = False
        completed_probe: tuple[int, ProjectionBinding, FollowupPrivacyProof] | None = None
        sibling_key: tuple[int, ProjectionBinding] | None = None
        try:
            acquired = await run_blocking(db_executor, claim.__enter__)
            entered = True
            if not acquired:
                return 'claim_busy'
            page = self.pages.get(segment)
            discovery_hint = self.hints.get(segment) if page is not None else None
            if (
                _PRECHECK.get()
                and discovery_hint is not None
                and await self.sibling_precheck(segment, page, discovery_hint)
            ):
                OUTCOMES.labels('sibling_precheck_incomplete').inc()
                return 'incomplete'
            early = (
                page is not None and projection_followup_page_enabled() and projection_followup_early_coalesce_enabled()
            )
            hints = None
            persisted = None
            if early and page and projection_followup_claimed_sibling_skip_enabled():
                # The same hint read read_persisted would issue; reused below.
                hints = await run_blocking(db_executor, store.read, segment)
                key = self.ready_sibling_key(page, hints)
                if key is not None and self.pages.get(segment) == page:
                    sibling_claim = self.sibling_claims.get(key)
                    if sibling_claim is None:
                        self.sibling_claims[key] = SiblingClaim()
                        sibling_key = key
                    else:
                        # Wait (bounded) for the claimant's live privacy proof, then
                        # verify it exactly as C1 does: this sibling's own privacy ids
                        # must be covered, unexpired, with the live token unchanged.
                        # Any miss returns this run's own full-path result instead.
                        try:
                            await asyncio.wait_for(sibling_claim.ready.wait(), CLAIM_PROOF_WAIT_SECONDS)
                        except TimeoutError:
                            pass
                        proof = sibling_claim.proof
                        if proof is not None and self.pages.get(segment) == page:
                            options = {'discovery_hint': discovery_hint} if discovery_hint is not None else {}
                            persisted = await run_blocking(
                                db_executor, self.read_persisted, segment, prior={key[1]: proof}, hints=hints, **options
                            )
                            if persisted.coalesced:
                                live = self.sibling_claims.get(key) is sibling_claim
                                if (
                                    persisted.proof is proof
                                    and (live or key in self.completion_attempts)
                                    and self.pages.get(segment) == page
                                    and time.monotonic() < proof.expires_at
                                    and not self.closed
                                ):
                                    if live:
                                        sibling_claim.waiting.append(segment)
                                    OUTCOMES.labels('claimed_sibling_skipped').inc()
                                    return 'coalesced'
                                persisted = None  # Claim ended without an attempt: take the full path.
            if persisted is None:
                options: dict[str, Any] = {}
                if page is not None:
                    probes = self.completed_probes.get(page, {})
                    if early:
                        options['prior'] = probes.copy()
                    if discovery_hint is not None and self.pages.get(segment) == page and (early or not probes):
                        options['discovery_hint'] = discovery_hint
                persisted = await run_blocking(db_executor, self.read_persisted, segment, hints=hints, **options)
            if sibling_key is not None:
                # Publish this claimant's live proof before its completion attempt.
                own = self.sibling_claims.get(sibling_key)
                if own is not None:
                    if not persisted.coalesced and persisted.proof is not None:
                        own.proof = persisted.proof
                    own.ready.set()
            job, entry, binding = persisted.job, persisted.entry, persisted.binding
            _SEEN.set((binding.owner_id, text_written_at(entry)))
            if persisted.coalesced:
                # A recovery wake, page cleanup or shutdown may have invalidated
                # the process-local witness while the token read was in flight.
                if (
                    page is not None
                    and self.pages.get(segment) == page
                    and persisted.proof is not None
                    and self.completed_probes.get(page, {}).get(binding) is persisted.proof
                    and time.monotonic() < persisted.proof.expires_at
                    and not self.closed
                    and projection_followup_page_enabled()
                    and projection_followup_early_coalesce_enabled()
                ):
                    OUTCOMES.labels('early_check_skipped').inc()
                    return 'coalesced'
                persisted = await run_blocking(db_executor, self.read_persisted, segment, hints=(job, entry, binding))
                job, entry, binding = persisted.job, persisted.entry, persisted.binding
                _SEEN.set((binding.owner_id, text_written_at(entry)))  # the snapshot the attempt goes on with
            if projection_followup_page_enabled():
                policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
                if not policy.async_projection:
                    return 'sync_owned'  # The synchronous sweep owns these receipts.
            self.due_clock.observe(segment, entry)
            was_ready = entry['projection']['state'] == 'ready' and all(
                part.get('state') == 'ready' for part in (entry.get('projection_parts') or {}).values()
            )
            item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
            policy_options = {'policy': persisted.policy} if persisted.policy is not None else {}
            parts = entry.get('projection_parts')
            for index, receipt in (
                sorted(parts.items(), key=lambda pair: int(pair[0])) if parts else [(None, entry['projection'])]
            ):
                part_index = int(index) if index is not None else None
                try:
                    await self.finish_part(item, binding, receipt, part_index, head=(job, entry), **policy_options)
                except (SyncAssignmentSuperseded, BatchPrivacyBlocked) as error:
                    # A deleted output takes no bridge, audio or notes. The synchronous path settles it
                    # before those steps; ask that same settlement why one of them refused here.
                    if receipt['state'] != 'persisted' or (
                        isinstance(error, BatchPrivacyBlocked)
                        and error.reason != BatchPrivacyReason.CONVERSATION_DELETED
                    ):
                        raise
                    await run_blocking(
                        db_executor,
                        self.projector.store.settle_deleted_output,
                        segment,
                        binding,
                        self.projector.clock(),
                        receipt,
                        part_index=part_index,
                        **policy_options,
                    )
                    if receipt['state'] != 'ready':
                        raise
            _READY.set(True)
            # Usage is resolved only when every sibling has ready receipts;
            # complete() atomically fences ledger/usage/client status as before.
            current_page = self.pages.get(segment, 0)
            key = (current_page, binding)
            coalesce = projection_followup_page_enabled() and was_ready and current_page != 0
            if coalesce:
                if key in self.completion_attempts:
                    return 'coalesced'
                self.completion_attempts.add(key)
                if sibling_key == key and (own := self.sibling_claims.get(key)) is not None:
                    own.attempted = True
            try:
                result = await run_blocking(
                    postprocess_executor,
                    self.projector.complete_content,
                    segment,
                    binding,
                    silence=entry.get('result', {}).get('outcome') == 'silence',
                    **policy_options,
                )
            except BaseException:
                # Failure/cancellation is not a readiness result. Another
                # sibling in this page may immediately retry the probe.
                if coalesce:
                    self.completion_attempts.discard(key)
                raise
            # None: the content is not finishable yet (a sibling is still owed or
            # a partial holds). The sibling's own follow-up probes completion.
            if result is not None and result.get('reason_code') == 'source_deleted':
                return 'source_deleted'
            if (
                early
                and page is not None
                and coalesce
                and result is not None
                and result.get('reason_code') is None
                and persisted.proof is not None
                and page == self.pages.get(segment)
                and not self.closed
            ):
                completed_probe = (page, binding, persisted.proof)
            return 'completed' if result is not None else 'incomplete'
        except (ProjectionBlocked, BatchPrivacyBlocked) as error:
            logger.info(
                'event=batch_projection_followup outcome=blocked unit=%s block_reason=%s%s%s',
                self.unit_key(segment),
                projection_block_reason(error),
                fence_reason_field(error),
                error_site_field(error),
            )
            return 'blocked'
        except Exception as error:
            logger.error(
                'event=batch_projection_followup outcome=retry unit=%s exception_type=%s%s',
                self.unit_key(segment),
                error_type(error),
                error_site_field(error),
            )
            return 'retry'
        finally:
            if sibling_key is not None:
                # Before the claim exit, so a release failure cannot strand skipped siblings.
                self.release_sibling_claim(sibling_key)
            if entered:
                # Cleanup must not hold a follow-up slot if Redis/the DB pool
                # stalls. The advisory claim also has its own bounded TTL.
                try:
                    async with asyncio.timeout(CLAIM_RELEASE_TIMEOUT_SECONDS):
                        await run_blocking(db_executor, claim.__exit__, None, None, None)
                except TimeoutError:
                    logger.warning(
                        'event=batch_projection_followup action=release outcome=timeout unit=%s', self.unit_key(segment)
                    )
                else:
                    if completed_probe is not None:
                        probe_page, binding, proof = completed_probe
                        if probe_page == self.pages.get(segment) and not self.closed:
                            self.completed_probes.setdefault(probe_page, {})[binding] = proof

    async def playback_retry_closed(self, segment_id, job, entry, error) -> bool:
        """The walk's poison-head rule for a failed playback step, so the async retry is bounded.

        Retryability is the playback store's own test (``retry_owed``: the error, its cause, or an
        exhausted SDK retry's last attempt), so a failure the store re-raised is never closed as poison.
        A retryable failure stamps the head's first failure time (one write per episode) and keeps
        retrying. Anything else, or a failure past the existing 24 h head bound, closes this playback
        attempt so the committed receipt can finish. The stamp may predate the receipt (an assignment
        failure left it), so the bound never ends sooner than it would counted from the text's own
        ``persisted_at``. No disposition is written: the receipt is already
        committed, and the walk's hold on it is at best a replay.
        """
        projector = self.projector
        now = projector.clock()
        written = text_written_at(entry)
        expired = head_retry_bound_exceeded(entry, now) and (
            written is None or now - written > PROJECTION_HEAD_RETRY_SECONDS
        )
        if not retry_owed(projection_exception_transient, error) or expired:
            logger.warning(
                'event=batch_projection_followup action=playback outcome=closed unit=%s exception_type=%s',
                self.unit_key(segment_id),
                error_type(error),
            )
            return True
        try:
            await run_blocking(db_executor, projector.store.note_head_blocked, segment_id, now, error_type(error))
        except Exception as note_error:  # The stamp only starts the bound; the retry stands without it.
            logger.warning(
                'event=batch_projection_followup action=head_block_note outcome=error exception_type=%s',
                error_type(note_error),
            )
        return False

    async def step(self, segment_id, phase_policy, phase, executor, function, *args, **kwargs):
        with projection_phase(phase, phase_policy, unit_key=segment_id):
            return await run_blocking(executor, function, *args, **kwargs)

    async def finish_part(self, item, binding, receipt, index, *, policy=None, head=None):
        if receipt['state'] in {'ready', 'quarantined'}:
            return
        policy_options = {'policy': policy} if policy is not None else {}
        waiver: dict[str, bool] = {}

        def waive_allowance() -> None:
            waiver['waive_allowance'] = True

        policy = policy or await run_blocking(db_executor, self.projector.store.policy, item.segment_id)
        if receipt.get('conversation_id'):
            from utils.sync.bridge import finish_sync_bridges

            outputs = receipt.get('size_rollover_outputs') or [{'conversation_id': receipt['conversation_id']}]
            canonicals = []
            for output in outputs:
                canonical = output['conversation_id']
                if not binding.record_origin:
                    canonical = await self.step(
                        item.segment_id,
                        policy,
                        'bridge',
                        postprocess_executor,
                        finish_sync_bridges,
                        binding.owner_id,
                        canonical,
                        require_python_owner=True,
                        on_custody_keep=waive_allowance,
                        **({'silent': True} if receipt.get('silent_redrive') else {}),
                    )
                if receipt.get('audio_required') and not binding.native_record:
                    try:
                        if self.projector.playback is not None:
                            await self.step(
                                item.segment_id,
                                policy,
                                'playback',
                                postprocess_executor,
                                self.projector.playback,
                                item,
                                canonical,
                            )
                        else:
                            await self.step(
                                item.segment_id,
                                policy,
                                'playback',
                                postprocess_executor,
                                self.projector.persist_playback,
                                item,
                                binding,
                                canonical,
                                receipt,
                            )
                    except (ProjectionBlocked, BatchPrivacyBlocked):
                        raise
                    except Exception as error:
                        if head is None or not await self.playback_retry_closed(
                            item.segment_id, head[0], head[1], error
                        ):
                            raise
                    if not binding.record_origin:
                        # A later assignment can bridge this target while audio is
                        # being stored. Follow its redirect and recopy late donor
                        # audio even if an earlier bridge already checkpointed it.
                        canonical = await self.step(
                            item.segment_id,
                            policy,
                            'bridge',
                            postprocess_executor,
                            finish_sync_bridges,
                            binding.owner_id,
                            canonical,
                            audio_source_id=canonical,
                            require_python_owner=True,
                            on_custody_keep=waive_allowance,
                            **({'silent': True} if receipt.get('silent_redrive') else {}),
                        )
                canonicals.append(canonical)
            canonical = canonicals[0]
            if receipt['enrichment_required']:
                await self.step(
                    item.segment_id,
                    policy,
                    'enrichment',
                    db_executor,
                    self.projector.store.mark_enrichment,
                    item.segment_id,
                    binding,
                    self.projector.clock(),
                    canonical,
                    receipt['language'],
                    part_index=index,
                    **policy_options,
                    **waiver,
                )
                return
        await run_blocking(
            db_executor,
            self.projector.store.ready,
            item.segment_id,
            binding,
            self.projector.clock(),
            part_index=index,
            **policy_options,
            **waiver,
        )
