"""Exact per-stock counts and oldest-age readings for the batch census registry.

One pass over ``config.batch_census.ENTRIES``: each stock costs one non-retrying
``count()`` aggregation, except for the three approved large stocks, which use
stock-specific bounded ranges at one Firestore read time. Two of those, the
terminal ``HOURLY_COUNT_STOCKS``, have one initial exact-count claim per UTC
hour and at most one later recovery claim per stock when its current-hour cache
is missing. Other passes sample only their oldest row (``sample_oldest``). Each
clocked stock has at most one oldest-row projection read of that clock field.
No document content, transcript, audio reference, uid or email is read: the
oldest read selects only the clock path.

A failure on one stock is isolated. The caller publishes the stocks that
succeeded and counts the failures; a stock that never sampled has no series, so
it can never read as a healthy zero.

This module never writes to Firestore, never transitions state and never creates
an index. Scheduled execution is the only caller.
"""

from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from google.api_core.retry import Retry
from google.cloud.firestore_v1 import FieldFilter

from config.batch_census import (
    AGE_THRESHOLDS_DAYS,
    COLLECTION,
    COLLECTION_GROUP,
    COLLECTIONS,
    WAITING_CLOCKS,
    AgeCutoff,
    CensusEntry,
)
from database.firestore_document_probe import record_raw_count_aggregation
from database.firestore_retry import within

