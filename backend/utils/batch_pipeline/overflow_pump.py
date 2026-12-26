"""GPU-capacity overflow to batch STT vendors: one rule for every recording (SCA-5986).

Outside idle allowance processing, a GPU-capable unit that has waited for the GPU longer than ``BATCH_VENDOR_OVERFLOW_ENTER_SECONDS``
moves to a vendor, oldest first, whatever its priority. The GPU keeps serving in priority order;
the vendors take whatever has waited longest. A vendor takes a unit only into a free fleet-wide
in-flight slot (``VendorHealthService.reserve_slot``), so overflow can never send a vendor more than its
bound; a unit that does not fit stays in the GPU ring and waits for the GPU or the next free slot.

Admission decides once whether a unit may ever move (contract (c)): inside the vendor-routing cohort,
with the owner's legacy sync draining or dark, a unit that starts on the GPU while the served table
lists a capable vendor for its language is stamped ``overflow_language``. A unit without the stamp
(outside the cohort, legacy on, the GPU floor share, a GPU-only language, admitted before this
build) never moves. The cohort is re-checked at the current percent, so a ramp rollback stops moves.

Each move is one transaction: on its own fresh reads it moves the unit only if it is still ready,
admissible, never offered to GPU compute admission (``unattempted``: no GPU allowance reserved),
past the threshold, inside the cohort at the current percent, and still linked in its owner's FIFO.
It takes the unit out of the ring (``scheduler.unlink_ready_in_transaction``: a head as a lease
does, a later unit spliced after its ready predecessor, so an unstamped or GPU-only head never
blocks the stamped units behind it), writes the provider route an admission-time vendor start
writes (``route_selection._as_stt_route``), bumps the owner revision and arms the provider-stt
outbox row; the wake follows the commit, and a lost wake is re-woken by the outbox sweep. The moved
unit also takes the merge class provider admission stamps (``fresh_on_vendor_route``), and a unit
the merge would hold on the vendor route does not move. A scanned
row the pump cannot move leaves the scan (``settle_in_transaction``), so it never holds the prefix.
A row whose move or settle raises cannot be written that way, so it stays in the scan; the guarded scan
reads past it and resumes after it on the next pass (SCA-7909). When the privacy fence refused the write
(``BatchPrivacyBlocked``), the fence-exempt, overflow_due_at-only ``defer_privacy_blocked_overflow`` takes
the row out of the scan for the record defer's window, ``RECORD_DRAIN_PRIVACY_DEFER_SECONDS`` (#27881).
Any other error leaves the row as it is.

A pass runs at most once per ``PUMP_INTERVAL_SECONDS`` fleet-wide (a Redis token): after each
provider-stage delivery, which frees a slot, and from the enrichment maintenance sweep (every 2 min).
``BATCH_VENDOR_OVERFLOW_ENABLED=false`` stops it; every unit then stays on the GPU.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import logging
import time
from typing import Any, Callable, cast

from config import batch_pipeline_ambient as ambient
from config.batch_pipeline import (
    FRESH_CAPTURE_LAG_SECONDS,
    Priority,
    provider_backlog_held,
    provider_fresh_capture_lag_seconds,
    provider_merge_membership_enabled,
)
from config.batch_pipeline_vendor_overflow import overflow_enabled, thresholds
from config.record_drain import record_drain_privacy_defer_seconds
from config.policy import BatchUnitPolicy
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import AGED_READY_SCAN_LIMIT, is_admissible_ready
from database.guarded_scan import GuardedScan, Outcome
from utils.batch_pipeline import vendor_admission as admission
from utils.batch_pipeline import vendor_route_contracts as contracts
from utils.batch_pipeline import vendor_route_metrics as metrics
from utils.batch_pipeline.provider_stt_admission import (
    ELIGIBILITY_SOURCE_FIELD,
    ELIGIBILITY_SOURCE_OVERFLOW,
    ELIGIBLE_AT_FIELD,
    OVERFLOW_DUE_FIELD,
    OVERFLOW_LANGUAGE_FIELD,
    PENDING,
    ProviderService,
    SttRoute,
)
from utils.batch_pipeline.scheduler import owner_key, unlink_ready_in_transaction

logger = logging.getLogger(__name__)

PUMP_INTERVAL_SECONDS = 5.0
# Moves per pass; with the 5 s pacing this is far above any vendor's slot bound.
MAX_MOVES_PER_PASS = 32
# Pages one pass reads past rows that stay in the scan (a move or settle that raised or was refused, a
# unit waiting for a slot). 2026-12-09: 100 such rows of 4 privacy-blocked owners filled the only page
# and no unit moved for hours. Past this bound the next pass resumes from the guarded scan's cursor, so
# a longer head of stuck rows costs passes, not a stall; #27885 read up to 8 pages with no cursor.
STUCK_SCAN_PAGES = 4
# Rows that left the scan (moved, settled or privacy-deferred, #27965) do not end the pass early: moves are
# capped by MAX_MOVES_PER_PASS and free slots, and reads by STUCK_SCAN_PAGES, so a head of 120 deferred
# rows clears in one pass.
PUMP_SCAN = GuardedScan(
    'vendor_overflow_pump',
    page_size=AGED_READY_SCAN_LIMIT,
    max_pages=STUCK_SCAN_PAGES,
    progress_budget=STUCK_SCAN_PAGES * AGED_READY_SCAN_LIMIT,
)


@dataclass
class PumpPass:
    scanned: int = 0
    moved: int = 0
    # Scanned rows that could not move, taken out of the scan: re-dated to their wait's end, or unstamped.
    settled: int = 0
    # Rows the privacy fence refused, taken out of the scan by the fence-exempt overflow_due_at defer.
    deferred: int = 0


def waited_since(job: dict) -> float:
    """When the unit last became runnable on the GPU: admission, or a later deferral's end."""
    enqueued = float(job.get('enqueued_at') or 0.0)
    available = job.get('available_at')
    return max(enqueued, float(available)) if isinstance(available, (int, float)) else enqueued


