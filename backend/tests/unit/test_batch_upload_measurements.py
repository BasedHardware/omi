"""First creation and original-clock observations, independent of metric scraping."""

from types import SimpleNamespace
from unittest.mock import Mock
from pathlib import Path
import json
import re

import pytest
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.parser import text_string_to_metric_families
import yaml

from database import batch_pipeline_upload_metrics as upload_metrics
from config.request_clock import HOLD_STATES
from diarizer import batch_pipeline_runtime as runtime
from diarizer.batch_pipeline_runtime import merge_metrics
from utils.batch_pipeline import upload_entitlement
from utils.metrics import metrics_response
from utils.observability import sync_upload
from tests.unit.test_batch_pipeline_intake import proposal, submit, cohort  # noqa: F401
from tests.unit.test_batch_pipeline_scheduler import MemoryStore

SPLIT_METRICS = (
    'omi_batch_pipeline_upload_hold_duration_seconds',
    'omi_batch_pipeline_upload_post_release_wait_seconds',
)
SPLIT_SERIES = [f'{metric}_{suffix}' for metric in SPLIT_METRICS for suffix in ('bucket', 'count', 'sum')]
MISMATCH_METRIC = 'omi_batch_pipeline_upload_recovery_label_mismatch_total'
COMPARISONS_METRIC = 'omi_batch_pipeline_upload_recovery_label_comparisons_total'


@pytest.mark.parametrize(
    'plan,status,expected',
    [
        ('basic', 'active', 'free'),
        ('plus', 'active', 'paid'),
        ('plus', 'trialing', 'trial'),
        ('alien', 'active', 'unknown'),
    ],
)
def test_effective_allowance_plan_without_usage_reads(monkeypatch, plan, status, expected):
    sub = SimpleNamespace(plan=plan, status=status)
    users = SimpleNamespace(get_user_valid_subscription=Mock(return_value=sub))
    policy = SimpleNamespace(
        is_marketplace_reviewer=lambda _: False,
        RELEASE_PROBE_UID='probe',
        is_paid_plan=lambda p: p == 'plus',
        transcription_allowance_seconds=lambda _: 1200,
    )
    monkeypatch.setattr(upload_entitlement, 'subscription_policy', lambda: (users, policy))
    assert upload_entitlement.classify('synthetic') == expected
    users.get_user_valid_subscription.assert_called_once_with('synthetic', provision=False)


def test_entitlement_failure_stays_unknown(monkeypatch):
    monkeypatch.setattr(upload_entitlement, 'subscription_policy', Mock(side_effect=RuntimeError('unavailable')))
    assert upload_entitlement.classify('synthetic') == 'unknown'


def test_created_unit_count_is_not_a_reack_or_transaction_attempt(cohort, monkeypatch):
    created = Mock()
    monkeypatch.setattr(upload_metrics, 'CREATED', created)
    s = MemoryStore()
    submit(s, *proposal())
    submit(s, *proposal('bp_replay', 'replay'))
    created.labels.assert_called_once_with('unknown')
    created.labels.return_value.inc.assert_called_once_with(1)


@pytest.mark.parametrize('clock', [None, float('nan'), float('inf'), True, -1])
def test_invalid_clocks_never_create_latency_observations(monkeypatch, clock):
    delivered = Mock()
    monkeypatch.setattr(upload_metrics, 'DELIVERED', delivered)
    upload_metrics.observe_delivery({'upload_arrived_at': clock}, 100)
    delivered.labels.assert_not_called()


@pytest.mark.parametrize(
    'state,expected',
    [
        ('none', 'none'),
        ('bg300', 'bg300'),
        ('fg_preview300', 'fg_preview300'),
        ('fg60', 'fg60'),
        ('unknown', 'unknown'),
        (None, 'unknown'),
        ('synthetic-private-user', 'unknown'),
    ],
)
def test_upload_latency_labels_are_closed(monkeypatch, state, expected):
    assert HOLD_STATES == {'none', 'bg300', 'fg_preview300', 'fg60', 'unknown'}
    delivered = Mock()
    monkeypatch.setattr(upload_metrics, 'DELIVERED', delivered)
    upload_metrics.observe_delivery(
        {'upload_arrived_at': 10, 'upload_entitlement': 'free', 'upload_hold_state': state}, 370
    )
    delivered.labels.assert_called_once_with('free', expected, 'false', 'unknown', '')
    delivered.labels.return_value.observe.assert_called_once_with(360)
    assert upload_metrics.bounded_class('synthetic-private-user') == 'unknown'


@pytest.mark.parametrize(
    'age_ms,state,expected_label,seconds',
    [
        ('0', 'fg60', 'fg60', 0),
        ('0' * 100, 'fg60', 'fg60', 0),
        ('360123', 'bg300', 'bg300', 360.123),
        ('000086400', 'bg300', 'bg300', 86.4),
        ('00086400000', 'invalid', 'unknown', 86400),
    ],
)
@pytest.mark.parametrize('recovered,label', [(True, 'true'), (False, 'false'), ('private', 'false')])
def test_hold_age_observes_bounded_milliseconds(monkeypatch, age_ms, state, expected_label, seconds, recovered, label):
    histogram = Mock()
    monkeypatch.setattr(sync_upload, 'HOLD_AGE', histogram)
    sync_upload.observe_hold_age(age_ms, state, recovered, upload_trace='sealed=100;gate=offline', received_at=400)
    histogram.labels.assert_called_once_with(expected_label, label, 'offline')
    histogram.labels.return_value.observe.assert_called_once_with(seconds)


