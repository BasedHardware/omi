"""Focused tests for the capture-clock queue sampler."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from prometheus_client import CollectorRegistry

from utils.batch_pipeline import live_ready, metrics


@pytest.mark.parametrize(
    ('due_count', 'measured_count', 'untrusted_count', 'expected_unmeasured'),
    ((5, 3, 1, 3), (1, 4, 1, 0), (1, 0, 3, 1), (0, 4, 0, 0)),
)
def test_live_ready_query(monkeypatch, due_count, measured_count, untrusted_count, expected_unmeasured):
    now = 3_000_000
    monkeypatch.setenv('LIVE_WINDOW_SECONDS', '900')
    clock = iter((0, 1, 2, 3, 4))
    monkeypatch.setattr(live_ready.time, 'monotonic', lambda: next(clock))
    client = Mock()

    def job(capture, duration=60, **changes):
        return {
            'state': 'ready',
            'merge_pending': True,
            'compute_decision': {'outcome': 'unattempted'},
            'available_at': now,
            'capture_at': capture,
            'duration_seconds': duration,
            **changes,
        }

    due = client.collection.return_value
    for _ in range(4):
        due = due.where.return_value
    due.count.return_value.get.return_value = [[SimpleNamespace(value=due_count)]]
    measured = due
    for _ in range(3):
        measured = measured.where.return_value
    measured.count.return_value.get.return_value = [[SimpleNamespace(value=measured_count)]]
    untrusted = measured.where.return_value
    untrusted.count.return_value.get.return_value = [[SimpleNamespace(value=untrusted_count)]]
    candidates = (
        measured.where.return_value.order_by.return_value.order_by.return_value.order_by.return_value.select.return_value
    )
    candidates.stream.return_value = [
        Mock(to_dict=Mock(return_value=row))
        for row in (
            job(now - 960),
            job(now - 600),
            job(now - 961),
            job(now - 28 * 86400),
            job(None),
            job(now - 100, duration=True),
            job(now - 100, capture_time_trust='untrusted'),
            job(now - 100, compute_decision={'outcome': 'held'}),
            job(now - 100, available_at=now + 1),
            job(now - 100, merge_pending=False),
            job(now - 100, state='retry'),
        )
    ]

    assert live_ready.sample_live_ready(client, 'batch_pipeline_test_live', now) == live_ready.LiveReady(
        2, 900, expected_unmeasured
    )
    client.transaction.assert_not_called()
    timeouts = [query.count.return_value.get.call_args.kwargs['timeout'] for query in (untrusted, due, measured)]
    timeouts.append(candidates.stream.call_args.kwargs['timeout'])
    assert timeouts == [10, 10, 10, 10]
    assert all(0 < timeout <= live_ready.QUERY_TIMEOUT_SECONDS for timeout in timeouts)
    client.collection.assert_called_once_with('batch_pipeline_test_live_jobs')
    bound = measured.where.call_args.kwargs['filter']
    assert (bound.field_path, bound.op_string, bound.value) == ('capture_at', '>=', now - 900 - 7200)
    untrusted_filter = measured.where.call_args_list[0].kwargs['filter']
    assert (untrusted_filter.field_path, untrusted_filter.op_string, untrusted_filter.value) == (
        'capture_time_trust',
        '==',
        'untrusted',
    )
    for query in (untrusted, due, measured):
        assert 'transaction' not in query.count.return_value.get.call_args.kwargs
    assert 'transaction' not in candidates.stream.call_args.kwargs
    assert live_ready.summarize([], now, 900, 2) == live_ready.LiveReady(0, 0, 2)


def test_live_ready_count_timeout_reserves_the_candidate_read(monkeypatch):
    monkeypatch.setattr(live_ready.time, 'monotonic', lambda: 29.5)
    assert live_ready._remaining_timeout(40, reserve_seconds=10) == 0.5

    monkeypatch.setattr(live_ready.time, 'monotonic', lambda: 30)
    with pytest.raises(TimeoutError, match='live-ready read deadline exceeded'):
        live_ready._remaining_timeout(40, reserve_seconds=10)


def test_live_ready_gauges_disappear_after_failure_expiry_or_queue_lease_loss(monkeypatch):
    registry = CollectorRegistry()
    leader = Mock()
    leader.is_current_holder.return_value = True
    sampler = metrics.QueueMetrics(
        registry, capacity_sampling=True, worker_release='test', namespace='ns', live_ready_leader=leader
    )

    class FakeStore:
        client = Mock()
        namespace = 'batch_pipeline_test_live'

    monkeypatch.setattr(metrics, 'FirestoreStore', FakeStore)
    store = FakeStore()
    sample = Mock(return_value=live_ready.LiveReady(1, 900, 2))
    monkeypatch.setattr(metrics, 'sample_live_ready', sample)
    clock = Mock(return_value=1000)
    monkeypatch.setattr(metrics.time, 'monotonic', clock)

    def values():
        return [
            registry.get_sample_value(
                f'omi_batch_pipeline_live_ready_{suffix}', dict(worker_release='test', namespace='ns')
            )
            for suffix in ('units', 'oldest_age_seconds', 'unmeasured_units')
        ]

    assert values() == [None, None, None]

    def stale():
        return registry.get_sample_value(
            'omi_batch_pipeline_live_ready_stale', dict(worker_release='test', namespace='ns')
        )

    assert stale() is None
    sample.side_effect = RuntimeError('failed read before first sample')
    sampler._refresh_live_ready(store, 999)
    assert values() == [None, None, None]
    assert stale() == 1
    sample.side_effect = None
    sampler._refresh_live_ready(store, 1000)
    assert values() == [1, 900, 2]
    assert stale() == 0
    clock.return_value += metrics.QUEUE_SAMPLE_FRESH_SECONDS
    assert values() == [None, None, None]
    sampler._refresh_live_ready(store, 1060)
    assert values() == [1, 900, 2]
    assert stale() == 0
    sample.side_effect = RuntimeError('failed read')
    sampler._refresh_live_ready(store, 1061)
    assert values() == [1, 900, 2]
    assert stale() == 1
    sampler._refresh_live_ready(store, 1062)
    assert values() == [1, 900, 2]
    assert stale() == 1
    sample.side_effect = None
    sampler._refresh_live_ready(store, 1063)
    assert values() == [1, 900, 2]
    assert stale() == 0
    leader.is_current_holder.return_value = False
    sampler._refresh_live_ready(store, 1064)
    assert values() == [None, None, None]
    assert stale() is None