def admission_lag(job: dict) -> float:
    """Capture end to admission, the lag both admissions class a unit on; the GPU wait is not in it."""
    return (
        float(job.get('enqueued_at') or 0.0)
        - float(job.get('capture_at') or 0.0)
        - float(job.get('duration_seconds') or 0.0)
    )


def fresh_on_vendor_route(job: dict) -> bool:
    """The merge class the moved unit carries: what a vendor start at its admission would have stamped.

    GPU admission classes a unit fresh within ten minutes of capture, provider admission within a
    day (``provider_fresh_capture_lag_seconds``), because a provider row that is not fresh is held
    with the provider backlog and has no other way to commit. A moved unit that kept the GPU stamp
    was transcribed by the vendor and never merged.
    """
    if job.get('fresh_capture') is True or not provider_merge_membership_enabled():
        return job.get('fresh_capture') is True
    return admission_lag(job) <= provider_fresh_capture_lag_seconds()


def movable(job: dict, now: float, cutoff: float) -> bool:
    """The pump's rule on one row; the move transaction checks it again on the fresh read."""
    return (
        bool(job)
        and job.get('state') == 'ready'
        and job.get('priority') != Priority.BACKLOG
        and not job.get('idle_backlog')
        and not ambient.late(job)
        and isinstance(job.get(OVERFLOW_LANGUAGE_FIELD), str)
        and bool(job[OVERFLOW_LANGUAGE_FIELD])
        and (job.get('compute_decision') or {}).get('outcome') == 'unattempted'
        and is_admissible_ready(job, now)
        and waited_since(job) <= cutoff
        # A unit the merge would hold on the vendor route stays on the GPU.
        and (fresh_on_vendor_route(job) or not provider_backlog_held())
    )


def move_in_transaction(
    tx: Any,
    segment_id: str,
    service: str,
    *,
    now: float,
    cutoff: float,
    outbox: Any,
    wakes: dict[str, str],
    in_cohort: Callable[[dict], bool] = lambda job: True,
) -> bool:
    """Move one waiting GPU unit to ``service`` (see the module docstring); False changes nothing.

    Every predicate is checked on this transaction's fresh reads: the rule, the cohort at the
    current percent, and the unit's link in its owner's FIFO.
    """
    job = tx.get('jobs', segment_id)
    if not movable(job, now, cutoff) or not in_cohort(job):
        return False
    language = job[OVERFLOW_LANGUAGE_FIELD]
    if not unlink_ready_in_transaction(tx, job):
        return False
    policy = BatchUnitPolicy.from_dict(job['policy'])
    if provider_merge_membership_enabled() and job.get('fresh_capture') is not True:
        job['fresh_capture'] = fresh_on_vendor_route(job)
        if job['fresh_capture'] and admission_lag(job) > FRESH_CAPTURE_LAG_SECONDS:
            # Fresh for the merge only, as provider admission stamps it (enqueue_in_transaction).
            job['late_upload'] = True
    route = SttRoute(
        'provider',
        'byok' if policy.provider_reason == 'byok' else 'none',
        cast(ProviderService, service),
        language[:16],
    )
    job.update(
        {
            'state': PENDING,
            'stt_route': asdict(route),
            'policy': replace(
                policy, stt_route='provider', provider_reason=route.provider_reason, provider_service=service
            ).to_dict(),
            # The shape an admission-time vendor start writes (provider_stt_admission.enqueue_in_transaction).
            'requires_compute_admission': False,
            'next': '',
            'attempt': 0,
            'token': '',
            'lease_until': 0.0,
            'available_at': now,
            'merge_pending': True,
            ELIGIBLE_AT_FIELD: now,
            ELIGIBILITY_SOURCE_FIELD: ELIGIBILITY_SOURCE_OVERFLOW,
            'vendor_overflow': {'moved_at': now, 'from_priority': int(job['priority']), 'language': language},
        }
    )
    # Dropping the stamp takes the unit out of the pump's query for good.
    for name in (
        OVERFLOW_LANGUAGE_FIELD,
        OVERFLOW_DUE_FIELD,
        'compute_decision',
        'admission_refusals',
        'retry_started_at',
        'shared_gpu_key',
    ):
        job.pop(name, None)
    tx.put('jobs', segment_id, job)
    key = owner_key(job['owner_id'])
    owner = tx.get('owners', key)
    owner['revision'] = owner.get('revision', 0) + 1
    tx.put('owners', key, owner)
    result = outbox.enqueue(segment_id, job['owner_id'], {'segment_id': segment_id}, now, tx=tx, now=now)
    if result.wake_token:
        wakes[result.row_id] = result.wake_token
    return True


