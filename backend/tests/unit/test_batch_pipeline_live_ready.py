"""Focused tests for the capture-clock queue sampler."""

from types import SimpleNamespace
from unittest.mock import Mock

from prometheus_client import CollectorRegistry

from utils.batch_pipeline import live_ready, metrics


def test_live_ready_query(monkeypatch):
    now = 3_000_000
    monkeypatch.setenv('LIVE_WINDOW_SECONDS', '900')
    monkeypatch.setattr(live_ready, 'transactional', lambda read: read)
    clock = iter((0, 1, 2, 3, 4))
    monkeypatch.setattr(live_ready.time, 'monotonic', lambda: next(clock))
    client = Mock()
    transaction = client.transaction.return_value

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
    due.count.return_value.get.return_value = [[SimpleNamespace(value=5)]]
    measured = due
    for _ in range(3):
        measured = measured.where.return_value
    measured.count.return_value.get.return_value = [[SimpleNamespace(value=3)]]
    untrusted = measured.where.return_value
    untrusted.count.return_value.get.return_value = [[SimpleNamespace(value=1)]]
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

    assert live_ready.sample_live_ready(client, 'batch_pipeline_test_live', now) == live_ready.LiveReady(2, 900, 3)
    client.transaction.assert_called_once_with(read_only=True, max_attempts=1)
    timeouts = [query.count.return_value.get.call_args.kwargs['timeout'] for query in (untrusted, due, measured)]
    timeouts.append(candidates.stream.call_args.kwargs['timeout'])
    assert timeouts == [7, 6, 5, 4]
    assert all(0 < timeout <= live_ready.READ_DEADLINE_SECONDS for timeout in timeouts)
    client.collection.assert_called_once_with('batch_pipeline_test_live_jobs')
    bound = measured.where.call_args.kwargs['filter']
    assert (bound.field_path, bound.op_string, bound.value) == ('capture_at', '>=', now - 900 - 7200)
    untrusted_filter = measured.where.call_args_list[0].kwargs['filter']
    assert (untrusted_filter.field_path, untrusted_filter.op_string, untrusted_filter.value) == (
        'capture_time_trust',
        '==',
        'untrusted',
    )
    for query in (due, measured):
        assert query.count.return_value.get.call_args.kwargs['transaction'] is transaction
    assert candidates.stream.call_args.kwargs['transaction'] is transaction
    assert live_ready.summarize([], now, 900, 2) == live_ready.LiveReady(0, 0, 2)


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
    sampler._refresh_live_ready(store, 1000)
    assert values() == [1, 900, 2]
    clock.return_value += metrics.QUEUE_SAMPLE_FRESH_SECONDS
    assert values() == [None, None, None]
    sampler._refresh_live_ready(store, 1060)
    assert values() == [1, 900, 2]
    sample.side_effect = RuntimeError('failed read')
    sampler._refresh_live_ready(store, 1061)
    assert values() == [None, None, None]
    sample.side_effect = None
    sampler._refresh_live_ready(store, 1062)
    leader.is_current_holder.return_value = False
    sampler._refresh_live_ready(store, 1063)
    assert values() == [None, None, None]
