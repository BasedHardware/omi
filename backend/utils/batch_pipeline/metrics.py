"""Queue-age autoscaling export. Refresh from a supervised worker, never import IO."""

import logging
import math
import threading
import time
import traceback
from enum import Enum
from functools import partial
from typing import NamedTuple

from config import batch_ready_count_cap
from config.firestore_read_levers import lever_enabled
from config.policy.kill_switches import kill_switch

from prometheus_client import CollectorRegistry, Gauge, Histogram, Counter, REGISTRY
from prometheus_client.core import GaugeMetricFamily

from database.firestore_read_origin import read_origin
from utils.batch_pipeline import claimable_ready
from utils.executors import db_executor, submit_with_context

from config.batch_timeliness import (
    SLA_SECONDS,
    TERMINAL_EMPTY_IS_PROCESSED,
    batch_timeliness_alarm_enabled,
    timeliness_epoch,
    timeliness_interval_seconds,
)
from database.batch_pipeline_store import (
    Store,
    FirestoreStore,
    PROJECTION_OBLIGATION_STATES,
    timeliness_all_time_counts,
    timeliness_sample,
    allowance_held_count,
    held_replay_sample,
)
from utils.batch_pipeline.leader import TIMELINESS_LEASE_GRACE_SECONDS, TIMELINESS_METRICS, LeaderLease
from utils.batch_pipeline.contracts import Priority, WORK_OUTCOMES
from utils.observability.reasons import AdmissionHoldReason, ReasonFamily, reason_label
from utils.lifecycle_metrics import DEFAULT_REFRESH_SECONDS, PhaseMetrics
from utils.batch_pipeline import vendor_route_metrics as vendor_metrics, record_wal_metrics
from utils.batch_pipeline.fresh_guard import FreshGuard
from utils.batch_pipeline.delivered_share import DeliveredShare
from utils.batch_pipeline.packing_counterfactual import PackingMetrics
from utils.batch_pipeline.live_ready import sample_live_ready

PROJECTION_FINISH_READS = Counter(
    'omi_batch_projection_finish_reads_total',
    'Finish-page rows read by the projection sweep',
)
PROJECTION_STOCK_PASSES = Counter(
    'omi_batch_projection_stock_passes_total',
    'Projection sweep passes while the old-stock read is paced, by whether the pass read the stock',
    ['outcome'],
)
PROJECTION_FINISH_COMPLETED = Counter(
    'omi_batch_projection_finish_completed_total',
    'Finish-page rows completed by the projection sweep',
)
PROJECTION_FINISH_CLASSIFIED = Counter(
    'omi_batch_projection_finish_classified_total',
    'Legacy async finish clocks successfully classified by the sweep',
)
PROJECTION_FINISH_CLASSIFICATION_FAILURES = Counter(
    'omi_batch_projection_finish_classification_failures_total',
    'Legacy async finish clock classification attempts that raised; rows remain eligible',
)
# SCA-6814 Phase 0: shadow sizing of one fleet-wide sweep discoverer. Metrics only;
# every label is a small closed set, never an owner or row identifier.
SWEEP_SHADOW_READS = ('newest', 'main', 'finish')
SWEEP_SHADOW_OUTCOMES = ('completed', 'waiting', 'blocked', 'error', 'drain_skip', 'chained_skip', 'async_skip')
SWEEP_SHADOW_SHARDS = 4
SWEEP_SHADOW_ROWS = Counter(
    'omi_batch_pipeline_sweep_shadow_rows_total',
    'Projection sweep page rows by the read that found them and what the pass did with them. drain_skip: the '
    'owner was already draining or handed off this pass; chained_skip: an earlier walk or page row of this pass '
    'already handled it; async_skip: a finish-page row owned by the follow-up drain',
    ['read', 'outcome'],
)
SWEEP_SHADOW_OWNER_SHARD = Counter(
    'omi_batch_pipeline_sweep_shadow_owner_shard_total',
    'Owner visits by owner_key hash shard: one per owner per projection sweep page, so an owner on several pages '
    'counts on each. Size distinct owners from the sweep_owners HLL sketch',
    ['shards', 'shard'],
)
SWEEP_SHADOW_OWNER_MISSING = Counter(
    'omi_batch_pipeline_sweep_shadow_owner_missing_total',
    'Projection sweep page rows whose already-read result document had no usable owner_key',
    ['read'],
)
SWEEP_SHADOW_LEADER_CAPACITY = Counter(
    'omi_batch_pipeline_sweep_shadow_leader_capacity_rows_total',
    'Row limit each projection sweep read actually used (half a page on a paced newest-only pass); the '
    'per-instance rate is one leader\'s row capacity',
)
for _read in SWEEP_SHADOW_READS:
    SWEEP_SHADOW_OWNER_MISSING.labels(_read)
    for _outcome in SWEEP_SHADOW_OUTCOMES:
        SWEEP_SHADOW_ROWS.labels(_read, _outcome)
for _shard in range(SWEEP_SHADOW_SHARDS):
    SWEEP_SHADOW_OWNER_SHARD.labels(str(SWEEP_SHADOW_SHARDS), str(_shard))
_SILENT_READ_SKIPS = Counter(
    'omi_batch_pipeline_silent_read_skips_total',
    'Silent projection read decisions by stage and outcome',
    ['stage', 'outcome'],
)
_SILENT_READS_AVOIDED = Counter(
    'omi_batch_pipeline_silent_read_skip_reads_avoided_total',
    'Fixed Firestore document lookups avoided by silent projection. Excludes variable per-sibling speech rechecks.',
    ['stage'],
)


# Bounded owner-wait queue classes (config.batch_pipeline.Priority names).
_OWNER_WAIT_PRIORITIES = frozenset(p.name.lower() for p in Priority)


class SilentReadStage(Enum):
    ASSIGNMENT_PRECHECK = 'projection_session_prepare'
    READY_ACK = 'projection_ready'
    ACCOUNTING = 'prepare_accounting'
    COMPLETION_SNAPSHOT = 'completion_snapshot'
    COMPLETION_PRIVACY = 'privacy_read'


class SilentReadOutcome(Enum):
    SKIPPED = 'skipped'
    NOT_SILENT = 'not_silent'
    DISABLED = 'disabled'


def record_silent_read_skip(stage: SilentReadStage, outcome: SilentReadOutcome) -> None:
    _SILENT_READ_SKIPS.labels(stage.value, outcome.value).inc()
    if stage is SilentReadStage.COMPLETION_SNAPSHOT and outcome is SilentReadOutcome.SKIPPED:
        # The completion commit reuses its current unit's job and result snapshots.
        _SILENT_READS_AVOIDED.labels(stage.value).inc(2)


def record_silent_completion_reads(outcome: SilentReadOutcome) -> None:
    record_silent_read_skip(SilentReadStage.COMPLETION_SNAPSHOT, outcome)
    record_silent_read_skip(SilentReadStage.COMPLETION_PRIVACY, outcome)


PROJECTION_DRAIN_CLAIM_HELD = Counter(
    'omi_batch_projection_drains_skipped_total', 'Owner drain admissions deferred because the fleet claim is held'
)
PROJECTION_DRAIN_CLAIM_BUSY_BACKOFFS = Counter(
    'omi_batch_projection_claim_busy_backoffs_total', 'Owner drain turns deferred after losing the fleet claim race'
)

