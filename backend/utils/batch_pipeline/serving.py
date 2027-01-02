"""Serving-side lease API. Authentication is at the router; all IO is lazy."""

import random
import asyncio
import functools
from functools import lru_cache
from datetime import datetime, timezone
import logging
import os
from threading import Lock
import time

from config import batch_idle_backlog
from config import batch_pipeline_protected_share as protected_share
from config.batch_pipeline import (
    batch_held_dead_letter_enabled,
    held_partial_enabled,
    inline_quarantine_sweep_enabled,
    owner_chain_projection_enabled,
    owner_drain_enabled,
    recovered_merge_release_enabled,
    recovery_owner_only_enabled,
    recovery_dispatch_interval_seconds,
    recovery_fresh_window_seconds,
    RECOVERY_WINDOW_DISPATCH_WORKERS,
    projection_hold_recovery_enabled,
    projection_outbox_enabled,
    python_intake_refused,
    serving_metrics_min_refresh_seconds,
    serving_projection_sweep_enabled,
    serving_tick_seconds,
    scan_parking_enabled,
    sweep_leader_only_enabled,
)
from database.outbox import OutboxKind, outbox_for
from database.batch_privacy_attempt import batch_privacy_attempt, with_batch_privacy_attempt
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from database.batch_custody_lane import observe_stock_pass
from database.batch_pipeline_scan_parking import count as count_parking, unpark
from database.batch_pipeline_shadow_hook import shadow_from_env
from utils.batch_pipeline.record_wal_cleanup import reap
from utils.batch_pipeline import commit_wake, followup_push, projection_followup_recent
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.live import drain_recordings
from utils.batch_pipeline.projection import HELD_PARTIAL_PAGE, Projector, Walk, error_type
from utils.batch_pipeline.projection_outbox import ProjectionOutbox
from utils.async_tasks import wait_for_event
from utils.executors import batch_serving_executor, db_executor, run_blocking, start_background_task
from utils.batch_pipeline.contracts import PoolCapacity, WorkResult
from config.batch_pipeline_leader import UPLOAD_COALESCING_SCAN, UPLOAD_COALESCING_SCAN_TTL
from utils.batch_pipeline.leader import (
    ARCHIVE_FOLLOWUP,
    ARTIFACT_CLEANUP,
    QUEUE_METRICS,
    SERVING_LEGACY_METRICS,
    SERVING_MAINTENANCE,
    SERVING_SWEEP,
    STAGING_REAP,
    LeaderLease,
)
from utils.batch_pipeline.held_dead_letter import HeldDeadLetter, ProjectionHeldDeadLetter
from utils.batch_pipeline.ready_discovery import ReadyDiscovery
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.metrics import PROJECTION_STOCK_PASSES, QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler, idle_deep_enabled, owner_key
from database.batch_pipeline_projection_claim import projection_claim_held
from database.batch_pipeline_recovery_discovery import RecoveryCaller
from utils.batch_pipeline.allowance_hold import OWNER_BATCH_SIZE, AllowanceHolds, entitlement
from utils.batch_pipeline.allowance_grace import AutoGrace
from utils.batch_pipeline.retention import CLEANUP_LEASE_TTL_SECONDS, CLEANUP_TICK_SECONDS, cleanup_completed_artifacts
from utils.sync.stage import current_stage
from utils.batch_pipeline import archive_followup
from utils.sync import reprocess

HELD_PARTIAL_INTERVAL_SECONDS = 300
ALLOWANCE_HOLD_TICK_SECONDS = 20.0
# One maintenance tick chains held-partial pages into at most this much sweep
# time; a pass stopped by either budget keeps its cursor and resumes on the
# next supervisor tick instead of waiting out the interval above.
HELD_PARTIAL_TICK_SECONDS = 20.0
# Hourly read governor for the held sweep. The sweep charges its exact
# code-derived read count (one per examined document plus 5 per sibling and 7
# per attempted upload); this per-unit figure is only the pacing estimate for
# the page cap and the fallback for projector models that report no reads.
# 16 is the measured worst case for an upload per held unit (15 attempt reads
# + the query read; steady replays cost 14).
HELD_PARTIAL_READS_PER_HOUR = 120_000
HELD_PARTIAL_READS_PER_UNIT = 16
# One lookup and one normal CAS read per sweep segment. Charge retries after execution.
HELD_PARTIAL_CHECKPOINT_READ_RESERVE = 2
HELD_PARTIAL_WINDOW_SECONDS = 3600.0
# Re-examine landed targets at most once per minute on the maintenance leader.
# One page has its own inter-row time budget, so fresh projection resumes.
RELEASE_HELD_INTERVAL_SECONDS = 60.0
# Count keys of one held-partial pass, summed across its budget-resumed segments.
HELD_PASS_COUNT_KEYS = ('pages', 'units', 'partial', 'waiting', 'error', 'reads')


