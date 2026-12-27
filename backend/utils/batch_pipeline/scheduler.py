"""Fenced, duration-fair pull scheduling over durable transactional documents."""

import hashlib
from dataclasses import dataclass
import math
from config import batch_pipeline_ambient as ambient, batch_idle_backlog

import logging
import random
from threading import Lock
import uuid
from time import monotonic, time as wall_time

from database.batch_pipeline_staging import (
    result_attach_retirement_enabled,
    retire_attached_result,
    run_result_attach,
)
from database.batch_engine_pin import require_python_admission
from utils.observability.deleted_time import Site
from utils.observability.queue_flow import record_queue_rows
from database.batch_pipeline_store import Store, Transaction, pull_operation
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_recovery_fence import RecoveryFence, RetainedCapture, check_record_retention
from database.firestore_transaction_retry import FirestoreContentionExhausted
from config.batch_pipeline import (
    FRESH_CAPTURE_LAG_SECONDS,
    SCHEDULER_SHARDS,
    control_candidate_fanout,
    fresh_gpu_priority_enabled,
    pull_busy_borrow_enabled,
    pull_multi_lease_enabled,
    scheduler_control_key,
    shard_spread_enabled,
    skip_unchanged_control_write_enabled,
)
from config.deleted_time import HOLD_SECONDS, DeletedTimeUnreadable
from config.record_latency import recent_record_end
from config.policy import resolve_batch_policy
from config.batch_pipeline_packing import sample_rate as packing_sample_rate
from config import batch_pipeline_protected_share as protected_share
from config.stt_cap_dispatch import offline_admission_enabled as cap_dispatch_enabled
from database.batch_pipeline_policy import stage_in_transaction, record_policy_observations, check_unit_privacy
from utils.batch_pipeline.correctness_metrics import record as record_correctness
from utils.batch_pipeline.contracts import LeasedWork, Priority, WorkItem, WorkResult, PoolCapacity, attach_held_vad
from utils.batch_pipeline.queue_transaction import (
    PullTransaction as _OwnWrites,
    job_privacy_conversation_ids,
    probe_queue_head,
    unlink_ready_in_transaction as unlink_ready_in_transaction,
)
from utils.batch_pipeline.capacity import within_unit_ceiling
from utils.batch_pipeline import deleted_head
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.packing_counterfactual import job_observation, sampled as packing_sampled
from utils.batch_pipeline.control import activate, consume_frontier_hint, field, migrate_legacy, read_control
from utils.batch_pipeline.errors import error_site_field, validate_worker_failure
from utils.batch_pipeline.held_terminal import refused_for_good
from utils.batch_pipeline.input_retention import sync_input_age_deleted
from utils.batch_pipeline.retry_policy import quarantine_job, expire_lease, observe_recovery
from config.backlog_state_machine import MAX_HELD_REDRIVES, held_redrive_budget_enabled, held_redrive_counter_enabled
from database import batch_pipeline_allowance_hold as allowance_hold, deleted_time
from database.batch_pipeline_legacy_period import legacy_period, stamped_period
from database.batch_pipeline_recovery_discovery import RecoveryCaller, RecoveryQuery
from database.guarded_scan import GuardedScan

QUANTUM_SECONDS = 30.0
LEASE_SECONDS = 120.0
RETRY_BACKOFF_CAP_SECONDS = 600
MAX_ACTIVE_OWNERS = 1024
MAX_VISITS = 128
# Offer one unreserved turn after a maximum-size batch of FRESH leases.
FRESH_BURST = 32
# The walk visits another queue only below this many buffered writes (flush
# refuses 450); a stop commits the rotations so far and the next pull resumes.
PULL_WRITE_HEADROOM = 300
BACKLOG_PULL_LIMIT = 8
HEAD_OWNER_BUDGET = 64
CONTENTION_BACKOFF_CAP_SECONDS = 30.0
# Recovery scans (SCA-7909): a due row whose recovery raises or is refused never blocks the rows behind
# it. Retry rows are paged past and resumed after on the next pass; lease discovery is a bounded hint
# list, so its rows are guarded one by one.
RETRY_RECOVERY_SCAN = GuardedScan('batch_retry_recovery', page_size=100, max_pages=2)
LEASE_RECOVERY_SCAN = GuardedScan('batch_lease_recovery', page_size=100, max_pages=1)
PULL_CLAIM_SECONDS = 30.0
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RedriveResult:
    """Updated job staged by a successful re-drive and its post-commit signal."""

    job: dict
    spent: bool = False


def _admission_retry_delay(value: object, streak: int) -> float:
    minimum = min(300, 30 * 2 ** (streak - 1))
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return minimum
    if isinstance(value, float) and not math.isfinite(value):
        return minimum
    return max(minimum, min(86400, value))


def owner_key(owner_id: str) -> str:
    return hashlib.sha256(owner_id.encode()).hexdigest()


def idle_deep_enabled() -> bool:
    return ambient.idle_only() and fresh_gpu_priority_enabled()


def _keep_fresh(job: dict) -> bool:
    return job.get('fresh_capture') is True and job['priority'] == Priority.FRESH and fresh_gpu_priority_enabled()


def _recent_admitted_record(job: dict) -> bool:
    # A recording that ended recently was admitted on time even when its capture is old.
    enqueued_at = job.get('enqueued_at')
    if isinstance(enqueued_at, bool) or not isinstance(enqueued_at, (int, float)):
        return False
    return recent_record_end(job.get('record_finished_at'), enqueued_at)


def _append(tx: Transaction, control: dict, job: dict, *, admitting: bool = False) -> None:
    if (
        not _recent_admitted_record(job)
        and not job.get('idle_backlog')
        and ambient.late(job)
        and fresh_gpu_priority_enabled()
    ):
        if job['priority'] != Priority.DEEP:
            job.setdefault('admitted_priority', job['priority'])
            job['priority'] = int(Priority.DEEP)
    elif not admitting and job.get('admitted_priority', 0) > job['priority']:
        # A genuine fresh promotion survives retries, holds and restarts.
        # Other promotions still cover only the first wait.
        if not _keep_fresh(job):
            job['priority'] = job['admitted_priority']
    queue_key = f"{job['priority']}_{job['owner_key']}"
    queue = tx.get('queues', queue_key) or {'head': '', 'tail': '', 'deficit': 0.0, 'continuing': False}
    ring = control['rings'][str(job['priority'])]
    tail = None
    if not queue['head']:
        if len(ring) >= MAX_ACTIVE_OWNERS:
            raise RuntimeError('active owner capacity exceeded; admission must retry')
        if queue_key not in ring:
            ring.append(queue_key)
        queue['head'] = job['segment_id']
        queue['deficit'] = 0.0
        queue['continuing'] = False
    else:
        tail = tx.get('jobs', queue['tail'])
        tail['next'] = job['segment_id']
    queue['tail'] = job['segment_id']
    job['next'] = ''
    control_key = scheduler_control_key(job['owner_key'])
    activate(tx, control, job['priority'], job['available_at'], control_key)
    # An owner already in the ring, on an active shard with no pull backoff to clear, leaves
    # the shard identical; rewriting it only conflicts with every pull and admission on it.
    write_control = not skip_unchanged_control_write_enabled() or control != tx.get('control', control_key)
    # Finish queue/frontier/control reads before staging the first write.
    if tail is not None:
        tx.put('jobs', tail['segment_id'], tail)
    tx.put('queues', queue_key, queue)
    if write_control:
        tx.put('control', control_key, control)


def _pool_allows(job: dict, max_seconds: float) -> bool:
    return within_unit_ceiling(job['duration_seconds'], max_seconds)


