"""Scheduler-owned awaited redrive; persisted choice and worker leases own work."""

import asyncio
from collections.abc import Callable
import logging
import os
import time
from typing import Any, TypedDict

from database import cap_hold_redrive as store
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, run_blocking, start_background_task, storage_executor
from utils import funded_processing, processing_backlog_worker
from config.stt_cap_dispatch import execution_admission_configured, recovery_cohort_admits
from utils.observability.held_content import publish_fleet, publish_paid_oldest, record_owner_result
from utils.sync import cap_hold_recovery, cap_hold_reservations, live_cap_staging

logger = logging.getLogger(__name__)

LEGACY_CHOICES_PAGE = 5
CHOICES_PAGE_CEILING = 16
# One paid-first probe reads this many choice rows and keeps the first paid ones.
# The next probe resumes after the last kept owner, so every paid owner gets a turn
# once per rotation, never only after the owners ahead of it finish.
CHOICES_EXAMINE_CEILING = 64
OWNER_ITEMS_CEILING = 10
OWNER_TURNS_CEILING = 100
LEGACY_SWEEP_SECONDS = 900
# Slots refill, so a sweep with one big backlog always lasts this long. It stays short because
# the sealing, hand-off and fleet-gauge steps run once per sweep (gauge alert at 900 s).
SWEEP_SECONDS = 300
# Keep the refresh cadence below the held-content acceptance gate's 300-second
# maximum age, leaving 180 seconds for aggregation completion and scheduler delay.
FLEET_SNAPSHOT_MAX_AGE_SECONDS = 300.0
FLEET_SNAPSHOT_INTERVAL_SECONDS = 120.0
FLEET_SNAPSHOT_WAIT_CEILING = 300.0


class _SnapshotGate(TypedDict):
    inflight: bool
    attempt_at: float | None


# Process-local gate: one fleet aggregation at a time, no more often than the
# configured interval. None means no attempt has run yet, including on a newly
# started process whose monotonic clock is still below the interval.
_snapshot_gate: _SnapshotGate = {'inflight': False, 'attempt_at': None}


def enabled() -> bool:
    return os.getenv('CAP_HOLD_DURABLE_REDRIVE_ENABLED', 'true').lower() == 'true'