PROJECTION_DRAIN_PRIVACY_STOPS = Counter(
    'omi_batch_projection_privacy_blocked_stops_total',
    'Owner drain turns stopped by privacy, with bounded reasons',
    ['reason'],
)
PROJECTION_DRAIN_PRIVACY_BACKOFFS = Counter(
    'omi_batch_projection_privacy_backoffs_total', 'Zero-progress privacy owner drain backoffs applied'
)
PROJECTION_DRAIN_LIVE_TARGET_BACKOFFS = Counter(
    'omi_batch_projection_live_target_backoffs_total', 'Zero-progress awaiting-live-target owner drain backoffs applied'
)
PROJECTION_DRAIN_PRIVACY_ROW_CHANGED = Counter(
    'omi_batch_projection_privacy_row_changed_total', 'Early owner re-requests after a blocked head row changes'
)


PROJECTION_PRIVACY_RESUMES_ATTEMPTED = Counter(
    'omi_batch_projection_privacy_resumes_attempted_total', 'Fenced privacy refusal replays attempted'
)
PROJECTION_PRIVACY_RESUMES_SUCCEEDED = Counter(
    'omi_batch_projection_privacy_resumes_succeeded_total', 'Fenced privacy refusal replays completed'
)
PROJECTION_PRIVACY_FALLTHROUGHS = Counter(
    'omi_batch_projection_privacy_fallthroughs_total', 'Stale privacy refusals retried without a stored refusal'
)
PROJECTION_PRIVACY_STILL_REFUSED = Counter(
    'omi_batch_projection_privacy_still_refused_total', 'Applicable privacy refusals held, including unchanged holds'
)


RECORD_SEAL_ORPHAN_PARKED = Counter(
    'omi_record_seal_orphan_parked_total',
    'Seal passes observing a parked restore obligation on a discarded row',
    ['seal_path'],
)


def record_privacy_stop(stop: str) -> None:
    PROJECTION_DRAIN_PRIVACY_STOPS.labels(
        reason=(
            'tombstone'
            if stop == 'blocked_privacy_disposition_requires_a_source_deletion_tombstone'
            else ('refusal_no_longer_applies' if stop == 'blocked_privacy_refusal_no_longer_applies' else 'other')
        )
    ).inc()


LABELS = {Priority.FRESH: 'fresh', Priority.RECENT: 'recent', Priority.DEEP: 'deep', Priority.BACKLOG: 'backlog'}
AGE_TARGETS = {Priority.FRESH: 30, Priority.RECENT: 300, Priority.DEEP: 3600}
PARK_REASONS = frozenset({'privacy', 'pool_duration'})
# Retired dead-head reasons (utils/batch_pipeline/deleted_head.py, SCA-9622).
PURGE_REASONS = frozenset({'conversation_deleted', 'recording_privacy_changed'})


def age_seconds(started: float | None, now: float) -> float:
    # Preserve an explicitly incomplete bounded scan as NaN. max(0, NaN)
    # would silently turn unknown debt into a healthy zero.
    if started is None:
        return 0
    return max(0.0, now - started) if math.isfinite(started) else float('nan')


QUEUE_SAMPLE_FRESH_SECONDS = 60.0
# The age and HPA capacity gauges refresh at most every 45 s (3 x METRICS_SAMPLE_SECONDS) and are
# stamped when their Firestore reads start, so reads that end more than 15 s late blanked the
# capacity series between refreshes (FailedGetExternalMetric). 90 s tolerates one slow refresh
# and stays inside the adapter's 120 s capacity cutoff (#28590).
CAPACITY_SAMPLE_FRESH_SECONDS = 90.0
# The queue sampler's admissible ready count is capped at the HPA saturation point (SCA-6363); one
# uncapped count per priority this often keeps the backlog series true for dashboards.
READY_UNCAPPED_SAMPLE_SECONDS = 300.0


class _FreshQueueGauge(Gauge):
    """Expire fleet samples at collection even if their supervised refresh stops."""

    def __init__(self, *args, fresh=None, **kwargs):
        self._fresh = fresh
        super().__init__(*args, **kwargs)

    def collect(self):
        if self._fresh is None or self._fresh():
            yield from super().collect()


class _HeldAgeGauge(Gauge):
    """Timeliness and idle promotion run under separate leader leases."""

    def __init__(self, *args, visible=None, **kwargs):
        self._visible = visible
        super().__init__(*args, **kwargs)

    def collect(self):
        for metric in super().collect():
            if self._visible:
                metric.samples = [s for s in metric.samples if self._visible(s.labels.get('leg'))]
            if metric.samples:
                yield metric


class _Census(NamedTuple):
    epoch: object
    started: float
    timestamp: float
    token: str
    counts: dict
    # A bounded ring census (due rows over MAX_ROWS) is a capped reachable count with
    # head-only exclusions, so it publishes no growth term above its own count.
    bounded: bool = False

    def excluded(self, priority):
        row = self.counts[priority]
        return sum(row.values()) - row.get(None, 0)

    def ready(self, priority, total):
        # Treat all net growth as reachable so bursts need not wait for the
        # next privacy walk. Only a complete walk may lower the baseline.
        if self.bounded:
            return self.counts[priority].get(None, 0)
        return max(self.counts[priority].get(None, 0), total - self.excluded(priority))