class Serving:
    def __init__(
        self,
        store,
        *,
        metrics=None,
        projector=None,
        cleanup=None,
        reap_staging=None,
        enrichment_sweep=None,
        recovery=None,
        leader=None,
        legacy_metrics_leader=None,
        outbox=None,
        cleanup_leader=None,
        sweep_leader=None,
    ):
        self.store = store
        self.metrics = metrics
        # Bounded process state: FRESH burst count, retry cursors and share cadence
        # must survive queue() calls on the serving/maintenance plane too.
        self._queues = {'batch': Scheduler(store, metrics=metrics)}
        self.projector = projector
        self.outbox = outbox
        self.cleanup = cleanup
        self.reap_staging = reap_staging
        self.enrichment_sweep = enrichment_sweep
        self.recovery = recovery
        # Optional single-owner lease for periodic maintenance (see reconcile).
        self.leader = leader
        # A non-serving legacy /metrics process still runs idempotent maintenance,
        # but must not hold the lease used by the serving supervisor.
        self.legacy_metrics_leader = legacy_metrics_leader
        # Strict lease for artifact cleanup (SCA-8001): its pace is fleet-wide, so exactly one deleter.
        self.cleanup_leader = cleanup_leader
        # Advisory lease for the periodic sweep and follow-up discovery (BATCH_PIPELINE_SWEEP_LEADER_ONLY).
        self.sweep_leader = sweep_leader
        # Rule batch_followup_recent_read: the follow-up scheduler's read of recent commits runs only
        # where the last periodic pass held the maintenance lease (see ``reconcile``).
        self.recent_lead = projection_followup_recent.RecentLead()
        if projector is not None:
            projector.followup_recent_lead = self.recent_lead
        self.held_dead_letter = HeldDeadLetter(store, metrics=metrics)
        self.projection_held_dead_letter = ProjectionHeldDeadLetter(store, metrics=metrics)
        self.merge = OrderedMerge(store, metrics=metrics)
        self.ready_discovery = ReadyDiscovery(store, 'serving')
        # Held units change only on a recovery or operator settle: scan them
        # at a slow cadence, not every maintenance pass.
        self.held_partial_due = 0.0
        # Restore redrives are rarer still: one bounded page per slow tick.
        self.release_held_due = 0.0
        # Share one cadence across the dedicated loop and skipped-expiry maintenance.
        self.allowance_hold_due = 0.0
        self.idle_sample_due = 0.0
        self.idle_until = 0.0
        self.idle_promote_due = 0.0
        self.allowance_grace = AutoGrace()
        self.allowance_hold_lock = Lock()
        # (monotonic instant, reads charged) pairs: the hourly read governor.
        # Per serving instance; the maintenance lease usually pins one leader.
        self.held_partial_reads: list[tuple[float, int]] = []
        # The held-partial pass across budget-resumed segments: the first
        # segment's monotonic start and its summed counts. A wrapped scan
        # (``more == 0``) closes it; deferred ticks and failed sweeps leave an
        # in-flight pass alone.
        self.held_pass_started: float | None = None
        self.held_pass_counts = dict.fromkeys(HELD_PASS_COUNT_KEYS, 0)
        self.held_pass_segments = 0

    def queue(self):
        if not idle_deep_enabled() and not protected_share.enabled():
            return Scheduler(self.store, metrics=self.metrics)
        return self._queues['batch']

    def pull(self, limit: int, capacity: PoolCapacity):
        return self.queue().pull(time.time(), limit, capacity=capacity)

    def complete(self, result: WorkResult, token: str) -> bool:
        accepted = self.queue().complete(result, token, time.time())
        if accepted:
            job = self.store.run(lambda tx: tx.get('jobs', result.segment_id))
            if job:
                self.drain_owner(job['owner_id'])
        return accepted

    def drain_owner(self, owner_id: str, *, recovered: str | None = None) -> int:
        """Commit the owner's ready rows. ``recovered`` (a recovery wake) also
        releases that unit and its content's ready siblings past the head wait
        (the unit itself also past the catch-up depth hold). Returns the rows committed."""
        release = (
            list(self.merge.release_set(recovered))
            if recovered is not None and recovered_merge_release_enabled()
            else None
        )
        committed = 0
        for _ in range(100):
            entry = self.merge.commit_next(owner_id, time.time(), release=release)
            if entry is None:
                break
            committed += 1
            if self.outbox is not None:
                self.outbox.wake(entry)
        return committed

    def drain_owner_in_maintenance(self, owner_id: str) -> int:
        """``drain_owner`` for a maintenance pass, which is followed by no walk of that owner.

        Reliability experiment commit_wake: these commits are made here, so no worker sends a wake
        for them. For an admitted owner the in-process drain is asked instead (it starts when the
        pass ends). Off for the owner, the sweep finds the rows as before.
        """
        committed = self.drain_owner(owner_id)
        if committed and owner_drain_enabled():
            commit_wake.note_maintenance_commit(owner_id, self.projector)
        return committed

    @with_batch_privacy_attempt
    async def drain_settled_async(
        self, owner_id: str, *, origin: str = 'provider', started=None, claim_first: bool = False
    ) -> Walk:
        """A provider unit of ``owner_id`` settled: commit the owner's ready rows and walk its chain.

        The owner-only half of a recovery wake without a recovered unit, so no row skips the head
        wait or the catch-up depth hold. Global maintenance stays with the periodic owner.

        A commit wake uses the same walk with ``origin='wake'``. ``started`` is called on the worker
        thread as the walk begins. The walk is returned so the caller can see a busy owner claim.

        ``claim_first`` (a commit wake's retry after a busy claim) peeks the owner claim before the merge
        drain and, while it is held, returns ``claim_busy`` without draining.
        """
        if claim_first:
            walk = await run_blocking(batch_serving_executor(), self._walk_settled, owner_id, origin, started, True)
        else:
            walk = await run_blocking(batch_serving_executor(), self._walk_settled, owner_id, origin, started)
        if self.projector:
            if walk.followups:
                await self.projector.start_followups(walk.followups, discover=False)
            await followup_push.flush(self.projector)
            if getattr(self.projector, 'owes_index', False) is True:
                self.projector.schedule_index_flush(owner_id)
        return walk

    @with_batch_privacy_attempt
    async def reconcile_async(
        self,
        *,
        recover_quarantine=False,
        periodic=False,
        owner_id=None,
        recovered=None,
        owner_only=False,
        run_held_expiry=True,
    ):
        owner_only = owner_only and recovery_owner_only_enabled()
        priority = await run_blocking(
            batch_serving_executor(),
            self.reconcile,
            recover_quarantine=recover_quarantine,
            periodic=periodic,
            owner_id=owner_id,
            recovered=recovered,
            owner_only=owner_only,
            run_held_expiry=run_held_expiry,
        )
        # Walk-owed follow-ups keep the drain scheduled until they are queued.
        owes = getattr(self.projector, 'owes_followups', False) is True
        if self.projector:
            # The recent-commits read needs the scheduler's pass even when the sweep saw no async row.
            # Only a periodic pass makes it: a request (POST /reconcile) never starts the read.
            recent = periodic and not owner_only and self.recent_lead.current() and projection_followup_recent.rule_on()
            if owner_only:
                if priority:
                    await self.projector.start_followups(priority, discover=False)
            elif priority or self.projector.has_async_followups or owes or recent or not self._sweep_lead_held():
                # Follow-up discovery stays on every instance: its cursor and slots are the fleet's capacity for
                # rows no wake or walk names. A pass that did not sweep cannot tell whether async rows wait.
                # The keyword is passed only when set, so a pass with the rule off calls as before.
                await self.projector.start_followups(priority or (), **({'recent': True} if recent else {}))
            await followup_push.flush(self.projector)
        # A recovery wake may leave a durable owner continuation, but it must
        # not consume the process-wide queue of owners discovered by a sweep.
        # The periodic maintenance owner starts those drains on its next pass.
        if self.projector and not owner_only and getattr(self.projector, 'owes_drains', False) is True:
            self.projector.start_drains()
        # Deferred search/people-stats work left by walks converges off the chain.
        if self.projector and getattr(self.projector, 'owes_index', False) is True:
            self.projector.schedule_index_flush(owner_id if owner_only else None)

    def _leads(self, periodic: bool, *, leader=None) -> bool:
        # Explicit global RPC callers (POST /reconcile) always
        # run. Periodic ticks (supervisor, metrics scrape) run maintenance on
        # one serving instance per lease TTL; the lease fails open.
        lease = self.leader if leader is None else leader
        return not periodic or lease is None or lease.acquire()

    def _sweep_leads(self, periodic: bool) -> bool:
        """Whether this pass sweeps. With BATCH_PIPELINE_SWEEP_LEADER_ONLY a periodic pass sweeps only on
        the ``serving_sweep`` holder; explicit requests always do. The lease fails open, so a lease-store
        outage never stops projection."""
        if not periodic or self.sweep_leader is None or not sweep_leader_only_enabled():
            return True
        leads = self.sweep_leader.acquire()
        from utils.batch_pipeline.projection_drain import note_sweep_lead

        # A passive live-target hold is safe only where a sweep will re-request the owner.
        note_sweep_lead(leads)
        return leads

    def _sweep_lead_held(self) -> bool:
        """Whether this process swept: a held or failed-open ``serving_sweep`` lease, or the rule off."""
        if self.sweep_leader is None or not sweep_leader_only_enabled():
            return True
        return self.sweep_leader.allows_advisory_work()

    def _maintenance_leader(self, *, run_held_expiry: bool):
        # The held-expiry supervisor owns SERVING_MAINTENANCE. Any maintenance
        # pass that skips its inline expiry tick uses the separate lease.
        if not run_held_expiry and self.legacy_metrics_leader is not None:
            return self.legacy_metrics_leader
        return self.leader

    def _note_recent_lead(self, leads: bool, lease) -> bool:
        elected_now = bool(leads) and projection_followup_recent.elected(lease)
        self.recent_lead.note(elected_now, lease)
        return elected_now

    @with_batch_privacy_attempt
    def tick_allowance_holds(self) -> int:
        """Check one bounded due-owner batch on the shared maintenance lease."""
        if python_intake_refused():
            # Refusing Python intake leaves allowance-held units parked: no release, no rollback write.
            return 0
        maintenance_leader = self._maintenance_leader(run_held_expiry=False)
        leads = self._leads(True, leader=maintenance_leader)
        self._note_recent_lead(leads, maintenance_leader)
        if not leads:
            return 0
        with self.allowance_hold_lock:
            now = time.monotonic()
            if now < self.allowance_hold_due:
                return 0
            self.allowance_hold_due = now + ALLOWANCE_HOLD_TICK_SECONDS
        clock = time.time()
        from config.policy.kill_switches import kill_switch
        from utils.batch_pipeline.idle_promote import promote_page

        if (
            batch_idle_backlog.rollover_enabled()
            and clock >= self.idle_promote_due
            and kill_switch('BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED', log=False)
        ):
            self.idle_promote_due = clock + 600
            try:
                promote_page(self.store, clock, self.metrics)
            except Exception as error:
                # A missing age index must never interrupt normal upgrade releases.
                logging.getLogger(__name__).warning('event=idle_backlog_promote error=%s', type(error).__name__)
        if batch_idle_backlog.enabled() and clock >= self.idle_sample_due:
            self.idle_sample_due = clock + 30
            self.idle_until = 0.0
            try:
                from config.backlog_release import IDLE_MAX_FRESH_RECENT_READY, IDLE_MAX_DEEP_READY

                count = self.store.ready_for_capacity
                if (
                    count(0, clock) + count(1, clock) < IDLE_MAX_FRESH_RECENT_READY
                    and count(2, clock) < IDLE_MAX_DEEP_READY
                    and count(3, clock) < batch_idle_backlog.READY_TARGET
                ):
                    self.idle_until = self.idle_sample_due
            except Exception as error:
                logging.getLogger(__name__).warning('event=batch_idle_sample error=%s', type(error).__name__)
        return AllowanceHolds(
            self.store, entitlement, idle_until=self.idle_until, grace=self.allowance_grace.offer
        ).tick(clock, owners=OWNER_BATCH_SIZE)

    def refresh_serving_fresh_guard(self) -> bool:
        """Use the same lease as the serving loop, which leaves expiry to its supervisor."""
        if not self.metrics:
            return False
        leader = self._maintenance_leader(run_held_expiry=False)
        leads = self.refresh_fresh_guard(leader=leader)
        self._note_recent_lead(leads, leader)
        return leads

    @with_batch_privacy_attempt
    async def tick_followup_recent(self) -> None:
        """Advance the leader's recent-commits follow-up read on its own lightweight cadence.

        General maintenance (``reconcile``) can occupy its pool for minutes, which both
        outlives ``LEAD_FRESH_SECONDS`` and slows the 15-minute recent-commits lap below its
        target cadence. This tick runs on the event loop, borrows only ``db_executor`` for page
        reads, and does nothing while ``batch_followup_recent_read`` is off.
        """
        if self.projector is None:
            return
        if not projection_followup_recent.rule_on():
            followups = getattr(self.projector, 'followups', None)
            if followups is not None and followups.recent.led:
                followups.recent.reset()
            return
        if not self.recent_lead.current():
            leader = self._maintenance_leader(run_held_expiry=False)
            if projection_followup_recent.elected(leader):
                self._note_recent_lead(True, leader)
        from utils.batch_pipeline.projection_followup import ProjectionFollowups

        if self.projector.followups is None:
            self.projector.followups = ProjectionFollowups(self.projector)
        await self.projector.followups.offer_recent(True)

    def _walk_settled(self, owner_id: str, origin: str, started, claim_first: bool = False) -> Walk:
        """``_reconcile_owner`` without a recovered unit, keeping the walk's stop reason.

        With ``claim_first`` a held owner claim ends the try before the merge drain. The peek is a hint
        (it fails open to "free"), and what it skips is only work the commit wake was not owed: the
        woken unit was committed by its worker, and rows other units make ready are merged by their own
        completion, the ready-row sweep and the held re-offer. The caller retries or leaves the owner to
        the sweep exactly as for any busy walk.
        """
        try:
            if started is not None:
                started()
            if (
                claim_first
                and self.projector
                and owner_chain_projection_enabled()
                and owner_drain_enabled()
                and projection_claim_held(self.projector.store.store.namespace, owner_key(owner_id))
            ):
                return Walk([], [], stop='claim_busy')
            self.drain_owner(owner_id)
            if self.projector and owner_chain_projection_enabled():
                return self.projector.walk_owner(owner_id, origin=origin)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_projection action=owner_chain outcome=retry exception_type=%s', error_type(error)
            )
            return Walk([], [], stop='error')
        return Walk([], [], stop='chain_off')

    def _reconcile_owner(self, owner_id: str, recovered: str | None) -> list[str]:
        # The settled job remains result_ready/merge_pending until the fenced
        # commit; pending/persisted receipts then own projection/follow-up retry.
        # A failed request needs no in-memory callback to be rediscovered.
        try:
            self.drain_owner(owner_id, recovered=recovered)
            if recovered is not None:
                self.unpark_recovered(recovered)
            if self.projector and owner_chain_projection_enabled():
                return self.projector.project_owner(owner_id, recovered=recovered)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_projection action=owner_chain outcome=retry exception_type=%s', error_type(error)
            )
        return []

    def unpark_recovered(self, recovered: str) -> int:
        """Quarantine settle is a dependency event: the recovered unit and its content's parked rows
        return to their pages now instead of after their parking timer (BATCH_SCAN_PARKING)."""
        if self.projector is None or not scan_parking_enabled():
            return 0
        try:
            changed = unpark(self.projector.store, self.merge.release_set(recovered), time.time())
        except Exception as error:
            # A missed unpark costs at most one parking timer; the recovery itself goes on.
            count_parking('event', 'error')
            logging.getLogger(__name__).warning(
                'event=batch_scan_parking action=unpark outcome=error exception_type=%s', type(error).__name__
            )
            return 0
        count_parking('event', 'unparked', changed)
        return changed

    def reconcile(
        self,
        *,
        recover_quarantine=False,
        periodic=False,
        owner_id=None,
        recovered=None,
        owner_only=False,
        run_held_expiry=True,
    ) -> list[str]:
        """Returns async follow-ups an owner-chain wake wants run first."""
        if owner_only:
            if owner_id is None or recovered is None:
                raise ValueError('owner-only recovery requires an owner and recovered unit')
            return self._reconcile_owner(owner_id, recovered)
        # Metrics and explicit request paths may skip inline expiry. Keep their
        # maintenance on the separate lease so they cannot retain the
        # supervisor's expiry lease while omitting its tick.
        maintenance_leader = self._maintenance_leader(run_held_expiry=run_held_expiry)
        leads = self._leads(periodic, leader=maintenance_leader)
        if periodic:
            self._note_recent_lead(leads, maintenance_leader)
        if leads:
            maintenance_options = {}
            if maintenance_leader is not self.leader:
                maintenance_options['maintenance_leader'] = maintenance_leader
            self._maintain(
                recover_quarantine=recover_quarantine,
                recovery_caller=RecoveryCaller.SERVING if periodic else RecoveryCaller.RECONCILE,
                run_held_expiry=run_held_expiry,
                **maintenance_options,
            )
        elif self.metrics:
            self.metrics.fresh_guard.deactivate()
            self.metrics.delivered_share.deactivate()
        priority = []
        if owner_id is not None and self.projector and owner_chain_projection_enabled():
            # A settled recovery commits at this owner's log tail. Walk the
            # owner's chain now instead of waiting for the global cursor. The
            # wake is only a hint: on failure the generic sweep still runs.
            priority = self._reconcile_owner(owner_id, recovered)
        # Projection is throughput, ordered and fenced in its own transactions.
        # Metrics elect their own queue sampler; local samplers stay per instance.
        # Elected even with the sweep switched off: follow-up discovery follows the same lease.
        sweeps = self.projector is not None and self._sweep_leads(periodic)
        if self.projector and serving_projection_sweep_enabled():
            if sweeps:
                self.projector.sweep()
            else:
                PROJECTION_STOCK_PASSES.labels('leader_skip').inc()
        # Catch-up rows this instance held for projection depth may now fit. Every instance, leader or
        # not: only this process's own drains fill ``held_owners``.
        for held_owner in list(self.merge.held_owners):
            try:
                self.drain_owner_in_maintenance(held_owner)
            except BatchPrivacyBlocked as error:
                # The durable marker can re-offer this owner after the fence lifts.
                self.merge.held_owners.discard(held_owner)
                logging.getLogger(__name__).info(
                    'event=batch_merge action=held_drain outcome=privacy_fenced reason=%s', error.reason.value
                )
            except Exception as error:
                logging.getLogger(__name__).error(
                    'event=batch_merge action=held_drain outcome=retry exception_type=%s', type(error).__name__
                )
        if self.metrics:
            self.metrics.refresh(self.store, time.time())
        if periodic:
            self._note_recent_lead(projection_followup_recent.elected(maintenance_leader), maintenance_leader)
        return priority

    def dispatch_recovery(self):
        """Dispatch-loop tick: quarantine recovery only, on the maintenance leader."""
        if self.recovery is None or not self._leads(True):
            return None
        return self.recovery.sweep()

    async def dispatch_fresh_recovery(self):
        """Window-loop tick: hand lately refused units to recovery, a few side by side, on the
        maintenance leader. Runs beside ``dispatch_recovery``, which is unchanged; nothing happens
        unless the fresh window is set."""
        recovery = self.recovery
        if recovery is None or not recovery_fresh_window_seconds():
            return None
        if not await run_blocking(batch_serving_executor(), self._leads, True):
            return None
        if not recovery.begin_window_pass():
            return {}  # The previous window pass of this instance is still dispatching.
        try:
            candidates = await run_blocking(batch_serving_executor(), recovery.plan_windows)
            gate = asyncio.Semaphore(RECOVERY_WINDOW_DISPATCH_WORKERS)

            async def hand_over(candidate):
                # Orchestrated here so no worker thread waits on another (executor rules).
                async with gate:
                    return await run_blocking(batch_serving_executor(), recovery.dispatch_candidate, candidate)

            return recovery.tally(await asyncio.gather(*(hand_over(candidate) for candidate in candidates)))
        finally:
            recovery.end_window_pass()

    def sweep_held_dead_letters(self, *, periodic=False):
        if not batch_held_dead_letter_enabled() or not self._leads(periodic):
            return
        try:
            self.held_dead_letter.tick(time.time())
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_held_dead_letter outcome=retry exception_type=%s', type(error).__name__
            )

    def _charge_held_partial_reads(self, counts: dict) -> None:
        reads = counts.get('reads')
        if not isinstance(reads, int) or reads < 0:
            reads = counts.get('units', 0) * HELD_PARTIAL_READS_PER_UNIT
        if reads > 0:
            self.held_partial_reads.append((time.monotonic(), reads))

    def _held_partial_page_budget(self) -> int:
        """Full pages this tick may still examine under the hourly read governor."""
        now = time.monotonic()
        self.held_partial_reads = [
            charged for charged in self.held_partial_reads if now - charged[0] < HELD_PARTIAL_WINDOW_SECONDS
        ]
        spent = sum(reads for _, reads in self.held_partial_reads)
        remaining = max(0, HELD_PARTIAL_READS_PER_HOUR - spent - HELD_PARTIAL_CHECKPOINT_READ_RESERVE)
        return remaining // (HELD_PARTIAL_PAGE * HELD_PARTIAL_READS_PER_UNIT)

    def _log_held_partial_segment(self, counts: dict, segment_started: float, budget_pages: int) -> None:
        """One INFO line per sweep segment; a wrapped scan closes the pass with
        one summed line. Counts and durations only, never an id."""

        def count(key: str) -> int:
            value = counts.get(key)
            return value if isinstance(value, int) and value >= 0 else 0

        now = time.monotonic()
        if self.held_pass_started is None:
            self.held_pass_started = segment_started
            self.held_pass_segments = 0
            self.held_pass_counts = dict.fromkeys(HELD_PASS_COUNT_KEYS, 0)
        for key in HELD_PASS_COUNT_KEYS:
            self.held_pass_counts[key] += count(key)
        self.held_pass_segments += 1
        logging.getLogger(__name__).info(
            'event=batch_held_partial action=segment pages=%d units=%d partial=%d waiting=%d error=%d reads=%d '
            'more=%d elapsed_ms=%d budget_pages=%d',
            count('pages'),
            count('units'),
            count('partial'),
            count('waiting'),
            count('error'),
            count('reads'),
            1 if counts.get('more') else 0,
            int((now - segment_started) * 1000),
            budget_pages,
        )
        if not counts.get('more'):
            logging.getLogger(__name__).info(
                'event=batch_held_partial action=pass outcome=%s segments=%d pages=%d units=%d partial=%d '
                'waiting=%d error=%d reads=%d pass_seconds=%.1f',
                'cursor_unconfirmed' if counts.get('wrap_unconfirmed') else 'completed',
                self.held_pass_segments,
                self.held_pass_counts['pages'],
                self.held_pass_counts['units'],
                self.held_pass_counts['partial'],
                self.held_pass_counts['waiting'],
                self.held_pass_counts['error'],
                self.held_pass_counts['reads'],
                now - self.held_pass_started,
            )
            self.held_pass_started = None

    def refresh_fresh_guard(self, *, leader=None) -> bool:
        """Use the selected maintenance lease, including outside the potentially slow pass."""
        if not self.metrics:
            return False
        # Explicit reconcile bypasses the periodic lease; the guard never does.
        leads = self._leads(True, leader=leader)
        if leads:
            self.metrics.fresh_guard.refresh(self.store)
        else:
            self.metrics.fresh_guard.deactivate()
        return leads

    def _maintain(
        self,
        *,
        recover_quarantine: bool,
        recovery_caller=None,
        run_held_expiry=True,
        maintenance_leader=None,
    ):
        """Idempotent, transaction-fenced maintenance: cleanup, sweeps, discovery, recovery, drain."""
        if not run_held_expiry:
            try:
                self.tick_allowance_holds()
            except Exception as error:
                logging.getLogger(__name__).warning(
                    'event=batch_allowance_hold outcome=retry exception_type=%s', type(error).__name__
                )
        leads = self.refresh_fresh_guard(leader=maintenance_leader)
        if self.metrics:
            if leads:
                self.metrics.delivered_share.refresh(self.store)
            else:
                self.metrics.delivered_share.deactivate()
        if self.cleanup:
            # Separate failures: a reaper error must never skip artifact cleanup (SCA-7909).
            if self.reap_staging:
                try:
                    self.reap_staging(self.store, datetime.now(timezone.utc))
                except Exception as error:
                    logging.getLogger(__name__).error(
                        'event=batch_staging_reap outcome=retry exception_type=%s', type(error).__name__
                    )
            self.clean_artifacts()
        if self.enrichment_sweep:
            self.enrichment_sweep()
        if recover_quarantine and self.recovery:
            self.recovery.sweep()
        sweep_held = getattr(self.projector, 'sweep_held', None)
        if sweep_held is not None and time.monotonic() >= self.held_partial_due and held_partial_enabled():
            self.held_partial_due = time.monotonic() + HELD_PARTIAL_INTERVAL_SECONDS
            try:
                pages = self._held_partial_page_budget()
                if pages < 1:
                    # The hourly read governor is spent; rechecking it next tick
                    # costs no reads, and the backlog resumes as it refills.
                    self.held_partial_due = time.monotonic()
                else:
                    segment_started = time.monotonic()
                    counts = sweep_held(deadline=segment_started + HELD_PARTIAL_TICK_SECONDS, max_pages=pages)
                    if isinstance(counts, dict):
                        self._charge_held_partial_reads(counts)
                        self._log_held_partial_segment(counts, segment_started, pages)
                        if counts.get('more'):
                            # The tick or read budget stopped the pass mid-backlog.
                            self.held_partial_due = time.monotonic()
            except Exception as error:
                logging.getLogger(__name__).error(
                    'event=batch_held_partial action=sweep outcome=retry exception_type=%s', type(error).__name__
                )
        release_held = getattr(self.projector, 'release_held_scan', None)
        if release_held is not None and time.monotonic() >= self.release_held_due:
            self.release_held_due = time.monotonic() + (
                RELEASE_HELD_INTERVAL_SECONDS if projection_hold_recovery_enabled() else 900.0
            )
            try:
                release_counts = release_held()
                if self.metrics is not None and isinstance(release_counts, dict):
                    self.metrics.held_expired.inc(release_counts.get('expired', 0))
            except Exception as error:
                logging.getLogger(__name__).error(
                    'event=batch_projection action=release_held outcome=retry exception_type=%s', type(error).__name__
                )
        if run_held_expiry:
            self.sweep_held_dead_letters()
        try:
            self.projection_held_dead_letter.tick(time.time())
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_projection action=redrive_expired outcome=retry exception_type=%s', type(error).__name__
            )
        self.queue().recover(time.time(), caller=recovery_caller)
        page = self.ready_discovery.page()
        if page is not None:
            for _, owner_id in self.ready_discovery.owners(page):
                try:
                    if owner_id:
                        self.drain_owner_in_maintenance(owner_id)
                except Exception as error:
                    logging.getLogger(__name__).warning(
                        'event=batch_merge action=ready_drain outcome=retry exception_type=%s count=1',
                        type(error).__name__,
                    )
        if page is None or not self.ready_discovery.finish(page):
            self._drain_ready_page()
        # Held owners by durable marker: the page above can be all one held backlog.
        self.merge.reoffer_marked(self.drain_owner_in_maintenance)

    def clean_artifacts(self) -> None:
        """One artifact cleanup pass under its strict lease (SCA-8001). Maintenance calls it, and so does its own
        loop (_supervise_artifact_cleanup); the lease and the pass's own lock keep it to one pass at a time."""
        if not self.cleanup:
            return
        try:
            if self.cleanup_leader is None:
                self.cleanup(self.store, datetime.now(timezone.utc))
            elif self.cleanup_leader.acquire():
                self.cleanup(self.store, datetime.now(timezone.utc), lease=self.cleanup_leader)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_cleanup outcome=retry exception_type=%s', type(error).__name__
            )

    def _drain_ready_page(self):
        owners = set()
        for segment in self.store.due('result_ready', time.time(), 100):
            job = self.store.run(lambda tx: tx.get('jobs', segment))
            if job and job['owner_id'] not in owners:
                owners.add(job['owner_id'])
                try:
                    self.drain_owner_in_maintenance(job['owner_id'])
                except Exception as error:
                    # One fenced head must not stop the other owners or the held re-offer.
                    logging.getLogger(__name__).warning(
                        'event=batch_merge action=ready_drain outcome=retry exception_type=%s count=1',
                        type(error).__name__,
                    )


