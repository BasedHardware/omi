"""Supervised dedicated GPU loop. Admission rollback never stops durable draining."""

import asyncio
import contextlib
import contextvars
import inspect
import logging
import time
import threading
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from typing import Any
from database.batch_privacy_attempt import with_batch_privacy_attempt

from config.batch_pipeline import (
    MAX_PUBLISH_CONCURRENCY,
    publish_concurrency as configured_publish_concurrency,
    admission_parallel_calls_enabled,
    dispatch_overlap_enabled,
    dispatch_grant_max_age_seconds,
    idle_poll_max_seconds,
    pump_read_savings_enabled,
)
from config.batch_pipeline_shadow import shadow_percent
from utils.batch_pipeline.dispatch_receipts import GrantReceipts
from config.stt_cap_dispatch import offline_admission_enabled as cap_dispatch_enabled
from utils.batch_pipeline.contracts import (
    BatchWorker,
    HEARTBEAT_SECONDS,
    LeasedWork,
    PoolCapacity,
    HeldWork,
    FailedWork,
    RecoveryWork,
    ValidationFailureWork,
)
from utils.batch_pipeline.contracts import Priority
from utils.batch_pipeline.ready_discovery import ReadyDiscovery
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline import merge_wait
from utils.batch_pipeline.merge_wait import WaitTimers
from utils.batch_pipeline.errors import FatalGpuError, error_site_field
from utils.batch_pipeline.compute_client import from_env as compute_client_from_env, failure_outcome
from utils.batch_pipeline import worker_metrics
from utils.batch_pipeline.leader import LeaderLease
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler
from database.batch_pipeline_recovery_discovery import RecoveryCaller
from utils.batch_pipeline.stage_timings import StageTimings
from utils.executors import (
    admission_executor,
    create_task_with_read_origin,
    db_executor,
    run_blocking,
    sync_executor,
)

logger = logging.getLogger(__name__)

# Constant Firestore read origins for the worker's own loops (closed set, never ids). Task creation
# copies the context, so their reads stop recording 'unset'; run_blocking hands them on to threads.
LANE_READ_ORIGIN = 'task:batch_worker_lane'
MAINTENANCE_READ_ORIGIN = 'task:batch_worker_maintenance'

# Set per lane task: a cycle that claimed leases is not an empty queue, even
# when every lease was deferred (allowance-exhausted owners), so it must not
# grow the lane's idle backoff.
_CYCLE_CLAIMED: contextvars.ContextVar[list | None] = contextvars.ContextVar('batch_cycle_claimed', default=None)

# Maintenance re-reads every result_ready job each sweep to find its owner;
# jobs blocked behind an ordered predecessor would otherwise cost one read
# per sweep. Bounded well above the 100-row sweep page.
SEGMENT_OWNER_MEMO = 4096
REDUCED_POLL_SECONDS = 30
# Bound on one lease-renewal round trip; a timeout marks the lease lost but the
# blocking DB leaf may still land later, fenced by its token.
HEARTBEAT_TIMEOUT_SECONDS = 8
# Spend admission checks leases serially under the server deadline, so one call
# carries at most this many leases; leases a call cannot reach come back
# unevaluated and wait out the admission backoff (32% of leases at 25%,
# 2026-11-02). Each call gets its own wait, above the client HTTP timeout.
ADMISSION_LEASES_PER_CALL = 4
# Head-wait timer (rule commit_wake): how soon a drain that failed after publication (contention) is tried once more.
DRAIN_RETRY_SECONDS = 2.0
ADMISSION_CALL_TIMEOUT_SECONDS = 10
# SCA-6816 step 1 (metrics only): the proposed local-permit TTL. A dispatch
# recheck within this many seconds of its flight's first admission grant (same
# segment and lease) is one a permit would have answered locally.
DISPATCH_PERMIT_TTL_SECONDS = 15
# Bound on remembered flight grants; entries are dropped when their flight ends.
# Above flights (4) x batch_size (32) so eviction only guards against a leak.
ADMISSION_GRANTS_MEMO = 1024


class _AdmissionWaits:
    """Seconds per stage for one dispatch recheck; HTTP leaves may add from pool threads."""

    __slots__ = ('_guard', '_seconds', '_open')

    def __init__(self):
        self._guard = threading.Lock()
        self._seconds: dict[str, float] = {}
        self._open: dict[object, tuple[str, float]] = {}

    def begin(self, stage: str) -> object:
        """Start a stage; a recheck that times out still counts it up to the snapshot."""
        if stage not in worker_metrics.DISPATCH_ADMISSION_STAGES:
            raise ValueError(f'unknown dispatch admission stage {stage!r}')
        key = object()
        with self._guard:
            self._open[key] = (stage, time.monotonic())
        return key

    def end(self, key: object) -> None:
        with self._guard:
            opened = self._open.pop(key, None)
        if opened is not None:
            self.add(opened[0], time.monotonic() - opened[1])

    def add(self, stage: str, seconds: float) -> None:
        if stage not in worker_metrics.DISPATCH_ADMISSION_STAGES:
            raise ValueError(f'unknown dispatch admission stage {stage!r}')
        with self._guard:
            self._seconds[stage] = self._seconds.get(stage, 0.0) + seconds

    def snapshot(self) -> dict[str, float]:
        now = time.monotonic()
        with self._guard:
            seconds = dict(self._seconds)
            for stage, opened in self._open.values():
                seconds[stage] = seconds.get(stage, 0.0) + now - opened
            return seconds


async def _drain_task(task):
    """Repeated caller cancellation cannot orphan a non-preemptible IO leaf."""
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                raise


