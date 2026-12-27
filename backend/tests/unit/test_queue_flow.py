from pathlib import Path
import json
import re

import pytest

from scripts.check_prometheus_gmp_keep import effective_rules
from config.queue_flow import EVENTS, HOLDS, QUEUES
from scripts.queue_flow_rules import flow_alerts, recording_rules
from utils.observability import queue_flow as flow


@pytest.fixture(autouse=True)
def _empty_export_buffers(monkeypatch):
    """The export buffers are process-wide; earlier files in the chunk can leave rows in them."""
    monkeypatch.setattr(flow, '_pending', flow.Counts())
    monkeypatch.setattr(flow, '_age_bins', {})
    monkeypatch.setattr(flow, '_timer', None)


def test_default_on_and_kill_switch(monkeypatch):
    for key in ('QUEUE_FLOW_METRICS_ENABLED', 'QUEUE_FLOW_LOG_EXPORT', 'K_SERVICE', 'CLOUD_RUN_JOB'):
        monkeypatch.delenv(key, raising=False)
    child = flow.ROWS.labels('memory_outbox', 'done')
    before = child._value.get()
    flow.record_queue_rows('memory_outbox', 'done', 3)
    monkeypatch.setenv('QUEUE_FLOW_METRICS_ENABLED', 'off')
    flow.record_queue_rows('memory_outbox', 'done', 20)
    assert child._value.get() == before + 3


def test_metric_exception_and_bad_arguments_stay_off_the_write_path(monkeypatch, caplog):
    monkeypatch.setattr(flow.ROWS, 'labels', lambda *_: 1 / 0)
    for args in [
        ('private-user-id', 'done'),
        ('memory_outbox', 'private-user-id'),
        ('memory_outbox', 'done', -1),
        ('memory_outbox', 'done'),
    ]:
        flow.record_queue_rows(*args)
    assert caplog.text.count('event=queue_flow_metric_dropped') == 4
    assert 'private-user-id' not in caplog.text


def test_cloud_run_aggregates_updates_without_logging_on_the_caller(monkeypatch, capsys):
    from unittest.mock import Mock

    timer = Mock()
    monkeypatch.setattr(flow, 'Timer', timer)
    monkeypatch.setenv('K_SERVICE', 'backend')
    for count in (2, 4):
        flow.record_queue_rows('memory_outbox', 'in', count)
    assert capsys.readouterr().out == ''
    timer.return_value.start.assert_called_once()
    flow._flush()
    assert json.loads(capsys.readouterr().out) == dict(
        metric='omi_queue_rows', queue='memory_outbox', event='in', rows=6
    )


def test_every_queue_has_four_rules_and_all_labels_are_bounded():
    from collections import Counter

    kinds = Counter((queue, kind) for kind, _, _, _, names, _ in flow_alerts() for queue in names)
    for queue in QUEUES:
        assert re.fullmatch(r'[a-z][a-z0-9_-]+', queue)
        for kind in ('no-drain', 'growth', 'waste', 'silence'):
            assert kinds[queue, kind] == 1
    assert EVENTS == {'in', 'done', 'noop', 'parked', 'released'}


def test_hold_ruling_and_runtime_date_gauge_agree_with_alert_export():
    import yaml

    backend = Path(__file__).resolve().parents[2]
    rules = json.loads((backend / 'charts/monitoring/alerts/batch-census.json').read_text())
    hold_rules = {r['uid'] for r in rules if r['uid'].startswith('omi-hold-')}
    flow.publish_hold_reviews()
    samples = {s.labels['hold'] for metric in flow.REVIEW_BY.collect() for s in metric.samples}
    for hold in HOLDS:
        assert (backend.parent / hold.release_path).is_file()
        assert bool(hold.kept_by_ruling) != bool(hold.review_by)
        assert (hold.name in samples) == bool(hold.review_by)
        assert (f'omi-hold-{hold.name}' in hold_rules) == bool(hold.review_by)
    assert next(h for h in HOLDS if h.name == 'free_cap').review_by is None
    sidecar = yaml.safe_load((backend / 'deploy/cloud_run_gmp_sync.yaml').read_text())
    assert any(
        r.get('action') == 'keep' and re.fullmatch(r['regex'], flow.REVIEW_BY._name)
        for r in effective_rules(sidecar['spec']['endpoints'][0]['metricRelabeling'])
    )


