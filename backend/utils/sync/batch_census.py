"""Scheduler-owned census pass: sample every registered stock, then publish gauges.

The scheduler endpoint is the only caller. One entry at a time is dispatched to
the shared ``db_executor`` behind a small semaphore: concurrency is bounded and
no ad-hoc thread pool is created. Gauges are published in the process that runs
this pass, so GMP sees one replica with fresh values and the others with no
series (or an older observation timestamp). Alerts read the newest observation,
never a sum across replicas.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Any

from config.batch_census import BY_KEY, ENTRIES, RUNNABLE_STOCKS, WAITING_CLOCKS, CensusEntry
from database import batch_census_export
from utils.executors import db_executor, run_blocking
from utils.observability.batch_census import publish, publish_waiting_ages

logger = logging.getLogger(__name__)

_GRPC_STATUS_NAMES = frozenset(
    {
        'OK',
        'CANCELLED',
        'UNKNOWN',
        'INVALID_ARGUMENT',
        'DEADLINE_EXCEEDED',
        'NOT_FOUND',
        'ALREADY_EXISTS',
        'PERMISSION_DENIED',
        'RESOURCE_EXHAUSTED',
        'FAILED_PRECONDITION',
        'ABORTED',
        'OUT_OF_RANGE',
        'UNAUTHENTICATED',
        'INTERNAL',
        'UNAVAILABLE',
        'DATA_LOSS',
        'UNIMPLEMENTED',
    }
)

# A failed stock is reported, not raised: one broken query must not hide the
# other stocks the same pass measured.
OUTCOME_OK = 'ok'
OUTCOME_PARTIAL = 'partial'
OUTCOME_DISABLED = 'disabled'
CONCURRENCY = 4
SNAPSHOT_CONCURRENCY = 6
# Redis keeps the hour reservation and the stored count for two hours.
EXACT_COUNT_MAX_AGE_SECONDS = 7200
# A recovery may start only on a later ten-minute scheduler pass, leaving the
# original bounded range scan a grace window to finish before another attempt.
EXACT_COUNT_RECOVERY_DELAY_SECONDS = 600
# A stored count is republished only within the UTC hour whose reservation
# produced it. If that hour's count is missed or fails, every later pass in the
# hour and the next hour until its own count succeeds fails these stocks closed
# instead of carrying an older hour's count forward with a fresh observation.
# Tolerated scheduler clock skew between the replica that stored a count and
# the one that republishes it.
EXACT_COUNT_CLOCK_SKEW_SECONDS = 60


def _canonical_status(error: BaseException) -> str | None:
    """Return only a recognized gRPC status or numeric HTTP status."""
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for attribute in ('grpc_status_code', 'code'):
            try:
                value = getattr(current, attribute, None)
                if callable(value):
                    value = value()
            except Exception:
                continue
            name = getattr(value, 'name', None)
            if isinstance(name, str) and name in _GRPC_STATUS_NAMES:
                return name
            if isinstance(value, str) and value in _GRPC_STATUS_NAMES:
                return value
            if attribute == 'code' and isinstance(value, int) and not isinstance(value, bool):
                if 400 <= value <= 599:
                    return f'HTTP_{value}'
        current = (
            getattr(current, 'cause', None)
            or getattr(current, '__cause__', None)
            or getattr(current, '__context__', None)
        )
    return None


def _safe_exception_type(error: BaseException) -> str:
    name = type(error).__name__
    return name if name.isascii() and name.isidentifier() else 'Exception'


def _firestore_client() -> Any:
    from database._client import get_data_plane_firestore_client

    return get_data_plane_firestore_client()


def _prepare(firestore_client: Any) -> tuple[Any, float]:
    """Sync leaf: kill switch, client and RPC budget, off the event loop.

    Reading the switch and the budget here keeps them at the call boundary
    instead of snapshotted at import, and keeps the async coordinator free of
    module-level config calls that the async-blocker gate cannot classify.
    A disabled census keeps the configured budget so the return type stays one
    shape; the caller never samples in that case.
    """
    budget = batch_census_export.rpc_timeout_seconds()
    if not batch_census_export.enabled():
        return None, budget
    return (firestore_client or _firestore_client()), budget


def _claim_exact_count_hour(hour: int, moment: float) -> bool:
    from database.redis_db import r

    # One fleet-wide exact count of the hourly stocks per UTC hour.
    return bool(r.set(f'batch-census:exact-count:{hour}', repr(moment), nx=True, ex=EXACT_COUNT_MAX_AGE_SECONDS))


def _claim_exact_count_recovery(hour: int, key: str, moment: float) -> bool:
    """Reserve one later full-count retry for a stock whose hourly cache is missing."""
    from database.redis_db import r

    claimed_at_raw = r.get(f'batch-census:exact-count:{hour}')
    if claimed_at_raw in ('1', b'1'):
        # Older workers stored only ``1``. Start a conservative grace period
        # when this version first sees that reservation rather than guessing
        # whether the old count is still running.
        legacy_gate_key = f'batch-census:exact-count-recovery-ready:{hour}'
        gate_started_raw = r.get(legacy_gate_key)
        if gate_started_raw is None:
            r.set(legacy_gate_key, repr(moment), nx=True, ex=EXACT_COUNT_MAX_AGE_SECONDS)
            return False
        try:
            claimed_at = float(gate_started_raw)
        except (TypeError, ValueError):
            return False
    else:
        try:
            claimed_at = float(claimed_at_raw)
        except (TypeError, ValueError):
            return False
    if (
        not math.isfinite(claimed_at)
        or int(claimed_at // 3600) != hour
        or moment - claimed_at < EXACT_COUNT_RECOVERY_DELAY_SECONDS
    ):
        return False
    recovery_key = f'batch-census:exact-count-recovery:{hour}:{key}'
    return bool(r.set(recovery_key, '1', nx=True, ex=EXACT_COUNT_MAX_AGE_SECONDS))


def _exact_count_key(key: str) -> str:
    return f'batch-census:exact-count-value:{key}'


def _store_exact_count(key: str, units: int, moment: float) -> None:
    from database.redis_db import r

    payload = json.dumps({'units': units, 'read_at': moment})
    r.set(_exact_count_key(key), payload, ex=EXACT_COUNT_MAX_AGE_SECONDS)


def _cached_exact_count(key: str, moment: float) -> int | None:
    """Return a stored hourly exact count no older than the republish window."""
    from database.redis_db import r

    raw = r.get(_exact_count_key(key))
    if raw is None:
        return None
    try:
        stored = json.loads(raw)
        units = stored['units']
        read_at = stored['read_at']
    except (TypeError, ValueError, KeyError):
        return None
    if type(units) is not int or units < 0:
        return None
    if isinstance(read_at, bool) or not isinstance(read_at, (int, float)) or not math.isfinite(read_at):
        return None
    age = moment - read_at
    if int(read_at // 3600) != int(moment // 3600) or age < -EXACT_COUNT_CLOCK_SKEW_SECONDS:
        return None
    logger.info('event=batch_census_exact_count outcome=cached key=%s count_age_s=%d', key, max(0, int(age)))
    return units


def _sample_hourly_stock(
    client: Any, entry: CensusEntry, moment: float, budget: float, *, cached_units: int | None = None
) -> Any:
    """Fresh oldest-row age with the stored hourly exact count, or ``None``."""
    units = _cached_exact_count(entry.key, moment) if cached_units is None else cached_units
    if units is None:
        logger.warning('event=batch_census_sample outcome=error operation=exact_count_cache key=%s', entry.key)
        return None
    oldest = batch_census_export.sample_oldest(client, entry, now=moment, timeout=budget)
    return batch_census_export.StockSample(units=units, oldest_at=oldest)


def _sample(client: Any, entry: CensusEntry, moment: float, budget: float, exact_count: bool = True) -> Any:
    try:
        if entry.key in batch_census_export.HOURLY_COUNT_STOCKS:
            if not exact_count:
                cached_units = _cached_exact_count(entry.key, moment)
                if cached_units is not None:
                    return _sample_hourly_stock(client, entry, moment, budget, cached_units=cached_units)
                if not _claim_exact_count_recovery(int(moment // 3600), entry.key, moment):
                    logger.warning(
                        'event=batch_census_sample outcome=error operation=exact_count_cache key=%s', entry.key
                    )
                    return None
                logger.info('event=batch_census_exact_count outcome=recovery_claimed key=%s', entry.key)
            sample = batch_census_export.sample_entry(client, entry, now=moment, timeout=budget)
            try:
                _store_exact_count(entry.key, sample.units, moment)
                logger.info('event=batch_census_exact_count outcome=stored key=%s', entry.key)
            except Exception as error:
                # The count was measured; this pass still publishes it.
                logger.warning(
                    'event=batch_census_exact_count outcome=store_error key=%s exception_type=%s',
                    entry.key,
                    _safe_exception_type(error),
                )
            return sample
        return batch_census_export.sample_entry(client, entry, now=moment, timeout=budget)
    except batch_census_export.CensusOperationError as error:
        cause = error.__cause__ or error
        status = _canonical_status(cause)
        operation = error.operation
        if status is not None:
            logger.warning(
                'event=batch_census_sample outcome=error operation=%s key=%s status=%s',
                operation,
                entry.key,
                status,
            )
        else:
            logger.warning(
                'event=batch_census_sample outcome=error operation=%s key=%s exception_type=%s',
                operation,
                entry.key,
                _safe_exception_type(cause),
            )
        return None
    except Exception as error:  # One stock's failure must not blind the others.
        logger.warning(
            'event=batch_census_sample outcome=error operation=sample_entry key=%s exception_type=%s',
            entry.key,
            _safe_exception_type(error),
        )
        return None


def _claim_age_hour(hour: int) -> bool:
    from database.redis_db import r

    # One admission for all scheduler deliveries and backend-sync workers.
    return bool(r.set(f'batch-census:waiting-age:{hour}', '1', nx=True, ex=7200))


def _sample_age_stock(client: Any, entry: CensusEntry, moment: float, budget: float) -> bool:
    try:
        counts = batch_census_export.sample_waiting_ages(client, entry, now=moment, timeout=budget)
        publish_waiting_ages(entry.key, counts, moment)
        return True
    except Exception as error:
        logger.warning('event=batch_census_age outcome=error key=%s exception_type=%s', entry.key, type(error).__name__)
        return False


async def hourly_waiting_ages(*, firestore_client: Any = None, now: float | None = None) -> dict[str, Any]:
    client, budget = await run_blocking(db_executor, _prepare, firestore_client)
    if client is None:
        return {'outcome': OUTCOME_DISABLED, 'sampled': 0, 'failed': 0}
    moment = time.time() if now is None else now
    # Fail closed if Redis is unavailable: no expensive uncoordinated fallback.
    if not await run_blocking(db_executor, _claim_age_hour, int(moment // 3600)):
        return {'outcome': 'already_run', 'sampled': 0, 'failed': 0}
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(key: str) -> bool:
        async with gate:
            return await run_blocking(db_executor, _sample_age_stock, client, BY_KEY[key], moment, budget)

    results = await asyncio.gather(*(one(key) for key in WAITING_CLOCKS))
    failed = results.count(False)
    return {'outcome': OUTCOME_PARTIAL if failed else OUTCOME_OK, 'sampled': len(results) - failed, 'failed': failed}


async def snapshot(
    *,
    firestore_client: Any = None,
    now: float | None = None,
    timeout: float | None = None,
    concurrency: int = SNAPSHOT_CONCURRENCY,
    entries: tuple[CensusEntry, ...] = ENTRIES,
) -> dict[str, Any]:
    """One census pass. Returns counts-only metadata; no uid or content."""
    client, configured_budget = await run_blocking(db_executor, _prepare, firestore_client)
    if client is None:
        return {'status': OUTCOME_DISABLED, 'stocks': 0, 'failed': 0, 'units': 0}
    moment = time.time() if now is None else now
    budget = configured_budget if timeout is None else timeout
    gate = asyncio.Semaphore(max(1, concurrency))
    exact_count = True
    if any(entry.key in batch_census_export.HOURLY_COUNT_STOCKS for entry in entries):
        try:
            exact_count = await run_blocking(db_executor, _claim_exact_count_hour, int(moment // 3600), moment)
        except Exception as error:
            # Without the reservation no pass may run the large count; the
            # cached-count path then fails closed if Redis stays down.
            logger.warning(
                'event=batch_census_exact_count outcome=claim_error exception_type=%s', _safe_exception_type(error)
            )
            exact_count = False

    async def one(entry: CensusEntry) -> tuple[str, Any]:
        async with gate:
            sample = await run_blocking(db_executor, _sample, client, entry, moment, budget, exact_count)
        return entry.key, sample

    samples: dict[str, Any] = {}
    failures: list[str] = []
    results = await asyncio.gather(*(one(entry) for entry in entries))
    # A slow pass can cross the UTC hour after the cache or claim was checked.
    # Use the same instant for expiry and the observation timestamp.
    observed_at = time.time() if now is None else now
    hour_expired = observed_at // 3600 != moment // 3600
    for key, sample in results:
        if sample is None or (hour_expired and key in batch_census_export.HOURLY_COUNT_STOCKS):
            failures.append(key)
        else:
            samples[key] = sample
    published = publish(samples, failures=failures, now=observed_at)
    units = sum(int(sample.units) for key, sample in samples.items() if key in RUNNABLE_STOCKS)
    outcome = OUTCOME_PARTIAL if failures else OUTCOME_OK
    logger.info(
        'event=batch_census outcome=%s stocks=%d failed=%d units=%d',
        outcome,
        published,
        len(failures),
        units,
    )
    return {'status': outcome, 'stocks': published, 'failed': len(failures), 'units': units}