_serving_lock = Lock()


def serving_for_stage(stage: str) -> Serving:
    # Serving, the pump, and the outbox can cold-start in different executor workers.
    with _serving_lock:
        return _serving_for_stage(stage)


@lru_cache(maxsize=2)
def _serving_for_stage(stage: str) -> Serving:
    if stage != current_stage():
        raise ValueError('worker and serving stages must match')
    store = shadow_from_env(FirestoreStore(f'batch_pipeline_{stage}'))
    artifacts = artifacts_for(store)
    projector = Projector(store, artifacts.load_result, fetch_audio=artifacts.fetch_audio)
    from utils.batch_pipeline.quarantine_recovery import QuarantineRecovery

    metrics = _metrics()
    # Reuse the existing lease implementation, with a separate role so a slow
    # maintenance pass cannot strand metrics ownership. Default serving cadence
    # is 40s (30s reservation + 20s ticks); 20s TTL hands over within 60s.
    metrics.oldest_leader = LeaderLease(store, QUEUE_METRICS, ttl_seconds=20)
    return Serving(
        store,
        recovery=QuarantineRecovery(store, artifacts),
        metrics=metrics,
        projector=projector,
        outbox=ProjectionOutbox(store, projector, clock=time.time),
        cleanup=functools.partial(cleanup_completed_artifacts, read_legal_holds=_read_legal_holds),
        reap_staging=reap,
        enrichment_sweep=reprocess.sweep,
        # Supervisor ticks every 20s; a lapsed holder hands over within 60s.
        leader=LeaderLease(store, SERVING_MAINTENANCE, ttl_seconds=60),
        legacy_metrics_leader=LeaderLease(store, SERVING_LEGACY_METRICS, ttl_seconds=60),
        # Same TTL: a sweep pass is short, and a holder that stops sweeping hands over within 60s.
        sweep_leader=LeaderLease(store, SERVING_SWEEP, ttl_seconds=60),
        # A cleanup pass's deletes end before this lease can lapse, and a new holder takes it only after it
        # lapses, so two passes never overlap (retention.CLEANUP_LEASE_MARGIN_SECONDS).
        cleanup_leader=LeaderLease(store, ARTIFACT_CLEANUP, ttl_seconds=CLEANUP_LEASE_TTL_SECONDS),
    )