def test_generated_recording_manifest_and_log_metric_transport():
    root = Path(__file__).resolve().parents[2] / 'charts/monitoring/queue-flow'
    assert json.loads((root / 'recording-rules.json').read_text()) == recording_rules()
    log_metric, age_metric = json.loads((root / 'log-metrics.json').read_text())
    assert log_metric['valueExtractor'] == 'EXTRACT(jsonPayload.rows)'
    assert set(log_metric['labelExtractors']) == {'queue', 'event'}
    assert age_metric['name'] == 'omi_queue_drain_age_bucket_rows'
    assert age_metric['valueExtractor'] == 'EXTRACT(jsonPayload.rows)'
    assert set(age_metric['labelExtractors']) == {'queue', 'disposition', 'upper'}


def test_replay_checks_both_known_stop_dates_and_a_healthy_default():
    from tests.promql.queue_flow import fixture

    _, cases = fixture()
    checks = cases['tests'][0]['alert_rule_test']
    assert [(check['eval_time'], [r['exp_labels']['queue'] for r in check['exp_alerts']]) for check in checks] == [
        ('3h', ['memory_outbox']),
        ('1h', ['batch_backlog_release']),
        ('3h', []),
    ]


def test_only_single_drains_with_valid_clocks_and_dispositions_observe(monkeypatch):
    from datetime import datetime, timezone

    recorded = []
    monkeypatch.setattr(flow, '_log_export', lambda: False)
    monkeypatch.setattr(flow, 'epoch_time', lambda: 1000)
    monkeypatch.setattr(flow.DRAIN_AGE.labels('memory_outbox', 'deleted'), 'observe', recorded.append)

    def observed(event='done', count=1, clock=400, disposition='deleted'):
        flow.record_queue_rows('memory_outbox', event, count, accepted_at=clock, disposition=disposition)

    observed(clock=datetime.fromtimestamp(400, tz=timezone.utc))
    for invalid in (None, 0, -1, True, float('nan'), float('inf'), '400', 1001, datetime(2026, 1, 1)):
        observed(clock=invalid)
    for event in ('noop', 'in', 'parked'):
        observed(event)
    observed(count=2)
    observed(disposition='unbounded-id')
    monkeypatch.setenv('QUEUE_FLOW_METRICS_ENABLED', 'false')
    observed()
    assert recorded == [600]
    assert flow.DRAIN_DISPOSITIONS == {'done', 'released', 'retired', 'deleted', 'dead_letter'}


def test_log_buckets_match_the_scraped_histogram_without_per_row_logging(monkeypatch, capsys):
    from unittest.mock import Mock

    monkeypatch.setattr(flow, 'Timer', Mock())
    monkeypatch.setattr(flow, '_log_export', lambda: True)
    monkeypatch.setattr(flow, 'epoch_time', lambda: 100_000_000)
    for age in (1, 600, 90 * 86400 + 1):
        flow.observe_drain_age('memory_outbox', 100_000_000 - age, 'deleted')
    assert capsys.readouterr().out == ''
    flow.Timer.return_value.start.assert_called_once()
    flow._flush()
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    bounds = (
        1,
        10,
        60,
        300,
        900,
        3600,
        10800,
        21600,
        43200,
        86400,
        172800,
        345600,
        604800,
        1209600,
        2592000,
        5184000,
        7776000,
        float('inf'),
    )
    assert tuple(flow.DRAIN_AGE._upper_bounds) == bounds
    assert [(float(r['upper']), r['rows']) for r in rows] == [
        (bound, sum(age <= bound for age in (1, 600, 90 * 86400 + 1))) for bound in bounds
    ]


def test_log_export_flushes_every_five_minutes_unless_overridden(monkeypatch):
    from unittest.mock import Mock

    for value, expected in ((None, 300.0), ('60', 60.0)):
        timer = Mock()
        monkeypatch.setattr(flow, 'Timer', timer)
        monkeypatch.setattr(flow, '_timer', None)
        monkeypatch.setattr(flow, '_pending', flow.Counts())
        monkeypatch.setenv('K_SERVICE', 'backend')
        if value is None:
            monkeypatch.delenv('QUEUE_FLOW_FLUSH_SECONDS', raising=False)
        else:
            monkeypatch.setenv('QUEUE_FLOW_FLUSH_SECONDS', value)
        flow.record_queue_rows('memory_outbox', 'in', 1)
        assert timer.call_args.args[0] == expected