class _ClaimableMetrics:
    """Publish a single immutable generation to a scrape. Never block the HPA heartbeat."""

    def __init__(self, registry, scope, leader):
        self.scope, self.leader = scope, leader
        self.capacity: tuple[object, float, float, dict[int, int]] | None = None
        self.clear()
        self.future = None
        registry.register(self)

    def clear(self):
        # Invalidates an in-flight reader even if its lease survives a sampler reset.
        self.epoch = object()
        self.generation = None
        self.capacity = None
        self.due = 0.0

    def release(self):
        self.clear()
        self.leader.release()

    def current(self):
        generation = self.generation
        if generation is None:
            return None
        epoch, started, token = generation.epoch, generation.started, generation.token
        if (
            epoch is not self.epoch
            or time.monotonic() - started >= claimable_ready.CENSUS_TTL
            or self.leader.token != token
            or not self.leader.is_current_holder()
        ):
            return None
        return generation

    def refresh(self, store):
        primary = getattr(store, 'primary', store)
        if not isinstance(primary, FirestoreStore):
            self.clear()
            return
        observed = time.monotonic()
        if observed < self.due or (self.future is not None and not self.future.done()):
            return
        self.due = observed + claimable_ready.INTERVAL
        # Keep the last complete generation visible during a same-token renewal.
        # Its own deadline, lease loss or a failed walk still invalidates it.
        try:
            self.future = submit_with_context(db_executor, self._run, primary, observed, self.epoch)
        except Exception:
            self.clear()
            logging.getLogger(__name__).warning('event=batch_claimable outcome=submission_failed')

    def _run(self, store, submitted, epoch):
        budget = claimable_ready.Budget()
        try:
            if epoch is not self.epoch or time.monotonic() - submitted >= QUEUE_SAMPLE_FRESH_SECONDS:
                return
            if not self.leader.acquire():
                # A failed election spent no census budget. Retry on the next queue sample.
                if epoch is self.epoch:
                    self.due = 0.0
                return
            if epoch is not self.epoch:
                # The sampler reset between the initial epoch check and acquisition.
                self.leader.release()
                return
            token = self.leader.token
            if not token or not self.leader.is_current_holder():
                return
            started, timestamp = time.monotonic(), time.time()
            with read_origin('job:batch_claimable_ready'):
                counts = claimable_ready.sample(store, timestamp, budget)
            budget.timeout(1)
            if counts.keys() != set(claimable_ready.PRIORITIES) or any(
                reason not in (None, *claimable_ready.REASONS) or type(value) is not int or value < 0
                for row in counts.values()
                for reason, value in row.items()
            ):
                raise claimable_ready.Incomplete('invalid counts')
            if epoch is self.epoch and self.leader.token == token and self.leader.is_current_holder():
                self.generation = _Census(epoch, started, timestamp, token, counts, budget.bounded)
                logging.getLogger(__name__).info(
                    'event=batch_claimable outcome=%s rows=%d points=%d reachable=%d',
                    'bounded' if budget.bounded else 'complete',
                    budget.rows,
                    budget.points,
                    sum(row.get(None, 0) for row in counts.values()),
                )
        except Exception as error:
            # A failed walk still spent its read budget. Keep its scheduled interval.
            if epoch is self.epoch:
                self.generation = None
                self.capacity = None
            logging.getLogger(__name__).warning(
                'event=batch_claimable outcome=unavailable rows=%d points=%d exception_type=%s reason=%s',
                budget.rows,
                budget.points,
                type(error).__name__,
                str(error).replace(' ', '_') if isinstance(error, claimable_ready.Incomplete) else 'rpc_or_internal',
            )

    def collect(self):
        generation = self.current()
        if generation is None:
            return
        observed, census_at, counts = generation.started, generation.timestamp, generation.counts
        timestamp = census_at
        capacity = self.capacity
        # Never combine a new census with a refresh capped for its predecessor.
        # The census itself is also a complete count at its snapshot time.
        totals = {}
        if capacity is not None and capacity[0] is generation:
            _, observed, timestamp, totals = capacity
        if time.monotonic() - observed >= claimable_ready.CAPACITY_TTL:
            return
        scope = ['worker_release', 'namespace']
        ready = GaugeMetricFamily(
            'omi_batch_pipeline_claimable_ready_units',
            'Reachable units at census plus positive per-priority ready growth',
            labels=[*scope, 'priority'],
        )
        excluded = GaugeMetricFamily(
            'omi_batch_pipeline_claimable_excluded_units',
            'Distinct admissible units excluded by the first gate',
            labels=[*scope, 'priority', 'reason'],
        )
        clock = GaugeMetricFamily(
            'omi_batch_pipeline_claimable_refreshed_at_seconds',
            'Start of the complete capacity sample backing the claimable estimate',
            labels=scope,
        )
        census_clock = GaugeMetricFamily(
            'omi_batch_pipeline_claimable_census_at_seconds',
            'Start of the last complete gate census',
            labels=scope,
        )
        bounded = GaugeMetricFamily(
            'omi_batch_pipeline_claimable_bounded',
            'Whether the census is the capped ring walk used when due rows exceed the row budget',
            labels=scope,
        )
        for priority in claimable_ready.PRIORITIES:
            labels = [*self.scope, LABELS[priority]]
            ready.add_metric(labels, generation.ready(priority, totals.get(priority, 0)))
            for reason in claimable_ready.REASONS:
                excluded.add_metric([*labels, reason], counts[priority].get(reason, 0))
        clock.add_metric(list(self.scope), timestamp)
        census_clock.add_metric(list(self.scope), census_at)
        bounded.add_metric(list(self.scope), int(generation.bounded))
        yield from (ready, excluded, clock, census_clock, bounded)


