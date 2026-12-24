"""Census exporter, gauge publishing and rendered alarm contracts (SCA-2119).

The exporter is the only production reader of the registry. These tests pin the
two things that can silently make it lie: the query shape (a wrong filter or a
document read) and the age sentinel (a stock with no ageable clock must never
report a healthy zero).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import DeadlineExceeded
from google.cloud.firestore_v1.types import document as firestore_document
from google.cloud.firestore_v1.types import firestore as firestore_types
from google.cloud.firestore_v1.types import query_profile

from config.batch_census import (
    COLLECTION,
    COLLECTION_GROUP,
    ENTRIES,
    AgeCutoff,
    BY_KEY,
)
from config.request_timeouts import DEFAULT_SYNC_JOBS_RUN_TIMEOUT_SECONDS
from database import batch_census_export
from database.batch_census_export import StockSample, sample_entry
from utils.observability import batch_census as metrics

REPO = Path(__file__).resolve().parents[3]
MONITORING = REPO / 'backend/charts/monitoring'
GENERATOR = REPO / 'backend/scripts/generate_batch_census_alerts.py'
SCHEDULER = REPO / 'backend/deploy/scheduler/jobs.yaml'
DEFAULT_READ_TIME = datetime(2027, 1, 15, 8, 0, 0, 123_456, tzinfo=timezone.utc)
CONFLICTING_READ_TIME = datetime(2027, 1, 15, 8, 0, 1, 123_456, tzinfo=timezone.utc)


def _sdk_explain_metrics(
    *,
    index_count=1,
    debug_stats=None,
    read_operations=32,
    execution_ms=789,
):
    """Build Query Explain using the pinned Firestore proto-plus message types."""
    metrics = query_profile.ExplainMetrics()
    pb = metrics._pb
    for _ in range(index_count):
        pb.plan_summary.indexes_used.add().update({'properties': 'private index label'})
    pb.execution_stats.debug_stats.update(
        debug_stats if debug_stats is not None else {'index_entries_scanned': '31415', 'documents_scanned': '27182'}
    )
    pb.execution_stats.read_operations = read_operations
    pb.execution_stats.execution_duration.seconds, milliseconds = divmod(execution_ms, 1000)
    pb.execution_stats.execution_duration.nanos = milliseconds * 1_000_000
    return metrics


def _sdk_count_response(
    value=0,
    *,
    value_arm='integer_value',
    read_time=DEFAULT_READ_TIME,
    include_result=True,
    explain_metrics=None,
):
    """Build one actual pinned-SDK RunAggregationQueryResponse frame."""
    response = firestore_types.RunAggregationQueryResponse()
    if include_result:
        aggregate_value = firestore_document.Value(**{value_arm: value})
        response._pb.result.aggregate_fields['count'].CopyFrom(aggregate_value._pb)
    if read_time is not None:
        response._pb.read_time.FromDatetime(read_time)
    if explain_metrics is not None:
        response._pb.explain_metrics.CopyFrom(explain_metrics._pb)
    return response


class FakeSnapshot:
    def __init__(self, values):
        self._values = values

    def to_dict(self):
        return dict(self._values)


class FakeAggregationResults(list):
    def __init__(self, rows, explain_metrics):
        super().__init__(rows)
        self._explain_metrics = explain_metrics

    def get_explain_metrics(self):
        return self._explain_metrics


class FakeQuery:
    """Records the query shape; streams a scripted first row."""

    def __init__(self, store, name, scope, *, filters=(), order=None, projection=None, limit=None):
        self.store = store
        self.name = name
        self.scope = scope
        self.filters = tuple(filters)
        self.order = order
        self.projection = projection
        self.limit_value = limit

    def _clone(self, **changes):
        state = {
            'filters': self.filters,
            'order': self.order,
            'projection': self.projection,
            'limit': self.limit_value,
        }
        state.update(changes)
        return FakeQuery(self.store, self.name, self.scope, **state)

    def where(self, filter=None, **_kwargs):
        value = filter.value.id if filter.field_path == '__name__' and hasattr(filter.value, 'id') else filter.value
        return self._clone(filters=self.filters + ((filter.field_path, filter.op_string, value),))

    def document(self, document_id):
        return SimpleNamespace(id=document_id)

    def _parent_info(self):
        return 'projects/test-project/databases/(default)/documents', None

    def select(self, fields):
        return self._clone(projection=tuple(fields))

    def order_by(self, field):
        return self._clone(order=field)

    def limit(self, value):
        return self._clone(limit=value)

    def count(self):
        query = self

        class _Aggregation:
            _collection_ref = query

            def _to_protobuf(self):
                return query

            def get(self, transaction=None, retry='default', timeout=None, explain_options=None):
                call = ('count', query.name, query.scope, query.filters, timeout)
                if transaction is not None:
                    call += (transaction, retry)
                elif retry != 'default':
                    call += (retry,)
                if explain_options is not None:
                    call += (explain_options,)
                query.store.calls.append(call)

                def result(value):
                    rows = [[SimpleNamespace(value=value)]]
                    if explain_options is None:
                        return rows
                    return FakeAggregationResults(rows, query.store.explain_metrics)

                error = query.store.count_errors.get(query.name)
                if error is not None:
                    raise error
                if transaction is not None and query.name in query.store.partition_counts:
                    value = query.store.partition_counts[query.name].pop(0)
                    if isinstance(value, Exception):
                        raise value
                    return result(value)
                if any(field == '__name__' for field, _op, _value in query.filters):
                    # Ordinary census assertions get the full fake total from
                    # the first range; dedicated tests script every partition.
                    if not any(field == '__name__' and op == '>=' for field, op, _value in query.filters):
                        return result(query.store.counts.get(query.name, 0))
                    return result(0)
                return result(query.store.counts.get(query.name, 0))

        return _Aggregation()

    def stream(self, timeout=None):
        self.store.calls.append(('stream', self.name, self.scope, self.filters, self.order, self.projection, timeout))
        error = self.store.clock_errors.get(self.name)
        if error is not None:
            raise error
        row = self.store.oldest.get(self.name)
        if row is None:
            return iter([])
        for key in reversed(self.order.split('.')):
            row = {key: row}
        return iter([FakeSnapshot(row)])


class FakeClient:
    def __init__(
        self,
        counts=None,
        oldest=None,
        *,
        count_errors=None,
        clock_errors=None,
        partition_counts=None,
        rollback_error=None,
        explain_metrics=None,
        read_time=None,
        response_frames=None,
    ):
        self.counts = counts or {}
        self.oldest = oldest or {}
        self.count_errors = count_errors or {}
        self.clock_errors = clock_errors or {}
        self.partition_counts = {name: list(values) for name, values in (partition_counts or {}).items()}
        self.rollback_error = rollback_error
        self.read_time = read_time or DEFAULT_READ_TIME
        self.explain_metrics = explain_metrics or _sdk_explain_metrics()
        self.response_frames = list(response_frames or [])
        self.calls = []
        self.transaction_events = []
        self.transaction_rpc_calls = []
        self.transactions = []
        self._database_string = 'projects/test-project/databases/(default)'
        self._rpc_metadata = ()
        self._firestore_api = FakeFirestoreApi(self)

    def collection(self, name):
        return FakeQuery(self, name, COLLECTION)

    def collection_group(self, name):
        return FakeQuery(self, name, COLLECTION_GROUP)

    def transaction(self, *, max_attempts, read_only):
        assert max_attempts == 1 and read_only
        transaction = FakeTransaction(self)
        self.transactions.append(transaction)
        return transaction


class FakeFirestoreApi:
    def __init__(self, store):
        self.store = store

    def begin_transaction(self, *, request, metadata, retry, timeout):
        self.store.transaction_events.append('begin')
        self.store.transaction_rpc_calls.append(('begin', request, metadata, retry, timeout))
        return SimpleNamespace(transaction=b'snapshot')

    def run_aggregation_query(self, *, request, metadata, retry, timeout):
        query = request['structured_aggregation_query']
        transaction = request.get('transaction')
        read_time = request.get('read_time')
        explain_options = request.get('explain_options')
        self.store.calls.append(
            ('count', query.name, query.scope, query.filters, timeout, transaction, read_time, retry, explain_options)
        )
        if query.name in self.store.partition_counts:
            value = self.store.partition_counts[query.name].pop(0)
            if isinstance(value, Exception):
                raise value
        elif query.name in self.store.count_errors:
            raise self.store.count_errors[query.name]
        elif any(field == '__name__' for field, _op, _value in query.filters):
            value = (
                self.store.counts.get(query.name, 0)
                if not any(field == '__name__' and op == '>=' for field, op, _value in query.filters)
                else 0
            )
        else:
            value = self.store.counts.get(query.name, 0)
        if self.store.response_frames:
            yield from self.store.response_frames.pop(0)
            return
        yield _sdk_count_response(
            value,
            read_time=self.store.read_time,
            explain_metrics=self.store.explain_metrics if explain_options is not None else None,
        )

    def rollback(self, *, request, metadata, retry, timeout):
        self.store.transaction_events.append('rollback')
        self.store.transaction_rpc_calls.append(('rollback', request, metadata, retry, timeout))
        if self.store.rollback_error is not None:
            raise self.store.rollback_error


class FakeTransaction:
    def __init__(self, store):
        self.store = store
        self._id = None

    @property
    def id(self):
        return self._id

    @property
    def in_progress(self):
        return self._id is not None


def test_count_and_oldest_use_the_production_collection_without_reading_content():
    client = FakeClient(counts={'batch_pipeline_prod_jobs': 7}, oldest={})
    entry = BY_KEY['batch:ready']

    sample = sample_entry(client, entry, now=1_000.0, timeout=9.0)

    assert sample == StockSample(units=7, oldest_at=None)
    counts = [call for call in client.calls if call[0] == 'count']
    assert [call[1] for call in counts] == ['batch_pipeline_prod_jobs']
    assert counts[0][3] == (('state', '==', 'ready'),)
    assert counts[0][5] is batch_census_export._NO_COUNT_RETRY
    assert not counts[0][5]._predicate(RuntimeError())
    streams = [call for call in client.calls if call[0] == 'stream']
    assert [call[1] for call in streams] == ['batch_pipeline_prod_jobs']
    # Exactly the clock field: no document content can reach a log or a label.
    assert {call[5] for call in streams} == {('enqueued_at',)}


def test_entry_without_a_clock_never_issues_an_oldest_read():
    client = FakeClient(counts={'batch_pipeline_prod_results': 3, 'batch_pipeline_dev_results': 0})
    entry = BY_KEY['batch_projection:erased']

    sample = sample_entry(client, entry, now=1_000.0, timeout=1.0)

    assert sample.units == 3
    assert sample.oldest_at is None
    assert not [call for call in client.calls if call[0] == 'stream']


def test_age_cutoff_is_resolved_from_the_sample_moment():
    entry = BY_KEY['batch:deep_backlog']
    cutoff = [value for _field, _op, value in entry.filters if isinstance(value, AgeCutoff)]
    assert len(cutoff) == 1

    client = FakeClient(counts={'batch_pipeline_prod_jobs': 4, 'batch_pipeline_dev_jobs': 0})
    sample_entry(client, entry, now=10_000_000.0, timeout=1.0)

    count = [call for call in client.calls if call[0] == 'count'][0]
    assert ('enqueued_at', '<', 10_000_000.0 - cutoff[0].seconds) in count[3]


def test_collection_group_scope_is_used_for_group_stocks():
    client = FakeClient(counts={'stt_cap_holds': 2})
    entry = BY_KEY['cap_hold:held']

    sample_entry(client, entry, now=1_000.0, timeout=1.0)

    assert [call[2] for call in client.calls] == [COLLECTION_GROUP, COLLECTION_GROUP]


def test_partition_ranges_are_disjoint_and_cover_document_id_order():
    ranges_by_key = batch_census_export.COUNT_PARTITION_RANGES_BY_KEY
    assert ranges_by_key == {
        'batch:committed': (
            (None, '2'),
            ('2', '4'),
            ('4', '6'),
            ('6', '8'),
            ('8', 'a'),
            ('a', 'c'),
            ('c', 'e'),
            ('e', None),
        ),
        'batch:ready_runnable': ((None, '4'), ('4', '6'), ('6', '8'), ('8', 'a'), ('a', 'c'), ('c', 'e'), ('e', None)),
        'batch_projection:completed': (
            (None, '2'),
            ('2', '4'),
            ('4', '6'),
            ('6', '8'),
            ('8', 'a'),
            ('a', 'c'),
            ('c', 'e'),
            ('e', None),
        ),
    }
    ids = ('0', '3fff', '4', '7ffff', '8', '9fff', 'a', 'bp_job', 'bfff', 'c', 'dfff', 'e', 'f' * 64, 'z', '世界')
    for key, ranges in ranges_by_key.items():
        assert 1 < len(ranges) <= batch_census_export.COUNT_PARTITION_CAP, key
        for document_id in ids:
            matches = [
                (lower is None or document_id >= lower) and (upper is None or document_id < upper)
                for lower, upper in ranges
            ]
            assert sum(matches) == 1, (key, document_id)


@pytest.mark.parametrize('key', sorted(batch_census_export.PARTITIONED_COUNT_STOCKS))
def test_approved_stock_uses_stock_specific_nonretrying_ranges_at_one_snapshot(key, caplog):
    entry = BY_KEY[key]
    (name,) = batch_census_export.collection_names(entry)
    ranges = batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[key]
    partition_counts = [2, 3, 5, 7, 11, 13, 17, 19][: len(ranges)]
    client = FakeClient(partition_counts={name: partition_counts})

    with caplog.at_level(logging.INFO, logger='database.batch_census_export'):
        sample = sample_entry(client, entry, now=1_000.0, timeout=30.0)

    assert sample.units == sum(partition_counts)
    counts = [call for call in client.calls if call[0] == 'count']
    assert len(counts) == len(ranges)
    assert all(call[1] == name and call[7] is None for call in counts)
    assert counts[0][5] == b'snapshot' and counts[0][6] is None
    assert all(call[5] is None and call[6] == client.read_time for call in counts[1:])
    if key in batch_census_export.COUNT_EXPLAIN_STOCKS:
        assert all(len(call) == 9 and call[8] == {'analyze': True} for call in counts)
    else:
        assert all(len(call) == 9 and call[8] is None for call in counts)
    expected_timeout = 30 if key in batch_census_export.HOURLY_COUNT_STOCKS else 20
    assert all(call[4] == expected_timeout for call in counts)
    name_filters = [tuple((op, value) for field, op, value in call[3] if field == '__name__') for call in counts]
    expected_name_filters = []
    for lower, upper in ranges:
        filters = []
        if lower is not None:
            filters.append(('>=', lower))
        if upper is not None:
            filters.append(('<', upper))
        expected_name_filters.append(tuple(filters))
    assert name_filters == expected_name_filters
    assert client.transaction_events == ['begin', 'rollback']
    assert [call[0] for call in client.transaction_rpc_calls] == ['begin', 'rollback']
    assert all(call[3] is None for call in client.transaction_rpc_calls)
    assert all(
        call[4] == batch_census_export.PARTITIONED_TRANSACTION_TIMEOUT_SECONDS for call in client.transaction_rpc_calls
    )
    range_messages = [
        record.getMessage() for record in caplog.records if 'event=batch_census_range ' in record.getMessage()
    ]
    assert len(range_messages) == len(ranges)
    assert all(f'range_ordinal={ordinal}' in message for ordinal, message in enumerate(range_messages, start=1))
    assert all(
        'outcome=ok' in message and 'attempted=true' in message and 'status=OK' in message for message in range_messages
    )
    assert all('elapsed_ms=' in message for message in range_messages)
    assert all(f'timeout_ms={expected_timeout * 1000}' in message for message in range_messages)
    explain_messages = [
        record.getMessage() for record in caplog.records if 'event=batch_census_query_explain ' in record.getMessage()
    ]
    if key in batch_census_export.COUNT_EXPLAIN_STOCKS:
        assert len(explain_messages) == len(ranges)
        assert all('outcome=ok' in message and 'indexes_used=1' in message for message in explain_messages)
        assert all('index_entries_scanned=31415' in message for message in explain_messages)
        assert all('documents_scanned=27182' in message for message in explain_messages)
        assert all('read_operations=32' in message and 'execution_ms=789' in message for message in explain_messages)
    else:
        assert not explain_messages


@pytest.mark.parametrize('key', sorted(batch_census_export.COUNT_EXPLAIN_STOCKS))
def test_query_explain_logs_only_allowlisted_counts_and_does_not_change_request_budget(key, caplog):
    entry = BY_KEY[key]
    (name,) = batch_census_export.collection_names(entry)
    ranges = batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[key]
    client = FakeClient(
        partition_counts={name: [1] * len(ranges)},
        explain_metrics=_sdk_explain_metrics(
            debug_stats={
                'index_entries_scanned': '1234',
                'documents_scanned': '5',
                'private_debug_field': 'private query payload',
            },
            read_operations=6,
            execution_ms=321,
        ),
    )

    with caplog.at_level(logging.INFO, logger='database.batch_census_export'):
        sample = sample_entry(client, entry, now=1_000.0, timeout=30.0)

    assert sample.units == len(ranges)
    assert len([call for call in client.calls if call[0] == 'count']) == len(ranges)
    assert client.transaction_events == ['begin', 'rollback']
    assert [call[6] for call in client.calls if call[0] == 'count'][1:] == [client.read_time] * (len(ranges) - 1)
    messages = [record.getMessage() for record in caplog.records]
    explain_messages = [message for message in messages if 'event=batch_census_query_explain ' in message]
    assert len(explain_messages) == len(ranges)
    assert all('index_entries_scanned=1234' in message for message in explain_messages)
    assert all('documents_scanned=5' in message for message in explain_messages)
    assert all('read_operations=6' in message and 'execution_ms=321' in message for message in explain_messages)
    assert all('private' not in message for message in explain_messages)


@pytest.mark.parametrize(
    ('debug_field', 'invalid_value'),
    [
        ('index_entries_scanned', '²'),
        ('index_entries_scanned', '9' * 5_000),
        ('documents_scanned', '²'),
        ('documents_scanned', '9' * 5_000),
    ],
)
def test_invalid_query_explain_counter_preserves_exact_total_and_rpc_budget(debug_field, invalid_value, caplog):
    key = 'batch:committed'
    entry = BY_KEY[key]
    (name,) = batch_census_export.collection_names(entry)
    ranges = batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[key]
    partition_totals = [2, 3, 5, 7, 11, 13, 17, 19]
    debug_stats = {'index_entries_scanned': '123', 'documents_scanned': '456'}
    debug_stats[debug_field] = invalid_value
    client = FakeClient(
        partition_counts={name: partition_totals},
        explain_metrics=_sdk_explain_metrics(
            index_count=0,
            debug_stats=debug_stats,
            read_operations=6,
            execution_ms=321,
        ),
    )

    with caplog.at_level(logging.INFO, logger='database.batch_census_export'):
        sample = sample_entry(client, entry, now=1_000.0, timeout=30.0)

    assert sample.units == sum(partition_totals)
    count_calls = [call for call in client.calls if call[0] == 'count']
    assert len(count_calls) == len(ranges)
    assert all(call[7] is None for call in count_calls)
    assert all(call[8] == {'analyze': True} for call in count_calls)
    assert client.transaction_events == ['begin', 'rollback']
    explain_messages = [
        record.getMessage() for record in caplog.records if 'event=batch_census_query_explain ' in record.getMessage()
    ]
    assert len(explain_messages) == len(ranges)
    assert all(f'{debug_field}=-1' in message for message in explain_messages)


def test_partition_failure_discards_partial_total_and_logs_only_safe_range_diagnostics(caplog):
    from database.batch_census_export import CensusOperationError

    class DeadlineError(RuntimeError):
        def grpc_status_code(self):
            return SimpleNamespace(name='DEADLINE_EXCEEDED')

    client = FakeClient(partition_counts={'batch_pipeline_prod_jobs': [2, 3, DeadlineError('private detail')]})

    with caplog.at_level(logging.INFO, logger='database.batch_census_export'):
        with pytest.raises(CensusOperationError) as caught:
            sample_entry(client, BY_KEY['batch:ready_runnable'], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    counts = [call for call in client.calls if call[0] == 'count']
    assert len(counts) == 3
    assert all(call[7] is None for call in counts)
    assert client.transaction_events == ['begin', 'rollback']
    assert [call[0] for call in client.transaction_rpc_calls] == ['begin', 'rollback']
    range_messages = [
        record.getMessage() for record in caplog.records if 'event=batch_census_range ' in record.getMessage()
    ]
    assert len(range_messages) == len(batch_census_export.COUNT_PARTITION_RANGES_BY_KEY['batch:ready_runnable'])
    assert 'range_ordinal=1' in range_messages[0] and 'outcome=ok' in range_messages[0]
    assert 'range_ordinal=2' in range_messages[1] and 'outcome=ok' in range_messages[1]
    assert (
        'range_ordinal=3' in range_messages[2]
        and 'outcome=error' in range_messages[2]
        and 'attempted=true' in range_messages[2]
        and 'status=DEADLINE_EXCEEDED' in range_messages[2]
    )
    assert all(
        f'range_ordinal={ordinal}' in range_messages[ordinal - 1]
        and 'outcome=skipped' in range_messages[ordinal - 1]
        and 'attempted=false' in range_messages[ordinal - 1]
        and 'status=NOT_ATTEMPTED' in range_messages[ordinal - 1]
        for ordinal in range(4, len(range_messages) + 1)
    )
    assert all('private detail' not in message for message in range_messages)


def test_explained_range_failure_summarizes_prior_successes_without_extra_calls(caplog, monkeypatch):
    from database.batch_census_export import CensusOperationError

    class DeadlineError(RuntimeError):
        def grpc_status_code(self):
            return SimpleNamespace(name='DEADLINE_EXCEEDED')

    key = 'batch:committed'
    entry = BY_KEY[key]
    (name,) = batch_census_export.collection_names(entry)
    client = FakeClient(partition_counts={name: [2, 3, DeadlineError('private query detail')]})
    clock = [0.0]

    def monotonic():
        clock[0] += 0.25
        return clock[0]

    monkeypatch.setattr(batch_census_export, 'time', SimpleNamespace(monotonic=monotonic))

    with caplog.at_level(logging.INFO, logger='database.batch_census_export'):
        with pytest.raises(CensusOperationError) as caught:
            sample_entry(client, entry, now=1_000.0, timeout=30.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    count_calls = [call for call in client.calls if call[0] == 'count']
    assert len(count_calls) == 3
    assert all(call[7] is None for call in count_calls)
    assert all(call[8] == {'analyze': True} for call in count_calls)
    assert client.transaction_events == ['begin', 'rollback']
    range_messages = [
        record.getMessage() for record in caplog.records if 'event=batch_census_range ' in record.getMessage()
    ]
    failed_range = next(message for message in range_messages if 'outcome=error' in message)
    assert 'range_ordinal=3' in failed_range
    assert 'elapsed_ms=250' in failed_range
    assert 'prior_success_elapsed_ms=1000' in failed_range
    assert 'prior_explain_ranges=2' in failed_range
    assert 'prior_indexes_used=2' in failed_range
    assert 'prior_index_entries_scanned=62830' in failed_range
    assert 'prior_documents_scanned=54364' in failed_range
    assert 'prior_read_operations=64' in failed_range
    assert 'prior_execution_ms=1578' in failed_range
    assert 'private query detail' not in failed_range
    assert all('prior_success_elapsed_ms=' not in message for message in range_messages if message != failed_range)


@pytest.mark.parametrize(
    ('value_arm', 'value'),
    [('string_value', '0'), ('integer_value', -1)],
)
def test_partitioned_count_rejects_noninteger_and_negative_sdk_values(value_arm, value, monkeypatch):
    from database.batch_census_export import CensusOperationError

    recorded_counts = []
    monkeypatch.setattr(
        batch_census_export,
        'record_raw_count_aggregation',
        lambda _aggregation, count: recorded_counts.append(count),
    )
    client = FakeClient(response_frames=[[_sdk_count_response(value, value_arm=value_arm)]])

    with pytest.raises(CensusOperationError) as caught:
        sample_entry(client, BY_KEY['batch:ready_runnable'], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    assert isinstance(caught.value.__cause__, ValueError)
    assert len([call for call in client.calls if call[0] == 'count']) == 1
    assert client.transaction_events == ['begin', 'rollback']
    assert [call[0] for call in client.transaction_rpc_calls] == ['begin', 'rollback']
    assert len(client.transactions) == 1 and not client.transactions[0].in_progress
    assert len(recorded_counts) == 1


def test_partitioned_count_reports_every_raw_rpc_to_the_firestore_probe(monkeypatch):
    key = 'batch:ready_runnable'
    name = batch_census_export.collection_names(BY_KEY[key])[0]
    ranges = batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[key]
    partition_counts = [2, 3, 5, 7, 11, 13, 17, 19][: len(ranges)]
    recorded_counts = []
    monkeypatch.setattr(
        batch_census_export,
        'record_raw_count_aggregation',
        lambda _aggregation, count: recorded_counts.append(count),
    )
    client = FakeClient(partition_counts={name: partition_counts})

    sample = sample_entry(client, BY_KEY[key], now=1_000.0, timeout=20.0)

    assert sample.units == sum(partition_counts)
    assert recorded_counts == partition_counts


def test_partitioned_count_accepts_legitimate_zero_sdk_counts():
    key = 'batch:ready_runnable'
    name = batch_census_export.collection_names(BY_KEY[key])[0]
    ranges = batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[key]
    client = FakeClient(partition_counts={name: [0] * len(ranges)})

    sample = sample_entry(client, BY_KEY[key], now=1_000.0, timeout=20.0)

    assert sample.units == 0
    assert len([call for call in client.calls if call[0] == 'count']) == len(ranges)
    assert client.transaction_events == ['begin', 'rollback']
    assert len(client.transactions) == 1 and not client.transactions[0].in_progress


def test_seed_read_time_must_be_attached_to_its_result_frame():
    from database.batch_census_export import CensusOperationError

    key = 'batch:ready_runnable'
    client = FakeClient(
        response_frames=[
            [
                _sdk_count_response(2, read_time=None),
                _sdk_count_response(include_result=False, read_time=DEFAULT_READ_TIME),
            ]
        ]
    )

    with pytest.raises(CensusOperationError) as caught:
        sample_entry(client, BY_KEY[key], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    assert isinstance(caught.value.__cause__, ValueError)
    assert len([call for call in client.calls if call[0] == 'count']) == 1
    assert client.transaction_events == ['begin', 'rollback']
    assert len(client.transactions) == 1 and not client.transactions[0].in_progress


def test_conflicting_stream_read_time_fails_closed_and_rolls_back_seed():
    from database.batch_census_export import CensusOperationError

    key = 'batch:ready_runnable'
    client = FakeClient(
        response_frames=[
            [
                _sdk_count_response(2),
                _sdk_count_response(include_result=False, read_time=CONFLICTING_READ_TIME),
            ]
        ]
    )

    with pytest.raises(CensusOperationError) as caught:
        sample_entry(client, BY_KEY[key], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    assert isinstance(caught.value.__cause__, ValueError)
    assert len([call for call in client.calls if call[0] == 'count']) == 1
    assert client.transaction_events == ['begin', 'rollback']
    assert len(client.transactions) == 1 and not client.transactions[0].in_progress


@pytest.mark.parametrize('later_read_time', [None, CONFLICTING_READ_TIME])
def test_later_partition_must_match_seed_read_time(later_read_time):
    from database.batch_census_export import CensusOperationError

    key = 'batch:ready_runnable'
    name = batch_census_export.collection_names(BY_KEY[key])[0]
    client = FakeClient(
        partition_counts={name: [2, 3]},
        response_frames=[
            [_sdk_count_response(2)],
            [_sdk_count_response(3, read_time=later_read_time)],
        ],
    )

    with pytest.raises(CensusOperationError) as caught:
        sample_entry(client, BY_KEY[key], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    assert isinstance(caught.value.__cause__, ValueError)
    assert len([call for call in client.calls if call[0] == 'count']) == 2
    assert client.transaction_events == ['begin', 'rollback']
    assert len(client.transactions) == 1 and not client.transactions[0].in_progress


def test_snapshot_rollback_cleans_up_the_pinned_sdk_transaction_object():
    from google.cloud.firestore_v1.transaction import Transaction

    transaction = Transaction(SimpleNamespace(), max_attempts=1, read_only=True)
    transaction._id = b'pinned-sdk-transaction'
    calls = []

    def rollback(**kwargs):
        calls.append(kwargs)

    assert transaction.in_progress
    assert batch_census_export._rollback_snapshot_transaction(
        transaction,
        SimpleNamespace(rollback=rollback),
        'projects/test-project/databases/(default)',
        (),
        'batch:ready_runnable',
    )

    assert len(calls) == 1
    assert calls[0]['request']['transaction'] == b'pinned-sdk-transaction'
    assert not transaction.in_progress


def test_missing_seed_read_time_discards_total_and_rolls_back_transaction():
    from database.batch_census_export import CensusOperationError

    client = FakeClient(partition_counts={'batch_pipeline_prod_jobs': [2, 3, 5, 7, 11, 13, 17]})
    client.read_time = None

    with pytest.raises(CensusOperationError) as caught:
        sample_entry(client, BY_KEY['batch:ready_runnable'], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    assert isinstance(caught.value.__cause__, ValueError)
    assert len([call for call in client.calls if call[0] == 'count']) == 1
    assert client.transaction_events == ['begin', 'rollback']
    assert [call[0] for call in client.transaction_rpc_calls] == ['begin', 'rollback']


def test_seed_rollback_failure_discards_total_and_skips_later_ranges():
    from database.batch_census_export import CensusOperationError

    client = FakeClient(
        partition_counts={'batch_pipeline_prod_jobs': [2, 3, 5, 7, 11, 13, 17]},
        rollback_error=RuntimeError('private rollback detail'),
    )

    with pytest.raises(CensusOperationError) as caught:
        sample_entry(client, BY_KEY['batch:ready_runnable'], now=1_000.0, timeout=20.0)

    assert caught.value.operation == batch_census_export.COUNT_AGGREGATION
    assert isinstance(caught.value.__cause__, RuntimeError)
    assert 'private rollback detail' not in str(caught.value)
    assert len([call for call in client.calls if call[0] == 'count']) == 1
    assert client.transaction_events == ['begin', 'rollback']
    assert [call[0] for call in client.transaction_rpc_calls] == ['begin', 'rollback']


def test_one_failing_stock_does_not_blind_the_others(monkeypatch):
    import asyncio

    from utils.sync import batch_census as sweep

    def flaky(client, entry, *, now, timeout):
        if entry.key == 'batch:ready':
            raise RuntimeError('index missing')
        return StockSample(units=1, oldest_at=None)

    monkeypatch.setattr(batch_census_export, 'sample_entry', flaky)
    _fake_redis(monkeypatch)
    result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), now=1_000.0, concurrency=2))

    assert result['status'] == sweep.OUTCOME_PARTIAL
    assert result['failed'] == 1
    assert result['stocks'] == len(ENTRIES) - 1


def test_count_failure_logs_operation_and_unwrapped_status_without_error_details(caplog):
    from google.api_core.exceptions import FailedPrecondition, RetryError
    from utils.sync.batch_census import _sample

    client = FakeClient(
        count_errors={
            'batch_pipeline_prod_jobs': RetryError('private retry detail', FailedPrecondition('private query detail'))
        }
    )
    with caplog.at_level(logging.WARNING, logger='utils.sync.batch_census'):
        assert _sample(client, BY_KEY['batch:ready_runnable'], 1000.0, 5.0) is None

    message = caplog.records[-1].getMessage()
    assert message == (
        'event=batch_census_sample outcome=error operation=count_aggregation '
        'key=batch:ready_runnable status=FAILED_PRECONDITION'
    )
    assert 'private' not in message


def test_clock_projection_failure_logs_safe_exception_class(caplog):
    from utils.sync.batch_census import _sample

    client = FakeClient(clock_errors={'batch_pipeline_prod_jobs': RuntimeError('private document details')})
    with caplog.at_level(logging.WARNING, logger='utils.sync.batch_census'):
        assert _sample(client, BY_KEY['batch:ready_runnable'], 1000.0, 5.0) is None

    message = caplog.records[-1].getMessage()
    assert message == (
        'event=batch_census_sample outcome=error operation=oldest_clock_projection '
        'key=batch:ready_runnable exception_type=RuntimeError'
    )
    assert 'private' not in message


def test_disabled_census_reports_disabled_without_sampling(monkeypatch):
    import asyncio

    from utils.sync import batch_census as sweep

    monkeypatch.setenv('BATCH_CENSUS_EXPORT_ENABLED', 'false')
    result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), now=1_000.0))

    assert result['status'] == sweep.OUTCOME_DISABLED
    assert result['stocks'] == 0


def test_publish_uses_a_sentinel_for_rows_without_an_ageable_clock():
    metrics.publish({'batch:result_ready': StockSample(units=5, oldest_at=None)}, now=1_000.0)

    labels = {'machine': 'batch', 'state': 'result_ready'}
    assert metrics.UNITS.labels(**labels)._value.get() == 5
    assert metrics.OLDEST_AGE.labels(**labels)._value.get() == metrics.UNDATED_OLDEST_AGE_SENTINEL
    assert metrics.OBSERVED_AT.labels(**labels)._value.get() == 1_000.0


def test_publish_zeroes_an_empty_stock_and_reports_real_age():
    metrics.publish(
        {
            'batch:ready': StockSample(units=0, oldest_at=None),
            'batch:retry': StockSample(units=2, oldest_at=400.0),
        },
        now=1_000.0,
    )

    assert metrics.OLDEST_AGE.labels(machine='batch', state='ready')._value.get() == 0.0
    assert metrics.OLDEST_AGE.labels(machine='batch', state='retry')._value.get() == 600.0


def test_publish_keeps_the_previous_observation_for_a_failed_stock():
    labels = {'machine': 'batch', 'state': 'leased'}
    metrics.publish({'batch:leased': StockSample(units=1, oldest_at=900.0)}, now=1_000.0)
    before = metrics.OBSERVED_AT.labels(**labels)._value.get()

    metrics.publish({}, failures=('batch:leased',), now=2_000.0)

    assert metrics.OBSERVED_AT.labels(**labels)._value.get() == before
    assert metrics.UNITS.labels(**labels)._value.get() == 1


def test_publish_ignores_a_key_this_build_no_longer_declares():
    assert metrics.publish({'batch:gone': StockSample(units=4, oldest_at=None)}, now=1.0) == 0


def test_enrichment_pending_excludes_dormant_receipts_and_blocks_at_both_queries():
    client = FakeClient(counts={'sync_reprocess_outbox': 9001})
    sample = sample_entry(client, BY_KEY['enrichment_outbox:pending'], now=1000, timeout=5)
    assert sample.units == 9001
    assert all(call[3] == (('dormant', '==', False),) for call in client.calls)


def test_held_derived_and_terminal_rows_do_not_inflate_the_runnable_total():
    import asyncio
    from config.batch_census import DERIVED_STOCKS, HISTORY_STOCKS
    from utils.sync import batch_census as sweep

    assert {'batch:committed_hidden', 'batch:allowance_refused'} <= DERIVED_STOCKS
    assert HISTORY_STOCKS.isdisjoint(BY_KEY)
    client = FakeClient(counts={'batch_pipeline_prod_jobs': 3, 'batch_pipeline_prod_results': 100})
    entries = tuple(
        BY_KEY[key]
        for key in (
            'batch:ready_runnable',
            'batch:ready',
            'batch:ready_parked',
            'batch:committed_hidden',
            'batch:deep_backlog',
            'batch:allowance_refused',
            'batch:allowance_held',
        )
    )
    result = asyncio.run(sweep.snapshot(firestore_client=client, entries=entries, now=1000.0))
    assert result['units'] == 3


def test_account_erasure_deadline_ages_only_unresolved_account_deletion_intents():
    from datetime import datetime, timezone

    key = 'batch_privacy_late_sweeps'
    client = FakeClient(counts={key: 52}, oldest={key: datetime.fromtimestamp(10, timezone.utc)})
    sample = sample_entry(client, BY_KEY['privacy_late_erasure:account_deleted'], now=20, timeout=5)
    assert sample.units == 52 and sample.oldest_at == 10
    assert all(call[3] == (('reason', '==', 'account_deleted'),) for call in client.calls)
    assert client.calls[1][4:6] == ('changed_at', ('changed_at',))


@pytest.mark.parametrize(
    ('key', 'scope', 'filters'),
    [
        ('record_projection_rebuild:pending', COLLECTION, ()),
        ('conversation_batch_purge:ready', COLLECTION, (('due_at', '<=', None),)),
        ('frame_deletion_outbox:pending', COLLECTION_GROUP, ()),
        (
            'vector_repair_outbox:active',
            COLLECTION_GROUP,
            (('event_type', '==', 'vector_repair_purge'), ('status', 'in', ['pending', 'in_progress'])),
        ),
        ('dream_due:ready', COLLECTION, (('due_at', '<=', None),)),
    ],
)
def test_flow_depth_counts_only_live_work_without_an_oldest_read(key, scope, filters):
    from datetime import datetime, timezone
    from config.batch_census import COLLECTIONS

    entry = BY_KEY[key]
    (name,) = COLLECTIONS[entry.collection]
    client = FakeClient(counts={name: 2_000_001})
    sample = sample_entry(client, entry, now=3600.0, timeout=5)
    if key in {'dream_due:ready', 'conversation_batch_purge:ready'}:
        filters = (('due_at', '<=', datetime.fromtimestamp(3600, timezone.utc)),)
    assert client.calls == [('count', name, scope, filters, 5, batch_census_export._NO_COUNT_RETRY)]
    assert sample.units == 2_000_001


def test_privacy_and_wal_counts_cross_the_old_10001_ceiling(monkeypatch):
    from unittest.mock import Mock
    from database import privacy_check_metrics as privacy, record_wal_capacity as wal

    client = Mock()
    collection = client.collection.return_value
    count = Mock()
    count.count.return_value.get.return_value = [[SimpleNamespace(value=48823)]]
    collection.order_by.return_value = count
    privacy.observe_post_window_pending(collection, 'execute_at', 'artifact_execution')
    assert privacy.POST_WINDOW_PENDING.labels('artifact_execution')._value.get() == 48823
    count.limit.assert_not_called()
    monkeypatch.setattr(
        wal.FirestoreTransaction, 'intake_reference', staticmethod(lambda *args: SimpleNamespace(parent=collection))
    )
    collection.where.return_value = count
    count.limit.return_value.stream.return_value = [FakeSnapshot({'wal_pending_since': 11})]
    assert wal.pending_sample(client, 'test') == (48823, 11)
    count.limit.assert_called_once_with(1)  # Only the oldest-row lookup limits results.


def test_privacy_pending_observation_advances_only_on_success(monkeypatch):
    from unittest.mock import Mock
    from database import privacy_check_metrics as privacy

    collection = Mock()
    query = collection.order_by.return_value.count.return_value
    query.get.side_effect = [
        [[SimpleNamespace(value=9)]],
        TimeoutError(),
        [[SimpleNamespace(value=None)]],
        [[SimpleNamespace(value=0.0)]],
    ]
    monkeypatch.setattr(privacy, 'time', SimpleNamespace(time=iter((101, 104)).__next__))
    phase = 'artifact_proof'
    for depth, observed in ((9, 101), (9, 101), (9, 101), (0, 104)):
        privacy.observe_post_window_pending(collection, 'due_at', phase)
        assert privacy.POST_WINDOW_PENDING.labels(phase)._value.get() == depth
        assert privacy.POST_WINDOW_PENDING_OBSERVED_AT.labels(phase)._value.get() == observed


# --- audit coverage ---------------------------------------------------------


AUDIT_STOCKS = (
    'memory_outbox:pending',
    'speaker_outbox:open',
    'enrichment_outbox:pending',
    'cap_hold:held',
    'pipeline_ledger:capturing',
    'batch:committed_hidden',
    'batch:deep_backlog',
    'batch:allowance_held',
)


def test_allowance_parked_jobs_and_policy_refusals_remain_distinct_stocks():
    parked = BY_KEY['batch:allowance_held']
    refused = BY_KEY['batch:allowance_refused']
    assert parked.filters == (('state', '==', 'allowance_held'),)
    assert parked.clock == 'enqueued_at'
    assert refused.filters == (
        ('compute_decision.outcome', '==', 'held'),
        ('compute_decision.reason', 'in', ('allowance_exhausted', 'allowance_unavailable', 'budget_exhausted')),
    )
    assert refused.clock == 'compute_decision.at'
    assert parked.age_alarm_seconds is None
    assert refused.age_alarm_seconds is None


@pytest.mark.parametrize('key', AUDIT_STOCKS)
def test_every_stock_the_audit_named_is_registered_with_a_clock(key):
    entry = BY_KEY[key]
    if entry.machine in {'memory_outbox', 'speaker_outbox'}:
        # No immutable acceptance clock exists at the writer, and the retry/wake
        # clocks move into the future. The ruling requires the explicit undated
        # sentinel rather than an age that clamps to a healthy 0.
        assert entry.clock is None, key
        assert entry.age_alarm_seconds is None, key
        assert 'sentinel' in entry.note, key
    else:
        assert entry.clock, f'{key} has no ageable clock, so the audit finding is still blind'
        assert not entry.clock.endswith(('_deadline_at', '_until')), key
    assert entry.collection in {
        'jobs',
        'results',
        'memory_outbox',
        'enrichment_outbox',
        'speaker_outbox',
        'cap_holds',
        'pipeline_ledger',
    }


def test_retry_and_wake_clocks_are_never_published_as_an_age():
    """A retry/wake clock can move into the future; aging from it reads healthy."""
    for key, retry_clock in (
        ('memory_outbox:pending', 'available_at'),
        ('memory_outbox:processing', 'available_at'),
        ('memory_outbox:retryable_failure', 'available_at'),
        ('speaker_outbox:open', 'due_at'),
        ('speaker_outbox:terminal_pending', 'due_at'),
    ):
        entry = BY_KEY[key]
        assert entry.clock != retry_clock, key
        assert entry.clock is None, key
        assert entry.age_alarm_seconds is None, key


def test_undated_stocks_publish_a_count_and_no_oldest_read():
    client = FakeClient(counts={'memory_outbox': 4})
    entry = BY_KEY['memory_outbox:pending']

    sample = sample_entry(client, entry, now=1_000.0, timeout=1.0)

    assert sample.units == 4
    assert sample.oldest_at is None
    assert [call[0] for call in client.calls] == ['count']
    metrics.publish({entry.key: sample}, now=1_000.0)
    assert metrics.OLDEST_AGE.labels(machine='memory_outbox', state='pending')._value.get() == (
        metrics.UNDATED_OLDEST_AGE_SENTINEL
    )


def test_every_stock_keeps_its_count_cap_and_at_most_one_oldest_read():
    """The count exception is capped; every other stock keeps the one-count budget."""
    from config.batch_census import COLLECTIONS

    for entry in ENTRIES:
        names = COLLECTIONS[entry.collection]
        assert len(names) == 1, f'{entry.key} reads {names}; production census is one collection per stock'
        assert not names[0].endswith('_dev_jobs') and 'dev' not in names[0], entry.key

        client = FakeClient(counts={names[0]: 2}, oldest={names[0]: 500.0})
        sample_entry(client, entry, now=1_000.0, timeout=1.0)
        counts = [call for call in client.calls if call[0] == 'count']
        streams = [call for call in client.calls if call[0] == 'stream']
        expected_counts = (
            len(batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[entry.key])
            if entry.key in batch_census_export.PARTITIONED_COUNT_STOCKS
            else 1
        )
        assert len(counts) == expected_counts, entry.key
        if entry.key in batch_census_export.PARTITIONED_COUNT_STOCKS:
            assert all(call[7] is None for call in counts), entry.key
        else:
            assert counts[0][5] is batch_census_export._NO_COUNT_RETRY, entry.key
        assert len(streams) <= 1, entry.key


def test_every_registered_collection_resolves_to_physical_names():
    from config.batch_census import COLLECTIONS

    for entry in ENTRIES:
        assert COLLECTIONS[entry.collection], entry.key
        assert all(name for name in COLLECTIONS[entry.collection])


# --- rendered alarms --------------------------------------------------------


def _rendered_rules():
    import importlib.util

    spec = importlib.util.spec_from_file_location('generate_batch_census_alerts', GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_checked_in_alert_export_matches_the_registry():
    module = _rendered_rules()
    split = json.loads((MONITORING / 'alerts/batch-census.json').read_text())
    combined = json.loads((MONITORING / 'alert-rules.json').read_text())

    assert {rule['uid']: rule for rule in split} == {rule['uid']: rule for rule in module.rules()}
    by_uid = {rule['uid']: rule for rule in combined}
    for rule in split:
        assert by_uid[rule['uid']] == rule


def test_snapshot_blind_alert_uses_the_15_minute_freshness_threshold():
    module = _rendered_rules()
    by_uid = {item['uid']: item for item in module.rules()}
    rule = by_uid[module.SNAPSHOT_BLIND_UID]

    assert rule['for'] == '0s'
    assert by_uid[module.BLIND_UID]['for'] == '15m'
    assert module.SNAPSHOT_FRESH_SECONDS == 900
    assert rule['data'][0]['model']['expr'] == (
        '(time() - max(omi_batch_pipeline_census_snapshot_timestamp_seconds)) or vector(1e9)'
    )
    assert rule['data'][1]['model']['expression'] == '$A > 900'
    assert rule['for'] == '0s' and rule['isPaused'] is False
    assert rule['labels']['severity'] == 'warning'
    assert rule['labels']['tier'] == rule['labels']['audience'] == 'agent'
    assert rule['labels']['owner'] == 'goal-pipeline'
    assert rule['notification_settings']['receiver'] == 'Omi - Services Alerting (Telegram)'
    assert rule['notification_settings']['group_wait'] == '30s'
    assert rule['notification_settings']['group_interval'] == '1h'
    assert rule['notification_settings']['repeat_interval'] == '24h'
    assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    assert 'paging_target' not in rule['labels']


def test_queue_rules_retire_the_blanket_age_alarms():
    assert not any(rule['uid'].startswith('omi-census-age-') for rule in _rendered_rules().rules())


def test_alert_uids_fit_grafana_and_name_their_identity():
    module = _rendered_rules()
    for rule in module.rules():
        assert len(rule['uid']) <= 40, rule['uid']
        assert rule['labels']['alert_identity'] == rule['uid']
        assert rule['labels']['impact'] == 'product'
        if rule['labels']['component'] == 'queue-flow' and rule['labels']['tier'] == 'page':
            receiver = 'Omi - Queue flow phone wake'
        else:
            receiver = 'Omi - Services Alerting (Telegram)'
        assert rule['notification_settings']['receiver'] == receiver
        if rule['labels']['tier'] == 'agent':
            assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent'], rule['uid']


def test_phone_wake_matcher_cannot_route_the_five_rules_or_snapshot_blindness():
    from datetime import datetime, timezone

    from paging.publisher import QUEUE_ROUTES, QUEUE_PUBLISHER, parse_events
    from paging.queue_routes import QUEUE_PAGE_INSTANCES, QUEUE_PAGE_RECEIVER, QUEUE_SILENT_UIDS

    module = _rendered_rules()
    by_uid = {rule['uid']: rule for rule in module.rules()}
    expected = {
        'omi-flow-no-drain-1-page',
        'omi-flow-no-drain-6-page',
        'omi-erasure-account-deadline',
        'omi-staged-transcript-deadline',
        'omi-flow-cap-paid-hold-age',
    }
    assert QUEUE_SILENT_UIDS == expected
    assert set(QUEUE_PAGE_INSTANCES) == expected
    now = datetime.now(timezone.utc)

    for uid in expected:
        rule = by_uid[uid]
        labels = rule['labels']
        settings = rule['notification_settings']
        assert rule['isPaused'] is False
        assert labels['owner'] == 'goal-pipeline'
        assert labels['tier'] == labels['audience'] == 'agent'
        assert labels['severity'] == 'warning'
        assert 'paging_target' not in labels
        assert settings['receiver'] == 'Omi - Services Alerting (Telegram)'
        assert settings['mute_time_intervals'] == ['omi-tier-silent']
        assert rule['annotations']['owner'] == 'Pipeline'
        assert rule['annotations']['review_by'] == module.QUEUE_SILENT_REVIEW_BY
        assert rule['uid'] not in {route_uid for route_uid, _ in QUEUE_ROUTES}
        assert settings['receiver'] != QUEUE_PAGE_RECEIVER
        for queue in QUEUE_PAGE_INSTANCES[uid]:
            payload = {
                'alerts': [
                    {
                        'labels': {'alert_identity': uid, 'paging_target': 'prod-queue-flow', 'queue': queue},
                        'status': 'firing',
                        'startsAt': now.isoformat(),
                        'fingerprint': '0123456789abcdef',
                    }
                ],
                'truncatedAlerts': 0,
            }
            with pytest.raises(KeyError):
                parse_events(payload, now, publisher=QUEUE_PUBLISHER)

    blind = by_uid[module.SNAPSHOT_BLIND_UID]
    assert blind['notification_settings']['receiver'] == 'Omi - Services Alerting (Telegram)'
    assert blind['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    assert blind['notification_settings']['receiver'] != QUEUE_PAGE_RECEIVER
    assert 'paging_target' not in blind['labels']
    assert module.SNAPSHOT_BLIND_UID not in {route_uid for route_uid, _ in QUEUE_ROUTES}
    blind_payload = {
        'alerts': [
            {
                'labels': {
                    'alert_identity': module.SNAPSHOT_BLIND_UID,
                    'paging_target': 'prod-queue-flow',
                    'queue': 'batch_backlog_release',
                },
                'status': 'firing',
                'startsAt': now.isoformat(),
                'fingerprint': '0123456789abcdef',
            }
        ],
        'truncatedAlerts': 0,
    }
    with pytest.raises(KeyError):
        parse_events(blind_payload, now, publisher=QUEUE_PUBLISHER)


def test_erasure_deadline_reads_age_and_freshness_from_the_same_newest_source():
    rules = {rule['uid']: rule for rule in _rendered_rules().rules()}
    expr = rules['omi-erasure-account-deadline']['data'][0]['model']['expr']
    assert 'omi_batch_pipeline_census_state_oldest_age_seconds' in expr
    assert '== scalar(max(' in expr
    assert 'time() - 1800' in expr
    assert '> 86400' in expr


def test_alarmed_stocks_are_aged_from_an_acceptance_clock():
    """A deadline clock reads 0 for the whole legitimate wait, so a stock aged
    from one would show healthy while rows sit, and its alarm could only fire
    after the deadline had already dead-lettered them."""
    for entry in ENTRIES:
        if entry.age_alarm_seconds is None:
            continue
        assert entry.clock, entry.key
        assert not entry.clock.endswith(('_deadline_at', '_until')), entry.key


def test_deadline_clocks_stay_in_custody_not_in_the_age_reading():
    for key, deadline in (
        ('batch:record_pending', 'record_dead_letter_deadline_at'),
        ('batch:quarantined', 'held_deadline_at'),
        ('batch_projection:quarantine_held', 'held_deadline_at'),
    ):
        entry = BY_KEY[key]
        assert entry.clock != deadline, key
        assert entry.custody is not None and entry.custody.clock == deadline, key


def test_scheduler_declares_the_census_run_without_creating_it_in_code():
    import yaml
    from utils.sync import batch_census as sweep

    document = yaml.safe_load(SCHEDULER.read_text())
    jobs = document['environments']['prod']['jobs']
    census = next(job for job in jobs if job['name'] == 'batch-stock-census')
    assert census['target']['uri'].endswith('/v2/batch-census/run')
    assert census['schedule'] == '*/10 * * * *'
    assert census['state'] == 'ENABLED'
    assert census['owner'] == 'backend/docs/runbooks/batch-stuck-census.md'
    assert census['attempt_deadline'] == '1800s'

    endpoint_timeout = DEFAULT_SYNC_JOBS_RUN_TIMEOUT_SECONDS

    partition_counts_by_key = {
        key: len(ranges) for key, ranges in batch_census_export.COUNT_PARTITION_RANGES_BY_KEY.items()
    }
    count_requests = len(ENTRIES) - len(partition_counts_by_key) + sum(partition_counts_by_key.values())
    # The once-per-hour exact pass; the other five passes skip both hourly stocks' ranges.
    assert count_requests == 81
    hourly_ranges = sum(partition_counts_by_key[key] for key in batch_census_export.HOURLY_COUNT_STOCKS)
    assert count_requests - hourly_ranges == 65

    def stock_bound_seconds(entry):
        partition_count = partition_counts_by_key.get(entry.key)
        if partition_count is None:
            count_bound = batch_census_export.DEFAULT_RPC_TIMEOUT_SECONDS
        else:
            count_bound = (
                partition_count * batch_census_export.PARTITIONED_COUNT_TIMEOUT_SECONDS
                + 2 * batch_census_export.PARTITIONED_TRANSACTION_TIMEOUT_SECONDS
            )
        return count_bound + (batch_census_export.DEFAULT_RPC_TIMEOUT_SECONDS if entry.clock else 0)

    worker_seconds = sum(stock_bound_seconds(entry) for entry in ENTRIES)
    max_stock_seconds = max(stock_bound_seconds(entry) for entry in ENTRIES)
    partitioned_stock_bound = (
        max(partition_counts_by_key.values()) * batch_census_export.PARTITIONED_COUNT_TIMEOUT_SECONDS
        + 2 * batch_census_export.PARTITIONED_TRANSACTION_TIMEOUT_SECONDS
    )
    schedule_bound = (
        worker_seconds / sweep.SNAPSHOT_CONCURRENCY + (1 - 1 / sweep.SNAPSHOT_CONCURRENCY) * max_stock_seconds
    )
    assert worker_seconds == 6_850
    assert partitioned_stock_bound == 170
    assert schedule_bound == pytest.approx(1_333.3333333333)
    assert sweep.SNAPSHOT_CONCURRENCY == 6
    assert sweep.CONCURRENCY == 4  # hourly age reads retain their existing worker limit
    assert schedule_bound < endpoint_timeout
    assert endpoint_timeout - schedule_bound == pytest.approx(166.6666666667)
    assert int(census['attempt_deadline'][:-1]) - endpoint_timeout == 300
    assert schedule_bound < int(census['attempt_deadline'][:-1])


def test_dashboard_reads_the_census_series_and_is_not_empty():
    dashboard = json.loads((MONITORING / 'dashboards/general/batch-stuck-census.json').read_text())
    # Collapsed rows keep their panels nested under the row.
    panels = [nested for panel in dashboard['panels'] for nested in [panel, *panel.get('panels', [])]]
    expressions = [target['expr'] for panel in panels for target in panel.get('targets', []) if target.get('expr')]
    joined = '\n'.join(expressions)
    assert 'omi_batch_pipeline_census_state_units' in joined
    assert 'omi_batch_pipeline_census_state_oldest_age_seconds' in joined
    assert 'omi_batch_pipeline_census_snapshot_timestamp_seconds' in joined
    assert len(expressions) >= 4


@pytest.mark.parametrize('ref, metric', [('A', 'units'), ('B', 'oldest_age_seconds')])
def test_dashboard_covers_each_registered_stock_once(ref, metric):
    dashboard = json.loads((MONITORING / 'dashboards/general/batch-stuck-census.json').read_text())
    tables = {p['id']: p for row in dashboard['panels'] for p in row.get('panels', [])}
    coverage = {key: [] for key in BY_KEY}
    for panel_id in (100, 110, 120, 130, 140, 150):
        target = next(t for t in tables[panel_id]['targets'] if t['refId'] == ref)
        expr = target['expr']
        # Check the value selector and both newest-observation selectors before the history filter.
        selectors = re.findall(r'omi_batch_pipeline_census_state_(\w+)\{[^}]*machine=~"([^"]+)"', expr)
        assert selectors, panel_id
        machines = selectors[0][1]
        assert selectors == [(metric, machines), ('observed_at_seconds', machines), ('observed_at_seconds', machines)]
        terminal = set(re.findall(r'machine="(\w+)",state="(\w+)"', expr))
        if terminal or panel_id == 150:
            operator = 'and' if panel_id == 150 else 'unless'
            assert f'{operator} on(machine, state)' in expr
        for entry in ENTRIES:
            in_history = (entry.machine, entry.state) in terminal
            if re.fullmatch(machines, entry.machine) and in_history == (panel_id == 150):
                coverage[entry.key].append(panel_id)

    assert {key: panels for key, panels in coverage.items() if len(panels) != 1} == {}
    assert coverage['batch:committed'] == [150]


def test_changed_exporter_sources_select_the_export_contract():
    import runpy

    selector = runpy.run_path(str(REPO / 'backend/scripts/select_backend_unit_tests.py'))
    all_tests = selector['discover_all_tests']()
    for path in (
        'backend/database/batch_census_export.py',
        'backend/utils/observability/batch_census.py',
        'backend/utils/sync/batch_census.py',
        'backend/scripts/generate_batch_census_alerts.py',
    ):
        selected, reason = selector['tests_for_changed_paths']([path], all_tests)
        assert 'tests/unit/test_batch_census_export.py' in selected, (path, reason)


def test_census_series_survive_the_sync_scrape_and_ingestion_allowlist():
    """An alarm can only fire on a family the sync scrape keeps and Grafana imports."""
    import re

    import yaml

    from scripts.alert_backtest import metric_names, prometheus

    module = _rendered_rules()
    queried = set().union(
        *(
            metric_names(node['model'].get('expr', ''))
            for rule in module.rules()
            for node in rule['data']
            if prometheus(node) and node['datasourceUid'] == 'prometheus'
        )
    )
    assert queried
    assert queried <= set(json.loads((MONITORING / 'metric-inventory.prod.json').read_text())['declared_metrics'])

    gmp = yaml.safe_load((REPO / 'backend/deploy/cloud_run_gmp_sync.yaml').read_text())
    keep = next(item for item in gmp['spec']['endpoints'][0]['metricRelabeling'] if item['action'] == 'keep')['regex']
    for name in queried:
        assert re.fullmatch(keep, name), f'{name} is dropped by the sync GMP keep rule'

    for exporter in ('prod_sync_omi_cloud_run_metrics_exporter.yaml', 'dev_sync_omi_cloud_run_metrics_exporter.yaml'):
        values = yaml.safe_load((MONITORING / 'prometheus-stackdriver-exporter' / exporter).read_text())
        prefixes = values['stackdriver']['metrics']['prefixes']
        assert any(
            name.startswith(prefix.removeprefix('prometheus.googleapis.com/'))
            for name in queried
            for prefix in prefixes
            if prefix.endswith('_')
        )


def test_staged_transcript_deadline_uses_nested_settlement_clock():
    client = FakeClient(counts={'batch_pipeline_prod_jobs': 2}, oldest={'batch_pipeline_prod_jobs': 123})
    assert sample_entry(client, BY_KEY['batch:result_ready'], now=1000, timeout=1) == StockSample(2, 123)


def test_hourly_census_uses_only_verified_waiting_clocks():
    from config.batch_census import WAITING_CLOCKS

    assert WAITING_CLOCKS.keys() <= BY_KEY.keys()
    assert WAITING_CLOCKS['batch:ready_parked'] == 'enqueued_at'
    assert WAITING_CLOCKS['batch:result_ready'] == 'enqueued_at'
    assert WAITING_CLOCKS['batch_projection:ready'] == 'committed_at'
    assert {key for key in WAITING_CLOCKS if key.startswith('pipeline_ledger:')} == {
        entry.key for entry in ENTRIES if entry.machine == 'pipeline_ledger'
    }
    assert not {key for key in WAITING_CLOCKS if key.startswith(('cap_hold:', 'memory_outbox:', 'enrichment_outbox:'))}
    assert set(WAITING_CLOCKS).isdisjoint(
        {
            'record_projection_rebuild:pending',
            'dream_due:ready',
            'conversation_batch_purge:ready',
            'batch_projection:completed',
            'speaker_outbox:open',
            'vector_repair_outbox:active',
        }
    )


def test_hourly_range_counts_stock_predicates_and_clock_types():
    from datetime import datetime, timezone

    now = 1_800_000_000.0
    for key, clock, timestamp in [
        ('batch:allowance_refused', 'enqueued_at', False),
        ('pipeline_ledger:sealed', 'admitted_at', False),
        ('privacy_late_erasure:account_deleted', 'changed_at', True),
    ]:
        entry = BY_KEY[key]
        client = FakeClient()
        assert batch_census_export.sample_waiting_ages(client, entry, now=now, timeout=5) == {1: 0, 7: 0, 30: 0}
        assert len(client.calls) == 3
        for day, (kind, _, scope, filters, budget) in zip((1, 7, 30), client.calls):
            assert (kind, scope, budget) == ('count', entry.scope, 5)
            assert [(field, op) for field, op, _ in filters[:-2]] == [(field, op) for field, op, _ in entry.filters]
            cutoff = now - day * 86400
            epoch = datetime.fromtimestamp(0, timezone.utc) if timestamp else 0
            expected = datetime.fromtimestamp(cutoff, timezone.utc) if timestamp else cutoff
            assert filters[-2:] == ((clock, '>', epoch), (clock, '<', expected))

    client = FakeClient()
    batch_census_export.sample_waiting_ages(client, BY_KEY['batch:deep_backlog'], now=now, timeout=5)
    assert [call[3][-1] for call in client.calls] == [('enqueued_at', '<', now - days * 86400) for days in (7, 30)]


def test_hourly_schedule_is_fleet_wide_and_keeps_a_failed_stocks_last_observation(monkeypatch):
    import asyncio
    import yaml
    from unittest.mock import Mock
    from database import redis_db
    from utils.sync import batch_census as sweep

    jobs = yaml.safe_load(SCHEDULER.read_text())['environments']['prod']['jobs']
    hourly = [j for j in jobs if 'age_distribution=true' in j['target']['uri']]
    assert [(j['name'], j['schedule'], j['time_zone']) for j in hourly] == [
        ('batch-stock-census-ages', '5 * * * *', 'UTC')
    ]
    claimed = set()

    def claim(key, value, *, nx, ex):
        assert value == '1' and nx and ex >= 3600
        if key in claimed:
            return False
        claimed.add(key)
        return True

    redis = Mock()
    redis.set.side_effect = claim
    monkeypatch.setattr(redis_db, 'r', redis)
    monkeypatch.setattr(sweep, 'WAITING_CLOCKS', {'batch:leased': 'enqueued_at', 'batch:retry': 'enqueued_at'})
    now = 1_800_000_000.0
    early = {1: 5, 7: 3, 30: 1}

    def counts(client, entry, *, now: float, timeout: float):
        if now >= 1_800_003_600 and entry.key == 'batch:leased':
            raise TimeoutError
        return early if now < 1_800_003_600 else {1: 0, 7: 0, 30: 0}

    monkeypatch.setattr(batch_census_export, 'sample_waiting_ages', counts)
    for moment, expected in [(now, 'ok'), (now + 600, 'already_run'), (now + 3600, 'partial')]:
        result = asyncio.run(sweep.hourly_waiting_ages(firestore_client=FakeClient(), now=moment))
        assert result['outcome'] == expected
    assert metrics.AGE_OBSERVED_AT.labels('batch', 'leased')._value.get() == now
    assert metrics.AGE_OBSERVED_AT.labels('batch', 'retry')._value.get() == now + 3600
    for day, value in early.items():
        assert metrics.OLDER_UNITS.labels('batch', 'leased', f'{day}d')._value.get() == value
        assert metrics.OLDER_UNITS.labels('batch', 'retry', f'{day}d')._value.get() == 0
    redis.set.reset_mock()
    monkeypatch.setenv('BATCH_CENSUS_EXPORT_ENABLED', 'false')
    assert asyncio.run(sweep.hourly_waiting_ages(firestore_client=FakeClient()))['outcome'] == 'disabled'
    redis.set.assert_not_called()


def test_hourly_age_scrape_selects_same_workers_clock_and_counts_per_stock(monkeypatch, tmp_path):
    from prometheus_client.metrics_core import GaugeMetricFamily
    from utils.sync import worker_metrics

    workers = {}
    for name, readings in [('maintenance', [(11, 8), (5, 3)]), ('http', [(10, 20), (15, 0)])]:
        path = tmp_path / f'{name}.sock'
        path.touch()
        clock = GaugeMetricFamily(metrics.AGE_OBSERVED_AT._name, 'clock', labels=['machine', 'state'])
        buckets = GaugeMetricFamily(metrics.OLDER_UNITS._name, 'units', labels=['machine', 'state', 'age'])
        for state, (observed, count) in zip(('ready', 'retry'), readings):
            clock.add_metric(['batch', state], observed)
            for age in ('1d', '7d', '30d'):
                buckets.add_metric(['batch', state, age], count)
        workers[path] = [clock, buckets]
    (tmp_path / 'maintenance.owner').write_text('maintenance')
    monkeypatch.setattr(worker_metrics, '_scrape', workers.__getitem__)
    result = {f.name: f for f in worker_metrics.WorkerGroupCollector(str(tmp_path)).collect()}
    for name, expected in [
        (metrics.AGE_OBSERVED_AT._name, {'ready': 11, 'retry': 15}),
        (metrics.OLDER_UNITS._name, {'ready': 8, 'retry': 0}),
    ]:
        assert all(sample.value == expected[sample.labels['state']] for sample in result[name].samples)
    assert len(result[metrics.OLDER_UNITS._name].samples) == 6


def test_hourly_age_families_fit_both_backend_sync_profiles():
    import re
    import yaml

    for profile in ('cloud_run_gmp_backend_sync.yaml', 'cloud_run_gmp_sync.yaml'):
        spec = yaml.safe_load((REPO / 'backend/deploy' / profile).read_text())['spec']
        for name in (metrics.OLDER_UNITS._name, metrics.AGE_OBSERVED_AT._name):
            for rule in spec['endpoints'][0]['metricRelabeling']:
                value = ';'.join(name if source == '__name__' else '' for source in rule['sourceLabels'])
                assert bool(re.fullmatch(rule['regex'], value)) == (rule['action'] == 'keep')


# --- hourly exact counts for the terminal stocks ------------------------------


class _FakeRedis:
    def __init__(self, *, fail: bool = False):
        import threading

        self.values: dict[str, str] = {}
        self.fail = fail
        self.lock = threading.Lock()

    def set(self, key, value, *, nx=False, ex=None):
        if self.fail:
            raise ConnectionError('private redis detail')
        assert ex == 7200
        with self.lock:
            if nx and key in self.values:
                return False
            self.values[key] = value
            return True

    def get(self, key):
        if self.fail:
            raise ConnectionError('private redis detail')
        with self.lock:
            return self.values.get(key)


def _fake_redis(monkeypatch, **kwargs):
    from database import redis_db

    redis = _FakeRedis(**kwargs)
    monkeypatch.setattr(redis_db, 'r', redis)
    return redis


def _hourly_pass(monkeypatch, *, counts=None):
    """Record which sampler each stock used; hourly stocks count 50_000_000 rows."""
    calls = []

    def exact(client, entry, *, now, timeout):
        calls.append(('exact', entry.key, now))
        units = (counts or {}).get(entry.key, 50_000_000)
        if isinstance(units, Exception):
            raise units
        return StockSample(units=units, oldest_at=now - 100.0)

    def oldest(client, entry, *, now, timeout):
        calls.append(('oldest', entry.key, now))
        return now - 30.0

    monkeypatch.setattr(batch_census_export, 'sample_entry', exact)
    monkeypatch.setattr(batch_census_export, 'sample_oldest', oldest)
    return calls


_HOURLY_ENTRIES = tuple(BY_KEY[key] for key in ('batch:committed', 'batch_projection:completed', 'batch:ready'))


@pytest.mark.parametrize(
    ('hour', 'initial', 'recovery', 'delay'),
    [
        (11, (None, 1), (None, 7), 1200),
        (12, (6, 6), (3, 1), 600),
        (23, (2, 3), (5, None), 1200),
        (0, (8, 8), (8, 8), 600),  # worst case, both stocks use all 16 calls
    ],
)
@pytest.mark.parametrize('slow_seconds', [22, 35])
def test_terminal_deadlines_on_different_ranges(monkeypatch, hour, initial, recovery, delay, slow_seconds):
    """Dec 23 ordinals (committed, completed). Model a slow recovery or a second hard deadline."""
    import asyncio

    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    start = datetime(2026, 12, 23, hour, tzinfo=timezone.utc).timestamp()
    entries = _HOURLY_ENTRIES[:2]
    names = [batch_census_export.collection_names(entry)[0] for entry in entries]
    labels = [{'machine': entry.machine, 'state': entry.state} for entry in entries]
    metrics.publish({entry.key: StockSample(19, start - 3600) for entry in entries}, now=start - 600)

    def run(client, offset):
        return asyncio.run(sweep.snapshot(firestore_client=client, entries=entries, now=start + offset))

    first = FakeClient(
        partition_counts={
            name: [99] * (ordinal - 1) + [DeadlineExceeded('private')] if ordinal else [3] * 8
            for name, ordinal in zip(names, initial)
        },
        read_time=datetime.fromtimestamp(start, timezone.utc),
    )
    assert run(first, 0)['failed'] == sum(bool(ordinal) for ordinal in initial)
    early = FakeClient()
    run(early, 599)
    assert not any(call[0] == 'count' for call in early.calls)

    retry = FakeClient(
        partition_counts={name: [5] * 8 for name in names},
        oldest={name: start - 3600 for name in names},
        read_time=datetime.fromtimestamp(start + delay, timezone.utc),
    )
    original = retry._firestore_api.run_aggregation_query
    remaining = dict(zip(names, recovery))

    def timed_range(**kwargs):
        name = kwargs['request']['structured_aggregation_query'].name
        frames = list(original(**kwargs))
        if remaining[name]:
            remaining[name] -= 1
            if remaining[name] == 0 and kwargs['timeout'] < slow_seconds:
                raise DeadlineExceeded('private')
        return frames

    monkeypatch.setattr(retry._firestore_api, 'run_aggregation_query', timed_range)
    result = run(retry, delay)
    assert result['failed'] == (sum(bool(ordinal) for ordinal in recovery) if slow_seconds > 30 else 0)
    for entry, name, label, failed, slow in zip(entries, names, labels, initial, recovery):
        counts = [call for call in retry.calls if call[:2] == ('count', name)]
        streams = [call for call in retry.calls if call[:2] == ('stream', name)]
        assert sum(call[:2] == ('count', name) for call in first.calls) == (failed or 8)
        assert all(call[7] is None for call in counts)
        if failed:
            assert counts[0][5:7] == (b'snapshot', None)
            assert all(call[5:7] == (None, retry.read_time) for call in counts[1:])
        if slow and slow_seconds > 30:
            assert len(counts) == slow and not streams
            assert sweep._exact_count_key(entry.key) not in redis.values
            assert metrics.UNITS.labels(**label)._value.get() == 19
            assert metrics.OBSERVED_AT.labels(**label)._value.get() == start - 600
            assert metrics.OLDEST_AGE.labels(**label)._value.get() == 3000
        else:
            assert len(counts) == (8 if failed else 0)
            assert len(streams) == 1 and streams[0][5] == (entry.clock,)
            assert metrics.UNITS.labels(**label)._value.get() == (40 if failed else 24)
            assert metrics.OBSERVED_AT.labels(**label)._value.get() == start + delay
            assert metrics.OLDEST_AGE.labels(**label)._value.get() == 3600 + delay
    late = FakeClient()
    run(late, 3000)
    assert not any(call[0] == 'count' for call in late.calls)


def test_terminal_range_timeouts_share_the_original_stock_budget(monkeypatch):
    client = FakeClient()
    clock = [0.0]
    monkeypatch.setattr(batch_census_export, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    original = client._firestore_api.run_aggregation_query

    def delayed(**kwargs):
        frames = list(original(**kwargs))
        clock[0] += min(23, kwargs['timeout'])
        return frames

    monkeypatch.setattr(client._firestore_api, 'run_aggregation_query', delayed)
    with pytest.raises(batch_census_export.CensusOperationError):
        sample_entry(client, BY_KEY['batch:committed'], now=1000, timeout=25)
    assert [call[4] for call in client.calls] == [25] * 6 + [22]
    assert clock[0] == 160


def test_terminal_result_expiring_during_pass_cannot_refresh_observation(monkeypatch):
    import asyncio

    from utils.sync import batch_census as sweep

    _fake_redis(monkeypatch)
    start = datetime(2026, 12, 23, 23, tzinfo=timezone.utc).timestamp()
    entry = BY_KEY['batch:committed']
    metrics.publish({entry.key: StockSample(19, start - 3600)}, now=start - 600)
    times = iter([start + 3590, start + 3601])
    monkeypatch.setattr(sweep, 'time', SimpleNamespace(time=lambda: next(times)))
    result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=(entry, BY_KEY['batch:ready'])))
    assert result['stocks'] == result['failed'] == 1
    assert metrics.OBSERVED_AT.labels(machine='batch', state='committed')._value.get() == start - 600
    assert metrics.OBSERVED_AT.labels(machine='batch', state='ready')._value.get() == start + 3601


def test_hourly_stocks_count_once_per_hour_and_publish_fresh_ages_every_pass(monkeypatch):
    import asyncio

    from utils.sync import batch_census as sweep

    assert batch_census_export.HOURLY_COUNT_STOCKS == {'batch:committed', 'batch_projection:completed'}
    redis = _fake_redis(monkeypatch)
    calls = _hourly_pass(monkeypatch)
    hour = 1_800_000_000.0 - 1_800_000_000.0 % 3600

    first = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=hour + 10))
    assert first['stocks'] == 3 and first['failed'] == 0
    assert sorted(kind for kind, key, _ in calls) == ['exact', 'exact', 'exact']
    assert json.loads(redis.values['batch-census:exact-count-value:batch:committed']) == {
        'units': 50_000_000,
        'read_at': hour + 10,
    }

    calls.clear()
    later = hour + 610
    second = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=later))
    assert second['stocks'] == 3 and second['failed'] == 0
    assert sorted((kind, key) for kind, key, _ in calls) == [
        ('exact', 'batch:ready'),
        ('oldest', 'batch:committed'),
        ('oldest', 'batch_projection:completed'),
    ]
    for state, machine in (('committed', 'batch'), ('completed', 'batch_projection')):
        labels = {'machine': machine, 'state': state}
        assert metrics.UNITS.labels(**labels)._value.get() == 50_000_000
        assert metrics.OLDEST_AGE.labels(**labels)._value.get() == 30.0
        assert metrics.OBSERVED_AT.labels(**labels)._value.get() == later

    calls.clear()
    asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=hour + 3600 + 10))
    assert sorted(kind for kind, key, _ in calls) == ['exact', 'exact', 'exact']


def test_hourly_count_older_than_two_hours_fails_closed_without_refreshing(monkeypatch):
    import asyncio

    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    calls = _hourly_pass(monkeypatch)
    start = 1_900_000_000.0 - 1_900_000_000.0 % 3600
    asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=start + 5))
    labels = {'machine': 'batch', 'state': 'committed'}
    observed = metrics.OBSERVED_AT.labels(**labels)._value.get()
    # The hour's reservation exists but the stored count is past its window.
    stale = start + 7200 + 6
    redis.values[f'batch-census:exact-count:{int(stale // 3600)}'] = '1'
    calls.clear()

    result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=stale))

    assert result['failed'] == 2 and result['stocks'] == 1
    assert ('oldest', 'batch:committed', stale) not in calls
    assert metrics.OBSERVED_AT.labels(**labels)._value.get() == observed


def test_failed_exact_hour_recovers_on_one_later_pass_without_reusing_old_hour(monkeypatch):
    """A failed 04:00 count is absent at first, then a 04:10 retry restores it."""
    import asyncio

    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    _hourly_pass(monkeypatch, counts={'batch:committed': 41})
    three = 2_000_000_000.0 - 2_000_000_000.0 % 3600 + 3 * 3600
    labels = {'machine': 'batch', 'state': 'committed'}
    assert (
        asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=three + 5))['failed']
        == 0
    )
    for minute in (10, 20, 30, 40, 50):
        moment = three + minute * 60 + 5
        calls = _hourly_pass(monkeypatch)
        result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=moment))
        assert result['failed'] == 0, minute
        assert ('oldest', 'batch:committed', moment) in calls
        assert metrics.UNITS.labels(**labels)._value.get() == 41
        assert metrics.OBSERVED_AT.labels(**labels)._value.get() == moment

    _hourly_pass(monkeypatch, counts={'batch:committed': RuntimeError('DEADLINE_EXCEEDED')})
    four = three + 3600 + 5
    assert asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=four))['failed'] == 1
    observed = metrics.OBSERVED_AT.labels(**labels)._value.get()
    assert observed == three + 50 * 60 + 5

    calls = _hourly_pass(monkeypatch)
    too_soon = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=four + 300))
    assert too_soon['failed'] == 1
    assert ('exact', 'batch:committed', four + 300) not in calls

    calls = _hourly_pass(monkeypatch)
    after = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=four + 600))

    assert after['failed'] == 0 and after['stocks'] == 3
    assert ('exact', 'batch:committed', four + 600) in calls
    assert json.loads(redis.values['batch-census:exact-count-value:batch:committed']) == {
        'units': 50_000_000,
        'read_at': four + 600,
    }
    assert metrics.OBSERVED_AT.labels(**labels)._value.get() == four + 600


def test_late_claimed_hour_count_is_not_reused_but_can_recover_in_new_hour(monkeypatch):
    """03:10 count is not published at 04:00; a fresh 04:10 attempt can recover."""
    import asyncio

    from utils.sync import batch_census as sweep

    _fake_redis(monkeypatch)
    three = 2_100_000_000.0 - 2_100_000_000.0 % 3600 + 3 * 3600
    labels = {'machine': 'batch', 'state': 'committed'}
    _hourly_pass(monkeypatch, counts={'batch:committed': 43})
    claimed = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=three + 600))
    assert claimed['failed'] == 0
    for minute in (20, 30, 40, 50):
        moment = three + minute * 60
        calls = _hourly_pass(monkeypatch)
        result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=moment))
        assert result['failed'] == 0, minute
        assert ('oldest', 'batch:committed', moment) in calls
        assert metrics.UNITS.labels(**labels)._value.get() == 43
        assert metrics.OBSERVED_AT.labels(**labels)._value.get() == moment

    _hourly_pass(monkeypatch, counts={'batch:committed': RuntimeError('DEADLINE_EXCEEDED')})
    asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=three + 3600))
    assert metrics.OBSERVED_AT.labels(**labels)._value.get() == three + 50 * 60

    calls = _hourly_pass(monkeypatch)
    after = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=three + 4200))

    assert after['failed'] == 0
    assert ('exact', 'batch:committed', three + 4200) in calls
    assert metrics.OBSERVED_AT.labels(**labels)._value.get() == three + 4200


def test_hourly_recovery_is_bounded_per_stock_and_never_revives_expired_cache(monkeypatch):
    import asyncio

    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    start = 2_200_000_000.0 - 2_200_000_000.0 % 3600
    redis.values['batch-census:exact-count-value:batch:committed'] = json.dumps({'units': 43, 'read_at': start - 60})
    redis.values['batch-census:exact-count-value:batch_projection:completed'] = json.dumps(
        {'units': 44, 'read_at': start - 60}
    )

    first_calls = _hourly_pass(
        monkeypatch,
        counts={
            'batch:committed': RuntimeError('DEADLINE_EXCEEDED'),
            'batch_projection:completed': RuntimeError('DEADLINE_EXCEEDED'),
        },
    )
    first = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=start + 5))
    assert first['failed'] == 2
    assert sorted(
        (kind, key) for kind, key, _ in first_calls if key in sweep.batch_census_export.HOURLY_COUNT_STOCKS
    ) == [('exact', 'batch:committed'), ('exact', 'batch_projection:completed')]

    retry_calls = _hourly_pass(
        monkeypatch,
        counts={
            'batch:committed': RuntimeError('DEADLINE_EXCEEDED'),
            'batch_projection:completed': RuntimeError('DEADLINE_EXCEEDED'),
        },
    )
    retry = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=start + 605))
    assert retry['failed'] == 2
    assert sorted(
        (kind, key) for kind, key, _ in retry_calls if key in sweep.batch_census_export.HOURLY_COUNT_STOCKS
    ) == [('exact', 'batch:committed'), ('exact', 'batch_projection:completed')]

    no_more_calls = _hourly_pass(monkeypatch)
    no_more = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=start + 1205))
    assert no_more['failed'] == 2
    assert not [
        call
        for call in no_more_calls
        if call[0] == 'exact' and call[1] in sweep.batch_census_export.HOURLY_COUNT_STOCKS
    ]
    for key in sweep.batch_census_export.HOURLY_COUNT_STOCKS:
        attempts = [
            call
            for calls in (first_calls, retry_calls, no_more_calls)
            for call in calls
            if call[0] == 'exact' and call[1] == key
        ]
        assert len(attempts) == 2
        assert len(attempts) * len(batch_census_export.COUNT_PARTITION_RANGES_BY_KEY[key]) <= 16

    # A later hour gets one new initial attempt, but cannot reuse the prior
    # hour's cached value after its two-hour Redis TTL would have elapsed.
    expired_calls = _hourly_pass(
        monkeypatch,
        counts={
            'batch:committed': RuntimeError('DEADLINE_EXCEEDED'),
            'batch_projection:completed': RuntimeError('DEADLINE_EXCEEDED'),
        },
    )
    expired = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=start + 7205))
    assert expired['failed'] == 2
    assert sorted(
        (kind, key) for kind, key, _ in expired_calls if key in sweep.batch_census_export.HOURLY_COUNT_STOCKS
    ) == [('exact', 'batch:committed'), ('exact', 'batch_projection:completed')]
    assert batch_census_export.COUNT_PARTITION_CAP == 8
    # One initial plus at most one full recovery is 16 range RPCs per terminal stock.
    assert 2 * batch_census_export.COUNT_PARTITION_CAP == 16


def test_concurrent_hourly_recovery_claims_admit_one_worker(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    start = 2_300_000_000.0 - 2_300_000_000.0 % 3600
    hour = int(start // 3600)
    redis.values[f'batch-census:exact-count:{hour}'] = repr(start + 5)
    moment = start + 605

    with ThreadPoolExecutor(max_workers=8) as executor:
        claims = list(
            executor.map(lambda _: sweep._claim_exact_count_recovery(hour, 'batch:committed', moment), range(16))
        )

    assert sum(claims) == 1
    assert f'batch-census:exact-count-recovery:{hour}:batch:committed' in redis.values


def test_legacy_hour_claim_waits_a_full_interval_before_recovery(monkeypatch):
    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    start = 2_400_000_000.0 - 2_400_000_000.0 % 3600
    hour = int(start // 3600)
    redis.values[f'batch-census:exact-count:{hour}'] = '1'
    detected = start + 1000

    assert not sweep._claim_exact_count_recovery(hour, 'batch:committed', detected)
    assert not sweep._claim_exact_count_recovery(hour, 'batch:committed', detected + 599)
    assert sweep._claim_exact_count_recovery(hour, 'batch:committed', detected + 600)
    assert not sweep._claim_exact_count_recovery(hour, 'batch:committed', detected + 600)


@pytest.mark.parametrize(
    'stored',
    [
        'not json',
        json.dumps({'units': -1, 'read_at': 1.0}),
        json.dumps({'units': True, 'read_at': 1.0}),
        json.dumps({'units': 3, 'read_at': 'soon'}),
        json.dumps({'units': 3}),
    ],
)
def test_malformed_cached_count_is_not_published(monkeypatch, stored):
    from utils.sync import batch_census as sweep

    redis = _fake_redis(monkeypatch)
    redis.values['batch-census:exact-count-value:batch:committed'] = stored
    assert sweep._cached_exact_count('batch:committed', 2.0) is None


def test_redis_outage_fails_only_the_hourly_stocks_closed(monkeypatch, caplog):
    import asyncio

    from utils.sync import batch_census as sweep

    _fake_redis(monkeypatch, fail=True)
    calls = _hourly_pass(monkeypatch)

    with caplog.at_level(logging.INFO, logger='utils.sync.batch_census'):
        result = asyncio.run(sweep.snapshot(firestore_client=FakeClient(), entries=_HOURLY_ENTRIES, now=5_000.0))

    assert result['failed'] == 2 and result['stocks'] == 1
    assert [(kind, key) for kind, key, _ in calls] == [('exact', 'batch:ready')]
    assert all('private redis detail' not in record.getMessage() for record in caplog.records)


def test_oldest_only_sample_reads_the_clock_and_no_count():
    client = FakeClient(oldest={'batch_pipeline_prod_jobs': 500.0})

    oldest = batch_census_export.sample_oldest(client, BY_KEY['batch:committed'], now=1_000.0, timeout=1.0)

    assert oldest == 500.0
    assert [call[0] for call in client.calls] == ['stream']


def test_missing_stock_page_aggregates_registered_stocks_before_subtracting(tmp_path):
    """Registered stocks carry replica labels; count() has none, so the left side must be aggregated."""
    import os
    import shutil
    import subprocess

    import yaml

    module = _rendered_rules()
    rule = {rule['uid']: rule for rule in module.rules()}[module.BLIND_UID]
    expr = rule['data'][0]['model']['expr']
    assert expr.startswith('(max(omi_batch_pipeline_census_registered_stocks) or vector(0)) - count(')

    executable = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not executable:
        pytest.skip('set PROMTOOL_BIN to run the offline Prometheus semantic regression')
    replica = 'instance="a",job="backend-sync"'
    inputs = [{'series': f'omi_batch_pipeline_census_registered_stocks{{{replica}}}', 'values': '61+0x20'}]
    inputs += [
        {
            'series': f'omi_batch_pipeline_census_state_observed_at_seconds{{{replica},machine="m",state="s{index}"}}',
            'values': '600+0x20',
        }
        for index in range(59)
    ]
    tests = {
        'rule_files': [],
        'evaluation_interval': '1m',
        'tests': [
            {
                'interval': '1m',
                'input_series': inputs,
                'promql_expr_test': [{'expr': expr, 'eval_time': '10m', 'exp_samples': [{'labels': '{}', 'value': 2}]}],
            }
        ],
    }
    path = tmp_path / 'tests.yaml'
    path.write_text(yaml.safe_dump(tests))
    subprocess.run([executable, 'test', 'rules', str(path)], check=True, capture_output=True, timeout=60)
