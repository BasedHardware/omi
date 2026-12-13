"""Scheduler-owned awaited redrive; persisted choice and worker leases own work."""

import asyncio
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
from utils.sync import cap_hold_recovery, live_cap_staging

logger = logging.getLogger(__name__)

LEGACY_CHOICES_PAGE = 5
CHOICES_PAGE_CEILING = 16
# One paid-first probe reads this many choice rows and keeps the first paid ones.
# The next probe resumes after the last kept owner, so every paid owner gets a turn
# once per rotation, never only after the owners ahead of it finish.
CHOICES_EXAMINE_CEILING = 64
OWNER_ITEMS_CEILING = 10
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
    """Candidates one owner runs per rotation turn. Turns keep owners fair:
    every visited owner advances the same number of items before any peer
    gets another turn."""
    if not parallel_drain_enabled():
        return 1
    return int(_env_number(os.getenv('CAP_HOLD_REDRIVE_ITEMS_PER_OWNER', ''), 10, low=1, high=OWNER_ITEMS_CEILING))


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


async def _paid_choices(limit: int) -> list[Any]:
    """Paid-first discovery: read one bounded page and keep the first paid owners.

    Free and lapsed owners never consume the work slots or pin the probe on a page
    that holds no paid owner. The cursor resumes after the last kept owner when more
    paid owners remain on the page, else past the whole page. ``None`` restarts the rotation.
    """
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
    eligible = [index for index, result in enumerate(results) if result == 'eligible']
    kept = [rows[index] for index in eligible[:limit]]
    if len(eligible) > limit:
        # More paid owners wait on this page: resume right after the last one kept. Pages are
        # ordered by path, so skipping the whole page gave the same prefix every rotation and
        # left the rest waiting until an owner ahead of them finished.
        after = rows[eligible[limit - 1]].reference.path
    else:
        after = rows[-1].reference.path if len(rows) == size else None
    # Advance BEFORE awaited work, like every other rotation: a killed sweep may
    # revisit a paid owner next page, but it cannot pin discovery on this one.
    await run_blocking(db_executor, store.set_choices_cursor, after)
    return kept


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
    handoffs = await run_blocking(db_executor, store.discover, 'handoff', limit=store.HANDOFF_PAGE)
    for snap in handoffs:
        uid = owner(snap, 'stt_cap_holds')
        if uid is None:
            continue
        try:
            if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
                continue
            if await cap_hold_recovery.finish_handoff(uid, snap):
                counts['handoffs_erased'] = counts.get('handoffs_erased', 0) + 1
        except Exception as error:
            logger.warning('event=cap_hold_redrive outcome=handoff_deferred exception_type=%s', type(error).__name__)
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
    observed_listed_at: list[float] = []

    def observe(at: float) -> None:
        observed_listed_at.append(at)

    async def visit(snap: Any, turn: int):
        uid = owner(snap, 'processing_backlog')
        if (
            uid is None
            or await run_blocking(db_executor, account_deletion_blocks_user_work, uid)
            or not recovery_cohort_admits(uid)
            or not funded_processing.enabled(uid)
        ):
            return None
        try:
            # One bounded candidate batch per owner per round. A fast owner
            # cannot drain its candidates before its peers get a turn.
            more = await processing_backlog_worker.run(
                uid,
                continuation=turn > 0,
                max_items=items_per_turn,
                time_budget=max(0, 900 - (time.monotonic() - started)),
                observe=observe,
            )
            visited.add(uid)
            return snap if more else None
        except Exception as error:
            logger.warning(
                'event=cap_hold_redrive outcome=worker_deferred uid=%s exception_type=%s',
                uid,
                type(error).__name__,
                exc_info=True,
            )
            return None

    choices = await _paid_choices(choices_page())
    for turn in range(100):
        if not choices or time.monotonic() - started >= 900:
            break
        results = await asyncio.gather(*(visit(snap, turn) for snap in choices))
        choices = [snap for snap in results if snap is not None]
    counts['visited'] = len(visited)
    record_owner_result('visited', len(visited))
    if observed_listed_at:
        publish_paid_oldest(min(observed_listed_at))
    else:
        publish_paid_oldest(None)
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


async def sweep_with_journal():
    from utils.batch_pipeline import pendant_journal_worker

    result = await sweep()
    try:
        await pendant_journal_worker.sweep()
    except Exception as error:
        logger.warning('event=pendant_journal_sweep_deferred type=%s', type(error).__name__)
    return result