def _read_legal_holds(limit: int) -> list[dict]:
    """Artifact cleanup's legal-hold reader (SCA-8001). It lives here, the only production caller of cleanup, so the
    batch worker, which imports retention, does not import database.legal_holds."""
    from database import legal_holds

    return legal_holds.list_legal_holds(active_only=False, limit=limit)


@lru_cache(maxsize=1)
def _metrics() -> QueueMetrics:
    return QueueMetrics(min_refresh_seconds=serving_metrics_min_refresh_seconds())


async def _supervise_backlog_heartbeat(stop):
    from utils.batch_pipeline.backlog_heartbeat import HeartbeatAuthority, TICK_SECONDS

    authority = None
    while not stop.is_set():
        try:
            if authority is None:
                service = await run_blocking(db_executor, serving_for_stage, current_stage())
                authority = HeartbeatAuthority(service.store)
            await run_blocking(db_executor, authority.tick)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_backlog_heartbeat outcome=stopped exception_type=%s', type(error).__name__
            )
            return  # Fail closed until restart, even for config/ambiguous-commit errors.
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            pass


async def _supervise_fresh_guard(stop):
    # General maintenance (and its worker pool) may be occupied for minutes.
    # Keep the same lease as the serving loop, but borrow a DB thread only for
    # this bounded count pair. FreshGuard coalesces overlaps and enforces 60s spacing.
    while not stop.is_set():
        try:
            service = await run_blocking(db_executor, serving_for_stage, current_stage())
            await run_blocking(db_executor, service.refresh_serving_fresh_guard)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_fresh_guard outcome=retry exception_type=%s', type(error).__name__
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=20)
        except asyncio.TimeoutError:
            pass