@pytest.mark.parametrize('age_ms', [None, '', '1.5', ' 10', '-1', '+1', '١', '00086400001', '1' * 100, 1000])
def test_malformed_hold_age_is_not_observed(monkeypatch, age_ms):
    histogram = Mock()
    monkeypatch.setattr(sync_upload, 'HOLD_AGE', histogram)
    sync_upload.observe_hold_age(age_ms, 'bg300', False, upload_trace=None, received_at=400)
    histogram.labels.assert_not_called()


@pytest.mark.parametrize(
    'trace,expected',
    [
        ('sealed=100;gate=retries_exhausted', 'retries_exhausted'),
        ('sealed=100;gate=none', 'none'),
        ('sealed=100;gate=synthetic-private-value', 'other'),
        ('sealed=invalid;gate=offline', 'other'),
        (None, 'other'),
    ],
)
def test_hold_age_reuses_the_bounded_upload_trace_gate(monkeypatch, trace, expected):
    histogram = Mock()
    monkeypatch.setattr(sync_upload, 'HOLD_AGE', histogram)
    sync_upload.observe_hold_age('60000', 'fg60', False, upload_trace=trace, received_at=400)
    histogram.labels.assert_called_once_with('fg60', 'false', expected)


def test_hold_age_is_exported_from_sync_with_guard_buckets():
    sync_upload.observe_hold_age('60000', 'fg60', True, upload_trace='sealed=100;gate=none', received_at=400)
    samples = metrics_response().body
    for boundary in ('60.0', '300.0', '360.0', '600.0', '900.0', '1800.0'):
        assert (
            f'omi_batch_pipeline_upload_hold_age_seconds_bucket{{gate="none",hold_state="fg60",le="{boundary}",recovered="true"}}'.encode()
            in samples
        )


def test_split_hold_series_are_declared_and_exported():
    root = Path(__file__).resolve().parents[2]
    inventory = json.loads((root / 'charts/monitoring/metric-inventory.prod.json').read_text())
    assert set(SPLIT_SERIES) <= set(inventory['declared_metrics'])
    sync_upload.observe_hold_age(
        None,
        'bg300',
        False,
        upload_trace=None,
        received_at=400,
        hold_duration_ms='300000',
        post_release_wait_ms='600000',
    )
    samples = metrics_response().body
    for metric in SPLIT_SERIES:
        assert metric.encode() + b'{' in samples


def test_guard_selectors_keep_seal_and_arrival_buckets_separate_during_rollout(monkeypatch):
    histogram = upload_metrics.Histogram(
        'omi_batch_pipeline_upload_to_transcript_seconds',
        'test',
        upload_metrics.DELIVERED._labelnames,
        buckets=(60, 120, 300, 360, 600),
        registry=None,
    )
    monkeypatch.setattr(upload_metrics, 'DELIVERED', histogram)
    row = {
        'upload_arrived_at': 100,
        'upload_entitlement': 'free',
        'upload_hold_state': 'none',
        'upload_app_platform': 'ios',
        'upload_wal_seal_age_ms': 300_000,
    }
    upload_metrics.observe_delivery(row, 140, published_at=165)
    upload_metrics.observe_delivery({**row, 'upload_recovered': True}, 140, published_at=165)
    upload_metrics.observe_delivery({**row, 'upload_app_platform': 'unknown'}, 140, published_at=165)
    upload_metrics.observe_delivery({**row, 'upload_wal_seal_age_ms': None}, 140, published_at=165)
    legacy = upload_metrics.Histogram(
        'omi_batch_pipeline_upload_to_transcript_seconds',
        'test',
        ['entitlement', 'hold_state', 'recovered'],
        buckets=(60, 120, 300, 360, 600),
        registry=None,
    )
    legacy.labels('free', 'none', 'false').observe(40)
    samples = histogram.collect()[0].samples + legacy.collect()[0].samples

    def count(bound, **selector):
        return sum(
            sample.value
            for sample in samples
            if sample.name.endswith('_bucket')
            and sample.labels['le'] == bound
            and all(sample.labels.get(label, '') == value for label, value in selector.items())
        )

    absolute = {'timing_origin': '', 'hold_state': 'none', 'recovered': 'false'}
    paired = {**absolute, 'timing_origin': 'wal_seal', 'app_platform': 'ios'}
    assert count('60.0', **absolute) == 4
    assert count('60.0', **{**absolute, 'app_platform': 'ios'}) == 2  # Server-only shadow.
    assert count('360.0', **paired) == 0
    assert count('600.0', **paired) == 1


