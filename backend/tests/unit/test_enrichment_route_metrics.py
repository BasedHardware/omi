"""Observe one authenticated delivery, including callbacks that outlive the response."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
import re
import threading

import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from database.outbox import Outcome
from utils.observability import enrichment_route as meter
from utils.observability.reasons import ConsumerReason
from utils.workers.consumer import Result


def _value(metric, source, path):
    return metric.labels(source, path)._value.get()


@pytest.mark.parametrize(
    ('row', 'result', 'source', 'path'),
    [
        (None, Result(Outcome.STALE, ConsumerReason.STALE_TOKEN), 'unclaimed', 'stale_wake'),
        (None, Result(Outcome.DEFERRED, ConsumerReason.NOT_DUE), 'unclaimed', 'deferred_before_claim'),
        ({'effects_only': True}, Result(Outcome.DONE, ConsumerReason.PROCESSED), 'effects', 'processed'),
        (
            {'effects_only': True, 'go_eager_revision': 123},
            Result(Outcome.DONE, ConsumerReason.PROCESSED),
            'eager_effects',
            'processed',
        ),
        (
            {'summary_repair': True},
            Result(Outcome.STALE, ConsumerReason.REDIRECTED),
            'repair_or_first_week',
            'redirected',
        ),
        (
            {},
            Result(Outcome.DEFERRED, ConsumerReason.NOT_DUE, available_at=1, defer_cause='empty_output'),
            'other',
            'deferred_empty',
        ),
        ({}, Result(Outcome.STALE, ConsumerReason.EMPTY_OUTPUT_BLOCKED), 'other', 'empty_output_blocked'),
        ({}, Result(Outcome.STALE, ConsumerReason.STALE_TOKEN), 'other', 'lost_claim'),
        (
            {'go_session_summary': 'synthetic'},
            Result(Outcome.DEFERRED, ConsumerReason.NOT_DUE, available_at=1, defer_cause='private-value'),
            'session',
            'deferred_after_claim',
        ),
    ],
)
def test_route_counts_only_its_own_delivery(row, result, source, path):
    before = _value(meter._CALLS, source, path)

    def deliver():
        if row is not None:
            meter.claimed(row)
        return result

    with meter.attempt():
        meter.consumer_pending()
        assert meter.run_consumer(deliver) is result
    assert meter.run_consumer(deliver) is result
    assert _value(meter._CALLS, source, path) == before + 1
    assert meter._current.get() is None


def test_timeout_and_late_worker_keep_separate_clocks(monkeypatch):
    finish = threading.Event()
    started = threading.Event()
    before = _value(meter._CALLS, 'effects', 'consumer_pending')
    cpu = _value(meter._CPU, 'effects', 'processed')
    times = iter((2, 3))
    monkeypatch.setattr(meter.time, 'thread_time', lambda: next(times))

    def deliver():
        meter.claimed({'effects_only': True})
        started.set()
        assert finish.wait(3)
        return Result(Outcome.DONE, ConsumerReason.PROCESSED)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with meter.attempt():
            meter.consumer_pending()
            task = pool.submit(copy_context().run, meter.run_consumer, deliver)
            assert started.wait(3)
        finish.set()
        task.result(timeout=3)
    assert _value(meter._CALLS, 'effects', 'consumer_pending') == before + 1
    assert _value(meter._CPU, 'effects', 'processed') == cpu + 1


@pytest.mark.parametrize(
    ('change', 'label'),
    [
        ({}, 'session_text_source'),
        ({'client_platform': 'desktop'}, 'session_non_text'),
        ({'smart_merge': {'role': 'survivor'}}, 'session_merge'),
        ({'record_lane_owner': 'private-value'}, 'session_other_owner'),
        ({'transcript_segments': [{'speaker_id': 1, 'person_id': 'private-value'}]}, 'session_speakers_or_missing'),
        ({'transcript_segments': [{'speaker_id': i} for i in range(9)]}, 'session_speakers_or_missing'),
        (
            {'transcript_segments': [{'speaker_id': 1}, {'speaker_id': 1, 'speaker_id_scope': 'other'}]},
            'session_speakers_or_missing',
        ),
    ],
)
def test_session_source_uses_closed_labels(monkeypatch, change, label):
    from utils.sync import go_finalization

    row = {'sync_batch_session_id': 'private-value', 'transcript_segments': [{'speaker_id': 1}], **change}
    monkeypatch.setattr(go_finalization, 'callback_source', lambda *args, **kwargs: (row, False))
    with meter.attempt() as state:
        meter.claimed({'go_session_summary': 'private-value'})
        source, completed, _ = go_finalization.hold_source('uid', 'cid', force=True)
        assert source is row and not completed
        assert state.source == label
        assert 'private-value' not in repr(state)


def test_route_metrics_pass_the_serving_scrape():
    config = yaml.safe_load(
        (Path(__file__).parents[2] / 'deploy' / 'cloud_run_gmp_backend_integration.yaml').read_text()
    )
    patterns = [
        rule['regex']
        for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
        if rule['action'] == 'keep' and rule['sourceLabels'] == ['__name__']
    ]
    for metric in (meter._CALLS, meter._CPU, meter._WALL):
        assert any(re.fullmatch(pattern, metric._name + '_total') for pattern in patterns)
    assert not any(re.fullmatch(pattern, 'omi_enrichment_route_payload_total') for pattern in patterns)


def test_demand_park_and_metric_failure_do_not_change_the_response(monkeypatch):
    def fail(*args):
        raise RuntimeError('unavailable')

    result = Result(Outcome.DEFERRED, ConsumerReason.NOT_DUE)
    monkeypatch.setattr(meter._CALLS, 'labels', fail)
    monkeypatch.setattr(meter._CPU, 'labels', fail)
    with meter.attempt() as state:
        meter.demand_parked()
        assert meter.run_consumer(lambda: result) is result
        assert state.path == 'demand_parked'


def test_final_pass_records_worker_cpu_without_parsing_the_payload(monkeypatch):
    times = iter((1, 1.5))
    monkeypatch.setattr(meter.time, 'thread_time', lambda: next(times))
    cpu = _value(meter._CPU, 'unclaimed', 'final_pass')
    payload = {'outcome': 'success'}
    with meter.attempt() as state:
        state.path = 'final_pass'
        assert meter.run_consumer(lambda: payload) is payload
    assert _value(meter._CPU, 'unclaimed', 'final_pass') == cpu + 0.5
