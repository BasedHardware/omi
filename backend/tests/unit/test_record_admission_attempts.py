"""Count claimed drain attempts once, even when the transaction body repeats."""

import asyncio
import inspect
import time
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

from prometheus_client import CollectorRegistry
import pytest

from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction
from tests.unit.test_record_drain_pacing import _store
from utils.batch_pipeline import live
from utils.batch_pipeline.metrics import QueueMetrics
from utils.other import private_sync_get_metrics as usage


def counts(metrics):
    return [
        (sample.labels, sample.value)
        for metric in metrics.record_admission_attempts.collect()
        for sample in metric.samples
        if sample.name == 'omi_batch_record_admission_attempts_total'
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'error,outcome,reason',
    [
        (ValueError(live.BARRIER_NOT_CLOSED), 'retry', 'barrier_open'),
        (ValueError('retained capture not durable yet'), 'retry', 'capture_not_durable'),
        (ValueError('retained capture tail not durable yet'), 'retry', 'tail_not_durable'),
        (TimeoutError('speaker audio listing budget exhausted'), 'retry', 'inventory_limit'),
        (TimeoutError('artifact registration too old to begin upload'), 'retry', 'registration_timeout'),
        (TimeoutError('batch artifact upload deadline exceeded'), 'retry', 'upload_timeout'),
        (TimeoutError('sensitive arbitrary value'), 'retry', 'timeout'),
        (ValueError('sensitive arbitrary value'), 'retry', 'other'),
        (live.BatchPrivacyBlocked('sensitive arbitrary value'), 'privacy', 'privacy_blocked'),
        (None, 'deferred', 'none'),
    ],
)
async def test_count_once_per_claim_despite_replayed_transactions(monkeypatch, error, outcome, reason):
    store = _store(1)
    metrics = QueueMetrics(registry=CollectorRegistry())
    run = store.run

    def replay(body):
        body(MemoryTransaction(deepcopy(store.rows)))
        return run(body)

    async def attempt(store, pending):
        if error is not None:
            raise error

    monkeypatch.setattr(store, 'run', replay)
    monkeypatch.setattr(live, 'admit_recording', attempt)
    await live.drain_recordings(store, metrics=metrics)
    assert counts(metrics) == [({'stage': 'start', 'outcome': outcome, 'reason': reason}, 1)]
    assert store.rows['jobs', 's0']['state'] == 'record_pending'


@pytest.mark.asyncio
async def test_claim_lost_before_admission_is_not_an_attempt(monkeypatch):
    store = _store(1)
    metrics = QueueMetrics(registry=CollectorRegistry())
    monkeypatch.setattr(store, 'due_records', lambda *_, **__: [('s0', 1.0)])
    store.rows['jobs', 's0']['available_at'] = float('inf')
    await live.drain_recordings(store, metrics=metrics)
    assert counts(metrics) == []


@pytest.mark.asyncio
async def test_concurrent_stages_and_success_require_observed_progress(monkeypatch):
    store = _store(2)
    metrics = QueueMetrics(registry=CollectorRegistry())
    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '2')
    both = asyncio.Barrier(2)

    async def attempt(store, pending):
        key = pending['segment_id']
        live._admission_stage.set('intake' if key == 's0' else 'discovery')
        await asyncio.wait_for(both.wait(), timeout=3)
        if key == 's0':
            store.rows['jobs', key]['state'] = 'ready'
        else:
            raise TimeoutError()

    monkeypatch.setattr(live, 'admit_recording', attempt)
    await live.drain_recordings(store, metrics=metrics)
    assert sorted(counts(metrics), key=lambda pair: pair[0]['stage']) == [
        ({'stage': 'discovery', 'outcome': 'retry', 'reason': 'timeout'}, 1),
        ({'stage': 'intake', 'outcome': 'advanced', 'reason': 'none'}, 1),
    ]


@pytest.mark.asyncio
async def test_cancel_is_observed_then_propagated(monkeypatch):
    store = _store(1)
    metrics = QueueMetrics(registry=CollectorRegistry())

    async def cancel(*args):
        raise asyncio.CancelledError()

    monkeypatch.setattr(live, 'admit_recording', cancel)
    with pytest.raises(asyncio.CancelledError):
        await live.drain_recordings(store, metrics=metrics)
    assert counts(metrics) == [({'stage': 'start', 'outcome': 'cancelled', 'reason': 'none'}, 1)]


@pytest.mark.asyncio
async def test_broken_metric_cannot_block_progress(monkeypatch):
    store = _store(1)
    metrics = Mock()
    metrics.record_admission_attempts.labels.side_effect = RuntimeError('offline')
    monkeypatch.setenv('RECORD_DRAIN_BATCH', '1')

    async def admit(store, pending):
        store.rows['jobs', pending['segment_id']]['state'] = 'ready'

    monkeypatch.setattr(live, 'admit_recording', admit)
    assert await live.drain_recordings(store, metrics=metrics)
    assert store.rows['jobs', 's0']['state'] == 'ready'