def test_completion_latency_counts_originals_not_merged_units_or_replays(monkeypatch):
    delivered = Mock()
    monkeypatch.setattr(upload_metrics, 'DELIVERED', delivered)
    ordinary = {'upload_arrived_at': 10, 'upload_entitlement': 'paid'}
    members = [{'upload_arrived_at': stamp, 'upload_entitlement': 'free'} for stamp in (20, 50, 100)]
    upload_metrics.observe_completion(ordinary, members, merged=True, changed=True, result={}, now=400)
    assert [call.args for call in delivered.labels.return_value.observe.call_args_list] == [(380,), (350,), (300,)]
    delivered.labels.assert_called_with('free', 'unknown', 'false', 'unknown', '')
    delivered.reset_mock()
    upload_metrics.observe_completion(ordinary, [], merged=True, changed=False, result={}, now=500)
    upload_metrics.observe_completion(ordinary, [], merged=False, changed=False, result={}, now=500)
    upload_metrics.observe_completion(
        ordinary, members, merged=True, changed=True, result={'reason_code': 'source_deleted'}, now=500
    )
    upload_metrics.observe_completion(ordinary, members, merged=True, changed=False, result=None, now=500)
    delivered.labels.assert_not_called()
    upload_metrics.observe_completion(ordinary, [], merged=False, changed=True, result={}, now=400)
    delivered.labels.assert_called_once_with('paid', 'unknown', 'false', 'unknown', '')
    delivered.labels.return_value.observe.assert_called_once_with(390)


def test_upload_metrics_forward_through_worker_multiprocess_exposition():
    registry = CollectorRegistry()
    for collector in upload_metrics.COLLECTORS:
        registry.register(collector)
    upload_metrics.CREATED.labels('free').inc()
    upload_metrics.observe_delivery(
        {
            'upload_arrived_at': 100,
            'upload_entitlement': 'free',
            'upload_hold_state': 'fg60',
            'upload_app_platform': 'ios',
            'upload_wal_seal_age_ms': 60_000,
            'upload_recovered': True,
        },
        400,
        published_at=405,
    )
    upload_metrics.INTER_UPLOAD_GAP.labels('paid', 'fresh', 'within_group').observe(65)
    page = generate_latest(registry)
    merged = merge_metrics([(0, page), (1, page)])
    assert b'omi_batch_pipeline_created_units_total{entitlement="free",worker_process="0"}' in merged
    buckets = [
        sample
        for family in text_string_to_metric_families(merged.decode())
        for sample in family.samples
        if sample.name == 'omi_batch_pipeline_upload_to_transcript_seconds_bucket'
        and sample.labels.get('hold_state') == 'fg60'
        and sample.labels.get('worker_process') == '0'
    ]
    assert {sample.labels['timing_origin'] for sample in buckets} == {'', 'wal_seal'}
    assert all(sample.labels['app_platform'] == 'ios' and sample.labels['recovered'] == 'true' for sample in buckets)
    assert b'omi_batch_pipeline_inter_upload_gap_seconds_bucket' in merged
    assert b'worker_process="1"' in merged


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sidecar.yaml', 'cloud_run_gmp_sync.yaml'])
@pytest.mark.parametrize(
    'metric',
    [
        'omi_batch_pipeline_created_units_total',
        'omi_batch_pipeline_upload_to_transcript_seconds_bucket',
        'omi_batch_pipeline_upload_to_transcript_seconds_sum',
        'omi_batch_pipeline_upload_to_transcript_seconds_count',
        'omi_batch_pipeline_upload_hold_age_seconds_bucket',
        'omi_batch_pipeline_upload_hold_age_seconds_sum',
        'omi_batch_pipeline_upload_hold_age_seconds_count',
        *SPLIT_SERIES,
        MISMATCH_METRIC,
        COMPARISONS_METRIC,
    ],
)
def test_class_metrics_survive_every_cloud_run_relabel_rule(profile, metric):
    root = Path(__file__).resolve().parents[2]
    config = yaml.safe_load((root / 'deploy' / profile).read_text())
    for rule in config['spec']['endpoints'][0]['metricRelabeling']:
        labels = {'__name__': metric}
        value = ';'.join(labels.get(name, '') for name in rule['sourceLabels'])
        matched = bool(re.fullmatch(rule['regex'], value))
        assert rule['action'] != 'keep' or matched
        assert rule['action'] != 'drop' or not matched


def test_worker_actual_health_registry_exposes_both_collectors():
    registry = CollectorRegistry()
    server = runtime.health_server(runtime.RuntimeState(), registry, 0, '127.0.0.1')
    try:
        samples = generate_latest(registry)
        assert b'omi_batch_pipeline_created_units_total' in samples
        assert b'omi_batch_pipeline_upload_to_transcript_seconds_bucket' in samples
        assert b'omi_batch_pipeline_inter_upload_gap_seconds_bucket' in samples
    finally:
        server.shutdown()
        server.server_close()


def test_sync_default_registry_serves_the_created_and_latency_families():
    response = metrics_response()
    assert b'omi_batch_pipeline_created_units_total' in response.body
    assert b'omi_batch_pipeline_upload_to_transcript_seconds_bucket' in response.body
    assert b'omi_batch_pipeline_inter_upload_gap_seconds_bucket' in response.body