logger = logging.getLogger(__name__)
DEFAULT_RPC_TIMEOUT_SECONDS = 60.0
MAX_RPC_TIMEOUT_SECONDS = 300.0
MAX_WORKERS = 4
PARTITIONED_COUNT_STOCKS = frozenset({'batch:ready_runnable', 'batch:committed', 'batch_projection:completed'})
# The scheduled evidence shows repeated timeouts in old ranges 1 and 2 for
# committed/completed, and old ranges 2, 3, and 4 for ready_runnable. Split only
# those observed intervals. Every range remains disjoint and exhaustive, and
# all ranges for one stock use one Firestore read time.
# Explain measured ~7M index entries per hex-eighth for both terminal stocks.
_EIGHTHS = ((None, '2'), ('2', '4'), ('4', '6'), ('6', '8'), ('8', 'a'), ('a', 'c'), ('c', 'e'), ('e', None))
COUNT_PARTITION_RANGES_BY_KEY = {
    'batch:committed': _EIGHTHS,
    'batch:ready_runnable': ((None, '4'), ('4', '6'), ('6', '8'), ('8', 'a'), ('a', 'c'), ('c', 'e'), ('e', None)),
    'batch_projection:completed': _EIGHTHS,
}
COUNT_PARTITION_CAP = max(map(len, COUNT_PARTITION_RANGES_BY_KEY.values()))
# Terminal stocks of ~55M rows each. Their exact count costs ~55K billed reads
# and ~90 s, so the scheduler runs it once per UTC hour (~2.7M reads/day for
# both) and republishes that hour's exact count with a fresh oldest-row age on
# the other passes. See utils.sync.batch_census.
HOURLY_COUNT_STOCKS = frozenset({'batch:committed', 'batch_projection:completed'})
# Query Explain is enabled on the existing aggregate RPC for the two remaining
# failing stocks. Analyze returns the same count together with server execution
# stats, so this does not add a count request or change the per-stock budget.
COUNT_EXPLAIN_STOCKS = frozenset({'batch:committed', 'batch_projection:completed'})
MAX_EXPLAIN_COUNTER_DECIMAL_DIGITS = 20
PARTITIONED_COUNT_TIMEOUT_SECONDS = 20.0
# Dec 23 deadlines hit different eighths at ~18s, even on recovery. Allow a
# slow eighth to use slack within the original 8 x 20s terminal count budget.
TERMINAL_RANGE_TIMEOUT_SECONDS = 30.0
PARTITIONED_TRANSACTION_TIMEOUT_SECONDS = 5.0
_NO_COUNT_RETRY = Retry(predicate=lambda _error: False)
COUNT_AGGREGATION = 'count_aggregation'
OLDEST_CLOCK_PROJECTION = 'oldest_clock_projection'
_SAFE_PARTITION_STATUSES = frozenset(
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


class CensusOperationError(RuntimeError):
    """A failed Firestore read annotated with its fixed operation name."""

    def __init__(self, operation: str):
        if operation not in {COUNT_AGGREGATION, OLDEST_CLOCK_PROJECTION}:
            raise ValueError('unknown census operation')
        self.operation = operation
        super().__init__()


@dataclass(frozen=True)
class StockSample:
    """One stock's fleet reading. ``oldest_at`` is None when no row carries the clock."""

    units: int
    oldest_at: float | None


@dataclass(frozen=True)
class ExplainCounters:
    """Content-free Query Explain counters from one completed range."""

    indexes_used: int
    index_entries_scanned: int
    documents_scanned: int
    read_operations: int
    execution_ms: int


@dataclass(frozen=True)
class PriorExplainSummary:
    """Bounded summary of successful ranges preceding a failed range."""

    elapsed_ms: int
    available_ranges: int
    counters: ExplainCounters | None


def enabled() -> bool:
    return os.getenv('BATCH_CENSUS_EXPORT_ENABLED', 'true').strip().lower() not in {
        '0',
        'false',
        'off',
        'no',
        'disabled',
    }


def rpc_timeout_seconds() -> float:
    try:
        configured = float(os.getenv('BATCH_CENSUS_SNAPSHOT_TIMEOUT_SECONDS', '') or DEFAULT_RPC_TIMEOUT_SECONDS)
    except ValueError:
        configured = DEFAULT_RPC_TIMEOUT_SECONDS
    if not math.isfinite(configured):
        configured = DEFAULT_RPC_TIMEOUT_SECONDS
    return max(1.0, min(configured, MAX_RPC_TIMEOUT_SECONDS))


def collection_names(entry: CensusEntry) -> tuple[str, ...]:
    return COLLECTIONS[entry.collection]


def _scope(client: Any, entry: CensusEntry, name: str) -> Any:
    return client.collection_group(name) if entry.scope == COLLECTION_GROUP else client.collection(name)


def _resolved(value: object, now: float) -> object:
    if isinstance(value, AgeCutoff):
        cutoff = now - value.seconds
        return datetime.fromtimestamp(cutoff, timezone.utc) if value.timestamp else cutoff
    return value


def _in_values(value: object) -> list[Any]:
    """A declared ``in`` filter is a literal sequence; anything else is one value."""
    if isinstance(value, (tuple, list, set, frozenset)):
        return list(value)
    return [value]


def _filtered(query: Any, entry: CensusEntry, now: float) -> Any:
    for field, operator, value in entry.filters:
        if operator == 'in':
            query = query.where(filter=FieldFilter(field, 'in', _in_values(value)))
        else:
            query = query.where(filter=FieldFilter(field, operator, _resolved(value, now)))
    return query


def _epoch(value: object) -> float | None:
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return moment.timestamp()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value > 0 else None


def _safe_partition_status(error: BaseException) -> str:
    """Expose only a recognized transport status, never the provider error text."""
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
            if isinstance(name, str) and name in _SAFE_PARTITION_STATUSES:
                return name
            if isinstance(value, str) and value in _SAFE_PARTITION_STATUSES:
                return value
            if attribute == 'code' and isinstance(value, int) and not isinstance(value, bool):
                if 400 <= value <= 599:
                    return f'HTTP_{value}'
        current = getattr(current, 'cause', None) or current.__cause__ or current.__context__
    return 'ERROR'


def _log_partition(
    *,
    key: str,
    ordinal: int,
    outcome: str,
    elapsed_ms: int,
    attempted: bool,
    status: str,
    timeout_seconds: float | None = None,
    prior_explain_summary: PriorExplainSummary | None = None,
) -> None:
    message = 'event=batch_census_range outcome=%s key=%s range_ordinal=%d elapsed_ms=%d attempted=%s status=%s'
    values: tuple[object, ...] = (outcome, key, ordinal, elapsed_ms, str(attempted).lower(), status)
    if timeout_seconds is not None:
        message += ' timeout_ms=%d'
        values += (int(timeout_seconds * 1000),)
    if prior_explain_summary is not None:
        counters = prior_explain_summary.counters or ExplainCounters(-1, -1, -1, -1, -1)
        message += (
            ' prior_success_elapsed_ms=%d prior_explain_ranges=%d prior_indexes_used=%d'
            ' prior_index_entries_scanned=%d prior_documents_scanned=%d prior_read_operations=%d'
            ' prior_execution_ms=%d'
        )
        values += (
            prior_explain_summary.elapsed_ms,
            prior_explain_summary.available_ranges,
            counters.indexes_used,
            counters.index_entries_scanned,
            counters.documents_scanned,
            counters.read_operations,
            counters.execution_ms,
        )
    logger.info(
        message,
        *values,
    )


def _log_snapshot_transaction(*, key: str, phase: str, outcome: str, started: float, status: str) -> None:
    logger.info(
        'event=batch_census_snapshot_transaction phase=%s outcome=%s key=%s elapsed_ms=%d status=%s',
        phase,
        outcome,
        key,
        int((time.monotonic() - started) * 1000),
        status,
    )


def _safe_explain_count(value: object) -> int:
    """Accept only bounded nonnegative counters from Firestore's changing debug map."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str):
        if len(value) <= MAX_EXPLAIN_COUNTER_DECIMAL_DIGITS and value.isascii() and value.isdecimal():
            return int(value)
    return -1


def _log_query_explain(*, key: str, ordinal: int, explain: Any) -> ExplainCounters | None:
    """Log a small allowlist of content-free execution counters from Query Explain."""
    try:
        indexes_used = explain.plan_summary.indexes_used
        stats = explain.execution_stats
        debug_stats = stats.debug_stats
        if not isinstance(debug_stats, Mapping):
            debug_stats = {}
        index_entries_scanned = debug_stats.get('index_entries_scanned', debug_stats.get('indexes_entries_scanned'))
        duration = stats.execution_duration
        execution_ms = max(0, int(duration.total_seconds() * 1000))
        index_count = len(indexes_used) if isinstance(indexes_used, Sequence) else -1
        read_operations = _safe_explain_count(stats.read_operations)
    except Exception as error:
        # Explain is supplemental. A missing or changed metrics shape must not
        # discard an otherwise successful exact count.
        logger.info(
            'event=batch_census_query_explain outcome=unavailable key=%s range_ordinal=%d exception_type=%s',
            key,
            ordinal,
            type(error).__name__,
        )
        return None
    counters = ExplainCounters(
        indexes_used=index_count,
        index_entries_scanned=_safe_explain_count(index_entries_scanned),
        documents_scanned=_safe_explain_count(debug_stats.get('documents_scanned')),
        read_operations=read_operations,
        execution_ms=execution_ms,
    )
    logger.info(
        'event=batch_census_query_explain outcome=ok key=%s range_ordinal=%d indexes_used=%d '
        'index_entries_scanned=%d documents_scanned=%d read_operations=%d execution_ms=%d',
        key,
        ordinal,
        counters.indexes_used,
        counters.index_entries_scanned,
        counters.documents_scanned,
        counters.read_operations,
        counters.execution_ms,
    )
    return counters


def _run_count_request(
    api: Any,
    aggregation: Any,
    *,
    metadata: Any,
    timeout: float,
    transaction_id: bytes | None = None,
    read_time: Any = None,
    analyze: bool,
) -> tuple[int, Any, Any]:
    """Run one count RPC and return its count, snapshot time, and Explain metrics."""
    parent, _ = aggregation._collection_ref._parent_info()
    request = {
        'parent': parent,
        'structured_aggregation_query': aggregation._to_protobuf(),
    }
    if transaction_id is not None:
        request['transaction'] = transaction_id
    elif read_time is not None:
        request['read_time'] = read_time
    if analyze:
        # The SDK's ExplainOptions(analyze=True) serializes to exactly this request field.
        request['explain_options'] = {'analyze': True}

    count: int | None = None
    stream_read_time = None
    result_read_time = None
    explain_metrics = None
    try:
        for response in api.run_aggregation_query(request=request, metadata=metadata, retry=None, timeout=timeout):
            has_result = response._pb.HasField('result')
            frame_read_time = response.read_time if response._pb.HasField('read_time') else None
            if frame_read_time is not None:
                if stream_read_time is not None and frame_read_time != stream_read_time:
                    raise ValueError('count aggregation returned conflicting snapshot read times')
                stream_read_time = frame_read_time
            if has_result:
                fields = response.result.aggregate_fields
                if len(fields) != 1 or count is not None:
                    raise ValueError('count aggregation returned an unexpected result shape')
                count_value = next(iter(fields.values()))
                value_pb = getattr(count_value, '_pb', count_value)
                if not hasattr(value_pb, 'WhichOneof') or value_pb.WhichOneof('value_type') != 'integer_value':
                    raise ValueError('count aggregation returned a noninteger count')
                count = count_value.integer_value
                if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    raise ValueError('count aggregation returned an invalid count')
                if frame_read_time is None:
                    raise ValueError('count aggregation result omitted its snapshot read time')
                result_read_time = frame_read_time
            if response._pb.HasField('explain_metrics'):
                explain_metrics = response.explain_metrics
        if count is None:
            raise ValueError('count aggregation returned no result')
        return count, result_read_time, explain_metrics
    finally:
        record_raw_count_aggregation(aggregation, count)


def _rollback_snapshot_transaction(transaction: Any, api: Any, database: str, metadata: Any, key: str) -> bool:
    """Attempt one bounded rollback and report whether Firestore accepted it."""
    if not transaction.in_progress:
        return True
    rollback_started = time.monotonic()
    try:
        api.rollback(
            request={'database': database, 'transaction': transaction.id},
            metadata=metadata,
            retry=None,
            timeout=PARTITIONED_TRANSACTION_TIMEOUT_SECONDS,
        )
    except Exception as error:
        _log_snapshot_transaction(
            key=key,
            phase='rollback',
            outcome='error',
            started=rollback_started,
            status=_safe_partition_status(error),
        )
        return False
    else:
        _log_snapshot_transaction(key=key, phase='rollback', outcome='ok', started=rollback_started, status='OK')
        return True
    finally:
        transaction._id = None


def _sum_explain_counters(previous: ExplainCounters | None, current: ExplainCounters) -> ExplainCounters:
    if previous is None:
        return current

    def add(left: int, right: int) -> int:
        return left + right if left >= 0 and right >= 0 else -1

    return ExplainCounters(
        indexes_used=add(previous.indexes_used, current.indexes_used),
        index_entries_scanned=add(previous.index_entries_scanned, current.index_entries_scanned),
        documents_scanned=add(previous.documents_scanned, current.documents_scanned),
        read_operations=add(previous.read_operations, current.read_operations),
        execution_ms=add(previous.execution_ms, current.execution_ms),
    )


def _partitioned_count(client: Any, collection: Any, query: Any, *, key: str, timeout: float) -> int:
    """Count an approved large stock at one fixed Firestore read time.

    The first range runs in a read-only transaction and yields Firestore's
    snapshot timestamp. That transaction is rolled back before each remaining
    range uses the timestamp directly, avoiding cumulative transaction age.
    Each aggregation disables retries, so one stock can issue at most the
    number of count requests declared for its ranges, including transport failures.
    """

    ranges = COUNT_PARTITION_RANGES_BY_KEY[key]
    partition_cap = len(ranges)
    transaction = client.transaction(max_attempts=1, read_only=True)
    api = client._firestore_api
    database = client._database_string
    metadata = client._rpc_metadata
    begin_started = time.monotonic()
    try:
        response = api.begin_transaction(
            request={'database': database, 'options': {'read_only': {}}},
            metadata=metadata,
            retry=None,
            timeout=PARTITIONED_TRANSACTION_TIMEOUT_SECONDS,
        )
    except BaseException as error:
        _log_snapshot_transaction(
            key=key, phase='begin', outcome='error', started=begin_started, status=_safe_partition_status(error)
        )
        for ordinal in range(1, partition_cap + 1):
            _log_partition(
                key=key,
                ordinal=ordinal,
                outcome='skipped',
                elapsed_ms=0,
                attempted=False,
                status='NOT_ATTEMPTED',
            )
        raise
    _log_snapshot_transaction(key=key, phase='begin', outcome='ok', started=begin_started, status='OK')
    transaction._id = response.transaction
    units = 0
    read_time = None
    prior_success_elapsed_seconds = 0.0
    prior_explain_ranges = 0
    prior_explain_counters: ExplainCounters | None = None
    partition_timeout = min(timeout, PARTITIONED_COUNT_TIMEOUT_SECONDS)
    deadline = None
    if key in HOURLY_COUNT_STOCKS:
        deadline = time.monotonic() + partition_cap * partition_timeout
    for ordinal, (lower, upper) in enumerate(ranges, start=1):
        partition = query
        if lower is not None:
            partition = partition.where(filter=FieldFilter('__name__', '>=', collection.document(lower)))
        if upper is not None:
            partition = partition.where(filter=FieldFilter('__name__', '<', collection.document(upper)))
        range_started = time.monotonic()
        if deadline is not None:
            partition_timeout = max(0.0, min(timeout, TERMINAL_RANGE_TIMEOUT_SECONDS, deadline - range_started))
        try:
            if partition_timeout <= 0:
                raise TimeoutError('census count budget exhausted')
            aggregation = partition.count()
            count, response_read_time, explain_metrics = _run_count_request(
                api,
                aggregation,
                metadata=metadata,
                timeout=partition_timeout,
                transaction_id=transaction.id if read_time is None else None,
                read_time=read_time,
                analyze=key in COUNT_EXPLAIN_STOCKS,
            )
            if read_time is None:
                if response_read_time is None:
                    raise ValueError('initial count response omitted its snapshot read time')
                read_time = response_read_time
                if not _rollback_snapshot_transaction(transaction, api, database, metadata, key):
                    raise RuntimeError('snapshot transaction rollback failed')
            elif response_read_time != read_time:
                raise ValueError('partition count response did not match its pinned snapshot read time')
            explain_counters = None
            if key in COUNT_EXPLAIN_STOCKS:
                explain_counters = _log_query_explain(key=key, ordinal=ordinal, explain=explain_metrics)
            range_finished = time.monotonic()
            if deadline is not None and range_finished >= deadline:
                raise TimeoutError('census count budget exhausted')
            units += count
            range_elapsed_seconds = range_finished - range_started
        except BaseException as error:
            prior_explain_summary = None
            if key in COUNT_EXPLAIN_STOCKS:
                prior_explain_summary = PriorExplainSummary(
                    elapsed_ms=int(prior_success_elapsed_seconds * 1000),
                    available_ranges=prior_explain_ranges,
                    counters=prior_explain_counters,
                )
            _log_partition(
                key=key,
                ordinal=ordinal,
                outcome='error',
                elapsed_ms=int((time.monotonic() - range_started) * 1000),
                attempted=partition_timeout > 0,
                status=_safe_partition_status(error),
                timeout_seconds=partition_timeout,
                prior_explain_summary=prior_explain_summary,
            )
            for skipped_ordinal in range(ordinal + 1, partition_cap + 1):
                _log_partition(
                    key=key,
                    ordinal=skipped_ordinal,
                    outcome='skipped',
                    elapsed_ms=0,
                    attempted=False,
                    status='NOT_ATTEMPTED',
                )
            if transaction.in_progress:
                _rollback_snapshot_transaction(transaction, api, database, metadata, key)
            raise
        _log_partition(
            key=key,
            ordinal=ordinal,
            outcome='ok',
            elapsed_ms=int((time.monotonic() - range_started) * 1000),
            attempted=True,
            status='OK',
            timeout_seconds=partition_timeout,
        )
        prior_success_elapsed_seconds += range_elapsed_seconds
        if explain_counters is not None:
            prior_explain_counters = _sum_explain_counters(prior_explain_counters, explain_counters)
            prior_explain_ranges += 1
    return units


def sample_entry(client: Any, entry: CensusEntry, *, now: float, timeout: float) -> StockSample:
    """Count and oldest clock for one stock across its stage-scoped collections."""
    units = 0
    oldest: float | None = None
    for name in collection_names(entry):
        collection = _scope(client, entry, name)
        query = _filtered(collection, entry, now)
        try:
            if entry.key in PARTITIONED_COUNT_STOCKS:
                if entry.scope != COLLECTION or len(collection_names(entry)) != 1:
                    raise ValueError('partitioned census stocks must remain single-collection scoped')
                units += _partitioned_count(client, collection, query, key=entry.key, timeout=timeout)
            else:
                units += int(query.count().get(retry=_NO_COUNT_RETRY, timeout=timeout)[0][0].value)
        except Exception as error:
            raise CensusOperationError(COUNT_AGGREGATION) from error
        oldest = _earlier(oldest, _oldest_clock(query, entry, timeout=timeout))
    return StockSample(units=max(0, units), oldest_at=oldest)


def _earlier(left: float | None, right: float | None) -> float | None:
    if left is None:
        return right
    return left if right is None else min(left, right)


def _oldest_clock(query: Any, entry: CensusEntry, *, timeout: float) -> float | None:
    if not entry.clock:
        return None
    # Projection read: the clock field only, never document content.
    try:
        rows = list(query.select([entry.clock]).order_by(entry.clock).limit(1).stream(**within(timeout)))
    except Exception as error:
        raise CensusOperationError(OLDEST_CLOCK_PROJECTION) from error
    if not rows:
        return None
    # A Firestore field mask retains the nested map, e.g. provider_intent.settled_at.
    value = rows[0].to_dict() or {}
    for part in entry.clock.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    # A malformed clock is not a measured age; the sentinel covers it.
    return _epoch(value)


def sample_oldest(client: Any, entry: CensusEntry, *, now: float, timeout: float) -> float | None:
    """The one oldest-row clock read of ``sample_entry``, without its count."""
    oldest: float | None = None
    for name in collection_names(entry):
        oldest = _earlier(
            oldest, _oldest_clock(_filtered(_scope(client, entry, name), entry, now), entry, timeout=timeout)
        )
    return oldest


def sample_waiting_ages(client: Any, entry: CensusEntry, *, now: float, timeout: float) -> dict[int, int]:
    """Range COUNTs only. Equal cutoffs in the deep-backlog view share a query."""
    clock = WAITING_CLOCKS[entry.key]
    min_age = 0.0
    filters = []
    for field, op, value in entry.filters:
        if field == clock and op == '<' and isinstance(value, AgeCutoff):
            min_age = max(min_age, value.seconds)
        else:
            filters.append((field, op, value))
    stamp = entry.key == 'privacy_late_erasure:account_deleted'
    by_days: dict[int, int] = {days: 0 for days in AGE_THRESHOLDS_DAYS}
    for name in collection_names(entry):
        base = _filtered(_scope(client, entry, name), replace(entry, filters=tuple(filters)), now)
        counts = {}
        for days in AGE_THRESHOLDS_DAYS:
            age = max(days * 86400, min_age)
            if age not in counts:
                cutoff = _resolved(AgeCutoff(age, timestamp=stamp), now)
                # Bound both ends to exclude incompatible Firestore types, nulls
                # and zero placeholders. Only valid acceptance clocks contribute.
                epoch = datetime.fromtimestamp(0, timezone.utc) if stamp else 0.0
                query = base.where(filter=FieldFilter(clock, '>', epoch)).where(filter=FieldFilter(clock, '<', cutoff))
                counts[age] = int(query.count().get(**within(timeout))[0][0].value)
            by_days[days] += counts[age]
    return by_days


__all__ = [
    'StockSample',
    'CensusOperationError',
    'COUNT_AGGREGATION',
    'OLDEST_CLOCK_PROJECTION',
    'collection_names',
    'enabled',
    'rpc_timeout_seconds',
    'sample_oldest',
    'sample_entry',
    'sample_waiting_ages',
]