async def _supervise_followup_recent(stop):
    # General maintenance (and its worker pool) may be occupied for minutes,
    # starving both LEAD_FRESH_SECONDS (60 s) and the 15-minute recent-commits lap.
    # Drive the bounded recent-commits read on its own cadence via db_executor.
    while not stop.is_set():
        try:
            service = await run_blocking(db_executor, serving_for_stage, current_stage())
            tick = getattr(service, 'tick_followup_recent', None)
            if tick is not None:
                await tick()
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_followup_recent outcome=retry exception_type=%s', type(error).__name__
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=serving_tick_seconds())
        except asyncio.TimeoutError:
            pass


async def _supervise_allowance_holds(stop):
    # Keep allowance discovery independent of the broader reconciliation
    # pass. Its bounded batches need a fixed cadence even when maintenance
    # has unrelated slow work.
    while not stop.is_set():
        started = time.monotonic()
        try:
            service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
            await run_blocking(batch_serving_executor(), service.tick_allowance_holds)
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=batch_allowance_hold outcome=retry exception_type=%s', type(error).__name__
            )
        remaining = max(0.0, ALLOWANCE_HOLD_TICK_SECONDS - (time.monotonic() - started))
        if remaining:
            try:
                await asyncio.wait_for(stop.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                pass


async def _supervise_staging_reap(stop):
    # Serving-on maintenance already runs this pass. Keep it alive without
    # projection, admission or the artifact cleanup pace in residual mode.
    leader = None
    while not stop.is_set():
        try:
            service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
            if leader is None:
                leader = LeaderLease(service.store, STAGING_REAP, ttl_seconds=60)
            reap = service.reap_staging
            if reap is not None and await run_blocking(db_executor, leader.acquire):
                with batch_privacy_attempt():
                    await run_blocking(batch_serving_executor(), reap, service.store, datetime.now(timezone.utc))
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_staging_reap outcome=retry exception_type=%s', type(error).__name__
            )
        await wait_for_event(stop, 20)