def _prefer_merge_head(
    tx: Transaction,
    queue: dict,
    job: dict,
    budget: list[int],
    observations: list,
    *,
    now: float,
    max_seconds: float,
    candidates=None,
) -> dict:
    """Promote an indexed capture head with O(1) queries, independent of FIFO depth.

    The budget bounds owners visited, not positions within an owner's backlog.
    An ordinary FIFO remains valid with head priority disabled. Compute can run
    concurrently for an owner; OrderedMerge alone enforces pending predecessors.
    """
    if budget[0] <= 0:
        observations.append(('budget_exhausted', None))
        return job
    budget[0] -= 1
    head = tx.first_pending(job['owner_key'])
    if not head:
        observations.append(('head_not_found', None))
        return job
    if head['state'] == 'ready':
        observations.append(('ready_age', max(0.0, now - head['available_at'])))
    if (
        head['segment_id'] == job['segment_id']
        or head['state'] != 'ready'
        or head['priority'] != job['priority']
        or not _pool_allows(head, max_seconds)
    ):
        return job
    previous = tx.ready_predecessor(job['owner_key'], job['priority'], head['segment_id'])
    if not previous or previous.get('state') != 'ready' or previous.get('next') != head['segment_id']:
        observations.append(('head_not_found', None))
        return job
    try:
        for linked in (previous, head):
            tx.check_privacy(linked['owner_id'], job_privacy_conversation_ids(linked), linked.get('privacy_generation'))
        if not stage_in_transaction(
            tx, head, 'scheduler', observations=observations, candidates=candidates
        ).head_priority:
            return job
    except BatchPrivacyBlocked:
        return job
    previous['next'] = head['next']
    tx.put('jobs', previous['segment_id'], previous)
    if queue['tail'] == head['segment_id']:
        queue['tail'] = previous['segment_id']
    head['next'] = queue['head']
    queue['head'] = head['segment_id']
    tx.put('jobs', head['segment_id'], head)
    return head


def stage_ready_lease(tx: Transaction, queue_key: str, queue: dict, job: dict, now: float) -> str:
    """Buffer the ready-to-leased transition after the caller selects and checks the job."""
    token = uuid.uuid4().hex
    if (
        (job.get('projection_binding') or {}).get('native_record')
        and job['attempt'] == 0
        and not job.get('admission_refusals')
    ):
        job.setdefault('record_first_leased_at', wall_time())
    job.update(
        state='leased',
        token=token,
        attempt=job['attempt'] + 1,
        lease_until=now + LEASE_SECONDS,
    )
    if not job.get('requires_compute_admission') and not cap_dispatch_enabled(job['owner_id'], 'batch'):
        # The pump dispatches this lease without admission, so it
        # is a real commitment: a parked hold must not hide it.
        job.pop('last_policy_hold', None)
    tx.put('queues', queue_key, queue)
    tx.put('jobs', job['segment_id'], job)
    return token


def owns_lease(job: dict, token: str, now: float) -> bool:
    return job.get('state') == 'leased' and job.get('token') == token and job['lease_until'] > now


def _prefer_protected(tx, queue, job, budget, now, max_seconds):
    """One indexed page per owner visit, sharing the original FIFO and DRR credit.

    Old workers see a valid ordinary queue at every commit. A failed splice
    changes no links. The cursor can skip held/invalid/future-due candidates
    without an unbounded walk or a new priority value that old readers ignore.
    """
    if budget[0] <= 0:
        return None
    budget[0] -= 1
    page = tx.protected_ready(job['owner_key'], job['priority'], now, after=queue.get('protected_after'))
    budget[1] += max(1, len(page))  # Firestore charges at least one read for an empty query.
    queue['protected_after'] = None
    for candidate in page:
        queue['protected_after'] = [candidate['capture_at'], candidate['segment_id']]
        if not protected_share.eligible(candidate, now) or not _pool_allows(candidate, max_seconds):
            continue
        try:
            check_unit_privacy(tx, candidate)
        except BatchPrivacyBlocked:
            continue
        if candidate['segment_id'] == job['segment_id']:
            return candidate
        previous = tx.ready_predecessor(job['owner_key'], job['priority'], candidate['segment_id'])
        budget[1] += 2  # LIMIT 2; ambiguous predecessors fail closed.
        if not previous or previous.get('state') != 'ready' or previous.get('next') != candidate['segment_id']:
            continue
        try:
            check_unit_privacy(tx, previous)
        except BatchPrivacyBlocked:
            continue
        previous['next'] = candidate['next']
        if queue['tail'] == candidate['segment_id']:
            queue['tail'] = previous['segment_id']
        candidate['next'] = queue['head']
        queue['head'] = candidate['segment_id']
        tx.put('jobs', previous['segment_id'], previous)
        tx.put('jobs', candidate['segment_id'], candidate)
        return candidate
    return None


def _defer(job: dict, now: float, reason: str) -> None:
    job.update(
        state='retry',
        available_at=now + min(RETRY_BACKOFF_CAP_SECONDS, 5 * 2 ** min(7, max(0, job['attempt'] - 1))),
        retry_started_at=job.get('retry_started_at', now),
        token='',
        lease_until=0.0,
        # Only bounded machine reason codes belong here, never provider errors/text.
        failure=reason,
    )


def stored_identity(job: dict) -> dict:
    """The job as admitted: a demoted or promoted row compares against its admission priority."""
    if 'admitted_priority' not in job:
        return job
    return {**job, 'priority': job['admitted_priority']}


def requeue_due_retry(tx: Transaction, job: dict, now: float, *, priority: int | None = None) -> str | None:
    """A due retry row rejoins DRR, or parks if its latest decision is an allowance hold.

    ``priority`` may only lower the service class; the admission priority stays the row's identity."""
    if job.get('state') != 'retry' or job['available_at'] > now:
        return None
    if allowance_hold.enabled() and allowance_hold.park(tx, job, now):
        return 'allowance_parked'
    if priority is not None and int(priority) > job['priority'] and not _keep_fresh(job):
        job.setdefault('admitted_priority', job['priority'])
        job['priority'] = int(priority)
    control = read_control(tx, scheduler_control_key(job['owner_key']))
    job['state'] = 'ready'
    _append(tx, control, job)
    tx.put('jobs', job['segment_id'], job)
    return 'requeued'


def _has_deleted_time(job: dict) -> bool:
    """From memory. A shadow job publishes nothing."""
    try:
        return not job.get('shadow') and bool(deleted_time.account(job['owner_id']).spans)
    except DeletedTimeUnreadable:
        return False