def settle_in_transaction(tx: Any, segment_id: str, *, now: float, enter_seconds: float) -> bool:
    """Take a due row the pump could not move out of the scan, so it never blocks the bounded prefix.

    A row whose wait is not over (a later deferral, or a raised threshold) is re-dated to when it
    is; any other (outside the cohort now, not admissible, no vendor for its language) loses its
    stamp and stays on the GPU, today's routing. False changes nothing.
    """
    job = tx.get('jobs', segment_id)
    if not job or job.get('state') != 'ready' or not isinstance(job.get(OVERFLOW_DUE_FIELD), (int, float)):
        return False
    wait_ends = waited_since(job) + enter_seconds
    if wait_ends > now:
        job[OVERFLOW_DUE_FIELD] = wait_ends
    else:
        job.pop(OVERFLOW_LANGUAGE_FIELD, None)
        job.pop(OVERFLOW_DUE_FIELD, None)
    tx.put('jobs', segment_id, job)
    return True


def run_pass(
    store: Any,
    outbox: Any,
    health: Any,
    *,
    now: float,
    vendors_for: Callable[[str], tuple[str, ...]],
    in_cohort: Callable[[dict], bool],
) -> PumpPass:
    """One pump pass: fill the vendors' free slots with the oldest movable units. Never raises.

    The guarded scan (``PUMP_SCAN``) hands each due row to ``pump_one``. A row that moved or settled
    left the scan; a row whose move or settle raised or was refused stays, and the scan reads past it
    (up to ``STUCK_SCAN_PAGES`` pages, then from the next pass's cursor), so no head of stuck rows,
    candidates or not, can stop the pump. A candidate whose vendors have no free slot is held: the
    next pass starts no later than it, keeping the oldest unit first in line.
    """
    result = PumpPass()
    try:
        aged = getattr(store, 'aged_ready', None)
        if not overflow_enabled() or aged is None:
            return result
        free = {service: health.free_slots(service) for service in sorted(contracts.VENDOR_SERVICES)}
        if not any(free.values()):
            return result
        enter_seconds = thresholds()[0]
        cutoff = now - enter_seconds
        wakes: dict[str, str] = {}

        def settle(segment_id: str) -> bool:
            settled = bool(
                store.run(lambda tx: settle_in_transaction(tx, segment_id, now=now, enter_seconds=enter_seconds))
            )
            result.settled += settled
            return settled

        # A refused backlog lease does not imply the reserved fresh/Finish slots are full.
        refused_rank = {}

        def pump(job: dict) -> Outcome:
            segment_id = job['segment_id']
            if not (movable(job, now, cutoff) and in_cohort(job) and vendors_for(job[OVERFLOW_LANGUAGE_FIELD])):
                return Outcome.PROGRESSED if settle(segment_id) else Outcome.STAYED
            service = next(
                (
                    s
                    for s in vendors_for(job[OVERFLOW_LANGUAGE_FIELD])
                    if free.get(s, 0) > 0 and admission.rank(job) < refused_rank.get(s, 3)
                ),
                None,
            )
            if service is None:
                return Outcome.HELD  # Waits for its vendors' next free slot, first in line.
            # A fresh reservation only (another pass or a running call may hold this unit's slot), with
            # a lease token so the rollback below removes exactly this reservation.
            lease = health.reserve_slot(
                service, segment_id, **({'rank': admission.rank(job)} if admission.epoch() else {})
            )
            if lease is None:
                if admission.epoch():
                    refused_rank[service] = admission.rank(job)
                else:
                    free[service] = 0
                return Outcome.HELD
            moved = False
            try:
                moved = store.run(
                    lambda tx: move_in_transaction(
                        tx, segment_id, service, now=now, cutoff=cutoff, outbox=outbox, wakes=wakes, in_cohort=in_cohort
                    )
                )
            finally:
                if not moved:
                    health.release_reservation(service, segment_id, lease)
            if not moved:
                # The fresh read refused it (changed, or no longer linked): out of the scan too.
                return Outcome.PROGRESSED if settle(segment_id) else Outcome.STAYED
            free[service] -= 1
            result.moved += 1
            metrics.overflow_diverted(service, int(job['priority']))
            return Outcome.PROGRESSED

        defer_seconds = record_drain_privacy_defer_seconds()
        defer = getattr(store, 'defer_privacy_blocked_overflow', None)

        def pump_one(job: dict) -> Outcome:
            """A move or settle the privacy fence refused leaves the scan through the fence-exempt defer, which
            rechecks the fence in its own transaction; any other error, or a defer that wrote nothing, goes to
            the guard and the row stays in the scan."""
            try:
                return pump(job)
            except BatchPrivacyBlocked:
                if not defer_seconds or defer is None:
                    raise
                try:
                    deferred = bool(defer(job['segment_id'], now + defer_seconds, now))
                except Exception as defer_error:
                    logger.warning(
                        'event=batch_vendor_overflow_privacy_defer outcome=error exception_type=%s',
                        type(defer_error).__name__,
                    )
                    deferred = False
                if not deferred:
                    raise
                result.deferred += 1
                return Outcome.PROGRESSED

        scan = PUMP_SCAN.run(
            lambda after, size: aged(now, size) if after is None else aged(now, size, after=after),
            pump_one,
            key=lambda job: (job[OVERFLOW_DUE_FIELD], job['segment_id']),
            stop=lambda: result.moved >= MAX_MOVES_PER_PASS or not any(free.values()),
            # The bounds are read at pass time, as the pump read them before the guarded scan.
            page_size=AGED_READY_SCAN_LIMIT,
            max_pages=STUCK_SCAN_PAGES,
            progress_budget=STUCK_SCAN_PAGES * AGED_READY_SCAN_LIMIT,
        )
        result.scanned = scan.read
        for row_id, wake_token in wakes.items():
            try:
                outbox.wake(row_id, wake_token)
            except Exception as error:
                # The row is durable; the outbox sweep re-wakes it (contract (b), invariant 4).
                logger.warning(
                    'event=batch_vendor_overflow_wake outcome=deferred exception_type=%s', type(error).__name__
                )
    except Exception as error:
        logger.warning('event=batch_vendor_overflow_pump outcome=error exception_type=%s', type(error).__name__)
    if result.scanned:
        # Rows scanned on every pass that read any (the production-Firestore read contract).
        logger.info(
            'event=batch_vendor_overflow_pump rows_scanned=%d moved=%d settled=%d deferred=%d',
            result.scanned,
            result.moved,
            result.settled,
            result.deferred,
        )
    return result