async def _supervise_artifact_cleanup(stop):
    # SCA-8001: a cleanup pass every CLEANUP_TICK_SECONDS. Inside maintenance alone it ran once per 200-460 s
    # cycle with a budget of one tick, so it delivered about 2 rows/s whatever batch_cleanup_pace said. Each
    # pass's budget is the pace times the time since the last pass (at most one tick), so the rule's pace is
    # what is delivered; the rule at 0 still stops it within one pass.
    while not stop.is_set():
        started = time.monotonic()
        try:
            service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
            with batch_privacy_attempt():
                await run_blocking(batch_serving_executor(), service.clean_artifacts)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_cleanup action=loop outcome=retry exception_type=%s', type(error).__name__
            )
        remaining = max(0.0, CLEANUP_TICK_SECONDS - (time.monotonic() - started))
        try:
            await asyncio.wait_for(stop.wait(), timeout=remaining)
        except asyncio.TimeoutError:
            pass


async def _supervise_held_dead_letters(stop):
    # A slow or failed reconciliation (including quarantine discovery) must
    # still let the maintenance leader scan and expire dormant holds.
    while not stop.is_set():
        try:
            if batch_held_dead_letter_enabled():
                service = await run_blocking(db_executor, serving_for_stage, current_stage())
                with batch_privacy_attempt():
                    await run_blocking(db_executor, service.sweep_held_dead_letters, periodic=True)
        except Exception as error:
            logging.getLogger(__name__).error(
                'event=batch_held_dead_letter outcome=retry exception_type=%s', type(error).__name__
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=serving_tick_seconds())
        except asyncio.TimeoutError:
            pass