class Pump:
    def __init__(
        self,
        scheduler: Scheduler | None,
        worker: BatchWorker,
        *,
        merge: OrderedMerge | None = None,
        metrics: QueueMetrics | None = None,
        batch_size: int = 8,
        poll_seconds: float = 2,
        on_committed: Callable[[dict], Any] | None = None,
        capacity: Callable[[], PoolCapacity] | None = None,
        project_pending: Callable[[], Any] | None = None,
        authorize_compute: Callable[[list[LeasedWork]], dict] | None = None,
        publish_concurrency: int | None = None,
        leader: LeaderLease | None = None,
        inline_metrics: bool = True,
        flights: int = 1,
        shadow=None,
        timings: StageTimings | None = None,
    ):
        if publish_concurrency is None:
            publish_concurrency = configured_publish_concurrency()
        if (
            not 1 <= batch_size <= 32
            or not 0 < poll_seconds <= 30
            or not 1 <= publish_concurrency <= MAX_PUBLISH_CONCURRENCY
            or not 1 <= flights <= 4
        ):
            raise ValueError('invalid bounded pump configuration')
        self._local = scheduler
        self.worker = worker
        # A remote-only pump has no local queue to recover, sample or merge.
        if scheduler is not None:
            self.ready_discovery = ReadyDiscovery(scheduler.store, 'gpu_pump')
            self.merge = merge or OrderedMerge(scheduler.store, metrics=metrics, commit_source='gpu_pump')
        self.metrics = metrics
        self.batch_size = batch_size
        self.poll_seconds = poll_seconds
        self.on_committed = on_committed
        self.capacity = capacity
        self.project_pending = project_pending
        self.authorize_compute = authorize_compute
        # Shared across flights and the synchronous dispatch re-check. Locks
        # live until the actual HTTP leaf returns, even if its async wait times out.
        self._admission_locks: dict[str, list] = {}
        self._admission_lock_guard = threading.Lock()
        # (segment_id, lease token) -> monotonic send time of the flight admission
        # that granted it. Telemetry only (SCA-6816); never consulted for a decision.
        self._admission_grants: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._admission_grants_guard = threading.Lock()
        # Optional single-owner lease for the recovery/drain tick. None keeps
        # every pump running it (single-replica and test behaviour).
        self.leader = leader
        # False when a supervisor samples queue metrics on its own task, so
        # gauges stay fresh while this pump awaits a long GPU batch.
        self.inline_metrics = inline_metrics
        self._last_recovery = float('-inf')
        self._last_sweep = float('-inf')
        self._held_probed_at: dict[str, float] = {}
        self._last_metrics = float('-inf')
        self.publish_concurrency = publish_concurrency
        self._owner_locks: dict[str, list] = {}
        # Head-wait timer (rule commit_wake): owners to drain again when their head wait ends (in memory, bounded).
        self._wait_timers = WaitTimers(self.drain_owner)
        self._segment_owners: OrderedDict[str, str] = OrderedDict()
        # ``flights`` pump lanes overlap claim/admission and result publication
        # with another lane's GPU chain. The chain itself (decode through
        # persist and CUDA quiescence) stays exclusive under ``_gpu``, so device
        # and host memory remain those of one flight.
        self.flights = flights
        self._gpu = asyncio.Lock()
        # Only the serialized model thread reads/writes this. Retain a timed-out
        # wave until all started policy leaves drain, bounding pending dispatch work.
        self._draining_dispatch: Future[dict] | None = None
        # segment_id -> (scheduler that leased it, lease) while a flight holds it,
        # so a shutdown deadline can refund work it will not finish.
        self._held: dict[str, tuple[Any, LeasedWork]] = {}
        self._maintenance = asyncio.Lock()
        self.shadow = shadow
        self._normal_flights = 0
        self.timings = timings or StageTimings()

    @property
    def scheduler(self) -> Scheduler:
        if self._local is None:
            raise RuntimeError('local scheduler disabled')
        return self._local

    async def run(self, stop_event: asyncio.Event) -> None:
        """SIGTERM sets stop_event; in-flight chains drain with heartbeats intact."""
        halt = asyncio.Event()

        async def relay():
            await stop_event.wait()
            halt.set()

        relaying = asyncio.create_task(relay())
        # Periodic recovery and queue sampling get their own cadence so no
        # lane spends a claim/publication window on them between flights.
        maintaining = []
        if self._local is not None:
            maintaining.append(create_task_with_read_origin(self._maintain_loop(halt), origin=MAINTENANCE_READ_ORIGIN))
        # Lane 0 stays strictly fresh-first; later lanes may borrow backfill
        # while every fresh shard is claimed (BATCH_PULL_BUSY_BORROW_ENABLED).
        lanes = [
            create_task_with_read_origin(
                self._lane(halt, maintain=False, borrow_when_fresh_busy=index > 0), origin=LANE_READ_ORIGIN
            )
            for index in range(self.flights)
        ]
        try:
            await asyncio.wait(lanes, return_when=asyncio.FIRST_EXCEPTION)
        finally:
            # One lane's fatal GPU error stops every sibling from pulling; a
            # sibling already holding leases refunds them instead of computing.
            halt.set()
            outcomes = await asyncio.gather(*lanes, return_exceptions=True)
            relaying.cancel()
            await asyncio.gather(relaying, *maintaining, return_exceptions=True)
            await self._wait_timers.close()
        errors = [v for v in outcomes if isinstance(v, BaseException)]
        for error in errors:
            if isinstance(error, FatalGpuError):
                raise error
        if errors:
            raise errors[0]

    async def _maintain_loop(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                async with self._maintenance:
                    await self._maintain()
            except Exception as error:
                logger.error(
                    'event=batch_maintenance outcome=retry exception_type=%s%s',
                    type(error).__name__,
                    error_site_field(error),
                )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass

    async def _lane(
        self, stop_event: asyncio.Event, *, maintain: bool = True, borrow_when_fresh_busy: bool = False
    ) -> None:
        idle_delay = self.poll_seconds
        while not stop_event.is_set():
            claimed = [False]
            marker = _CYCLE_CLAIMED.set(claimed)
            try:
                count = await self.run_once(
                    stop_event=stop_event, maintain=maintain, borrow_when_fresh_busy=borrow_when_fresh_busy
                )
            except FatalGpuError:
                raise  # Fatal CUDA requires process replacement, never another pull.
            except Exception as error:
                logger.error(
                    'event=batch_pump outcome=retry exception_type=%s%s',
                    type(error).__name__,
                    error_site_field(error),
                )
                count = 0
                claimed[0] = False  # An error backs off like an empty queue.
            finally:
                _CYCLE_CLAIMED.reset(marker)
            if not count and claimed[0]:
                # Leased, then every lease deferred by admission (each carries
                # its own retry delay): the queue is not empty, so pull again
                # at once instead of backing off toward idlePollMaxSeconds.
                idle_delay = self.poll_seconds
            elif not count:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=idle_delay)
                except asyncio.TimeoutError:
                    pass
                idle_delay = min(max(self.poll_seconds, idle_poll_max_seconds()), idle_delay * 2)
            else:
                idle_delay = self.poll_seconds

    async def _renew(self, leases: list[LeasedWork], done: asyncio.Event, lost: set[str]) -> None:
        while not done.is_set():
            try:
                await asyncio.wait_for(done.wait(), timeout=HEARTBEAT_SECONDS)
                return
            except asyncio.TimeoutError:
                pass

            async def renew_one(lease: LeasedWork):
                try:
                    valid = await asyncio.wait_for(
                        self._run_blocking(
                            'renew',
                            db_executor,
                            self.scheduler.heartbeat,
                            lease.item.segment_id,
                            lease.token,
                            time.time(),
                        ),
                        timeout=HEARTBEAT_TIMEOUT_SECONDS,
                    )
                except Exception:
                    # Ambiguous renewal cannot authorize publication. A late
                    # DB leaf is fenced by its original token; CUDA still drains.
                    valid = False
                if valid:
                    lost.discard(lease.item.segment_id)
                else:
                    lost.add(lease.item.segment_id)

            await asyncio.gather(*(renew_one(lease) for lease in leases))

    async def _run_blocking(self, stage, executor, function, *args, **kwargs):
        with self.timings.measure(stage):
            return await run_blocking(executor, function, *args, **kwargs)

    async def run_once(
        self,
        *,
        stop_event: asyncio.Event | None = None,
        maintain: bool = True,
        borrow_when_fresh_busy: bool = False,
    ) -> int:
        with self.timings.measure('pump_cycle'):
            if maintain and self._local is not None and not self._maintenance.locked():
                async with self._maintenance:
                    await self._maintain()
            if stop_event is not None and stop_event.is_set():
                return 0
            return await self._flight(stop_event, borrow_when_fresh_busy=borrow_when_fresh_busy)

    async def _maintain(self) -> None:
        saving = pump_read_savings_enabled()
        if self.shadow is not None and (not saving or shadow_percent()):
            with worker_metrics.maintenance_reads('shadow'):
                try:
                    await self.shadow.maintain()
                except Exception:
                    pass
        sampled_at = time.monotonic()
        if sampled_at - self._last_recovery >= 5:
            # Advisory leader election fails open. Local completion drains and
            # in-memory holds remain each replica's responsibility.
            with worker_metrics.maintenance_reads('coordination'):
                leads = self.leader is None or await self._run_blocking('maintenance', db_executor, self.leader.acquire)
                if leads and self.project_pending:
                    await self._run_blocking('projection', sync_executor, self.project_pending)
            if leads:
                # Renew the 30s advisory lease every five seconds even between scans.
                if not saving or sampled_at - self._last_sweep >= REDUCED_POLL_SECONDS:
                    await self._recover_and_discover()
                    self._last_sweep = sampled_at
                with worker_metrics.maintenance_reads('markers'):
                    await self._drain_markers()
            with worker_metrics.maintenance_reads('held'):
                await self._reoffer_held(sampled_at, saving)
            self._last_recovery = sampled_at
        if self.inline_metrics and self.metrics and sampled_at - self._last_metrics >= 15:
            await self.sample_metrics()
            self._last_metrics = sampled_at

    async def _recover_and_discover(self) -> None:
        with worker_metrics.maintenance_reads('recover'):
            await self._run_blocking(
                'maintenance',
                db_executor,
                self.scheduler.recover,
                time.time(),
                caller=RecoveryCaller.PUMP,
            )
        with worker_metrics.maintenance_reads('ready_cursor'):
            page = await self._run_blocking('maintenance', db_executor, self.ready_discovery.page)
            if page is not None:
                while owner := await self._run_blocking(
                    'maintenance', db_executor, self.ready_discovery.next_owner, page
                ):
                    _, owner_id = owner
                    try:
                        if owner_id:
                            await self.drain_owner(owner_id)
                    except Exception as error:
                        self._log_held_retry('ready_cursor', error)
            if page is not None and await self._run_blocking(
                'maintenance', db_executor, self.ready_discovery.finish, page
            ):
                return
        with worker_metrics.maintenance_reads('ready_fallback'):
            ready = await self._run_blocking(
                'maintenance', db_executor, self.scheduler.store.due, 'result_ready', time.time(), 100
            )
            try:
                await self._drain_ready_owners(ready)
            except Exception as error:
                # A fenced head on the page must not stop the held-owner re-offer below.
                self._log_held_retry('ready_page', error)

    async def _drain_markers(self) -> None:
        # Durable hold markers outlive the in-memory set below (restarts).
        marked = await self._run_blocking('maintenance', db_executor, self.merge.marked_page, 50)
        for key, owner_id in marked:
            try:
                if owner_id:
                    await self.drain_owner(owner_id)
                await self._run_blocking('maintenance', db_executor, self.merge.release_hold, key, force=not owner_id)
            except Exception as error:
                self._log_held_retry('marker', error)

    async def _reoffer_held(self, now: float, saving: bool) -> None:
        # Every pump re-offers the owners its merge held for projection
        # depth; their rows may never surface in the 100-row page above.
        # Membership alone cannot reveal projection progress on another replica.
        # Keep only successful probes of still-held owners and force a periodic retry.
        if not saving:
            self._held_probed_at.clear()
        for owner_id in self._held_probed_at.keys() - self.merge.held_owners:
            del self._held_probed_at[owner_id]
        for owner_id in list(self.merge.held_owners):
            last = self._held_probed_at.get(owner_id)
            if saving and last is not None and now - last < REDUCED_POLL_SECONDS:
                continue
            self._held_probed_at.pop(owner_id, None)
            try:
                await self.drain_owner(owner_id)
                if saving and owner_id in self.merge.held_owners:
                    self._held_probed_at[owner_id] = now
            except Exception as error:
                self._log_held_retry('held', error)

    @property
    def recheck_compute(self):
        return self.authorize_compute

    def _receipts_ineligible(self, leases: list[LeasedWork]) -> str | None:
        """Why this flight takes no grant window; None when it may (SCA-5987 PR C)."""
        return None

    def _authorize_call(
        self,
        leases: list[LeasedWork],
        expired: threading.Event | None = None,
        observed=None,
        waits=None,
        *,
        recheck=False,
        sent=None,
    ) -> dict:
        """One fail-closed HTTP leaf; serialize shared owners across all flights."""
        waiting = waits.begin('lock') if waits is not None else None
        owners = sorted({v.item.owner_id for v in leases})
        with self._admission_lock_guard:
            entries = []
            for owner in owners:
                entry = self._admission_locks.setdefault(owner, [threading.Lock(), 0])
                entry[1] += 1
                entries.append((owner, entry))
        try:
            with contextlib.ExitStack() as stack:
                for _, entry in entries:
                    stack.enter_context(entry[0])
                if waits is not None:
                    waits.end(waiting)
                if expired is not None and expired.is_set():
                    return {}
                try:
                    authorize = self.recheck_compute if recheck else self.authorize_compute
                    asking = waits.begin('http') if waits is not None else None
                    # Before the request leaves: the server cannot decide earlier, so a grant's
                    # age measured from here never under-counts (SCA-5987 PR C).
                    sending = time.monotonic()
                    try:
                        part = (authorize(leases) or {}) if authorize else {}
                    finally:
                        if waits is not None:
                            waits.end(asking)
                    if observed is not None:
                        # Observe each grant at the actual HTTP leaf. The executor and
                        # event loop may deliver its result after other GPU work.
                        observed.update(dict.fromkeys(part.get('allowed', ()), time.monotonic()))
                    if sent is not None:
                        sent.update(dict.fromkeys(part.get('allowed', ()), sending))
                    result = {
                        'allowed': list(part.get('allowed') or []),
                        'retry_after': dict(part.get('retry_after') or {}),
                        'held_reason': dict(part.get('held_reason') or {}),
                    }
                except Exception as error:
                    worker_metrics.admission(failure_outcome(error))
                    return {}
                worker_metrics.admission('received')
                return result
        finally:
            with self._admission_lock_guard:
                for owner, entry in entries:
                    entry[1] -= 1
                    if not entry[1]:
                        del self._admission_locks[owner]

    @staticmethod
    def _merge_admission(parts: list[dict]) -> dict:
        allowed, retry_after, held_reason = [], {}, {}
        for part in parts:
            allowed += part.get('allowed', [])
            retry_after.update(part.get('retry_after', {}))
            held_reason.update(part.get('held_reason', {}))
        return {'allowed': allowed, 'retry_after': retry_after, 'held_reason': held_reason}

    def _remember_grants(self, leases: list[LeasedWork], granted_at: dict[str, float]) -> None:
        """Keep the first grant time per (segment, lease) for recheck telemetry.

        Times come from the HTTP leaf that returned each grant, so neither the owner-lock
        wait nor an earlier serialized call in the same flight ages a grant."""
        try:
            with self._admission_grants_guard:
                for lease in leases:
                    at = granted_at.get(lease.item.segment_id)
                    if at is not None:
                        self._admission_grants.setdefault((lease.item.segment_id, lease.token), at)
                while len(self._admission_grants) > ADMISSION_GRANTS_MEMO:
                    self._admission_grants.popitem(last=False)
        except Exception:
            pass

    def _forget_grants(self, leases: list[LeasedWork]) -> None:
        try:
            with self._admission_grants_guard:
                for lease in leases:
                    self._admission_grants.pop((lease.item.segment_id, lease.token), None)
        except Exception:
            pass

    def _count_rechecks(self, leases: list[LeasedWork], now: float) -> None:
        """Count each rechecked segment by its age against the proposed permit TTL.

        A segment with no remembered grant counts as outside: a permit could not
        have answered it.
        """
        try:
            within = 0
            with self._admission_grants_guard:
                for lease in leases:
                    granted = self._admission_grants.get((lease.item.segment_id, lease.token))
                    if granted is not None and now - granted <= DISPATCH_PERMIT_TTL_SECONDS:
                        within += 1
            if within:
                worker_metrics.dispatch_recheck(True, within)
            if len(leases) - within:
                worker_metrics.dispatch_recheck(False, len(leases) - within)
        except Exception:
            pass

    @staticmethod
    def _observe_grants(leases: list[LeasedWork], grant_sent: dict[str, float], lost) -> None:
        """SCA-5987 PR C coverage while the window is off: each submit's grant age, unknown and lost."""
        try:
            now = time.monotonic()
            unknown = gone = 0
            for lease in leases:
                segment = lease.item.segment_id
                if segment in lost:
                    gone += 1
                elif (sent := grant_sent.get(segment)) is None:
                    unknown += 1
                else:
                    worker_metrics.dispatch_grant_age(now - sent)
            worker_metrics.dispatch_grant_window('unknown', unknown)
            worker_metrics.dispatch_grant_window('lost', gone)
        except Exception:
            pass

    def _grant_receipts(
        self, leases: list[LeasedWork], grant_sent: dict[str, float], lost: set[str], *, eligible: bool
    ) -> GrantReceipts | None:
        """SCA-5987 PR C: this flight's lease-time grants as receipts, only with the window on.

        Off (the default), for Go flights or for a worker that cannot enforce them at the model
        handoff, None keeps every submit on the synchronous recheck.
        """
        window = dispatch_grant_max_age_seconds()
        if not window or not eligible:
            return None
        required = {
            v.item.segment_id for v in leases if cap_dispatch_enabled(v.item.owner_id, 'batch') and not v.item.shadow
        }
        if not required:
            return None
        process = getattr(self.worker, 'process_batch_deferred', self.worker.process_batch)
        try:
            accepts = 'dispatch_receipts' in inspect.signature(process).parameters
        except (TypeError, ValueError):
            accepts = False
        if not accepts:
            return None
        return GrantReceipts(
            {segment: sent for segment, sent in grant_sent.items() if segment in required},
            window,
            lost=lambda segment: segment in lost,
        )

    def _authorize_dispatch(self, leases: list[LeasedWork], loop: asyncio.AbstractEventLoop) -> dict:
        """Recheck one ASR dispatch, synchronously from the model thread."""
        started = time.monotonic()
        self._count_rechecks(leases, started)
        waits = _AdmissionWaits()
        try:
            return self._recheck_dispatch(leases, loop, waits)
        finally:
            waits.add('total', time.monotonic() - started)
            worker_metrics.dispatch_admission_wait(waits.snapshot())

    def _recheck_dispatch(self, leases: list[LeasedWork], loop: asyncio.AbstractEventLoop, waits) -> dict:
        with self.timings.measure('dispatch_admission'):
            if self._draining_dispatch is not None:
                if not self._draining_dispatch.done():
                    return {}
                self._draining_dispatch = None
            enabled = dispatch_overlap_enabled() and admission_parallel_calls_enabled()
            candidate = None
            if enabled and self.flights > 1:
                peek = getattr(self.worker, 'dispatch_vad_candidate', None)
                candidate = peek() if peek else None
            if enabled and (len(leases) > ADMISSION_LEASES_PER_CALL or candidate):
                calls = -(-len(leases) // ADMISSION_LEASES_PER_CALL)
                deadline = time.monotonic() + ADMISSION_CALL_TIMEOUT_SECONDS * calls
                result, stale = self._dispatch_wave(leases, loop, deadline, candidate, waits=waits)
                if stale:
                    # Refresh only grants stranded behind someone else's GPU work.
                    # Denials retain their reason and retry delay, and settled grants
                    # outside this subset do not repeat their ledger observation.
                    result['allowed'] = [segment for segment in result['allowed'] if segment not in stale]
                    with self.timings.measure('dispatch_refresh'):
                        refresh, _ = self._dispatch_wave(
                            [lease for lease in leases if lease.item.segment_id in stale], loop, deadline, waits=waits
                        )
                    result = self._merge_admission([result, refresh])
                return result
            return self._merge_admission(
                [
                    self._authorize_call(leases[start : start + ADMISSION_LEASES_PER_CALL], waits=waits, recheck=True)
                    for start in range(0, len(leases), ADMISSION_LEASES_PER_CALL)
                ]
            )

    def _dispatch_wave(self, leases, loop, deadline, candidate=None, waits=None):
        if time.monotonic() >= deadline:
            worker_metrics.admission('timeout')
            return {}, set()
        expired = threading.Event()
        observed: dict[str, float] = {}
        pending = asyncio.run_coroutine_threadsafe(
            self._authorize_flight(leases, expired, observed if candidate else None, waits, recheck=True), loop
        )
        try:
            run_vad = getattr(self.worker, 'run_prepared_vad', None)
            handoff = run_vad(candidate, pending) if candidate and run_vad else None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            blocked = time.monotonic() if waits is not None else 0.0
            try:
                result = pending.result(timeout=remaining)
            finally:
                if waits is not None:
                    waits.add('overlap_wait', time.monotonic() - blocked)
        except TimeoutError:
            worker_metrics.admission('timeout')
            expired.set()
            self._draining_dispatch = pending
            return {}, set()
        except BaseException:
            # Fatal CUDA or cancellation never authorizes ASR with a delayed response.
            expired.set()
            self._draining_dispatch = pending
            raise
        stale = {segment for segment, answered in observed.items() if answered < handoff} if handoff else set()
        return result, stale

    async def _authorize_flight_timed(self, leases: list[LeasedWork], observed=None, sent=None) -> dict:
        with self.timings.measure('admission'):
            return await self._authorize_flight(leases, observed=observed, sent=sent)

    async def _authorize_flight(
        self,
        leases: list[LeasedWork],
        expired: threading.Event | None = None,
        observed=None,
        waits=None,
        *,
        recheck=False,
        sent=None,
    ) -> dict:
        """Pack first-seen owners; run only owner-disjoint calls together.

        Orchestration stays on the event loop, with at most four HTTP leaves
        in the dedicated pool. The number of calls and serial timeout bound
        remain ceil(leases / cap), including a single owner's large flight.
        """

        parallel = admission_parallel_calls_enabled()
        cap = ADMISSION_LEASES_PER_CALL
        ordered = leases
        if parallel:
            groups: dict[str, list[LeasedWork]] = {}
            for lease in leases:
                groups.setdefault(lease.item.owner_id, []).append(lease)
            ordered = [lease for group in groups.values() for lease in group]
        # Spend unused space in the last call at earlier owner boundaries.
        # E.g. AAA|BB can overlap, whereas AAAB|B must wait for B twice.
        slack = -len(ordered) % cap if parallel else 0
        pending = []
        start = 0
        while start < len(ordered):
            end = min(start + cap, len(ordered))
            if end < len(ordered):
                for cut in range(end, end - slack - 1, -1):
                    if ordered[cut - 1].item.owner_id != ordered[cut].item.owner_id:
                        slack -= end - cut
                        end = cut
                        break
            pending.append(ordered[start:end])
            start = end
        parts = []
        while pending and not (expired is not None and expired.is_set()):
            wave, remaining, owners = [], [], set()
            for call in pending:
                call_owners = {v.item.owner_id for v in call}
                if len(wave) < (4 if parallel else 1) and owners.isdisjoint(call_owners):
                    wave.append(call)
                else:
                    remaining.append(call)
                # A later call must not overtake an earlier, blocked call
                # for the same owner, even when it could join this wave.
                owners.update(call_owners)
            parts.extend(
                await asyncio.gather(
                    *(
                        run_blocking(
                            admission_executor,
                            self._authorize_call,
                            call,
                            expired,
                            observed,
                            waits,
                            recheck=recheck,
                            sent=sent,
                        )
                        for call in wave
                    )
                )
            )
            pending = remaining
        return self._merge_admission(parts)

    @staticmethod
    def _log_held_retry(scope: str, error: Exception) -> None:
        logger.warning(
            'event=batch_merge action=held_reoffer outcome=retry scope=%s exception_type=%s count=1',
            scope,
            type(error).__name__,
        )

    @with_batch_privacy_attempt
    async def _flight(self, stop_event: asyncio.Event | None, *, borrow_when_fresh_busy: bool = False) -> int:
        now = time.time()
        snapshot = (
            self.capacity()
            if self.capacity
            else PoolCapacity(observed_at=now, available_slots=self.batch_size, reserved_fresh_slots=self.batch_size)
        )

        def claim():
            if stop_event is not None and stop_event.is_set():
                return []
            if borrow_when_fresh_busy:
                return self.scheduler.pull(time.time(), self.batch_size, capacity=snapshot, borrow_when_fresh_busy=True)
            return self.scheduler.pull(time.time(), self.batch_size, capacity=snapshot)

        leases = await self._run_blocking('pull', db_executor, claim)
        if not leases:
            if self.shadow is not None:
                try:
                    return await self.shadow.run_once(self, capacity=snapshot)
                except FatalGpuError:
                    raise
                except Exception as error:
                    logger.info('event=batch_shadow_worker outcome=error exception_type=%s', type(error).__name__)
            return 0
        self._normal_flights += 1
        cycle = _CYCLE_CLAIMED.get()
        if cycle is not None:
            cycle[0] = True
        claimed = leases
        scheduler = self.scheduler
        self._held.update((v.item.segment_id, (scheduler, v)) for v in claimed)
        done = asyncio.Event()
        lost: set[str] = set()
        renew = asyncio.create_task(self._renew(leases, done, lost))
        prepared = None
        watching = None
        try:
            if self.shadow is not None:
                try:
                    await self.shadow.close()
                except Exception:
                    pass  # Shadow control failure cannot interrupt ordinary work.
            required = [
                v for v in leases if v.item.requires_compute_admission or cap_dispatch_enabled(v.item.owner_id, 'batch')
            ]
            # Send times of this flight's lease-time grants (SCA-5987 PR C), on this process's
            # monotonic clock. Per flight and per lease, so a re-leased unit never inherits one.
            grant_sent: dict[str, float] = {}
            # Only Python-fenced flights: a Go flight publishes without the persist fence.
            grant_window_eligible = self._receipts_ineligible(leases) is None
            if required:
                receipt = {}
                try:
                    if self.authorize_compute is None:
                        self.authorize_compute = compute_client_from_env()
                except Exception:
                    pass  # Missing configuration is a policy denial, never GPU permission.
                granted_at: dict[str, float] = {}
                if self.authorize_compute:
                    calls = -(-len(required) // ADMISSION_LEASES_PER_CALL)
                    try:
                        receipt = await asyncio.wait_for(
                            self._authorize_flight_timed(required, observed=granted_at, sent=grant_sent),
                            timeout=ADMISSION_CALL_TIMEOUT_SECONDS * calls,
                        )
                    except Exception as error:
                        worker_metrics.admission(failure_outcome(error))
                        receipt = {}
                else:
                    worker_metrics.admission('unconfigured')
                permitted = set(receipt.get('allowed') or [])
                # A grant this flight's lease-time admission did not return is no grant.
                for segment in set(grant_sent) - permitted:
                    del grant_sent[segment]
                if permitted:
                    self._remember_grants(required, {k: v for k, v in granted_at.items() if k in permitted})
                retries = receipt.get('retry_after') or {}
                held_reason = receipt.get('held_reason') or {}
                for lease in required:
                    if lease.item.segment_id not in permitted:
                        lost.add(lease.item.segment_id)
                        await self._run_blocking(
                            'publication',
                            db_executor,
                            self.scheduler.defer,
                            lease.item.segment_id,
                            lease.token,
                            time.time(),
                            retries.get(lease.item.segment_id, 30),
                            held_reason=held_reason.get(lease.item.segment_id),
                            admission_refused=True,
                        )
                leases = [v for v in leases if v.item.segment_id not in lost]
                if not leases:
                    return 0
            dispatch_kwargs = {}
            receipts = None
            dispatch_retries = {}
            if any(cap_dispatch_enabled(v.item.owner_id, 'batch') for v in leases):

                loop = asyncio.get_running_loop()

                def authorize_dispatch(segments):
                    """Map each requested segment to its bounded hold reason.

                    ``None`` is an allow; any string, including '' for an
                    unevaluated unit, is a hold: missing policy authority never
                    becomes provider permission.
                    """
                    selected = [v for v in leases if v.item.segment_id in segments]
                    if not isinstance(receipts, GrantReceipts):
                        # Window off or not offered: this submit rechecks, and
                        # its grant age is observed here. With GrantReceipts the worker observes at assembly.
                        self._observe_grants(selected, grant_sent, lost)
                    receipt = {}
                    if self.authorize_compute is not None:
                        receipt = self._authorize_dispatch(selected, loop)
                    else:
                        worker_metrics.admission('unconfigured')
                    permitted = set(receipt.get('allowed') or [])
                    if dispatch_overlap_enabled() and admission_parallel_calls_enabled():
                        permitted.difference_update(lost)
                    held = receipt.get('held_reason') or {}
                    retries = receipt.get('retry_after') or {}
                    for segment in segments:
                        if segment not in permitted and segment in retries:
                            dispatch_retries[segment] = retries[segment]
                    return {segment: (None if segment in permitted else held.get(segment, '')) for segment in segments}

                dispatch_kwargs['authorize_dispatch'] = authorize_dispatch
                receipts = self._grant_receipts(leases, grant_sent, lost, eligible=grant_window_eligible)
                if receipts is not None:
                    dispatch_kwargs['dispatch_receipts'] = receipts
            prepare = getattr(self.worker, 'prepare_first', None)
            if prepare is not None and not (stop_event is not None and stop_event.is_set()):
                prepared = prepare([v.item for v in leases if v.item.segment_id not in lost])
            if prepared is not None:
                if dispatch_overlap_enabled() and admission_parallel_calls_enabled() and self.flights > 1:
                    offer = getattr(self.worker, 'offer_vad', None)
                    if offer:
                        segment_ids = prepared.segment_ids
                        offer(
                            prepared, lambda: lost.isdisjoint(segment_ids) and not (stop_event and stop_event.is_set())
                        )

                async def discard_invalid_preparation(handle):
                    while lost.isdisjoint(handle.segment_ids) and not (stop_event is not None and stop_event.is_set()):
                        await asyncio.sleep(0.1)
                    # Cancellation is immediate for queued work. Running SDK
                    # calls retain their reservation until the lane's final
                    # drain, and cannot be reused by a replacement attempt.
                    handle.cancel()

                watching = asyncio.create_task(discard_invalid_preparation(prepared))
            skipped: set[str] = set()
            try:
                async with self._gpu:
                    # Preparation belongs to the waiting lane. Once dispatch
                    # starts, the current bounded chain drains on stop/loss;
                    # cancelling a queued first fetch here would fake a failure.
                    if watching is not None:
                        watching.cancel()
                        watched = asyncio.gather(watching, return_exceptions=True)
                        try:
                            await asyncio.shield(watched)
                        except asyncio.CancelledError:
                            await _drain_task(watched)
                            raise
                        watching = None
                    if stop_event is not None and stop_event.is_set() and self.flights > 1:
                        # Claimed behind a sibling's chain when SIGTERM or a
                        # fatal GPU error arrived: refund without an attempt
                        # charge rather than start another chain. Leases marked
                        # lost by a timed-out renewal are refunded too: the
                        # token may still be ours, and defer is fenced by
                        # owns_lease, so another owner's job is never touched.
                        for lease in leases:
                            try:
                                await self._run_blocking(
                                    'publication',
                                    db_executor,
                                    self.scheduler.defer,
                                    lease.item.segment_id,
                                    lease.token,
                                    time.time(),
                                    1,
                                )
                            except Exception as error:
                                logger.error(
                                    'event=batch_flight outcome=lease_recovery exception_type=%s',
                                    type(error).__name__,
                                )
                        return 0
                    skipped = set(lost)
                    if prepared is not None:
                        # A queued decode may have been cancelled on stop/lease
                        # loss. Never let it become this or a replacement attempt.
                        if prepared.cancelled or not skipped.isdisjoint(prepared.segment_ids):
                            skipped.update(prepared.segment_ids)
                            # The fetch may already be running and cannot be
                            # cancelled. Final cleanup drains it after GPU unlock,
                            # with its reservation and lease renewal still held.
                            prepared.cancel()
                        else:
                            dispatch_kwargs['prepared'] = prepared
                    process = getattr(self.worker, 'process_batch_deferred', self.worker.process_batch)
                    compute = asyncio.create_task(
                        self._run_blocking(
                            # The HPA sizes on worker_flight: idle-only release must not buy a GPU.
                            (
                                'worker_flight_deep'
                                if all(v.item.priority >= Priority.DEEP for v in leases)
                                else 'worker_flight'
                            ),
                            sync_executor,
                            process,
                            [v.item for v in leases if v.item.segment_id not in skipped],
                            **dispatch_kwargs,
                        )
                    )
                    # Cancelling an asyncio wrapper does not stop CUDA. Keep renewal
                    # and the GPU slot until the bounded model operation finishes.
                    try:
                        results = await asyncio.shield(compute)
                    except asyncio.CancelledError:
                        results = await _drain_task(compute)
                        if callable(getattr(results, 'close', None)):
                            await _drain_task(
                                asyncio.shield(asyncio.create_task(run_blocking(sync_executor, results.close)))
                            )
                        raise
                # CUDA is quiescent and the next lane may compute. Leases stay
                # renewed until every write and fenced publication has settled.
                if callable(getattr(results, 'settle', None)):
                    settling = asyncio.create_task(self._run_blocking('persist_settle', sync_executor, results.settle))
                    try:
                        results = await asyncio.shield(settling)
                    except asyncio.CancelledError:
                        await _drain_task(settling)
                        raise
            except FatalGpuError:
                # The whole GPU flight is uncertain. Return every owned lease
                # without charging an attempt; preserve its ordered position.
                for lease in leases:
                    try:
                        await self._run_blocking(
                            'publication',
                            db_executor,
                            self.scheduler.defer,
                            lease.item.segment_id,
                            lease.token,
                            time.time(),
                        )
                    except Exception as error:
                        # A revoked owner / ambiguous DB response must not stop
                        # us refunding siblings. Lease recovery remains durable.
                        logger.error(
                            'event=batch_gpu_restart outcome=lease_recovery exception_type=%s', type(error).__name__
                        )
                raise
            except Exception as error:
                logger.error('event=batch_chain outcome=retry exception_type=%s', type(error).__name__)
                results = []
            finally:
                if receipts is not None:
                    # A closed flight drops its grants.
                    receipts.close()
            result_map = {v.segment_id: v for v in results}
            for segment, result in result_map.items():
                if isinstance(result, HeldWork) and segment in dispatch_retries:
                    result_map[segment] = replace(result, retry_after=dispatch_retries[segment])
            if len(result_map) != len(results) or not set(result_map).issubset(v.item.segment_id for v in leases):
                raise ValueError('worker returned duplicate or foreign results')
            # A renewal may recover after a waiting attempt was cancelled.
            # Never interpret its intentionally absent result as a GPU failure.
            for lease in leases:
                if lease.item.segment_id in skipped:
                    try:
                        await self._run_blocking(
                            'publication',
                            db_executor,
                            self.scheduler.defer,
                            lease.item.segment_id,
                            lease.token,
                            time.time(),
                            1,
                        )
                    except Exception as error:
                        logger.error(
                            'event=batch_flight outcome=lease_recovery exception_type=%s', type(error).__name__
                        )
            active = [v for v in leases if v.item.segment_id not in skipped]
            await self._publish_flight(active, result_map, lost)
            return len(active)
        except FatalGpuError:
            raise  # Its handler already refunded every lease without an attempt charge.
        except Exception:
            # Nothing else will touch these leases before LEASE_SECONDS expiry.
            # Release is fenced, so published, deferred or re-leased work is untouched.
            await self._release(claimed)
            raise
        finally:
            try:
                if watching is not None:
                    watching.cancel()
                    await _drain_task(asyncio.gather(watching, return_exceptions=True))
                if prepared is not None:
                    cleanup = asyncio.create_task(run_blocking(sync_executor, prepared.close))
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        await _drain_task(cleanup)
                        raise
            finally:
                self._forget_grants(claimed)
                for lease in claimed:
                    # A later flight may have re-claimed this segment; keep its entry.
                    if self._held.get(lease.item.segment_id, (None, None))[1] is lease:
                        del self._held[lease.item.segment_id]
                self._normal_flights -= 1
                done.set()
                await _drain_task(asyncio.shield(renew))

    async def refund_held(self) -> int:
        """Shutdown deadline: hand back every lease a flight still holds.

        Like the fatal-GPU path, the refund charges no attempt and makes the
        unit claimable again at once. Each defer is fenced by its token, so a
        flight that already published (or lost its lease) is untouched, and
        the abandoned flight's own later publication is refused.
        """
        refunded = 0
        for scheduler, lease in list(self._held.values()):
            try:
                if await run_blocking(db_executor, scheduler.defer, lease.item.segment_id, lease.token, time.time(), 1):
                    refunded += 1
            except Exception as error:
                # Lease expiry remains the durable fallback for this unit.
                logger.error('event=batch_drain_deadline outcome=refund_error exception_type=%s', type(error).__name__)
        return refunded

    async def _release(self, leases: list[LeasedWork]) -> None:
        for lease in leases:
            try:
                await self._run_blocking(
                    'publication', db_executor, self.scheduler.release, lease.item.segment_id, lease.token, time.time()
                )
            except Exception as error:
                # Ambiguous release leaves lease expiry as the durable fallback.
                logger.error('event=batch_flight outcome=lease_release exception_type=%s', type(error).__name__)

    @contextlib.asynccontextmanager
    async def _owner_serial(self, owner_id: str):
        """Per-owner mutual exclusion; the entry lives only while someone holds or waits."""
        entry = self._owner_locks.get(owner_id)
        if entry is None:
            entry = self._owner_locks[owner_id] = [asyncio.Lock(), 0]
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if not entry[1]:
                self._owner_locks.pop(owner_id, None)

    async def _bounded_map(self, function, values) -> list:
        """Run ``function`` over ``values`` with at most publish_concurrency in flight."""
        gate = asyncio.Semaphore(self.publish_concurrency)

        async def one(value):
            async with gate:
                return await function(value)

        # Every sibling settles before an error propagates: no orphaned drains.
        outcomes = await asyncio.gather(*(one(value) for value in values), return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
        return outcomes

    async def _drain_ready_owners(self, ready: list[str]) -> None:
        """Maintenance: discover owners with result_ready work, drain each once."""

        async def owner_of(segment: str) -> str | None:
            if self.publish_concurrency > 1 and segment in self._segment_owners:
                return self._segment_owners[segment]
            job = await self._run_blocking(
                'maintenance', db_executor, self.scheduler.store.run, lambda tx: tx.get('jobs', segment)
            )
            owner_id = job.get('owner_id') if job else None
            if owner_id:
                self._remember_owner(segment, owner_id)
            return owner_id

        if self.publish_concurrency <= 1:
            owners: list[str] = []
            for segment in ready:
                owner_id = await owner_of(segment)
                if owner_id and owner_id not in owners:
                    owners.append(owner_id)
                    await self.drain_owner(owner_id)
            return
        found = await self._bounded_map(owner_of, ready)
        # First-seen order; one drain per owner, owners drained concurrently.
        await self._bounded_map(self.drain_owner, list(dict.fromkeys(v for v in found if v)))

    def _remember_owner(self, segment_id: str, owner_id: str) -> None:
        """Bounded segment -> owner memo. A segment's owner is immutable after
        admission, so a stale entry can only cause a harmless fenced drain probe."""
        self._segment_owners[segment_id] = owner_id
        self._segment_owners.move_to_end(segment_id)
        while len(self._segment_owners) > SEGMENT_OWNER_MEMO:
            self._segment_owners.popitem(last=False)

    async def _publish(self, lease: LeasedWork, result_map: dict, lost: set[str]) -> bool:
        """One fenced transition. True only when the owner's ordered merge may advance."""
        segment = lease.item.segment_id
        if segment in lost:
            try:
                current = await asyncio.wait_for(
                    self._run_blocking(
                        'renew', db_executor, self.scheduler.heartbeat, segment, lease.token, time.time()
                    ),
                    timeout=HEARTBEAT_TIMEOUT_SECONDS,
                )
            except Exception:
                current = False
            if not current:
                return False
            lost.discard(segment)
        try:
            result = result_map.get(segment)
            if isinstance(result, HeldWork):
                await self._run_blocking(
                    'publication',
                    db_executor,
                    getattr(self.scheduler, 'defer_authorized', self.scheduler.defer),
                    segment,
                    lease.token,
                    time.time(),
                    result.retry_after,
                    held_reason=result.reason or None,
                    admission_refused=True,
                )
                return False
            if isinstance(result, ValidationFailureWork):
                return bool(
                    await self._run_blocking(
                        'publication',
                        db_executor,
                        self.scheduler.fail,
                        segment,
                        lease.token,
                        time.time(),
                        worker_failure={'stage': result.stage, 'reason': result.reason},
                        measured_held_vad_speech_seconds=result.measured_held_vad_speech_seconds,
                        worker_vad_receipt=result.worker_vad_receipt,
                    )
                )
            if isinstance(result, RecoveryWork):
                return bool(
                    await self._run_blocking(
                        'publication',
                        db_executor,
                        self.scheduler.fail,
                        segment,
                        lease.token,
                        time.time(),
                        quarantine=True,
                        padded_retry_empty=result.padded_retry_empty,
                        padded_retry=result.padded_retry,
                        worker_failure={'stage': 'assemble_words', 'reason': result.reason},
                        measured_held_vad_speech_seconds=result.measured_held_vad_speech_seconds,
                        worker_vad_receipt=result.worker_vad_receipt,
                    )
                )
            if result is None or isinstance(result, FailedWork):
                return bool(
                    await self._run_blocking(
                        'publication',
                        db_executor,
                        self.scheduler.fail,
                        segment,
                        lease.token,
                        time.time(),
                        measured_held_vad_speech_seconds=(
                            result.measured_held_vad_speech_seconds if result is not None else None
                        ),
                        worker_vad_receipt=result.worker_vad_receipt if result is not None else None,
                    )
                )
            return bool(
                await self._run_blocking(
                    'publication', db_executor, self.scheduler.complete, result, lease.token, time.time()
                )
            )
        except Exception as error:
            # One revoked owner or ambiguous DB reply cannot suppress
            # unrelated results in the same compute batch. Durable
            # lease/log recovery decides this item's next transition.
            lost.add(segment)
            logger.error('event=batch_completion outcome=retry exception_type=%s', type(error).__name__)
            return False

    async def _drain_after_publication(self, owner_id: str) -> None:
        try:
            await self.drain_owner(owner_id)
        except Exception as error:
            # The transition is durable; maintenance and serving drain later.
            logger.error('event=batch_merge outcome=retry exception_type=%s', type(error).__name__)
            if merge_wait.retryable(error) and merge_wait.timer_on(owner_id):
                # Head-wait timer (rule commit_wake): one more try shortly, instead of only at the owner's
                # next unit or when a discovery pass reaches the owner. The timer retries on its own
                # bounded schedule; a privacy fence, which refuses again every time, gets no timer.
                self._wait_timers.arm(owner_id, time.time() + DRAIN_RETRY_SECONDS)

    async def _publish_flight(self, leases: list[LeasedWork], result_map: dict, lost: set[str]) -> None:
        """Publish one flight's results.

        Each transition stays an independent lease-fenced transaction. Owners
        publish concurrently (bounded); an owner's transitions all land before
        its single ordered drain, which the per-owner lock serializes with every
        other drain this pump runs. ``publish_concurrency == 1`` is the legacy
        serial path: lease order, one drain after each accepted transition.
        """
        if self.publish_concurrency <= 1:
            for lease in leases:
                if await self._publish(lease, result_map, lost):
                    await self._drain_after_publication(lease.item.owner_id)
            return
        gate = asyncio.Semaphore(self.publish_concurrency)
        by_owner: dict[str, list[LeasedWork]] = {}
        for lease in leases:
            self._remember_owner(lease.item.segment_id, lease.item.owner_id)
            by_owner.setdefault(lease.item.owner_id, []).append(lease)

        async def publish_one(lease: LeasedWork) -> bool:
            async with gate:
                return await self._publish(lease, result_map, lost)

        async def publish_owner(owner_id: str, owned: list[LeasedWork]) -> None:
            accepted = await asyncio.gather(*(publish_one(lease) for lease in owned))
            if any(accepted):
                async with gate:
                    await self._drain_after_publication(owner_id)

        await asyncio.gather(*(publish_owner(owner_id, owned) for owner_id, owned in by_owner.items()))

    async def sample_metrics(self) -> None:
        """One complete queue-age sample; failures keep the last values and freshness."""
        if self.metrics:
            await run_blocking(db_executor, self.metrics.refresh, self.scheduler.store, time.time())

    async def drain_owner(self, owner_id: str) -> None:
        # Same-owner commits are strictly serial and capture-ordered: the merge
        # transaction picks the owner's first pending entry, and this lock keeps
        # two drains in this pump from racing on the owner's log tail.
        async with self._owner_serial(owner_id):
            for _ in range(100):
                entry = await self._run_blocking(
                    'ordered_merge', db_executor, self.merge.commit_next, owner_id, time.time()
                )
                if entry is None:
                    # Refused only because a ready row is still inside the head wait: try again when
                    # it ends, instead of at this owner's next unit or the next discovery pass.
                    due = self.merge.wait_due(owner_id)
                    # A released owner can re-enter the held set before the next maintenance tick.
                    if owner_id not in self.merge.held_owners:
                        self._held_probed_at.pop(owner_id, None)
                        if due is not None:
                            self._wait_timers.arm(owner_id, due)
                    return
                # A publication or marker drain advanced the owner since its last probe.
                self._held_probed_at.pop(owner_id, None)
                if self.on_committed:
                    await self._run_blocking('projection', sync_executor, self.on_committed, entry)