class Scheduler:
    def __init__(
        self,
        store: Store,
        *,
        metrics: QueueMetrics | None = None,
        worker_id: str = '',
        recovery_caller: RecoveryCaller = RecoveryCaller.UNKNOWN,
    ):
        self.store = store
        self.recovery_caller = recovery_caller
        self.metrics = metrics
        # The shared-live GPU pull is retired; the dedicated batch pool is the
        # only queue this scheduler serves.
        self.pool = 'batch'
        self.worker_id = worker_id or uuid.uuid4().hex
        self._contention_failures = 0
        self._contention_backoff_until = 0.0
        self._contention_generation = 0
        self._contention_lock = Lock()
        self._share_lock = Lock()
        self._fresh_leases = 0
        self._share_turn = 0
        self._residual_turn = 0
        self._protected_priority_turn = 0
        self._protected_retry_after = None

    def enqueue(self, item: WorkItem, now: float) -> bool:
        return self.store.run(lambda tx: self.enqueue_in_transaction(tx, item, now))

    @staticmethod
    def enqueue_in_transaction(
        tx: Transaction,
        item: WorkItem,
        now: float,
        *,
        policy=None,
        park_allowance: bool = False,
        service_priority=None,
        reserved_recording: bool = False,
        recording_end: float | None = None,
        deliberate_finish: bool = False,
        silence_result: WorkResult | None = None,
    ) -> bool:
        if item.priority == Priority.BACKLOG or service_priority == Priority.BACKLOG:
            raise ValueError('only held audio may enter the idle backlog')
        if silence_result is not None and (
            item.requires_compute_admission
            or silence_result.segment_id != item.segment_id
            or silence_result.outcome != 'silence'
        ):
            raise ValueError('intake result must be a fenced zero-compute silence result')
        if getattr(item, 'source_alias_of', None):
            raise ValueError('source aliases cannot enter paid queues')
        if item.shadow:
            raise ValueError('shadow jobs may only use idle offers')
        previous = tx.get('jobs', item.segment_id)
        # Live jobs are never shadow; keep their documents free of the field.
        immutable = {key: value for key, value in item.to_dict().items() if key != 'shadow'}
        immutable['priority'] = int(item.priority)
        if previous.get('state') == 'record_pending' and (
            previous.get('owner_id') != item.owner_id
            or previous.get('conversation_id') != item.conversation_id
            or previous.get('privacy_generation') != item.privacy_generation
        ):
            raise ValueError('pending recording owner cannot change')
        if previous and previous.get('state') != 'record_pending':
            stored = stored_identity(previous)
            if any(
                stored.get(key, {'unit_kind': 'conversation', 'requires_compute_admission': False}.get(key)) != value
                for key, value in immutable.items()
                if not (key == 'privacy_generation' and value is None)
            ):
                raise ValueError('segment ID reused with different immutable work')
            return False
        policy = policy or resolve_batch_policy(item.owner_id)
        key = owner_key(item.owner_id)
        owner = tx.get('owners', key)
        require_python_admission(owner, reserved_recording=reserved_recording)
        watermark = owner.get('watermark')
        job = {
            # Unstamped work keeps the legacy document shape; readers default to None.
            **{key: value for key, value in immutable.items() if key != 'timing_store' or value is not None},
            'policy': policy.to_dict(),
            'policy_source': 'admission',
            'protocol_version': 1,
            'owner_key': key,
            'enqueued_at': now,
            'state': 'ready',
            # Capacity may follow a newly admitted first attempt. This is not
            # paid permission: per-lease admission replaces it with allowed or
            # held, or removes it on an unevaluated refusal (also on old workers).
            'compute_decision': {'outcome': 'unattempted'},
            'attempt': 0,
            'token': '',
            'lease_until': 0.0,
            'available_at': now,
            'merge_pending': True,
            'late_capture': bool(
                watermark and (item.capture_at, item.segment_id) <= (watermark['capture_at'], watermark['segment_id'])
            ),
            # Merge class only: fresh rows commit ahead of the owner's catch-up backlog.
            'fresh_capture': now - item.capture_at - item.duration_seconds <= FRESH_CAPTURE_LAG_SECONDS,
        }
        if recording_end is not None:
            job['record_finished_at'] = recording_end
        if deliberate_finish:
            job['deliberate_finish'] = True
        sync_input_age_deleted(job)
        if silence_result is not None:
            job.update(state='result_ready', result=silence_result.to_dict(), ready_at=now)
            job.pop('compute_decision')
            job['intake_vad_speech_seconds'] = 0.0
            tx.put('jobs', item.segment_id, job)
        elif not (
            park_allowance
            and not previous
            and item.requires_compute_admission
            and policy.stt_route == 'parakeet'
            and policy.provider_reason != 'byok'
            and allowance_hold.park(tx, job, now, at_intake=True)
        ):
            if service_priority is not None and int(service_priority) < int(item.priority):
                # Served ahead of its class; identity, spending and enrichment keep the admitted one.
                job.update(admitted_priority=int(item.priority), priority=int(service_priority))
            control = read_control(tx, scheduler_control_key(key))
            _append(tx, control, job, admitting=True)
            tx.put('jobs', item.segment_id, job)
        # Admission and merge serialize through this fence even for different classes.
        owner['revision'] = owner.get('revision', 0) + 1
        tx.put('owners', key, owner)
        return True

    def pull(
        self,
        now: float,
        limit: int = 1,
        *,
        capacity: PoolCapacity | None = None,
        borrow_when_fresh_busy: bool = False,
    ) -> list[LeasedWork]:
        if not 1 <= limit <= 32:
            raise ValueError('pull limit must be in [1, 32]')
        with self._contention_lock:
            if self._contention_backoff_until > monotonic():
                return []
            contention_generation = self._contention_generation
        # No snapshot is the dedicated-batch worker contract only.
        allow_backfill, max_seconds, backfill_budget = True, 7200.0, limit
        if capacity is not None:
            slots, allow_backfill, max_seconds = capacity.limits(now)
            limit = min(limit, slots)
            backfill_budget = max(0, slots - capacity.reserved_fresh_slots)
        result = []
        contention_deferred = False
        # One shard transaction may lease several units from the ring it has
        # already read; the kill switch restores one lease per transaction.
        multi = pull_multi_lease_enabled()
        borrow = borrow_when_fresh_busy and pull_busy_borrow_enabled()
        # Protected share can put a day-old DEEP row ahead of RECENT work.
        # In idle-only mode both foreground classes must clear first.
        idle_deep = idle_deep_enabled()
        protected = not idle_deep and protected_share.enabled()
        bound_fresh = idle_deep or protected
        discovery_budget = [protected_share.READY_OWNER_BUDGET, 0, protected_share.READY_OWNER_BUDGET]
        service_plan = {}
        can_offer = bound_fresh and allow_backfill
        while len(result) < limit:
            remaining = limit - len(result) if multi else 1
            # Claim the turn once across concurrent pump lanes. A miss returns
            # the slot to FRESH immediately. Skipping FRESH cannot prove
            # idleness, so neither idle DEEP nor BACKLOG may take the turn.
            fresh_limit = remaining
            if can_offer and backfill_budget > 0:
                with self._share_lock:
                    fresh_limit = min(remaining, FRESH_BURST - self._fresh_leases)
                    if not fresh_limit:
                        self._fresh_leases = 0
                        can_offer = False  # At most one extra probe per pull, even on a miss.
            backfill_turn = fresh_limit == 0
            try:
                leases = self._pull_one(
                    now,
                    allow_backfill=allow_backfill and backfill_budget > 0,
                    max_seconds=max_seconds,
                    max_fresh=fresh_limit,
                    max_backfill=1 if backfill_turn else min(remaining, backfill_budget),
                    borrow_when_fresh_busy=borrow,
                    protected=protected,
                    discovery_budget=discovery_budget,
                    service_plan={} if backfill_turn else service_plan,
                    backlog_ok=not backfill_turn and not result and batch_idle_backlog.enabled(),
                    deep_idle=idle_deep,
                    deep_ok=not backfill_turn and (not result or result[0].item.priority == Priority.DEEP),
                    service_slots=1 if backfill_turn else min(backfill_budget, limit - len(result)),
                )
            except Exception as error:
                if isinstance(error, FirestoreContentionExhausted):
                    with self._contention_lock:
                        self._contention_failures += 1
                        maximum = min(
                            CONTENTION_BACKOFF_CAP_SECONDS,
                            2.0 ** min(self._contention_failures - 1, 5),
                        )
                        delay = maximum * (0.5 + 0.5 * random.random())
                        failed_at = monotonic()
                        self._contention_backoff_until = max(
                            self._contention_backoff_until,
                            failed_at + delay,
                        )
                        retry_after_ms = round((self._contention_backoff_until - failed_at) * 1000)
                        self._contention_generation += 1
                        contention_failures = self._contention_failures
                    contention_deferred = True
                    logger.error(
                        'event=batch_pull outcome=backoff failures=%d retry_after_ms=%d%s',
                        contention_failures,
                        retry_after_ms,
                        error_site_field(error),
                    )
                    break
                if not result:
                    raise
                # Each earlier lease is its own committed transaction. Raising
                # would strand them leased until LEASE_SECONDS expiry and
                # charge a retry; hand them to the caller instead.
                logger.error(
                    'event=batch_pull outcome=partial leased=%d exception_type=%s%s',
                    len(result),
                    type(error).__name__,
                    error_site_field(error),
                )
                break
            if not leases:
                if backfill_turn:
                    continue
                break
            result.extend(leases)
            if bound_fresh:
                with self._share_lock:
                    if leases[0].item.priority == Priority.FRESH:
                        self._fresh_leases = min(FRESH_BURST, self._fresh_leases + len(leases))
                    else:
                        self._fresh_leases = 0
            if leases[0].item.priority == Priority.BACKLOG:
                break
            backfill_budget -= sum(lease.item.priority != Priority.FRESH for lease in leases)
        if not contention_deferred:
            with self._contention_lock:
                if self._contention_generation == contention_generation:
                    self._contention_failures = 0
                    self._contention_backoff_until = 0.0
        if protected and self.metrics:
            try:
                self.metrics.record_discovery('ready', discovery_budget[1])
            except Exception:
                pass
        return result

    def _service_phases(self, protected, plan, slots):
        # Allocate quotas lazily, only when a non-fresh opportunity exists.
        # Batch within a quota to avoid one transaction per residual lease.
        yield Priority.FRESH, False
        if not protected:
            yield Priority.RECENT, False
            yield Priority.DEEP, False
            return
        if not plan:
            with self._share_lock:
                percent = protected_share.share_percent()
                quota = {'protected': 0, Priority.RECENT: 0, Priority.DEEP: 0}
                residual = (Priority.RECENT, Priority.DEEP)
                if self._residual_turn % 2:
                    residual = tuple(reversed(residual))
                for _ in range(slots):
                    if (self._share_turn * percent) % 100 < percent:
                        quota['protected'] += 1
                    else:
                        quota[(Priority.RECENT, Priority.DEEP)[self._residual_turn % 2]] += 1
                        self._residual_turn += 1
                    self._share_turn += 1
                urgent = (Priority.RECENT, Priority.DEEP)
                if self._protected_priority_turn % 2:
                    urgent = tuple(reversed(urgent))
                self._protected_priority_turn += bool(quota['protected'])
                plan.update(quota=quota, urgent=urgent, residual=residual)
        quota = plan['quota']
        if quota['protected']:
            for priority in plan['urgent']:
                yield priority, True
            # Neither protected priority supplied a lease (or discovery hit
            # its budget). Lend unused opportunities, never spend them on holds.
            with self._share_lock:
                for _ in range(quota['protected']):
                    quota[(Priority.RECENT, Priority.DEEP)[self._residual_turn % 2]] += 1
                    self._residual_turn += 1
            quota['protected'] = 0
        for priority in (*plan['residual'], plan['residual'][0]):
            if not quota[priority]:
                continue
            yield priority, False
            # Empty residual classes lend to the other one. Revisit the first
            # preference once if the second proved empty after it was served.
            other = Priority.DEEP if priority == Priority.RECENT else Priority.RECENT
            quota[other] += quota[priority]
            quota[priority] = 0

    def _pull_one(
        self,
        now: float,
        *,
        allow_backfill: bool,
        max_seconds: float,
        max_fresh: int = 1,
        max_backfill: int = 1,
        borrow_when_fresh_busy: bool = False,
        protected: bool = False,
        discovery_budget: list[int] | None = None,
        service_plan: dict | None = None,
        service_slots=0,
        backlog_ok=False,
        deep_idle=False,
        deep_ok=True,
    ) -> list[LeasedWork]:
        if discovery_budget is None:
            discovery_budget = [0, 0, 0]
        if service_plan is None:
            service_plan = {}
        from itertools import chain

        phases = self._service_phases(protected, service_plan, service_slots or max_backfill)
        higher_busy = False
        for priority, protected_phase in chain(phases, [(Priority.BACKLOG, False)] if backlog_ok else []):
            idle = priority == Priority.BACKLOG or (deep_idle and priority == Priority.DEEP)
            if idle and (higher_busy or not deep_ok):
                return []
            if priority != Priority.FRESH and not allow_backfill:
                break
            max_leases = max_fresh if priority == Priority.FRESH else max_backfill
            service_key = 'protected' if protected_phase else priority
            if priority == Priority.BACKLOG:
                max_leases = min(max_leases, BACKLOG_PULL_LIMIT)
            if protected and priority in (Priority.RECENT, Priority.DEEP):
                max_leases = min(max_leases, service_plan['quota'][service_key])
            if max_leases < 1:
                continue
            spread = shard_spread_enabled()
            excluded = set()
            busy = False
            candidates = None
            refreshed = False
            candidate_fanout = control_candidate_fanout()
            for _ in range(128):
                if protected_phase and (discovery_budget[0] <= 0 or discovery_budget[2] <= 0):
                    break
                if spread:
                    if candidates is None:
                        candidates = self.store.control_candidates(
                            int(priority), self.pool, now, worker_id=self.worker_id, fanout=candidate_fanout
                        )
                    shard = next((key for key in candidates if key not in excluded), None)
                else:
                    if protected_phase:
                        shard = self.store.control_candidate(int(priority), self.pool, now, exclude=excluded)
                    else:
                        shard = self.store.control_candidate(int(priority), self.pool, now)
                if shard is None:
                    if (
                        spread
                        and busy
                        and not refreshed
                        and candidate_fanout < SCHEDULER_SHARDS
                        and candidates is not None
                        and len(candidates) >= candidate_fanout
                    ):
                        # A full busy prefix proves nothing about the remaining
                        # shards. Spend the sole refresh on the legacy width,
                        # skipping every already-tried claim locally.
                        candidates = None
                        candidate_fanout = SCHEDULER_SHARDS
                        refreshed = True
                        continue
                    break
                if protected_phase:
                    discovery_budget[2] -= 1
                if protected:
                    receipts, eligible = self._pull_shard(
                        now,
                        shard,
                        priority,
                        max_seconds,
                        max_leases,
                        protected_phase=protected_phase,
                        discovery_budget=discovery_budget,
                        service=('protected' if protected_phase else priority.name.lower()) if protected else None,
                    )
                else:
                    receipts, eligible = self._pull_shard(now, shard, priority, max_seconds, max_leases)
                if receipts:
                    if protected and priority in (Priority.RECENT, Priority.DEEP):
                        service_plan['quota'][service_key] -= len(receipts)
                    for _, enqueued_at, relet in receipts:
                        if self.metrics:
                            try:
                                self.metrics.record(
                                    'leased',
                                    wait_seconds=now - enqueued_at,
                                    relet=relet,
                                    priority=priority.name.lower(),
                                )
                            except Exception:
                                pass  # Metrics cannot turn an issued lease into a failed pull.
                    return [lease for lease, _, _ in receipts]
                if eligible == 'busy':
                    higher_busy = True
                    excluded.add(shard)
                    busy = True
                    continue
                if spread:
                    if not eligible:
                        excluded.add(shard)
                    # Share one wide refresh budget with busy-window refill.
                    # Later deficit rounds retry the eligible head locally.
                    if not refreshed:
                        candidates = None
                        candidate_fanout = SCHEDULER_SHARDS
                        refreshed = True
                if eligible:
                    # Bounded deficit accrual must not bypass eligible fresh work.
                    continue
            else:
                return []
            if busy and not borrow_when_fresh_busy and not protected_phase:
                # Busy higher-priority work is still pending. Do not borrow
                # backfill capacity while another puller owns its shard.
                return []
            # A borrowing lane found every eligible shard of this priority
            # claimed: each claimant is serving that work right now, so this
            # lane leases the next priority instead of idling. The pump's
            # first lane never borrows, which keeps fresh-first per pump.
        return []

    def _pull_shard(
        self,
        now,
        shard,
        priority,
        max_seconds,
        max_leases=1,
        *,
        protected_phase=False,
        discovery_budget: list[int] | None = None,
        service=None,
    ):
        if discovery_budget is None:
            discovery_budget = [0, 0, 0]
        candidates = {}
        started = monotonic()
        spread = shard_spread_enabled()
        claim_token = uuid.uuid4().hex
        attempt_budgets: list[list[int]] = []
        packing_rate = packing_sample_rate() if self.metrics else 0.0

        def current_time():
            return now + max(0.0, monotonic() - started)

        if spread:
            # Hint reads take no transaction locks and never authorize writes.
            # A loser does not join the expensive control/queue/job read set.
            if not self.store.acquire_pull_claim(shard, claim_token, current_time(), PULL_CLAIM_SECONDS):
                return None, 'busy'

        def commit(tx):
            tx = _OwnWrites(tx)
            observations, receipts = [], []
            if spread:
                claim = tx.get('pull_claims', shard)
                if claim.get('token') != claim_token or claim.get('expires_at', 0) <= current_time():
                    return None, 'busy', observations
                # Buffered release commits atomically with the pull. Reading
                # this fence also invalidates a paused holder after takeover.
                tx.put('pull_claims', shard, {'token': '', 'expires_at': 0.0})
            control = read_control(tx, shard)
            consume_frontier_hint(tx, control, int(priority), current_time())
            ring = control['rings'][str(int(priority))]
            eligible_queues, blocked = {}, set()
            owner_count = max(1, len(ring))
            head_budget = [HEAD_OWNER_BUDGET]
            visits, write_stop = 0, False
            # Attempt-local accounting: retries cannot exhaust the next callback's budget.
            protected_budget = [discovery_budget[0], 0]
            if protected_phase:
                attempt_budgets.append(protected_budget)
            # MAX_VISITS still bounds the whole walk, and with it the queue
            # writes; later leases spend what the first left, from cached reads.
            while visits < MAX_VISITS and len(receipts) < max_leases:
                if tx.buffered_writes() >= PULL_WRITE_HEADROOM:
                    write_stop = True
                    break
                visits += 1
                if not ring:
                    break
                queue_key = ring[0]
                if (
                    protected_phase
                    and protected_budget[0] <= 0
                    and queue_key not in eligible_queues
                    and queue_key not in blocked
                ):
                    write_stop = True
                    break
                queue = tx.get('queues', queue_key)
                job = tx.get('jobs', queue['head']) if queue.get('head') else {}
                if not job:
                    ring.pop(0)  # A completed purge may have removed this queue.
                    continue
                if protected_phase and queue_key not in eligible_queues and queue_key not in blocked:
                    selected = _prefer_protected(tx, queue, job, protected_budget, current_time(), max_seconds)
                    tx.put('queues', queue_key, queue)
                    if selected is None:
                        blocked.add(queue_key)
                    else:
                        job = selected
                job.setdefault('unit_kind', 'conversation')
                if queue_key not in eligible_queues and queue_key not in blocked:
                    try:
                        probe_queue_head(tx, job)
                        privacy_checked_segment = job['segment_id']
                        policy = stage_in_transaction(
                            tx, job, 'scheduler', observations=observations, candidates=candidates
                        )
                    except BatchPrivacyBlocked as error:
                        blocked.add(queue_key)
                        observations.append(('parked_privacy', None))
                        deleted_head.note(observations, error, job, queue)
                    else:
                        if policy.head_priority and not protected_phase:
                            job = _prefer_merge_head(
                                tx,
                                queue,
                                job,
                                head_budget,
                                observations,
                                now=now,
                                max_seconds=max_seconds,
                                candidates=candidates,
                            )
                        job.setdefault('unit_kind', 'conversation')
                        park = None
                        try:
                            if job['segment_id'] != privacy_checked_segment:
                                probe_queue_head(tx, job)
                            # Legacy leases can dispatch without a compute RPC.
                            if not job.get('requires_compute_admission'):
                                check_record_retention(tx, job)
                            stage_in_transaction(tx, job, 'scheduler', candidates=candidates)
                            # Move pre-rollout ready stock on its first visit, under
                            # the same privacy fence, without consuming a lease.
                            if (
                                priority < Priority.DEEP
                                and not _recent_admitted_record(job)
                                and not job.get('idle_backlog')
                                and ambient.late(job)
                                and fresh_gpu_priority_enabled()
                            ):
                                queue['head'] = job['next']
                                if not queue['head']:
                                    queue.update(tail='', deficit=0.0, continuing=False)
                                    ring.pop(0)
                                tx.put('queues', queue_key, queue)
                                _append(tx, control, job)
                                tx.put('jobs', job['segment_id'], job)
                                continue
                            allowed = _pool_allows(job, max_seconds)
                        except (BatchPrivacyBlocked, RetainedCapture):
                            allowed, park = False, 'privacy'
                        if allowed:
                            if protected_phase:
                                allowed = protected_share.eligible(job, current_time())
                        if allowed:
                            eligible_queues[queue_key] = job['duration_seconds']
                        else:
                            blocked.add(queue_key)
                            # Parking is otherwise silent: the owner's whole FIFO waits behind this head.
                            park = park or 'pool_duration'
                            observations.append((f'parked_{park}', None))
                if queue_key in blocked:
                    ring.append(ring.pop(0))
                    if len(blocked) == len(ring):
                        break
                    continue
                if not queue['continuing']:
                    queue['deficit'] += QUANTUM_SECONDS
                cost = job['duration_seconds']
                if cost > queue['deficit']:
                    queue['continuing'] = False
                    ring.append(ring.pop(0))
                    tx.put('queues', queue_key, queue)
                    # Skip empty DRR rounds in metadata, not repeated privacy IO.
                    if len(eligible_queues) + len(blocked) == len(ring):
                        rounds = min(
                            max(0, math.ceil((duration - tx.get('queues', key)['deficit']) / QUANTUM_SECONDS))
                            for key, duration in eligible_queues.items()
                        )
                        if rounds > 1:
                            for key in eligible_queues:
                                other = tx.get('queues', key)
                                other['deficit'] += (rounds - 1) * QUANTUM_SECONDS
                                tx.put('queues', key, other)
                    continue
                lease_clock = current_time()
                if protected_phase and not protected_share.eligible(job, lease_clock):
                    blocked.add(queue_key)
                    eligible_queues.pop(queue_key, None)
                    continue
                queue['deficit'] -= cost
                queue['head'] = job['next']
                queue['continuing'] = True
                if not queue['head']:
                    queue.update(tail='', deficit=0.0, continuing=False)
                    ring.pop(0)
                cohort_age = (
                    lease_clock - protected_share.capture_end(job)
                    if service is not None and protected_share.eligible(job, lease_clock)
                    else None
                )
                token = stage_ready_lease(tx, queue_key, queue, job, now)
                control[field(int(priority), 'service')] += cost / owner_count
                item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
                # defer() refunds the attempt, so an admission-deferred re-lease
                # is a relet only through its admission_refusals streak; a
                # charged attempt (> 1 after this lease's increment) marks every
                # other re-lease.
                relet = job.get('admission_refusals', 0) > 0 or job['attempt'] > 1
                receipts.append(
                    (LeasedWork(item, token, job['attempt'], job['lease_until']), job['enqueued_at'], relet)
                )
                if service is not None:
                    observations.append(('service_' + service, cohort_age))
                if packing_sampled(token, packing_rate):
                    observations.append(
                        ('packing', (job['owner_key'], job['segment_id'], int(priority), job['attempt'], lease_clock))
                    )
                # The owner's next head is a different unit: it gets its own
                # privacy, policy and pool checks before it can be leased.
                eligible_queues.pop(queue_key, None)
                owner_count = max(1, len(ring))
            # Ring rotations after the last lease commit with their deficits.
            control[field(int(priority), 'active')] = bool(ring)
            if not receipts and not eligible_queues and not write_stop and not protected_phase:
                control[field(int(priority), self.pool + '_available_at')] = now + 30
            tx.put('control', shard, control)
            # A write stop proved nothing about the unvisited queues: no backoff.
            return receipts or None, bool(receipts or eligible_queues or write_stop), observations, protected_budget

        try:
            with pull_operation('pull', shard):
                outcome = self.store.run(commit)
        finally:
            if protected_phase:
                discovery_budget[1] += sum(budget[1] for budget in attempt_budgets)
        receipts, eligible, observations = outcome[:3]
        observations = deleted_head.retire(self.store, observations, now, priority, self.metrics)
        if protected_phase and len(outcome) == 4:
            used, _ = outcome[3]
            discovery_budget[0] = used
        try:
            record_policy_observations(observations)
        except Exception:
            pass  # Telemetry after commit cannot drop the lease it just issued.
        # Only committed attempts emit telemetry; Firestore may retry callbacks.
        if self.metrics:
            for event, age in observations:
                if event in {'policy_fallback', 'policy_stage'}:
                    continue
                try:
                    if event == 'packing':
                        owner, segment, lane_priority, attempt, lease_clock = age
                        # Reconstruct ready candidates leased later by this same
                        # commit. The projected read sees their new lease state.
                        later = {}
                        selected = False
                        for lease, _, _ in receipts or ():
                            if selected:
                                later[lease.item.segment_id] = lease.attempt
                            elif lease.item.segment_id == segment:
                                selected = True
                        self.metrics.packing.observe(
                            self.store, owner, segment, lane_priority, attempt, lease_clock, max_seconds, later
                        )
                    elif event.startswith('service_'):
                        self.metrics.record_service(event[len('service_') :], age=age)
                    else:
                        self.metrics.record_head(event, priority, age=age)
                except Exception:
                    pass  # Metrics cannot turn an issued lease into a failed pull.
        return receipts, eligible

    def heartbeat(self, segment_id: str, token: str, now: float) -> bool:
        def commit(tx):
            job = tx.get('jobs', segment_id)
            if not owns_lease(job, token, now):
                return False
            job['lease_until'] = max(job['lease_until'], now + LEASE_SECONDS)
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def complete(self, result: WorkResult, token: str, now: float) -> bool:
        retirement = bool(result.result_uri) and result_attach_retirement_enabled()
        unasked: list[dict] = []
        asked = False

        def commit(tx):
            job = tx.get('jobs', result.segment_id)
            if job.get('state') in {'result_ready', 'committed'}:
                return result.matches_persisted(job.get('result')) and job.get('token') == token, False, 0, {}
            if not owns_lease(job, token, now):
                return False, False, 0, {}
            if job.get('requires_compute_admission') and job.get('compute_admission_token') != token:
                return False, False, 0, {}
            unasked.clear()
            if not asked and _has_deleted_time(job):
                unasked.append(dict(job))
                return False, False, 0, {}
            retire_attached_result(tx, job, result.segment_id, result.result_uri, enabled=retirement)
            packing = job_observation(job)
            job.update(state='result_ready', result=result.to_dict(), ready_at=now)
            job.pop('retry_started_at', None)
            job.pop('admission_refusals', None)
            job.pop('packing_observation', None)
            tx.put('jobs', result.segment_id, job)
            return True, True, job['duration_seconds'], packing

        accepted, changed, seconds, packing = run_result_attach(
            self.store.run, commit, result.result_uri, enabled=retirement
        )
        if unasked:
            if self._withheld(unasked[0], result.segment_id, token, now):
                return False
            asked = True
            accepted, changed, seconds, packing = run_result_attach(
                self.store.run, commit, result.result_uri, enabled=retirement
            )
        if changed and self.metrics:
            self.metrics.record('completed')
            try:
                self.metrics.record_completed_audio(result.outcome, seconds)
            except Exception:
                pass  # Duration telemetry cannot undo a fenced completion.
            try:
                self.metrics.packing.complete(packing)
            except Exception:
                pass  # The intake cohort is optional telemetry.
        return accepted

    def _withheld(self, job: dict, segment_id: str, token: str, now: float) -> bool:
        """The owner deleted this time while the GPU had the sound: it waits again as it is, and the job never names the text.

        A result that no job names is removed by the ordinary cleanup of staged results (``batch_pipeline_staging.reap``),
        which keeps what is under a legal hold. If this cannot be read the result stays: it is asked once more before
        anything is published (``Projector.from_deleted_time``).
        """
        try:
            waits = deleted_time.holds(job['owner_id'], {**job, 'segment_id': segment_id}, Site.GPU)
        except DeletedTimeUnreadable:
            return False
        return waits and self.defer(
            segment_id, token, now, HOLD_SECONDS, held_reason='privacy_blocked', admission_refused=True
        )

    def fail(
        self,
        segment_id: str,
        token: str,
        now: float,
        *,
        quarantine: bool = False,
        padded_retry_empty: bool = False,
        padded_retry: str | None = None,
        worker_failure: dict | None = None,
        measured_held_vad_speech_seconds: float | None = None,
        worker_vad_receipt: dict | None = None,
    ) -> bool:
        if worker_failure is not None:
            validate_worker_failure(worker_failure)
        if padded_retry is None and padded_retry_empty:
            padded_retry = 'empty'
        elif padded_retry == 'empty' and not padded_retry_empty:
            padded_retry_empty = True
        if padded_retry not in {None, 'empty', 'skipped_oversize', 'skipped_long_speech'} or (
            padded_retry_empty and padded_retry != 'empty'
        ):
            raise ValueError('invalid padded retry evidence')

        candidates = {}
        observations = []

        def commit(tx):
            observations.clear()
            job = tx.get('jobs', segment_id)
            if not owns_lease(job, token, now):
                return None
            policy = stage_in_transaction(tx, job, 'scheduler', candidates=candidates, observations=observations)
            attach_held_vad(job, measured_held_vad_speech_seconds, worker_vad_receipt)
            if quarantine or worker_failure is not None or job['attempt'] >= policy.max_attempts:
                quarantine_job(tx, job, now, 'worker_failed', worker_failure=worker_failure)
                if quarantine and padded_retry in {'empty', 'skipped_oversize', 'skipped_long_speech'}:
                    job['worker_empty_evidence'] = {'padded_retry': padded_retry, 'version': 1}
            else:
                _defer(job, now, 'worker_failed')
            tx.put('jobs', segment_id, job)
            return job['state'], job['attempt'], job['duration_seconds']

        outcome = self.store.run(commit)
        record_policy_observations(observations)
        if outcome:
            state, attempt, seconds = outcome
            if state == 'quarantined':
                record_correctness('failed', seconds=seconds)
            else:
                record_queue_rows('batch_jobs', 'noop')
                try:
                    logger.info('event=batch_retry reason=worker_failed outcome=deferred attempt=%d', attempt)
                except Exception:
                    pass
            # Best effort AFTER the transaction/exception scope: telemetry may
            # neither fail a sibling nor reveal a worker exception via handleError.
            if self.metrics:
                try:
                    self.metrics.record('quarantined' if state == 'quarantined' else 'retry')
                    if state == 'quarantined':
                        self.metrics.record('recovery_held')
                except Exception:
                    pass
            if state == 'quarantined':
                try:
                    logger.error(
                        'event=batch_quarantined reason=worker_failed attempt=%d recovery=held stage=%s worker_reason=%s',
                        attempt,
                        worker_failure['stage'] if worker_failure else 'unknown',
                        worker_failure['reason'] if worker_failure else 'unclassified',
                    )
                    logger.warning('event=batch_recovery outcome=held reason=awaiting_fenced_recovery')
                except Exception:
                    pass
        return bool(outcome)

    def defer(
        self,
        segment_id: str,
        token: str,
        now: float,
        retry_after: float = 30,
        *,
        held_reason: str | None = None,
        admission_refused: bool = False,
    ) -> bool:
        """Policy/capacity refusal is waiting, not a provider failure attempt.

        ``held_reason`` carries the bounded machine reason from the admission
        decision that caused the defer; it records the latest decision in the
        same transaction, so an outside reader can classify the wait without
        a second round-trip. Refund defers (shutdown, GPU abort) pass none and
        preserve the previously recorded decision. ``last_policy_hold`` keeps
        the latest hold across an unevaluated re-evaluation (which clears the
        decision to BLIND) until an allow is sealed or another hold replaces
        it, so the uncommitted-age proxy does not flap on a parked job.
        """

        def commit(tx):
            job = tx.get('jobs', segment_id)
            if not owns_lease(job, token, now):
                return False
            delay = retry_after
            if admission_refused:
                previous = job.get('admission_refusals', 0)
                previous = previous if type(previous) is int and 0 <= previous <= 5 else 0
                streak = min(previous + 1, 5)
                job['admission_refusals'] = streak
                # Bad/missing authority stays deferred; it never grants compute.
                delay = _admission_retry_delay(delay, streak)
                if not held_reason:
                    # A prior allow is not the latest decision when this RPC
                    # was unevaluated. Preserve BLIND instead of a false hold.
                    job.pop('compute_decision', None)
            job.update(
                state='retry',
                available_at=now + max(1, min(86400, delay)),
                attempt=max(0, job['attempt'] - 1),
                token='',
                lease_until=0.0,
            )
            if held_reason:
                job['compute_decision'] = {'reason': held_reason, 'outcome': 'held', 'at': now}
                job['last_policy_hold'] = {'reason': held_reason, 'at': now}
            if allowance_hold.enabled() and held_reason == 'allowance_exhausted' and allowance_hold.park(tx, job, now):
                return True
            tx.put('jobs', segment_id, job)
            return True

        deferred = self.store.run(commit)
        if deferred and admission_refused and self.metrics:
            try:
                self.metrics.record(
                    'admission_policy_deferred' if held_reason else 'admission_unevaluated_deferred',
                    reason=held_reason,
                )
            except Exception:
                pass  # Metrics cannot turn a committed defer into a retry.
        return deferred

    def release(self, segment_id: str, token: str, now: float) -> bool:
        """Expire a held lease now: the lease-expiry transition without the wait.

        For a holder that can no longer publish. The attempt stays charged and
        the retry backoff applies, exactly as ``recover`` would after expiry;
        a stale token is fenced like every other transition.
        """

        def commit(tx):
            job = tx.get('jobs', segment_id)
            if not owns_lease(job, token, now):
                return False
            _defer(job, now, 'lease_released')
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def recover(self, now: float, limit: int = 100, *, caller: RecoveryCaller | None = None) -> int:
        with RecoveryQuery(self.store, now, limit, caller if caller is not None else self.recovery_caller) as query:
            return self._recover(now, limit, query)

    def _recover(self, now: float, limit: int, query: RecoveryQuery) -> int:
        self.store.run(lambda tx: migrate_legacy(tx, now))
        recovered = 0
        candidates, observations = {}, []
        protected = protected_share.enabled()
        offered: set[str] = set()

        def recover_one(segment_id: str, state: str, protected_ids: set, discovery=None) -> bool:
            """True when the row left its due scan: recovered, or quarantined behind the privacy fence."""
            nonlocal recovered
            offered.add(segment_id)

            def commit(tx: Transaction):
                observations.clear()
                job = tx.get('jobs', segment_id)
                if state == 'leased' and job.get('state') == 'leased' and job['lease_until'] <= now:
                    outcome = expire_lease(
                        tx,
                        job,
                        now,
                        stage_policy=stage_in_transaction,
                        candidates=candidates,
                        observations=observations,
                        defer=_defer,
                    )
                elif state == 'retry' and job.get('state') == 'retry' and job['available_at'] <= now:
                    if segment_id in protected_ids and not protected_share.eligible(job, now):
                        return None
                    return (requeue_due_retry(tx, job, now), 0, None)
                else:
                    return None
                tx.put('jobs', segment_id, job)
                return outcome

            try:
                outcome = self.store.run(commit)
                record_policy_observations(observations)
            except BatchPrivacyBlocked:
                # The fence-exempt path: the row leaves the due scan without an ordinary job write.
                if discovery is not None:
                    discovery.candidate(False)
                return bool(self.store.quarantine_fenced(segment_id, now))
            except Exception:
                # Discovery needs feedback for every hinted row, or the whole recovery call fails on exit.
                if discovery is not None:
                    discovery.candidate(False)
                raise
            if discovery is not None:
                discovery.candidate(bool(outcome))
            if outcome:
                recovered += 1
                observe_recovery(outcome, self.metrics)
                return True
            return False

        def recover_hinted(segments, discovery=None):
            # Discovery hints are already bounded and rotate on their own; guard each row.
            LEASE_RECOVERY_SCAN.run_rows(
                segments, lambda segment_id: recover_one(segment_id, 'leased', set(), discovery)
            )

        def recover_due(state: str, size: int, protected_ids: set) -> int:
            """The oldest due rows of ``state``; rows that stay never block the rows behind them."""
            page = getattr(self.store, 'due_page', None)
            scan = LEASE_RECOVERY_SCAN if state == 'leased' else RETRY_RECOVERY_SCAN
            if page is None:  # A store without a cursor (tests, legacy adapters): one guarded page.
                return scan.run_rows(
                    self.store.due(state, now, size), lambda segment_id: recover_one(segment_id, state, protected_ids)
                ).read
            return scan.run(
                lambda after, limit: page(state, now, limit, after),
                lambda row: recover_one(row[0], state, protected_ids),
                key=lambda row: (row[1], row[0]),
                # The protected retry share fetches fewer ordinary rows (75 of 100): a full short page is
                # not the end of the due rows.
                page_size=min(size, scan.page_size),
            ).read

        for state in ('leased', 'retry'):
            if state == 'leased':
                recover_hinted(query.discover(), query)
                if query.needs_primary():
                    recover_hinted(query.primary('hint_ineligible'), query)
            elif protected:
                size = max(1, min(limit, protected_share.RETRY_PAGE_SIZE))
                reserved = max(1, size * protected_share.retry_reserve_percent() // 100)
                with self._share_lock:
                    page = self.store.protected_retries(now, reserved, after=self._protected_retry_after)
                    self._protected_retry_after = [page[-1]['capture_at'], page[-1]['segment_id']] if page else None
                protected_ids = {row['segment_id'] for row in page if protected_share.eligible(row, now)}
                # Preserve at least one oldest-due discovery, even for limit=1.
                ordinary = recover_due(state, max(1, size - reserved), protected_ids)
                if self.metrics:
                    try:
                        self.metrics.record_discovery('retry', max(1, ordinary) + max(1, len(page)))
                    except Exception:
                        pass
                RETRY_RECOVERY_SCAN.run_rows(
                    sorted(protected_ids - offered), lambda segment_id: recover_one(segment_id, state, protected_ids)
                )
            else:
                recover_due(state, limit, set())
        return recovered

    @staticmethod
    def release_allowance_in_transaction(tx: Transaction, job: dict, now: float, *, idle=False) -> None:
        """Capture-ordered owner release rejoins DRR; current admission is still mandatory."""
        if not idle and job.pop('idle_backlog', None):
            job['priority'] = job['admitted_priority']
        allowance_hold.restore_retry(job, now)
        if not idle and job['priority'] < Priority.DEEP and (stamped_period(job) or legacy_period(job)):
            job.setdefault('admitted_priority', job['priority'])
            job['priority'] = int(Priority.DEEP)
        job.update(state='ready', compute_decision={'outcome': 'unattempted'})
        control = read_control(tx, scheduler_control_key(job['owner_key']))
        _append(tx, control, job)
        tx.put('jobs', job['segment_id'], job)

    @staticmethod
    def release_backlog_in_transaction(tx, job, now, *, promote=False):
        if job.get('state') != allowance_hold.STATE:
            return False
        marker = job.get('idle_backlog') or {}
        capture = batch_idle_backlog.trustworthy_capture(job, now)
        if capture is None:
            if not promote:
                return False
            # Preserve the corrupt original for diagnosis; WorkItem requires a
            # finite clock. Mark receipt-clock geometry as untrusted for projection.
            if batch_idle_backlog.promotion_reason(job, now) == 'invalid_clocks':
                marker['invalid_clocks'] = True
            if 'invalid_capture_at' not in job:
                job['invalid_capture_at'] = job.get('capture_at')
                job.update(capture_at=now, capture_time_trust='untrusted')
            period = batch_idle_backlog.capture_period(batch_idle_backlog.capture_cutoff(now + 600) - 1)
        elif capture < batch_idle_backlog.capture_cutoff(now):
            period = batch_idle_backlog.capture_period(capture)
        else:
            return False
        releases = marker.get('releases', 0)
        if releases >= 3 and not promote:
            return False
        key = job['owner_key']
        row = tx.get(allowance_hold.OWNERS, key)
        if not row.get('held_count'):
            return False
        enqueued_at = job.get('enqueued_at')
        if type(enqueued_at) not in (float, int) or not math.isfinite(enqueued_at) or enqueued_at <= 0:
            job['enqueued_at'] = capture or now
        job.setdefault('admitted_priority', job['priority'])
        job.update(
            priority=int(Priority.DEEP if promote else Priority.BACKLOG),
            idle_backlog=dict(marker, period=marker.get('period', period), released_at=now, releases=releases + 1),
        )
        row['held_count'] -= 1
        row['active'] = row['held_count'] > 0
        Scheduler.release_allowance_in_transaction(tx, job, now, idle=True)
        tx.put(allowance_hold.OWNERS, key, row)
        return True

    @staticmethod
    def reclaim_backlog_in_transaction(tx, job, now):
        if not (job.get('state') == 'ready' and job.get('priority') == Priority.BACKLOG and job.get('idle_backlog')):
            return False
        if not unlink_ready_in_transaction(tx, job):
            return False
        job.pop('idle_backlog')
        job.update(priority=job['admitted_priority'], available_at=now)
        control = read_control(tx, scheduler_control_key(job['owner_key']))
        _append(tx, control, job)
        tx.put('jobs', job['segment_id'], job)
        return True

    @staticmethod
    def promote_backlog_in_transaction(tx, job, now):
        if job.get('state') == allowance_hold.STATE:
            return Scheduler.release_backlog_in_transaction(tx, job, now, promote=True)
        if not (job.get('state') == 'ready' and job.get('priority') == Priority.BACKLOG and job.get('idle_backlog')):
            return False
        if not unlink_ready_in_transaction(tx, job):
            return False
        job.update(priority=int(Priority.DEEP), available_at=now)
        control = read_control(tx, scheduler_control_key(job['owner_key']))
        _append(tx, control, job)
        tx.put('jobs', job['segment_id'], job)
        return True

    @staticmethod
    def restore_audio_in_transaction(tx: Transaction, job: dict, now: float) -> None:
        """Requeue one CAS-verified missing-input repair under its original identity.

        The artifact-missing store owns the content/privacy/staging checks. No
        paid recovery intent or sibling receipt is reset by this queue mutation.
        """
        if job.get('source_alias_of') or job.get('source_alias'):
            raise ValueError('source aliases cannot enter paid queues')
        marker = job.get('artifact_disposition') or {}
        if (
            job.get('state') != 'quarantined'
            or job.get('recovery_state') != 'failed_held'
            or marker.get('state') != 'restored'
            or job.get('result')
            or job.get('merge_pending') is not False
            or job.get('token')
            or job.get('lease_until', 0) > now
        ):
            raise ValueError('verified missing-input repair required')
        control = read_control(tx, scheduler_control_key(job['owner_key']))
        job.update(state='ready', available_at=now, merge_pending=True, token='', lease_until=0.0)
        sync_input_age_deleted(job)
        _append(tx, control, job)
        tx.put('jobs', job['segment_id'], job)

    @staticmethod
    def held_requeue_eligible(tx: Transaction, job: dict, now: float, *, allow_dead=True) -> bool:
        """Dormant worker holds only; never reopen an active paid/operator intent."""
        held_dead = (
            allow_dead
            and job.get('state') == 'dead'
            and job.get('dead_letter_reason') in {'held_expired', 'input_expiring'}
        )
        parked = allow_dead and job.get('state') == 'quarantine_parked' and job.get('recovery_state') == 'parked'
        state_ok = job.get('state') == 'quarantined' or held_dead or parked
        lease_until = job.get('lease_until', 0)
        if (
            not state_ok
            or job.get('quarantine_reason') != 'worker_failed'
            # Provider-STT units do not belong to the GPU DRR ring. Their
            # vendor-attempt custody needs its own sanctioned re-drive path.
            or (job.get('stt_route') or {}).get('stt_route') == 'provider'
            or (not parked and job.get('recovery_state') not in {'held', 'failed_held'})
            or job.get('result')
            # Expiry retains the legacy dead re-drive contract. Also accept
            # earlier held-expired rows written with merge_pending=False.
            or not (job.get('merge_pending') is False or (held_dead and job.get('merge_pending') is True))
            or job.get('token')
            or isinstance(lease_until, bool)
            or not isinstance(lease_until, (int, float))
            or not math.isfinite(lease_until)
            or lease_until > now
        ):
            return False
        recovery = job.get('recovery') or {}
        if recovery and not recovery.get('settled_at'):
            return False
        if any(
            job.get(key) and (job.get(key) or {}).get('state') not in {'completed', 'failed_held'}
            for key in ('silence_disposition', 'terminal_disposition', 'speech_redrive')
        ):
            return False
        return not tx.get('results', job['segment_id'])

    @staticmethod
    def requeue_quarantined_in_transaction(
        tx: Transaction, job: dict, now: float, *, account=True
    ) -> RedriveResult | None:
        """CAS requeue without deleting audio, results, intent or attempt history.

        RecoveryStore owns content/ledger/privacy checks, as the missing-input
        store does for restore_audio_in_transaction. The commit fence still runs.
        """
        if not Scheduler.held_requeue_eligible(tx, job, now):
            return None
        control = read_control(tx, scheduler_control_key(job['owner_key']))
        owner = tx.get('owners', job['owner_key'])
        owner['revision'] = owner.get('revision', 0) + 1
        if job.get('state') == 'quarantine_parked':
            from utils.batch_pipeline.input_retention import age_deleted, staged_enqueue, TERMINAL_SECONDS

            staged = staged_enqueue(job)
            if staged is None or (age_deleted(job) and now - staged >= TERMINAL_SECONDS):
                return None
            job.pop('quarantine_parked_at', None)
            job.pop('recovery_state', None)
        job.update(state='ready', available_at=now, merge_pending=True, token='', lease_until=0.0, held_requeued_at=now)
        spent = account_held_redrive(job, now) if account else False
        _append(tx, control, job)
        tx.put('owners', job['owner_key'], owner)
        tx.put('jobs', job['segment_id'], job)
        return RedriveResult(job, spent)

    @staticmethod
    def redrive_in_transaction(
        tx: Transaction, job: dict, now: float, *, operator=False, checked=None
    ) -> RedriveResult | None:
        """Return the staged job and spent signal; refuse without a result."""
        # Status polling must not silently undo an input-expiring terminal.
        if job.get('dead_letter_reason') == 'input_expiring' and not operator:
            return None
        if job.get('state') != 'dead' or not job.get('merge_pending'):
            return None
        if job.get('dead_letter_reason') == 'held_expired':
            # A fresh budget and its telemetry require the same content-owner,
            # privacy, result and active-intent CAS as an operator requeue.
            if checked is None:
                return None
            job, _ = checked(tx, job['segment_id'])
            if not operator and refused_for_good(job):
                # Deleted audio, or a source that can never satisfy its
                # manifest: automatic intake redrive must not spend a requeue.
                return None
            return Scheduler.requeue_quarantined_in_transaction(tx, job, now)
        control = read_control(tx, scheduler_control_key(job['owner_key']))
        job.update(
            state='ready',
            available_at=now,
            failure='',
            token='',
            lease_until=0.0,
            retry_started_at=job.get('retry_started_at', now),
        )
        _append(tx, control, job)
        tx.put('jobs', job['segment_id'], job)
        return RedriveResult(job)

    def redrive_dead(self, segment_id: str, now: float) -> bool:
        """Authenticated recovery of historical dead records; never skips a gap."""
        outcome = self.store.run(
            lambda tx: self.redrive_in_transaction(
                tx, tx.get('jobs', segment_id), now, operator=True, checked=RecoveryFence(self.store).checked
            )
        )
        if outcome is not None and outcome.spent:
            from utils.backlog_metrics import record_transition

            record_transition('held_redrive_budget_spent')
        return bool(outcome)


def held_redrives(job: dict) -> int:
    """Nonnegative integer metadata; integral Firestore doubles are valid.

    Invalid legacy metadata is repaired from zero on the next committed re-drive.
    Log only the static signal, never the malformed value or content.
    """
    count = job.get('held_redrives', 0)
    if type(count) is int and count >= 0:
        return count
    if type(count) is float and math.isfinite(count) and count >= 0 and count.is_integer():
        return int(count)
    logger.warning('event=batch_held_redrives_malformed action=restart_budget')
    return 0


def account_held_redrive(job: dict, now: float) -> bool:
    """Account a verified held re-drive; return its once-per-unit spent event.

    Durable accounting bounds class 3 independently of the telemetry switch.
    The caller emits the returned signal only after the transaction commits.
    Input-expiring repairs consume no held grant.
    """
    if job.get('dead_letter_reason') == 'input_expiring':
        return False
    prior = held_redrives(job)
    spent = prior >= MAX_HELD_REDRIVES and 'held_redrive_budget_spent_at' not in job
    job['held_redrives'] = prior + 1
    if spent:
        job['held_redrive_budget_spent_at'] = now
    if held_redrive_budget_enabled() and prior < MAX_HELD_REDRIVES and retry_cap_enforced_for(job.get('owner_id', '')):
        job['held_redrive_last_attempt'] = job.get('attempt', 0)
        job['attempt'] = 0
    return spent and held_redrive_counter_enabled()


def retry_cap_enforced_for(owner_id: str) -> bool:
    """Whether the batch lease-expiry retry cap quarantines at the cap for this owner."""
    # Rollback: switching class 1 OFF stops new cap enforcement; existing grants
    # persist until they finish; no clawback. Each grant is capped at
    # MAX_ATTEMPTS only while the retry cap enforces for the owner (class 1 on,
    # or the owner in the served cohort). With class 1 off, lease expiries
    # defer, as on main.
    from utils.capture.retry_cap import retry_cap

    decision = retry_cap(owner_id, 0, 1, enforce=True)
    return decision is not None and decision.serving