class QueueMetrics:
    def __init__(
        self,
        registry: CollectorRegistry = REGISTRY,
        *,
        worker_release: str = 'unscoped',
        namespace: str = 'unscoped',
        capacity_sampling: bool = False,
        min_refresh_seconds: float = 0.0,
        oldest_leader=None,
        worker_sampler_leader: LeaderLease | None = None,
        live_ready_leader=None,
        timeliness_leader=None,
        oldest_min_refresh_seconds: float = 0.0,
        retry_min_refresh_seconds: float = 0.0,
        lifecycle_refresh_seconds: float = DEFAULT_REFRESH_SECONDS,
        uncapped_leader=None,
        claimable_leader=None,
    ):
        self.timeliness_leader = timeliness_leader
        self.fresh_guard = FreshGuard(registry)
        self.delivered_share = DeliveredShare(registry)
        self.packing = PackingMetrics(registry)
        self._timeliness_lock = threading.Lock()
        self._timeliness_all_time_visible = False
        self._timeliness_visible = False
        self._timeliness_expires = 0.0
        self.scope = (worker_release, namespace)
        self.claimable = (
            _ClaimableMetrics(registry, self.scope, claimable_leader)
            if capacity_sampling and claimable_leader is not None
            else None
        )
        self.oldest_leader = oldest_leader
        self.worker_sampler_leader = worker_sampler_leader
        self.live_ready_leader = live_ready_leader
        # When the worker sampler election is bypassed, this lease owns the 300 s uncapped count.
        self.uncapped_leader = uncapped_leader
        self.oldest_min_refresh_seconds = oldest_min_refresh_seconds
        self._oldest_due = 0.0
        self.retry_min_refresh_seconds = retry_min_refresh_seconds
        self.lifecycle_refresh_seconds = lifecycle_refresh_seconds
        self._retry_due = 0.0
        self._retry_observed = None
        self._held_due = 0.0
        self._provider_observed = None
        self._oldest_lock = threading.Lock()
        self._oldest_observed = None
        self._capacity_observed = None
        self._uncapped_observed = None
        self._uncapped_due = 0.0
        self._live_ready_observed = None
        self._live_ready_attempted = None
        self.held_expired = Counter(
            'omi_batch_held_expired_total',
            'Unique fenced held expirations across jobs and projection receipts; content retained',
            registry=registry,
        )
        self.held_expired_stock = Gauge(
            'omi_batch_held_expired_units',
            'Retained held_expired job and projection receipt stock across all ages',
            registry=registry,
        )
        self.held_expired_observed_at = Gauge(
            'omi_batch_held_expired_observed_at_seconds', 'Last successful held-expired stock sample', registry=registry
        )
        self.record_admission_attempts = Counter(
            'omi_batch_record_admission_attempts_total',
            'Claimed record drain attempts by last admission stage and final disposition, including peer progress',
            ['stage', 'outcome', 'reason'],
            registry=registry,
        )
        self.record_dead_letter = Counter(
            'omi_batch_record_dead_letter_total',
            'Committed record dead letters for aged barriers and admission refusals',
            registry=registry,
        )
        # Cause counters (RECORD_BARRIER_CAUSE_METRICS). Attempts repeat per
        # row; aged counts committed record_barrier_aged transitions once.
        self.record_barrier_refusals = Counter(
            'omi_batch_record_barrier_refusals_total',
            'Record admission barrier refusal attempts by first failing clause',
            ['blocker', 'token_kind'],
            registry=registry,
        )
        self.record_barrier_aged = Counter(
            'omi_batch_record_barrier_aged_total',
            'Committed record_barrier_aged transitions by first failing clause',
            ['blocker', 'token_kind'],
            registry=registry,
        )
        # Closed vocabularies: utils/batch_pipeline/record_tail_refusal.py.
        self.record_tail_refusals = Counter(
            'omi_batch_record_tail_refusals_total',
            'Record admission attempts refused because retained audio ends before Finish',
            ['source', 'close_reason', 'shortfall', 'finish_clock'],
            registry=registry,
        )
        self.record_dead_letter_stock = Gauge(
            'omi_batch_record_dead_letter_units',
            'Retained record_barrier_aged and record_admission_refused job stock',
            registry=registry,
        )
        self.record_dead_letter_observed_at = Gauge(
            'omi_batch_record_dead_letter_observed_at_seconds',
            'Last successful record dead-letter stock sample',
            registry=registry,
        )
        # Serving instances share one global queue; workers keep 0 for the HPA.
        self.min_refresh_seconds = min_refresh_seconds
        self._refresh_due = 0.0
        self._refresh_lock = threading.Lock()
        self.capacity_sampling = capacity_sampling
        self.projection_age = Gauge(
            'omi_batch_projection_obligation_oldest_age_seconds',
            'Oldest unfinished committed projection age, including held content; alarm above 900s',
            registry=registry,
        )
        self.projection_observed_at = Gauge(
            'omi_batch_projection_obligation_observed_at_seconds',
            'Last successful oldest projection obligation observation',
            registry=registry,
        )
        # 2-hour timeliness alarm (David, 2026-11-02). Alert-only: no scheduler, ramp or rollback guard reads it.
        self.timeliness_age = _FreshQueueGauge(
            'omi_batch_timeliness_new_oldest_age_seconds',
            'Oldest unpublished unit admitted (projection legs: committed) at or after the epoch; alarm above 7200s',
            ['leg'],
            registry=registry,
            fresh=self._timeliness_sample_visible,
        )
        self.drain_age = _FreshQueueGauge(
            'omi_batch_projection_drain_oldest_age_seconds',
            'Oldest runnable projection age across all epochs; excludes quarantine_held; alert-only',
            registry=registry,
            fresh=self._timeliness_sample_visible,
        )
        self.idle_age_expires = 0.0
        self.held_age = _HeldAgeGauge(
            'omi_batch_held_oldest_age_seconds',
            'Oldest held row age without an epoch or rolling cohort cutoff; alert-only',
            ['leg'],
            registry=registry,
            visible=lambda leg: (
                time.monotonic() < self.idle_age_expires if leg == 'idle_backlog' else self._timeliness_sample_visible()
            ),
        )
        self.staged_input_clock_invalid = Counter(
            'omi_batch_staged_input_clock_invalid_total',
            'Malformed clock observations in bounded held pages and age samples; repeated observations count again',
            registry=registry,
        )
        self.timeliness_over_sla = _FreshQueueGauge(
            'omi_batch_timeliness_new_over_sla_units',
            'Units admitted at or after the epoch and still unpublished past the 2h SLA, by counted leg',
            ['leg'],
            registry=registry,
            fresh=self._timeliness_sample_visible,
        )
        self._allowance_due = self._allowance_expires = 0.0
        self.allowance_held = _FreshQueueGauge(
            'omi_batch_allowance_held_units',
            'Policy parked stock, separate from lateness; hourly leader-only aggregate, no job reads',
            registry=registry,
            fresh=lambda: self._timeliness_sample_visible() and time.monotonic() < self._allowance_expires,
        )
        self._replay_due = self._replay_expires = 0.0

        def replay_gauge(name: str, help_text: str):
            return _FreshQueueGauge(
                name,
                help_text + ' Excludes held units after their 24-hour mark expires.',
                registry=registry,
                fresh=lambda: self._timeliness_sample_visible() and time.monotonic() < self._replay_expires,
            )

        self.replay_units = replay_gauge(
            'omi_batch_timeliness_held_replay_units', 'Held units temporarily deferred from local replay.'
        )
        self.replay_age = replay_gauge(
            'omi_batch_timeliness_held_replay_oldest_age_seconds', 'Oldest deferred capture age at sampling.'
        )
        self.replay_observed = replay_gauge(
            'omi_batch_timeliness_held_replay_observed_at_seconds', 'Unix time of the last complete sample.'
        )
        self.replay_capped = Counter(
            'omi_batch_timeliness_held_replay_sample_capped_total',
            'Deferred replay samples over the row limit',
            registry=registry,
        )
        self.timeliness_all_time = _FreshQueueGauge(
            'omi_batch_timeliness_all_time_units',
            'Unpublished stock across all epochs and ages; exact aggregate counts by projection hold leg',
            ['leg'],
            registry=registry,
            fresh=lambda: self._timeliness_sample_visible()
            and self._timeliness_all_time_visible
            and kill_switch('BATCH_TIMELINESS_ALL_TIME_COUNTS_ENABLED', log=False),
        )
        self.timeliness_backlog = _FreshQueueGauge(
            'omi_batch_timeliness_backlog_units',
            'Pre-epoch unpublished units by leg; capped at 10000 (lower bound) with batch_timeliness_leader',
            ['leg'],
            registry=registry,
            fresh=self._timeliness_sample_visible,
        )
        self.timeliness_truncated = _FreshQueueGauge(
            'omi_batch_timeliness_scan_truncated',
            '1 when a leg\'s bounded walk or unusable clock may hide an older unpublished unit',
            ['leg'],
            registry=registry,
            fresh=self._timeliness_sample_visible,
        )
        self.timeliness_observed_at = _FreshQueueGauge(
            'omi_batch_timeliness_observed_at_seconds',
            'Last successful timeliness sample',
            registry=registry,
            fresh=self._timeliness_sample_visible,
        )
        self.timeliness_samples = Counter(
            'omi_batch_timeliness_samples_total',
            'Timeliness sample attempts by outcome',
            ['outcome'],
            registry=registry,
        )
        self._timeliness_due = 0.0
        self._timeliness_cursors = {}
        phase_gauge = partial(_FreshQueueGauge, fresh=self._worker_sample_visible)
        self.record_pending = PhaseMetrics(
            'omi_batch_record_pending',
            ['state'],
            registry=registry,
            gauge_factory=phase_gauge,
            refresh_seconds=lifecycle_refresh_seconds,
        )
        self.nojob = PhaseMetrics(
            'omi_record_seal_nojob',
            ['kind'],
            registry=registry,
            gauge_factory=phase_gauge,
            refresh_seconds=lifecycle_refresh_seconds,
        )
        self.oldest_age = _FreshQueueGauge(
            'omi_batch_pipeline_oldest_age_seconds',
            'Oldest admitted uncommitted item age',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(self._oldest_observed),
        )
        self.ready_age = _FreshQueueGauge(
            'omi_batch_pipeline_ready_age_seconds',
            'Oldest item ready for GPU capacity',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(self._oldest_observed),
        )
        self.retry_age = _FreshQueueGauge(
            'omi_batch_pipeline_retry_age_seconds',
            'Age since first compute failure; alert above 600 seconds',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(
                self._retry_observed,
                max(CAPACITY_SAMPLE_FRESH_SECONDS, self.retry_min_refresh_seconds + QUEUE_SAMPLE_FRESH_SECONDS),
            ),
        )
        self.sampler_observed_at = Gauge(
            'omi_batch_pipeline_sampler_observed_at_seconds',
            'Last successful per-instance sampler tick, independent of fleet queue-query cadence',
            ['worker_release', 'namespace'],
            registry=registry,
        )
        self.refreshed_at = _FreshQueueGauge(
            'omi_batch_pipeline_metrics_refreshed_at_seconds',
            'Last complete queue sample timestamp',
            ['worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(self._oldest_observed),
        )
        self.provider_stage_units = _FreshQueueGauge(
            'omi_batch_pipeline_provider_stage_units',
            'Provider-STT stage stock by state (provider_pending, provider_running); capped at 1e6',
            ['state', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._provider_fresh(),
        )
        self.provider_stage_oldest_age = _FreshQueueGauge(
            'omi_batch_pipeline_provider_stage_oldest_age_seconds',
            'Oldest provider-STT stage row age by state, all epochs; no paging rule reads it',
            ['state', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._provider_fresh(),
        )
        self.ready_units = _FreshQueueGauge(
            'omi_batch_pipeline_admissible_ready_units',
            'Ready admitted units excluding held, parked, unmarked legacy and unevaluated refusals',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(self._capacity_observed),
        )
        self.ready_units_capped = _FreshQueueGauge(
            'omi_batch_pipeline_admissible_ready_units_capped',
            '1 when omi_batch_pipeline_admissible_ready_units is held at the HPA saturation cap (the true count is '
            'at least that value), else 0',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(self._capacity_observed),
        )
        self.ready_units_uncapped = _FreshQueueGauge(
            'omi_batch_pipeline_admissible_ready_units_uncapped',
            'Uncapped admissible ready units, sampled by the queue leader at most every 300 s; for dashboards, '
            'not the HPA',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._uncapped_fresh(),
        )
        self.live_ready_gauges = tuple(
            _FreshQueueGauge(
                f'omi_batch_pipeline_live_ready_{suffix}',
                description,
                ['worker_release', 'namespace'],
                registry=registry,
                fresh=self._live_ready_sample_fresh,
            )
            for suffix, description in (
                ('units', 'Due admissible ready units with audio ending inside the live window'),
                ('oldest_age_seconds', 'Age since audio end of the oldest live ready unit'),
                ('unmeasured_units', 'Due admissible ready units without a usable capture clock'),
            )
        )
        self.live_ready_stale = _FreshQueueGauge(
            'omi_batch_pipeline_live_ready_stale',
            '1 when the latest live-ready sample failed or no successful sample exists; 0 after success',
            ['worker_release', 'namespace'],
            registry=registry,
            fresh=self._live_ready_fresh,
        )
        self.capacity_refreshed_at = _FreshQueueGauge(
            'omi_batch_pipeline_capacity_refreshed_at_seconds',
            'Last complete three-priority admissible capacity count',
            ['worker_release', 'namespace'],
            registry=registry,
            fresh=lambda: self._sample_fresh(self._capacity_observed),
        )
        self.owner_wait = Histogram(
            'omi_batch_pipeline_owner_wait_seconds',
            'Per-item admission to lease wait; no owner labels; relet="true" is a re-lease, not fresh wait; '
            'priority is the leased queue class (fresh|recent|deep|unknown)',
            ['relet', 'priority'],
            buckets=(1, 10, 30, 60, 300, 3600, 43200, 86400, 604800, 1209600, 2592000, 5184000),
            registry=registry,
        )
        self.leased_by_priority = Counter(
            'omi_batch_pipeline_leased_total',
            'Leases by actual service priority, including idle and promoted work',
            ['priority'],
            registry=registry,
        )
        self.scheduler_leases = Counter(
            'omi_batch_pipeline_scheduler_leases_total',
            'Lease opportunities by service; recent/deep are explicit residual service, not compute authorization',
            ['service'],
            registry=registry,
        )
        self.protected_cohort_leases = Counter(
            'omi_batch_pipeline_protected_cohort_leases_total',
            'Eligible immutable capture-end cohort at lease, through any service',
            registry=registry,
        )
        self.protected_cohort_age = Histogram(
            'omi_batch_pipeline_protected_cohort_age_seconds',
            'Immutable capture-end to lease age; not transcript delivery latency',
            buckets=(0, 60, 300, 600, 1800, 3600, 5400, 7200),
            registry=registry,
        )
        self.protected_discovery_reads = Histogram(
            'omi_batch_pipeline_protected_discovery_reads',
            'Discovery document read upper bound per cycle including transaction retries; excludes control/claim/privacy',
            ['phase'],
            buckets=(0, 1, 8, 16, 32, 64, 100, 128, 256, 384, 768, 1920),
            registry=registry,
        )
        self.events = Counter(
            'omi_batch_pipeline_events_total',
            'Worker transition receipts; jobs/s is rate of completed events',
            ['event'],
            registry=registry,
        )
        self.admission_hold_reasons = Counter(
            'omi_batch_pipeline_admission_hold_reasons_total',
            'Evaluated compute-admission hold reasons on policy defers; bounded enum, unknown folds to unknown',
            ['reason'],
            registry=registry,
        )
        self.completed_audio = Counter(
            'omi_batch_pipeline_completed_audio_seconds_total',
            'Capture audio seconds at unique fenced completion, including silence',
            ['outcome'],
            registry=registry,
        )
        self.completed_units = Counter(
            'omi_batch_rollout_completed_units_total',
            'Newly settled successful Batch compute units, including silence.',
            ['engine'],
            registry=registry,
        ).labels('python')

        self.head_not_found = Counter(
            'omi_batch_pipeline_head_not_found_total',
            'Capture head or unique ready FIFO predecessor not found',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
        )
        self.head_budget_exhausted = Counter(
            'omi_batch_pipeline_head_budget_exhausted_total',
            'Owner head lookup budget exhausted in a pull transaction',
            ['priority', 'worker_release', 'namespace'],
            registry=registry,
        )
        self.predecessor_ready_age = Histogram(
            'omi_batch_pipeline_predecessor_ready_age_seconds',
            'Capture-order head ready age at scheduler visit',
            ['priority', 'worker_release', 'namespace'],
            buckets=(1, 10, 30, 60, 120, 300, 600, 900, 3600, 86400),
            registry=registry,
        )
        self.gpu_depth_held_age = Histogram(
            'omi_batch_pipeline_gpu_depth_held_age_seconds',
            'Age source of GPU rows refused by the projection depth gate at a merge attempt',
            ['worker_release', 'namespace', 'age_source'],
            buckets=(60, 600, 3600, 10800, 21600, 43200, 86400, 259200),
            registry=registry,
        )
        self.gpu_aged_releases = Counter(
            'omi_batch_pipeline_gpu_aged_releases_total',
            'Aged GPU catch-up rows released through the projection depth gate',
            ['worker_release', 'namespace'],
            registry=registry,
        )
        self.gpu_aged_release_age = Histogram(
            'omi_batch_pipeline_gpu_aged_release_age_seconds',
            'Age of GPU catch-up rows when released through the projection depth gate',
            ['worker_release', 'namespace', 'age_source'],
            buckets=(3600, 21600, 43200, 86400, 259200, 604800),
            registry=registry,
        )
        self.head_parked = Counter(
            'omi_batch_pipeline_head_parked_total',
            'Owner queue visits parked behind an unleasable head, by bounded reason',
            ['priority', 'reason', 'worker_release', 'namespace'],
            registry=registry,
        )
        self.head_purged = Counter(
            'omi_batch_pipeline_head_purged_total',
            'Dead ready FIFO heads retired to privacy_blocked: deleted conversation, or sync-off recording (SCA-9622)',
            ['priority', 'reason', 'worker_release', 'namespace'],
            registry=registry,
        )

    def record_service(self, service: str, *, age: float | None = None) -> None:
        if service not in ('fresh', 'protected', 'recent', 'deep', 'backlog'):
            raise ValueError('static scheduler service required')
        self.scheduler_leases.labels(service).inc()
        if age is not None:
            self.protected_cohort_leases.inc()
            self.protected_cohort_age.observe(age)

    def record_discovery(self, phase: str, reads: int) -> None:
        if phase not in ('ready', 'retry'):
            raise ValueError('static discovery phase required')
        self.protected_discovery_reads.labels(phase).observe(reads)

    def record_head(self, event: str, priority: Priority, *, age: float | None = None) -> None:
        if event == 'ready_age' and age is not None:
            self.predecessor_ready_age.labels(LABELS[priority], *self.scope).observe(age)
        elif event.startswith('parked_') and event[len('parked_') :] in PARK_REASONS:
            self.head_parked.labels(LABELS[priority], event[len('parked_') :], *self.scope).inc()
        elif event.startswith('purged_') and event[len('purged_') :] in PURGE_REASONS:
            self.head_purged.labels(LABELS[priority], event[len('purged_') :], *self.scope).inc()
        elif event == 'head_not_found':
            self.head_not_found.labels(LABELS[priority], *self.scope).inc()
        elif event == 'budget_exhausted':
            self.head_budget_exhausted.labels(LABELS[priority], *self.scope).inc()
        else:
            raise ValueError('static head scheduling event required')

    def refresh(self, store: Store, now: float) -> None:
        if self.min_refresh_seconds <= 0:
            self._refresh(store, now)
            return
        # The serving loop and the /metrics handler share this object across
        # executors: reserve the interval before reading so concurrent callers
        # skip. A skipped call reads nothing and changes nothing; a failed
        # refresh releases its reservation so the next call reads again.
        due = now + self.min_refresh_seconds
        with self._refresh_lock:
            if now < self._refresh_due:
                return
            previous, self._refresh_due = self._refresh_due, due
        try:
            self._refresh(store, now)
        except BaseException:
            with self._refresh_lock:
                if self._refresh_due == due:
                    self._refresh_due = previous
            raise

    def _worker_sample_visible(self) -> bool:
        leader = self.worker_sampler_leader
        return leader is None or not lever_enabled('batch_metrics_oldest_leader') or leader.allows_advisory_work()

    def _sample_fresh(self, observed: float | None, max_age: float = CAPACITY_SAMPLE_FRESH_SECONDS) -> bool:
        return not lever_enabled('batch_metrics_oldest_leader') or (
            self._worker_sample_visible() and observed is not None and time.monotonic() - observed < max_age
        )

    def _uncapped_elected(self) -> bool:
        # The elected worker already owns capacity sampling. Checking the pump
        # lease here as well would lose the dashboard count when the leaders differ.
        if self.worker_sampler_leader is not None and lever_enabled('batch_metrics_oldest_leader'):
            return self.worker_sampler_leader.allows_advisory_work()
        leader = self.uncapped_leader
        return leader is None or leader.is_current_holder()

    def _uncapped_fresh(self) -> bool:
        # The dashboard count has a longer freshness window than the HPA count.
        observed = self._uncapped_observed
        return (
            self._worker_sample_visible()
            and observed is not None
            and time.monotonic() - observed < READY_UNCAPPED_SAMPLE_SECONDS + QUEUE_SAMPLE_FRESH_SECONDS
        )

    def _forget_queue_sample(self) -> None:
        if self.claimable is not None:
            self.claimable.release()
        # Remove only this process's labelled children. A follower never writes
        # a synthetic zero, and cannot change another process's leader sample.
        for gauge in (
            self.oldest_age,
            self.ready_age,
            self.retry_age,
            self.ready_units,
            self.ready_units_capped,
            self.ready_units_uncapped,
            self.refreshed_at,
            self.capacity_refreshed_at,
            *self.live_ready_gauges,
            self.live_ready_stale,
        ):
            gauge.clear()
        # The held gauges live in the vendor-route module: a former leader must not keep exporting
        # its last stock. Zero is a floor under max(), never a fleet claim.
        vendor_metrics.HELD_UNITS.clear()
        vendor_metrics.HELD_OLDEST_AGE.set(0)
        self._held_due = 0.0
        self._provider_observed = None
        self._retry_observed, self._retry_due = None, 0.0
        self._oldest_observed = self._capacity_observed = self._live_ready_observed = None
        self._live_ready_attempted = None
        self._uncapped_observed, self._uncapped_due = None, 0.0

    def _refresh(self, store: Store, now: float) -> None:
        elected = lever_enabled('batch_metrics_oldest_leader')
        worker_owner = True
        worker_leader = self.worker_sampler_leader
        with self._oldest_lock:
            if elected and worker_leader is not None:
                # Renew even between queue samples. Expired holders stop
                # exporting fleet gauges at scrape time, even if stalled.
                was_owner = worker_leader.allows_advisory_work()
                worker_owner = worker_leader.acquire() and worker_leader.allows_advisory_work()
                if self._oldest_due and (not was_owner or not worker_owner):
                    self._forget_queue_sample()
                    self.record_pending.reset()
                    self.nojob.reset()
                    self._oldest_due = 0.0
            if worker_owner and (not elected or now >= self._oldest_due):
                if elected and self.oldest_leader is not None and not self.oldest_leader.acquire():
                    self._forget_queue_sample()
                else:
                    self._refresh_queue(store, now)
                self._oldest_due = now + self.oldest_min_refresh_seconds
        # Timeliness has its own role shared with serving. Projection sampling
        # also keeps its existing schedule.
        if isinstance(store, FirestoreStore):
            if worker_owner:
                from database.lifecycle_metrics_queries import record_pending, nojob

                self.record_pending.refresh(now, lambda: record_pending(store.client, store.namespace, now))
                self.nojob.refresh(now, lambda: nojob(store.client, store.namespace))
            self.refresh_timeliness(store, now)
            self.refresh_projection(store, now)
        self.sampler_observed_at.labels(*self.scope).set(now)

    def _refresh_queue(self, store: Store, now: float) -> None:
        # Publish the complete scaling sample before the advisory age scans.
        self._refresh_capacity(store, now)
        observed = time.monotonic()
        samples = []
        for priority in Priority:
            pending = store.oldest(int(priority), ready_only=False)
            ready = store.oldest(int(priority), ready_only=True)
            samples.append((priority, pending, ready))
        for priority, pending, ready in samples:
            self.oldest_age.labels(LABELS[priority], *self.scope).set(age_seconds(pending, now))
            self.ready_age.labels(LABELS[priority], *self.scope).set(max(0.0, now - ready) if ready is not None else 0)
        self.refreshed_at.labels(*self.scope).set(now)
        self._oldest_observed = observed
        self._refresh_retry_age(store, now)
        self._refresh_live_ready(store, now)
        self._refresh_vendor_held(store, now)
        if self.claimable is not None:
            self.claimable.refresh(store)

    def _refresh_retry_age(self, store: Store, now: float) -> None:
        observed = time.monotonic()
        if lever_enabled('batch_metrics_oldest_leader') and now < self._retry_due:
            return
        # A failed scan can still bill reads. Keep its interval and expire the
        # previous sample on its own clock rather than borrowing queue freshness.
        self._retry_due = now + self.retry_min_refresh_seconds
        try:
            samples = [(priority, store.oldest_retry(int(priority))) for priority in Priority]
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=batch_retry_age_sample outcome=unavailable exception_type=%s', type(error).__name__
            )
            return
        for priority, retry in samples:
            self.retry_age.labels(LABELS[priority], *self.scope).set(age_seconds(retry, now))
        self._retry_observed = observed

    def _refresh_capacity(self, store: Store, now: float) -> None:
        observed = time.monotonic()
        capacity = []
        # The HPA sums the three priorities and saturates at maxReplicas; past the chart-rendered cap
        # every count yields maxReplicas (tests/unit/test_batch_ready_count_cap.py), so a count capped
        # there scales identically (SCA-6363). The sampler takes one uncapped dashboard count per
        # READY_UNCAPPED_SAMPLE_SECONDS. With no cap (unset or disabled), every sample is uncapped.
        cap = batch_ready_count_cap.hpa_cap() if batch_ready_count_cap.enabled() else None
        uncapped = cap is None or (observed >= self._uncapped_due and self._uncapped_elected())
        # Older injected stores may expose only the age contract. Their absent
        # capacity clock stays never-observed, so no adapter can fabricate zero.
        generation = self.claimable.current() if self.claimable is not None else None
        sampler = getattr(store, 'ready_for_capacity', None)
        if self.capacity_sampling and callable(sampler):
            try:
                for priority in (Priority.FRESH, Priority.RECENT, Priority.DEEP):
                    # Only the census holder needs headroom above parked stock.
                    # Reuse the existing three aggregates. The original HPA gauge
                    # stays capped below, even if this query sees more rows.
                    limit = cap
                    if not uncapped and generation is not None:
                        limit += generation.excluded(priority)
                    count = sampler(int(priority), now) if uncapped else sampler(int(priority), now, cap=limit)
                    if type(count) is not int or count < 0:
                        raise ValueError('nonnegative integer capacity count required')
                    capacity.append((priority, count))
            except Exception as error:
                # Freeze this independent scaling signal without failing an
                # otherwise successful recovery/projection request. Publish no
                # partial counts and never advance its freshness on failure.
                capacity = []
                logging.getLogger(__name__).warning(
                    'event=batch_capacity_sample outcome=unavailable exception_type=%s', type(error).__name__
                )
        if capacity:
            for priority, count in capacity:
                labels = (LABELS[priority], *self.scope)
                self.ready_units.labels(*labels).set(count if cap is None else min(count, cap))
                self.ready_units_capped.labels(*labels).set(int(cap is not None and count >= cap))
                if uncapped:
                    self.ready_units_uncapped.labels(*labels).set(count)
            self.capacity_refreshed_at.labels(*self.scope).set(now)
            self._capacity_observed = observed
            if self.claimable is not None and generation is not None:
                self.claimable.capacity = generation, observed, now, dict(capacity)
            if uncapped:
                self._uncapped_observed = observed
                self._uncapped_due = observed + READY_UNCAPPED_SAMPLE_SECONDS

    def _live_ready_fresh(self) -> bool:
        observed = self._live_ready_attempted
        return (
            self._worker_sample_visible()
            and observed is not None
            and time.monotonic() - observed < QUEUE_SAMPLE_FRESH_SECONDS
        )

    def _live_ready_sample_fresh(self) -> bool:
        return self._live_ready_observed is not None and self._live_ready_fresh()

    def _clear_live_ready_sample(self) -> None:
        # The gauge collectors hide prior children until this leader succeeds again.
        self._live_ready_observed = None
        self._live_ready_attempted = None

    def _refresh_live_ready(self, store: Store, now: float) -> None:
        primary = getattr(store, 'primary', store)
        if not self.capacity_sampling or not isinstance(primary, FirestoreStore):
            return
        if self.worker_sampler_leader is not None and lever_enabled('batch_metrics_oldest_leader'):
            can_sample = self.worker_sampler_leader.allows_advisory_work()
        else:
            can_sample = self.live_ready_leader is not None and self.live_ready_leader.is_current_holder()
        if not can_sample:
            self._clear_live_ready_sample()
            return
        self._live_ready_attempted = time.monotonic()
        try:
            sample = sample_live_ready(primary.client, primary.namespace, now)
        except Exception as error:
            self._live_ready_attempted = time.monotonic()
            self.live_ready_stale.labels(*self.scope).set(1)
            # Identify the failing read without logging provider messages or job data.
            frames = traceback.walk_tb(error.__traceback__)
            sampler_line = next(
                (line for frame, line in frames if frame.f_code.co_name == 'sample_live_ready'),
                0,
            )
            logging.getLogger(__name__).warning(
                'event=batch_live_ready_sample outcome=unavailable exception_type=%s sampler_line=%d',
                type(error).__name__,
                sampler_line,
            )
            return
        for gauge, value in zip(
            self.live_ready_gauges, (sample.units, sample.oldest_age_seconds, sample.unmeasured_units)
        ):
            gauge.labels(*self.scope).set(value)
        self._live_ready_observed = self._live_ready_attempted = time.monotonic()
        self.live_ready_stale.labels(*self.scope).set(0)

    def _refresh_vendor_held(self, store: Store, now: float) -> None:
        """Feed ``vendor_route_metrics.held_units``, which had no producer: the gauges read 0 over a real stock.

        Runs on the elected queue sampler. The lifecycle cadence also gates provider-stage reads.
        A failed read keeps the last values; it never publishes a synthetic zero.
        """
        if not isinstance(store, FirestoreStore) or now < self._held_due:
            return
        self._held_due = now + self.lifecycle_refresh_seconds
        from database.lifecycle_metrics_queries import vendor_held

        try:
            counts, age, truncated = vendor_held(store.client, store.namespace, now)
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=batch_vendor_held_sample outcome=unavailable exception_type=%s', type(error).__name__
            )
        else:
            vendor_metrics.held_units(counts, age)
            if truncated:
                # Counts at the cap are lower bounds; the frozen held collectors carry no truncation label.
                logging.getLogger(__name__).warning('event=batch_vendor_held_sample outcome=truncated')
        # Independent of the held sample: provider_pending has no other stock signal.
        from database.lifecycle_metrics_queries import provider_stage

        try:
            stage = provider_stage(store.client, store.namespace, now)
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=batch_provider_stage_sample outcome=unavailable exception_type=%s', type(error).__name__
            )
            return
        for state, (count, oldest_age) in stage.items():
            self.provider_stage_units.labels(state, *self.scope).set(count)
            self.provider_stage_oldest_age.labels(state, *self.scope).set(oldest_age)
        self._provider_observed = time.monotonic()

    def _provider_fresh(self) -> bool:
        # Allow the existing freshness grace, including when the worker lifecycle interval is longer.
        observed = self._provider_observed
        return (
            self._worker_sample_visible()
            and observed is not None
            and time.monotonic() - observed
            < max(2 * DEFAULT_REFRESH_SECONDS, self.lifecycle_refresh_seconds) + QUEUE_SAMPLE_FRESH_SECONDS
        )

    def _timeliness_sample_visible(self) -> bool:
        # A stalled replica must not combine its old breach with another
        # replica's fresh timestamp in max-based alerts. Expire at collection
        # in every election mode, including rollback to per-instance sampling.
        return self._timeliness_visible and time.monotonic() < self._timeliness_expires

    def refresh_timeliness(self, store: FirestoreStore, now: float) -> None:
        """One fleet sample per interval; errors preserve the last successful timestamp."""
        with self._timeliness_lock:
            self._refresh_timeliness(store, now)

    def _refresh_timeliness(self, store: FirestoreStore, now: float) -> None:
        if now < self._timeliness_due:
            return
        interval = timeliness_interval_seconds()
        self._timeliness_due = now + interval
        if not batch_timeliness_alarm_enabled():
            record_wal_metrics.deactivate()
            self.timeliness_samples.labels('disabled').inc()
            return
        elected = lever_enabled('batch_timeliness_leader')
        lease_seconds = interval + TIMELINESS_LEASE_GRACE_SECONDS
        sample_expires = time.monotonic() + lease_seconds
        if elected:
            if self.timeliness_leader is None:
                # Lazy and shared by both planes, using the data namespace, not
                # pod/release identity. No import-time or disabled-path IO.
                self.timeliness_leader = LeaderLease(store, TIMELINESS_METRICS, ttl_seconds=lease_seconds)
            self.timeliness_leader.ttl_seconds = lease_seconds
            if not self.timeliness_leader.acquire():
                # Retry through the incumbent's refresh grace without waiting
                # another full sample interval after it stops. Followers do
                # at most one lease check per minute and never sample on loss.
                self._timeliness_due = now + min(interval, TIMELINESS_LEASE_GRACE_SECONDS)
                self._timeliness_visible = False
                record_wal_metrics.deactivate()
                return
        if elected:
            record_wal_metrics.refresh(store, now, expires_at=sample_expires)
        else:
            record_wal_metrics.deactivate()
        # Companion counts need leader mode and this replica's lease, so a fleet
        # never runs them on every replica. Election off means no companion counts.
        all_time_counts = elected and kill_switch('BATCH_TIMELINESS_ALL_TIME_COUNTS_ENABLED', log=False)
        try:
            sample = timeliness_sample(
                store.client,
                store.namespace,
                timeliness_epoch(),
                now,
                SLA_SECONDS,
                terminal_empty_processed=TERMINAL_EMPTY_IS_PROCESSED,
                walk_cursors=self._timeliness_cursors if elected else None,
            )
        except Exception as error:
            self.timeliness_samples.labels('error').inc()
            logging.getLogger(__name__).warning(
                'event=batch_timeliness_sample outcome=unavailable exception_type=%s', type(error).__name__
            )
            return
        self.staged_input_clock_invalid.inc(sample.get('staged_input_clock_invalid', 0))
        self.drain_age.set(age_seconds(sample['drain_oldest'], now))
        for leg, started in sample['held_oldest'].items():
            self.held_age.labels(leg).set(age_seconds(started, now))
        for leg, started in sample['new_oldest'].items():
            self.timeliness_age.labels(leg).set(max(0.0, now - started) if started is not None else 0)
        for leg, units in sample['new_over_sla'].items():
            self.timeliness_over_sla.labels(leg).set(units)
        for leg, units in sample['backlog'].items():
            self.timeliness_backlog.labels(leg).set(units)
        for leg, truncated in sample['truncated'].items():
            self.timeliness_truncated.labels(leg).set(1 if truncated else 0)
        self.timeliness_observed_at.set(now)
        # Only a successful sample extends visibility, including with election
        # disabled. A lease renewal/fail-open result alone cannot revive debt.
        self._timeliness_expires = sample_expires
        self._timeliness_visible = True
        self.timeliness_samples.labels('ok').inc()
        if elected and now >= self._allowance_due:
            self._allowance_due = now + 3600
            try:
                self.allowance_held.set(allowance_held_count(store.client, store.namespace))
                self._allowance_expires = time.monotonic() + 3600 + interval
            except Exception as error:
                self._allowance_expires = 0.0
                self._allowance_due = now + 300
                logging.getLogger(__name__).warning(
                    'event=batch_allowance_count outcome=unavailable exception_type=%s', type(error).__name__
                )
        if elected and now >= self._replay_due:
            self._refresh_deferred_replay(store, now, interval)
        # Companion counts run only after the epoch gauges above are published,
        # so a slow or failed COUNT can never delay or stale the epoch series.
        if all_time_counts:
            self._refresh_all_time(store)
        else:
            self._timeliness_all_time_visible = False

    def _refresh_deferred_replay(self, store: FirestoreStore, now: float, interval: float) -> None:
        self._replay_due = now + 3600
        self._replay_expires = 0.0
        try:
            sample = held_replay_sample(store.client, store.namespace, now)
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=held_replay_sample outcome=unavailable exception_type=%s', type(error).__name__
            )
            return
        if sample is None:
            self.replay_capped.inc()
            return
        count, oldest = sample
        self.replay_units.set(count)
        self.replay_age.set(oldest)
        self.replay_observed.set(now)
        self._replay_expires = time.monotonic() + 3600 + interval

    def _refresh_all_time(self, store: FirestoreStore) -> None:
        try:
            counts = timeliness_all_time_counts(store.client, store.namespace)
        except Exception as error:
            logging.getLogger(__name__).warning(
                'event=batch_timeliness_all_time_sample outcome=unavailable exception_type=%s', type(error).__name__
            )
            counts = {}
        # A failed leg must disappear, including a value from the previous refresh;
        # it cannot become a fake zero or stay stale.
        self.timeliness_all_time.clear()
        for leg, units in counts.items():
            self.timeliness_all_time.labels(leg).set(units)
        self._timeliness_all_time_visible = bool(counts)

    def refresh_projection(self, store: FirestoreStore, now: float) -> None:
        # Reuses the indexed discovery shape, one row, including durable holds.
        # A failed query/read leaves freshness unchanged; never exports false zero.
        ids, _ = store.projection_page(limit=1, states=PROJECTION_OBLIGATION_STATES)
        age = 0.0
        if ids:
            row = store.client.collection(f'{store.namespace}_results').document(ids[0]).get().to_dict()
            if row is None:  # concurrent privacy erase; retry next supervised tick
                return
            age = max(0.0, now - row['committed_at'])
        self.projection_age.set(age)
        self.projection_observed_at.set(now)

    def record(
        self,
        event: str,
        *,
        wait_seconds: float | None = None,
        relet: bool = False,
        reason: str | None = None,
        priority: str | None = None,
    ) -> None:
        if event not in {
            'leased',
            'completed',
            'retry',
            'requeued',
            'allowance_parked',
            'lease_expired',
            'dead',
            'committed',
            'quarantined',
            'recovery_held',
            'admission_policy_deferred',
            'admission_unevaluated_deferred',
        }:
            raise ValueError('metric event must be a static worker transition')
        self.events.labels(event).inc()
        if event == 'leased' and wait_seconds is not None:
            queue_class = priority if priority in _OWNER_WAIT_PRIORITIES else 'unknown'
            self.leased_by_priority.labels(queue_class).inc()
            self.owner_wait.labels('true' if relet else 'false', queue_class).observe(max(0.0, wait_seconds))
        if event == 'admission_policy_deferred' and reason:
            self.admission_hold_reasons.labels(
                reason=reason_label(ReasonFamily.ADMISSION_HOLD, reason, AdmissionHoldReason)
            ).inc()

    def record_completed_audio(self, outcome: str, seconds: float) -> None:
        if outcome not in WORK_OUTCOMES:
            raise ValueError('invalid completion outcome')
        if outcome in {'success', 'silence', 'no_recoverable_speech'}:
            self.completed_units.inc()
        self.completed_audio.labels(outcome).inc(seconds)