def serving_store() -> Any:
    """The provider stage's serving job store (``provider_stt._service_stage``'s, without its artifacts)."""
    from database.batch_pipeline_shadow_hook import shadow_from_env
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    return shadow_from_env(FirestoreStore(f'batch_pipeline_{current_stage()}'))


def maybe_pump(store: Any = None, outbox: Any = None, *, clock: Callable[[], float] = time.time) -> PumpPass:
    """A serving pass, at most one per ``PUMP_INTERVAL_SECONDS`` fleet-wide. Never raises."""
    try:
        if not overflow_enabled():
            return PumpPass()
        from utils.batch_pipeline import route_selection

        health = route_selection.serving_health()
        try_pump = getattr(health, 'try_overflow_pump', None)
        if try_pump is None or not try_pump(PUMP_INTERVAL_SECONDS):
            return PumpPass()
        if store is None:
            store = serving_store()
        if outbox is None:
            from database.outbox import OutboxKind, outbox_for

            outbox = outbox_for(OutboxKind.PROVIDER_STT)
        return run_pass(
            store,
            outbox,
            health,
            now=clock(),
            vendors_for=route_selection.overflow_vendors,
            in_cohort=route_selection.overflow_in_cohort,
        )
    except Exception as error:
        logger.warning('event=batch_vendor_overflow_pump outcome=error exception_type=%s', type(error).__name__)
        return PumpPass()