async def _supervise_archive_followup(stop):
    try:
        leader = None
        while not stop.is_set():
            delay = 2
            try:
                if archive_followup.links.enabled():
                    if leader is None:
                        service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
                        leader = LeaderLease(service.store, ARCHIVE_FOLLOWUP, ttl_seconds=30)
                    if leader.seconds_left() > 10 or await run_blocking(batch_serving_executor(), leader.acquire):
                        if await archive_followup.sweep(leader):
                            delay = 0.1
                    else:
                        archive_followup.clear_report()
                        delay = 10
                else:
                    archive_followup.clear_report()
            except Exception as error:
                archive_followup.clear_report()
                logging.getLogger(__name__).warning(
                    'event=archive_followup outcome=sweep_failed exception_type=%s', type(error).__name__
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
    finally:
        archive_followup.clear_report()


def start_serving_from_env():
    """Start projection consumers on the processes that own projection policy."""
    serving_enabled = os.getenv('BATCH_PIPELINE_SERVING_ENABLED', 'false').strip().lower() == 'true'
    if not serving_enabled:
        # SCA-7495: with serving off, the serving role keeps artifact cleanup (its own ARTIFACT_CLEANUP lease) and the
        # Record drain, the only caller of the Go native Record handoff; it never admits into Python while serving is
        # off. Set only on backend-integration: every CPU host calls this with serving off.
        residual = os.getenv('BATCH_PIPELINE_RESIDUAL_LOOPS_WHEN_SERVING_OFF', 'false').strip().lower() == 'true'
        if not residual:
            return None
    outbox_enabled = projection_outbox_enabled()
    stop = asyncio.Event()

    async def supervise():
        while not stop.is_set():
            try:
                service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
                recover_inline = recovery_dispatch_interval_seconds() == 0 or inline_quarantine_sweep_enabled()
                # Publishes the custody rows this pass already read, by lane; reads nothing itself.
                await observe_stock_pass(
                    service.reconcile_async(recover_quarantine=recover_inline, periodic=True, run_held_expiry=False)
                )
            except Exception as error:
                logging.getLogger(__name__).error(
                    'event=batch_serving outcome=retry exception_type=%s', type(error).__name__
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=serving_tick_seconds())
            except asyncio.TimeoutError:
                pass

    async def supervise_projection_outbox():
        while not stop.is_set():
            try:
                service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
                outbox = getattr(service, 'outbox', None)
                if outbox is not None:
                    await outbox.run(stop)
                    return
            except Exception as error:
                logging.getLogger(__name__).warning(
                    'event=batch_projection_outbox outcome=supervise_retry exception_type=%s', type(error).__name__
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=serving_tick_seconds())
            except TimeoutError:
                pass

    @with_batch_privacy_attempt
    async def drain_tick():
        service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
        return await drain_recordings(
            service.store,
            provider_outbox_factory=lambda: outbox_for(OutboxKind.PROVIDER_STT),
            metrics=getattr(service, 'metrics', None),
            python_admission=serving_enabled,
        )

    async def drain():
        # Record admission must not wait for a full reconciliation pass.
        while not stop.is_set():
            try:
                if await drain_tick():
                    # Keep draining a backlog without the idle poll delay, but
                    # always yield so shutdown and sibling loops can progress.
                    await asyncio.sleep(0)
                    continue
            except Exception as error:
                logging.getLogger(__name__).error(
                    'event=batch_serving action=record_drain outcome=retry exception_type=%s', type(error).__name__
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=20)
            except asyncio.TimeoutError:
                pass

    async def dispatch_recovery():
        # Quarantine -> recovery start rode the whole serving pass plus its 20 s
        # sleep; this loop dispatches on its own short cadence.
        while not stop.is_set():
            interval = recovery_dispatch_interval_seconds()
            if interval > 0:
                try:
                    service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
                    await run_blocking(batch_serving_executor(), service.dispatch_recovery)
                except Exception as error:
                    logging.getLogger(__name__).error(
                        'event=batch_serving action=recovery_dispatch outcome=retry exception_type=%s',
                        type(error).__name__,
                    )
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval if interval > 0 else 20)
            except asyncio.TimeoutError:
                pass

    async def dispatch_fresh_recovery():
        # Lately refused units get a pass of their own, so the document-order sweep above keeps
        # its pace and its duties whether or not this is on. Idle unless the fresh window is set.
        while not stop.is_set():
            interval = recovery_dispatch_interval_seconds()
            if interval > 0 and recovery_fresh_window_seconds():
                try:
                    service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
                    await service.dispatch_fresh_recovery()
                except Exception as error:
                    logging.getLogger(__name__).error(
                        'event=batch_serving action=fresh_recovery_dispatch outcome=retry exception_type=%s',
                        type(error).__name__,
                    )
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval if interval > 0 else 20)
            except asyncio.TimeoutError:
                pass

    async def drain_upload_holds():
        from utils.batch_pipeline.upload_coalescing import drain as drain_uploads

        leader = None
        try:
            await asyncio.wait_for(stop.wait(), timeout=random.uniform(0, 2))
        except asyncio.TimeoutError:
            pass

        while not stop.is_set():
            try:
                service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
                if leader is None:
                    leader = LeaderLease(service.store, UPLOAD_COALESCING_SCAN, ttl_seconds=UPLOAD_COALESCING_SCAN_TTL)
                await drain_uploads(service.store, leader=leader)
            except Exception as error:
                logging.getLogger(__name__).warning(
                    'event=batch_coalescing outcome=scan_retry exception_type=%s', type(error).__name__
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass

    async def run():
        from utils.batch_pipeline.projection_drain import set_recurring_sweep

        # Owner drains hold live-target owners passively only while this loop
        # will sweep them again.
        set_recurring_sweep('serving')
        try:
            loops = (
                supervise(),
                _supervise_allowance_holds(stop),
                drain(),
                dispatch_recovery(),
                dispatch_fresh_recovery(),
                _supervise_held_dead_letters(stop),
                _supervise_artifact_cleanup(stop),
                _supervise_archive_followup(stop),
                drain_upload_holds(),
                _supervise_fresh_guard(stop),
                _supervise_followup_recent(stop),
                _supervise_backlog_heartbeat(stop),
            )
            if outbox_enabled:
                loops += (supervise_projection_outbox(),)
            await asyncio.gather(*loops)
        finally:
            set_recurring_sweep(None)

    async def serving_off_loops():
        await asyncio.gather(
            drain(), _supervise_artifact_cleanup(stop), _supervise_archive_followup(stop), _supervise_staging_reap(stop)
        )

    main = run() if serving_enabled else serving_off_loops()
    return stop, start_background_task(main, name='batch_pipeline_serving')


async def stop_serving(runtime):
    if runtime is None:
        return
    stop, task = runtime
    stop.set()
    # Allow any transactional projection to finish; retries are durable if the
    # process shutdown budget ends first. Recovery may await a bounded legacy STT request; its durable started intent
    # prevents a replacement process from issuing it again.
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=5)
    except asyncio.TimeoutError:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