@pytest.mark.asyncio
async def test_defer_failure_is_counted_once_and_propagated(monkeypatch):
    store = _store(1)
    metrics = QueueMetrics(registry=CollectorRegistry())
    run = store.run

    def fail_defer(body):
        if body.__name__ == 'defer':
            raise RuntimeError('unavailable')
        return run(body)

    async def noop(*args):
        return None

    monkeypatch.setattr(store, 'run', fail_defer)
    monkeypatch.setattr(live, 'admit_recording', noop)
    with pytest.raises(RuntimeError, match='unavailable'):
        await live.drain_recordings(store, metrics=metrics)
    assert counts(metrics) == [({'stage': 'defer', 'outcome': 'error', 'reason': 'other'}, 1)]


@pytest.mark.asyncio
async def test_expiry_counts_only_the_committed_dead_letter(monkeypatch):
    store = _store(1)
    store.rows['jobs', 's0']['record_dead_letter_deadline_at'] = 1
    metrics = QueueMetrics(registry=CollectorRegistry())
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')

    async def refuse(*args):
        raise ValueError(live.BARRIER_NOT_CLOSED)

    monkeypatch.setattr(live, 'admit_recording', refuse)
    await live.drain_recordings(store, metrics=metrics)
    assert counts(metrics) == [({'stage': 'start', 'outcome': 'expired', 'reason': 'barrier_open'}, 1)]
    assert store.rows['jobs', 's0']['state'] == 'dead'


@pytest.mark.asyncio
@pytest.mark.parametrize('closed', [False, True])
async def test_real_admission_attributes_barrier_and_discovery_separately(monkeypatch, closed):
    store = _store(1)
    metrics = QueueMetrics(registry=CollectorRegistry())
    store.rows['jobs', 's0'].update(conversation_id='conversation', record_snapshot={}, record_content_id='synthetic')
    store.client = Mock()
    store.client.collection().document().collection().document().get().to_dict.return_value = {
        'record_lane_owner': 'batch_live_v1',
        'status': 'completed',
        'record_audio_closed': closed,
        'finished_at': 'finish',
        'record_upload_revision': 2,
    }
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(live.go_native_record, 'resume', AsyncMock(return_value=None))
    monkeypatch.setattr(live, 'create_storage_client', Mock())
    monkeypatch.setattr(live, 'create_artifact_store', Mock())
    callers = []
    monkeypatch.setattr(usage, '_callers', set())

    def refused_inventory(*args, **kwargs):
        callers.append(usage._first_party_caller(inspect.currentframe().f_back))
        raise TimeoutError('raw capture manifest index budget exhausted')

    listing = Mock(side_effect=refused_inventory)
    monkeypatch.setattr(live, 'list_audio_chunks', listing)
    await live.drain_recordings(store, metrics=metrics)
    assert listing.call_count == int(closed)
    assert callers == (['utils.batch_pipeline.live:list_admission_chunks'] if closed else [])
    stage, reason = ('discovery', 'inventory_limit') if closed else ('barrier', 'barrier_open')
    assert counts(metrics) == [({'stage': stage, 'outcome': 'retry', 'reason': reason}, 1)]


@pytest.mark.asyncio
async def test_admission_listing_is_strict_and_missing_manifest_stays_pending(monkeypatch):
    # LC-4: admission lists raw packs strictly, and a missing custody manifest can still
    # arrive later, so it retries instead of being dead-lettered.
    store = _store(1)
    # A young row: the manifest can still land within the grace window.
    store.rows['jobs', 's0'].update(
        conversation_id='conversation', record_snapshot={}, record_content_id='synthetic', enqueued_at=time.time()
    )
    store.client = Mock()
    store.client.collection().document().collection().document().get().to_dict.return_value = {
        'record_lane_owner': 'batch_live_v1',
        'status': 'completed',
        'record_audio_closed': True,
        'finished_at': 'finish',
        'record_upload_revision': 2,
    }
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setattr(live.go_native_record, 'resume', AsyncMock(return_value=None))
    monkeypatch.setattr(live, 'create_storage_client', Mock())
    monkeypatch.setattr(live, 'create_artifact_store', Mock())
    listing = Mock(side_effect=ValueError('raw capture has no unique custody manifest'))
    monkeypatch.setattr(live, 'list_audio_chunks', listing)
    await live.drain_recordings(store)
    assert listing.call_count == 1
    assert listing.call_args.kwargs['strict_raw'] is True
    assert listing.call_args.kwargs['require_archive'] is True
    job = store.rows['jobs', 's0']
    assert job['state'] == 'record_pending'
    assert 'dead_letter_reason' not in job
