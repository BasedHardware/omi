"""Tail refusals are counted by cause without changing what admission or the drain does."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

from prometheus_client import CollectorRegistry
import pytest

from models.conversation_enums import ConversationSource
from tests.unit.test_batch_pipeline_live import recording
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import live
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.record_tail_refusal import (
    CLIENT_CLOSE_REASONS,
    UNKNOWN_LABELS,
    listed_end,
    shortfall_bucket,
    tail_labels,
)

NOW = 8 * 86400
FINISH = 1000.0


def at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def producer(phase):
    return {'listen_batch_producer': {'version': 1, 'phase': phase}}


@pytest.mark.parametrize(
    'seconds,bucket',
    [
        (0.11, '<10s'),
        (9.999, '<10s'),
        (10, '10s_60s'),
        (59.999, '10s_60s'),
        (60, '1m_10m'),
        (600, '1m_10m'),
        (600.001, '>10m'),
        (86400, '>10m'),
        (0, 'unknown'),
        (-5, 'unknown'),
        (float('nan'), 'unknown'),
        (float('inf'), 'unknown'),
    ],
)
def test_shortfall_buckets(seconds, bucket):
    assert shortfall_bucket(seconds) == bucket


@pytest.mark.parametrize(
    'source,label',
    [
        ('omi', 'omi'),
        ('limitless', 'limitless'),
        ('phone', 'phone'),
        ('desktop', 'desktop'),
        (ConversationSource.omi, 'omi'),
        ('friend', 'unknown'),
        ('synthetic user text', 'unknown'),
        (['omi'], 'unknown'),
        (None, 'unknown'),
    ],
)
def test_source_label_is_closed(source, label):
    assert tail_labels({'source': source}, FINISH - 5, at(FINISH))[0] == label


@pytest.mark.parametrize(
    'row,label',
    [
        *[
            ({'external_data': {'conversation_finalization_reason': r}, **producer('ended')}, r)
            for r in sorted(CLIENT_CLOSE_REASONS)
        ],
        ({'external_data': {'conversation_finalization_reason': 'synthetic user text'}}, 'unknown'),
        ({'external_data': {'conversation_finalization_reason': ['user_stop']}}, 'unknown'),
        ({'external_data': 'malformed', **producer('ended')}, 'producer_ended'),
        ({'v3_native_manual_stop': {'job_id': 'j'}, **producer('ended')}, 'native_stop'),
        (producer('active'), 'producer_active'),
        (producer('disconnected'), 'producer_disconnected'),
        (producer('ended'), 'producer_ended'),
        (producer('synthetic'), 'unknown'),
        (producer(['ended']), 'unknown'),
        ({}, 'unknown'),
    ],
)
def test_close_reason_label_is_closed(row, label):
    assert tail_labels(row, FINISH - 5, at(FINISH))[1] == label


@pytest.mark.parametrize(
    'committed,label',
    [
        (FINISH, 'committed_audio'),
        (FINISH - 0.05, 'committed_audio'),
        (FINISH - 0.2, 'past_committed_audio'),
        (None, 'no_committed_end'),
        (True, 'no_committed_end'),
        ('1000', 'no_committed_end'),
        (float('nan'), 'no_committed_end'),
    ],
)
def test_finish_clock_label(committed, label):
    assert tail_labels({'server_batch_audio_end': committed}, FINISH - 5, at(FINISH))[3] == label


def test_labels_measure_the_later_finish_and_never_raise():
    assert tail_labels({}, FINISH - 5, at(FINISH), at(FINISH + 60))[2] == '1m_10m'
    assert tail_labels({}, FINISH - 5, None, at(FINISH))[2] == '<10s'
    assert tail_labels({}, None, at(FINISH))[2] == 'unknown'
    assert tail_labels({}, FINISH, None) == UNKNOWN_LABELS
    assert tail_labels(None, FINISH, at(FINISH)) == UNKNOWN_LABELS


def test_listed_end_needs_a_span_on_every_object():
    spanned = {'timestamp': 100.0, 'span': {'samples': 48000, 'sample_rate': 48000}}
    assert listed_end([spanned, {'timestamp': 100.5, 'span': {'samples': 1600}}]) == 101.0
    assert listed_end([spanned, {'timestamp': 200.0}]) is None
    assert listed_end([]) is None


@pytest.fixture
def world(monkeypatch):
    """A closed omi recording whose Finish is 2 minutes past its only retained second."""
    current = recording(
        source='omi',
        record_audio_closed=True,
        finished_at=at(221),
        server_batch_audio_end=101.0,
        external_data={'conversation_finalization_reason': 'user_stop'},
    )
    store = MemoryStore()
    live.register_recording('synthetic', current, store=store, now=0)
    client = Mock()
    client.collection.return_value = client.document.return_value = client
    client.get.return_value.to_dict.return_value = current
    setattr(store, 'client', client)
    chunk = {
        'path': 'chunks/synthetic/record/0.bin',
        'generation': 7,
        'metageneration': 1,
        'timestamp': 100.0,
        'size': 64,
        'span': {'samples': 16000},
    }
    monkeypatch.setattr(live, 'create_storage_client', Mock())
    monkeypatch.setattr(live, 'create_artifact_store', Mock())
    monkeypatch.setattr(live, 'authorize_record_language', AsyncMock(return_value=(None, False)))
    monkeypatch.setattr(live, 'native_finish_route', Mock(return_value=None))
    monkeypatch.setattr(live, 'list_audio_chunks', Mock(side_effect=lambda *a, **k: [dict(chunk)]))
    monkeypatch.setattr(live, 'retained_record_units', lambda *a, **k: iter_units())
    monkeypatch.setattr(live.time, 'time', lambda: NOW)
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'e' * 40)
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    for name in ('K_REVISION', 'ROLLOUT_POD_TEMPLATE_HASH', 'RECORD_READ_CUT_ENABLED', 'RECORD_BARRIER_CAUSE_METRICS'):
        monkeypatch.delenv(name, raising=False)

    def iter_units():
        yield (100.0, 1.0, [])

    return store, chunk


def job(store):
    (row,) = [value for (table, _), value in store.rows.items() if table == 'jobs']
    return row


def samples(metrics):
    return [
        (tuple(s.labels[k] for k in ('source', 'close_reason', 'shortfall', 'finish_clock')), s.value)
        for family in metrics.record_tail_refusals.collect()
        for s in family.samples
        if s.name == 'omi_batch_record_tail_refusals_total'
    ]


EXPECTED = ('omi', 'user_stop', '1m_10m', 'past_committed_audio')


@pytest.mark.asyncio
@pytest.mark.parametrize('site', ['precheck', 'reuse', 'walk'])
async def test_every_refusal_site_counts_the_same_labels_once(world, site):
    store, chunk = world
    if site == 'precheck':
        chunk['raw_offset_samples'] = 0
    metrics = QueueMetrics(registry=CollectorRegistry())
    if site == 'reuse':
        for _ in range(live.TAIL_REFUSAL_REUSE_MIN_REFUSALS):
            await live.drain_recordings(store)
            job(store)['available_at'] = 0
    await live.drain_recordings(store, metrics=metrics)
    assert samples(metrics) == [(EXPECTED, 1)]
    stages = [s.labels['stage'] for f in metrics.record_admission_attempts.collect() for s in f.samples if s.value == 1]
    assert stages == [{'precheck': 'tail', 'reuse': 'tail_reuse', 'walk': 'tail'}[site]]


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['counted', 'switched_off', 'broken'])
async def test_job_row_is_identical_with_and_without_the_counter(world, monkeypatch, mode):
    store, _ = world
    before = deepcopy(store.rows)
    await live.drain_recordings(store)
    unobserved = deepcopy(store.rows)
    store.rows.clear()
    store.rows.update(before)

    metrics = QueueMetrics(registry=CollectorRegistry())
    if mode == 'switched_off':
        monkeypatch.setenv('RECORD_BARRIER_CAUSE_METRICS', 'false')
    if mode == 'broken':
        metrics.record_tail_refusals = Mock(labels=Mock(side_effect=RuntimeError('metrics down')))
    await live.drain_recordings(store, metrics=metrics)
    assert store.rows == unobserved
    assert job(store)['state'] == 'record_pending' and job(store)['available_at'] == NOW + 900
    if mode != 'broken':
        assert samples(metrics) == ([(EXPECTED, 1)] if mode == 'counted' else [])


@pytest.mark.asyncio
async def test_other_refusals_are_not_counted(world, monkeypatch):
    store, _ = world
    monkeypatch.setattr(live, 'retained_record_units', lambda *a, **k: iter([(100.0, 1.0, [])] * 129))
    metrics = QueueMetrics(registry=CollectorRegistry())
    await live.drain_recordings(store, metrics=metrics)
    assert samples(metrics) == []
