"""Producer-side observability for Review erasure. No calls to monitoring services."""

import json
import re
from pathlib import Path

import pytest
import yaml
from database import review_item_erasure as erasure

BACKEND = Path(__file__).resolve().parents[2]
COUNTER = 'omi_review_item_erasure_total'


@pytest.mark.parametrize('profile', ['sidecar', 'backend_sync', 'backend_integration', 'sync'])
def test_review_counter_survives_cloud_run(profile):
    spec = yaml.safe_load((BACKEND / 'deploy' / f'cloud_run_gmp_{profile}.yaml').read_text())['spec']
    rules = spec['endpoints'][0]['metricRelabeling']
    for rule in rules:
        if rule['sourceLabels'] == ['__name__'] and rule['action'] in {'keep', 'drop'}:
            assert bool(re.fullmatch(rule['regex'], COUNTER)) == (rule['action'] == 'keep')


@pytest.mark.parametrize('service', ['backend-listen', 'pusher'])
def test_review_counter_survives_the_pod_monitor(service):
    chart = BACKEND / 'charts' / service / f"prod_omi_{service.replace('-', '_')}_values.yaml"
    defaults = yaml.safe_load((chart.parent / 'values.yaml').read_text())['podMonitoring']
    config = {**defaults, **yaml.safe_load(chart.read_text())['podMonitoring']}
    assert config['enabled']
    assert config['bulkInterval'] or re.fullmatch(config['fastMetrics'], COUNTER)
    assert not re.fullmatch(config['dropMetrics'], COUNTER)
    assert not any(re.fullmatch(f'({family})(?:_total)?', COUNTER) for family in config['unreadFamilies'])


def test_every_critical_event_matches_the_log_metric(caplog):
    config = json.loads((BACKEND / 'deploy/monitoring/review-item-erasure.metric.json').read_text())
    expressions = re.findall(r'=~ "([^"]+)"', config['filter'])
    assert len(expressions) == 2
    for outcome in ('state_failed', 'notice_failed', 'lookup_failed', 'blocked'):
        caplog.clear()
        erasure._event(outcome)
        [record] = caplog.records
        assert record.levelname == 'CRITICAL'
        assert any(
            sample.name == COUNTER and sample.labels['outcome'] == outcome
            for metric in erasure._EVENTS.collect()
            for sample in metric.samples
        )
        for pattern in expressions:
            assert re.search(pattern, record.getMessage())
            assert not re.search(pattern, 'event=review_item_erasure outcome=unreadable count=1')


@pytest.mark.parametrize('value, expected', [('unreadable', 'unreadable'), ('private detail', 'unknown')])
def test_warning_outcomes_are_closed_in_metrics_and_logs(value, expected, caplog):
    counter = erasure._EVENTS.labels(outcome=expected)
    before = counter._value.get()
    erasure._event(value, 2)
    assert counter._value.get() == before + 2
    [record] = caplog.records
    assert record.levelname == 'WARNING'
    assert record.getMessage() == f'event=review_item_erasure outcome={expected} count=2'