def _env_number(raw_value: str | None, default: float, *, low: float, high: float) -> float:
    try:
        value = float(raw_value or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def parallel_drain_enabled() -> bool:
    """Bounded multi-owner drain is on unless switched off; off restores 5x1."""
    return os.getenv('CAP_HOLD_REDRIVE_PARALLEL_DRAIN_ENABLED', 'true').lower() == 'true'


def choices_page() -> int:
    """Processing owners visited per sweep, bounded below the shared sync pool."""
    if not parallel_drain_enabled():
        return LEGACY_CHOICES_PAGE
    return int(_env_number(os.getenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', ''), 8, low=1, high=CHOICES_PAGE_CEILING))


def choices_examine() -> int:
    """Choice rows one paid-first probe reads before it stops keeping work slots.

    A fixed bound, not a new env flag (flag budget): the page size stays the tuning knob.
    """
    return max(choices_page(), CHOICES_EXAMINE_CEILING)


def owner_items() -> int:
    """Candidates one owner runs before the sweep rechecks deletion, cohort and time."""
    if not parallel_drain_enabled():
        return 1
    return int(_env_number(os.getenv('CAP_HOLD_REDRIVE_ITEMS_PER_OWNER', ''), 10, low=1, high=OWNER_ITEMS_CEILING))


def sweep_seconds() -> int:
    return SWEEP_SECONDS if parallel_drain_enabled() else LEGACY_SWEEP_SECONDS


def fleet_snapshot_enabled() -> bool:
    return os.getenv('CAP_HOLD_FLEET_SNAPSHOT_ENABLED', 'true').lower() == 'true'


def fleet_snapshot_interval() -> float:
    return _env_number(
        os.getenv('CAP_HOLD_FLEET_SNAPSHOT_MIN_INTERVAL_SECONDS', ''),
        FLEET_SNAPSHOT_INTERVAL_SECONDS,
        low=0.0,
        high=3600.0,
    )


def fleet_snapshot_wait() -> float:
    return _env_number(
        os.getenv('CAP_HOLD_FLEET_SNAPSHOT_WAIT_SECONDS', ''), 90.0, low=0.0, high=FLEET_SNAPSHOT_WAIT_CEILING
    )


def owner(snap: Any, collection: str) -> str | None:
    parts = snap.reference.path.split('/')
    if len(parts) != 4 or parts[0] != 'users' or parts[2] != collection:
        logger.warning('event=cap_hold_redrive outcome=invalid_owner_path')
        return None
    if collection == 'processing_backlog' and parts[3] != 'current':
        return None
    return parts[1]


async def _classify(snap: Any) -> str:
    """One discovery row as a closed-set result: which owners deserve a work slot.

    Free, lapsed, unreadable and blocked owners are classified and counted but
    never take a slot. An unreadable entitlement fails closed.
    """
    uid = owner(snap, 'processing_backlog')
    if uid is None:
        return 'invalid'
    if (
        await run_blocking(db_executor, account_deletion_blocks_user_work, uid)
        or not recovery_cohort_admits(uid)
        or not funded_processing.enabled(uid)
    ):
        return 'out_of_scope'
    if not await run_blocking(db_executor, funded_processing.paid_owner, uid):
        return 'not_paid'
    return 'eligible'


async def _paid_page() -> tuple[list[Any], str | None]:
    """The paid owners on the next bounded rotation page, in order, and the cursor past that page (``None`` = restart)."""
    after = await run_blocking(db_executor, store.choices_cursor)
    size = choices_examine()
    rows = await run_blocking(db_executor, store.page, 'choices', after=after, limit=size)
    results: list[str] = []
    # Classify in the sweep's own page-sized rounds: the same peak concurrency as
    # the eight-owner visit below, not 3 x examine() blocking reads at once.
    round_size = max(1, choices_page())
    for start in range(0, len(rows), round_size):
        chunk = rows[start : start + round_size]
        results.extend(await asyncio.gather(*(_classify(snap) for snap in chunk)))
    for result in results:
        record_owner_result(result)
    paid = [snap for snap, result in zip(rows, results) if result == 'eligible']
    return paid, rows[-1].reference.path if len(rows) == size else None


async def _paid_choices(limit: int) -> list[Any]:
    """Paid-first discovery: read one bounded page and keep the first paid owners.

    Free and lapsed owners never consume the work slots or pin the probe on a page
    that holds no paid owner. The cursor resumes after the last kept owner when more
    paid owners remain on the page, else past the whole page. ``None`` restarts the rotation.
    """
    paid, page_end = await _paid_page()
    kept = paid[:limit]
    # More paid owners wait on this page: resume right after the last one kept. Pages are
    # ordered by path, so skipping the whole page gave the same prefix every rotation and
    # left the rest waiting until an owner ahead of them finished.
    after = kept[-1].reference.path if len(paid) > limit else page_end
    # Advance BEFORE awaited work, like every other rotation: a killed sweep may
    # revisit a paid owner next page, but it cannot pin discovery on this one.
    await run_blocking(db_executor, store.set_choices_cursor, after)
    return kept


class _Refill:
    """Next owner for a freed slot: the same rotation, at most once around, so no owner is visited twice."""

    def __init__(self, first: list[Any], out_of_time: Callable[[], bool]) -> None:
        self._taken = {snap.reference.path for snap in first}
        self._out_of_time = out_of_time
        self._page: list[Any] = []
        self._page_end: str | None = None
        self._wraps = 0
        self._done = False
        self._lock = asyncio.Lock()

    async def take(self) -> Any | None:
        async with self._lock:
            if self._done or self._out_of_time():
                return None
            try:
                snap = await self._next()
            except Exception as error:
                logger.warning('event=cap_hold_redrive outcome=refill_deferred exception_type=%s', type(error).__name__)
                snap = None
            self._done = snap is None
            return snap

    async def _next(self) -> Any | None:
        while not self._page:
            if self._wraps == 2 or self._out_of_time():
                return None
            self._page, self._page_end = await _paid_page()
            self._wraps += self._page_end is None
            if not self._page:
                await run_blocking(db_executor, store.set_choices_cursor, self._page_end)
        if self._out_of_time():
            return None
        snap = self._page.pop(0)
        path = snap.reference.path
        if path in self._taken:
            return None  # Full circle. The cursor stays before this owner, so the next sweep starts with them.
        # One owner at a time, before their work: owners this sweep never reaches keep their place.
        await run_blocking(db_executor, store.set_choices_cursor, path if self._page else self._page_end)
        self._taken.add(path)
        return snap


async def _run_fleet_snapshot() -> None:
    try:
        publish_fleet(await run_blocking(db_executor, store.fleet_snapshot))
        logger.info('event=cap_hold_redrive outcome=fleet_snapshot_complete')
    except Exception as error:
        logger.warning('event=cap_hold_redrive outcome=fleet_snapshot_deferred exception_type=%s', type(error).__name__)
    finally:
        _snapshot_gate['inflight'] = False


def _schedule_fleet_snapshot() -> asyncio.Task[Any] | None:
    """Start the gauge aggregation beside the sweep, never ahead of its work."""
    if not fleet_snapshot_enabled():
        return None
    now = time.monotonic()
    last_attempt_at = _snapshot_gate['attempt_at']
    if _snapshot_gate['inflight'] or (
        last_attempt_at is not None and now - last_attempt_at < fleet_snapshot_interval()
    ):
        return None
    _snapshot_gate.update(inflight=True, attempt_at=now)
    return start_background_task(_run_fleet_snapshot(), name='cap_hold_fleet_snapshot')


async def _settle_fleet_snapshot(task: asyncio.Task[Any] | None) -> None:
    """Publish before the sweep returns when the aggregation fits its wait."""
    if task is None:
        return
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=fleet_snapshot_wait())
    except asyncio.TimeoutError:
        # The shielded aggregation keeps running under its own RPC budget; the
        # in-flight gate stops a second one piling up behind it.
        logger.warning('event=cap_hold_redrive outcome=fleet_snapshot_slow')


async def _finish_rows(handoffs: list[Any], counts: dict, *, deadline: float | None = None) -> int:
    visited = 0
    for snap in handoffs:
        if visited and deadline is not None and time.monotonic() >= deadline:
            break
        visited += 1
        uid = owner(snap, 'stt_cap_holds')
        if uid is None:
            continue
        try:
            if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
                continue
            if await cap_hold_recovery.finish_handoff(uid, snap):
                counts['handoffs_erased'] = counts.get('handoffs_erased', 0) + 1
            # If admission won after a lost response, settle it first and
            # resume the owner's request against any detached remainder.
            if deadline is None:
                row = snap.to_dict() or {}
                if row.get('state') == 'batch_admitted' and row.get('cancel_job_id'):
                    from utils.sync.owner_cancel_legacy import resume_cancel

                    await run_blocking(storage_executor, resume_cancel, uid, row['cancel_job_id'], snap.id)
        except Exception as error:
            logger.warning('event=cap_hold_redrive outcome=handoff_deferred exception_type=%s', type(error).__name__)
    return visited


async def recheck_opt_out(uid: str) -> None:
    """After the response, give this owner a head start. The rotating sweep owns retries."""
    deadline = time.monotonic() + 30
    after = None
    try:
        while time.monotonic() < deadline:
            if not await run_blocking(db_executor, cap_hold_reservations.private_cloud_sync_explicitly_disabled, uid):
                return
            rows = await run_blocking(db_executor, store.owner_audio_page, uid, after)
            if not rows or any(owner(snap, 'stt_cap_holds') != uid for snap in rows):
                return
            visited = await _finish_rows(rows, {}, deadline=deadline)
            if visited < len(rows) or len(rows) < store.HANDOFF_PAGE:
                return
            after = rows[-1]
    except Exception as error:
        logger.warning('event=cap_hold_redrive outcome=opt_out_deferred exception_type=%s', type(error).__name__)


async def sweep() -> dict:
    if not enabled():
        return {'disabled': True}
    sweep_started = time.monotonic()
    snapshot_task = _schedule_fleet_snapshot()
    counts = {'sealed': 0, 'visited': 0}
    staging = await run_blocking(db_executor, store.discover, 'staging')
    for snap in staging:
        uid = owner(snap, 'stt_cap_holds')
        if uid is None:
            continue
        try:
            if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
                continue
            if await run_blocking(storage_executor, live_cap_staging.seal, uid, snap.id, expired_only=True):
                counts['sealed'] += 1
        except Exception as error:
            logger.warning('event=cap_hold_redrive outcome=seal_deferred exception_type=%s', type(error).__name__)
    cleanup = await run_blocking(db_executor, store.discover, 'cleanup')
    for snap in cleanup:
        uid = owner(snap, 'stt_cap_holds')
        if uid is None:
            continue
        try:
            if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
                continue
            await run_blocking(storage_executor, live_cap_staging.cleanup, uid, snap.reference)
        except Exception as error:
            logger.warning('event=cap_hold_redrive outcome=cleanup_deferred exception_type=%s', type(error).__name__)
    fresh = await run_blocking(db_executor, store.discover, 'handoff', limit=store.HANDOFF_PAGE)
    await _finish_rows(fresh, counts)
    try:
        limit = max(store.MIN_AUDIO_RECHECK_PAGE, store.HANDOFF_PAGE - len(fresh))
        waiting = await run_blocking(db_executor, store.discover, 'awaiting_audio', limit=limit)
        page_started = time.monotonic()
        visited = await _finish_rows(waiting, counts, deadline=page_started + 30)
        elapsed = time.monotonic() - page_started
        budget_exit = visited < len(waiting)
        # Count flags on visited snapshots, without reading the rows again.
        observed = [snap.to_dict() or {} for snap in waiting[:visited]]
        logger.info(
            'event=cap_hold_redrive outcome=audio_page fetched=%d visited=%d duration_seconds=%.3f '
            'partial_audio_blocked=%d partial_audio_unsaved=%d awaiting_python=%d budget_exit=%d',
            len(waiting),
            visited,
            elapsed,
            sum(row.get('partial_audio_blocked') is True for row in observed),
            sum(row.get('partial_audio_unsaved') is True for row in observed),
            sum(row.get('state') == 'awaiting_python' for row in observed),
            int(budget_exit),
        )
        if budget_exit:
            await run_blocking(db_executor, store.resume_audio_after, waiting[visited - 1])
    except Exception as error:
        logger.warning('event=cap_hold_redrive outcome=audio_page_deferred exception_type=%s', type(error).__name__)
    if not execution_admission_configured():
        await _settle_fleet_snapshot(snapshot_task)
        publish_paid_oldest(None)
        logger.info(
            'event=cap_hold_redrive outcome=complete visited=0 sealed=%s duration_seconds=%.3f',
            counts['sealed'],
            time.monotonic() - sweep_started,
        )
        return counts

    started = time.monotonic()
    visited = set()
    items_per_turn = owner_items()
    budget = sweep_seconds()
    observed_listed_at: list[float] = []
    waiting_listed_at: list[float] = []

    def observe(at: float, waiting: bool) -> None:
        (waiting_listed_at if waiting else observed_listed_at).append(at)

    async def visit(snap: Any, turn: int) -> bool:
        """One bounded candidate batch; True when this owner can take another turn now."""
        uid = owner(snap, 'processing_backlog')
        if uid is None:
            return False
        try:
            if (
                await run_blocking(db_executor, account_deletion_blocks_user_work, uid)
                or not recovery_cohort_admits(uid)
                or not funded_processing.enabled(uid)
            ):
                return False
            more = await processing_backlog_worker.run(
                uid,
                continuation=turn > 0,
                max_items=items_per_turn,
                time_budget=max(0, budget - (time.monotonic() - started)),
                observe=observe,
            )
            visited.add(uid)
            return bool(more)
        except Exception as error:
            logger.warning(
                'event=cap_hold_redrive outcome=worker_deferred uid=%s exception_type=%s',
                uid,
                type(error).__name__,
                exc_info=True,
            )
            return False

    def out_of_time() -> bool:
        return time.monotonic() - started >= budget

    async def slot(snap: Any | None, refill: _Refill) -> None:
        """Run one owner until they have no work left, then take the next owner in the rotation."""
        while not out_of_time():
            if snap is None and (snap := await refill.take()) is None:
                return
            for turn in range(OWNER_TURNS_CEILING):
                if out_of_time() or not await visit(snap, turn):
                    break
            snap = None

    limit = choices_page()
    choices = await _paid_choices(limit)
    if choices and parallel_drain_enabled():
        # Slots are independent: an owner whose uploads take minutes holds one slot, never the others.
        refill = _Refill(choices, out_of_time)
        await asyncio.gather(*(slot(snap, refill) for snap in [*choices, *[None] * (limit - len(choices))]))
    else:
        # The legacy 5x1 shape: everyone waits for the slowest owner before the next turn.
        for turn in range(OWNER_TURNS_CEILING):
            if not choices or out_of_time():
                break
            results = await asyncio.gather(*(visit(snap, turn) for snap in choices))
            choices = [snap for snap, more in zip(choices, results) if more]
    counts['visited'] = len(visited)
    record_owner_result('visited', len(visited))
    publish_paid_oldest(min(observed_listed_at, default=None), waiting_at=min(waiting_listed_at, default=None))
    await _settle_fleet_snapshot(snapshot_task)
    logger.info(
        'event=cap_hold_redrive outcome=complete visited=%s sealed=%s duration_seconds=%.3f choices_page=%s owner_items=%s',
        counts['visited'],
        counts['sealed'],
        time.monotonic() - sweep_started,
        choices_page(),
        items_per_turn,
    )
    return counts
