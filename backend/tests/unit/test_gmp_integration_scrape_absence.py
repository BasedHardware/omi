"""Whole-namespace GMP scrape absence for backend-integration (SCA-8627).

The project-wide ``max(up)`` canary in ``datasource-health.json`` stays green while
any other Cloud Run service is still scraped, so a total Integration scrape outage
is invisible to it. This rule scopes absence to the backend-integration namespace
and only fires while an independent Cloud Monitoring signal (Cloud Run container
instance count) says the service ran instances. That keeps absence distinct from
stalled work and keeps a legitimate scale-to-zero, a disabled service and a mixed
revision rollout quiet.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.alert_backtest import episodes, evaluate, seconds

MONITORING = Path(__file__).resolve().parents[2] / 'charts/monitoring'
UID = 'omi-scrape-backend-integration'
EXPECTATION_DATASOURCE = 'beuxmaq8oxhq8e'
INTEGRATION = (
    'project_id="based-hardware",cluster="__run__",'
    'job="omi-cloud-run-application-metrics",namespace="backend-integration"'
)
STEP = 60


def _split():
    return {rule['uid']: rule for rule in json.loads((MONITORING / 'alerts/scrape-health.json').read_text())}


def _rule():
    return _split()[UID]


def _node(rule, ref):
    return next(node for node in rule['data'] if node['refId'] == ref)


def _expr(rule):
    return _node(rule, 'A')['model']['expr']


def test_split_source_and_combined_export_carry_the_rule():
    combined = {rule['uid']: rule for rule in json.loads((MONITORING / 'alert-rules.json').read_text())}
    assert combined[UID] == _rule()


def test_rule_is_a_quiet_agent_warning_until_its_expectation_is_present():
    rule = _rule()
    assert len(UID) <= 40
    assert rule['labels']['alert_identity'] == UID
    assert rule['labels']['tier'] == rule['labels']['audience'] == 'agent'
    assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
    # A missing independent expectation (scale to zero, disabled service) must read
    # as NoData and stay silent, not as a scrape outage.
    assert rule['noDataState'] == 'OK'
    assert rule['for'] == '5m'


def test_absence_is_scoped_to_the_integration_namespace():
    rule = _rule()
    expr = _expr(rule)
    assert _node(rule, 'A')['datasourceUid'] == 'gmp-cloud-run'
    # The absence branch only counts the Integration namespace; another service's
    # healthy scrape cannot satisfy it.
    assert expr == ('max(absent_over_time(up{' + INTEGRATION + '}[5m]) or (max(up{' + INTEGRATION + '}) < bool 1))')
    # max() drops the labels absent_over_time infers from equality matchers, so the
    # absent and down branches share one alert instance.
    assert 'namespace=~' not in expr and 'vector(0)' not in expr
    assert expr.count('namespace="backend-integration"') == 2


def test_expectation_comes_from_cloud_run_not_from_the_scrape_it_guards():
    rule = _rule()
    query = _node(rule, 'B')
    assert query['datasourceUid'] == EXPECTATION_DATASOURCE
    listing = query['model']['timeSeriesList']
    assert listing['crossSeriesReducer'] == 'REDUCE_MAX'
    assert listing['groupBys'] == []
    assert listing['perSeriesAligner'] == 'ALIGN_MAX'
    assert listing['filters'] == [
        'metric.type',
        '=',
        'run.googleapis.com/container/instance_count',
        'AND',
        'resource.label.service_name',
        '=',
        'backend-integration',
    ]
    assert _node(rule, 'D')['model'] == {
        'datasource': {'type': '__expr__', 'uid': '__expr__'},
        'expression': 'B',
        'intervalMs': 60000,
        'maxDataPoints': 43200,
        'reducer': 'last',
        'refId': 'D',
        'type': 'reduce',
    }
    assert _node(rule, 'E')['model']['expression'] == '$C > 0 && $D > 0'
    condition = _node(rule, rule['condition'])
    assert condition['model']['type'] == 'reduce' and condition['model']['reducer'] == 'last'
    assert condition['model']['conditions'][0]['evaluator'] == {'params': [0], 'type': 'gt'}


def test_detection_budget_stays_within_fifteen_minutes():
    rule = _rule()
    # The [5m] range is inclusive of its left edge, so absence can read 1 up to one
    # evaluation step after the window plus the 5m pending period; the promtool
    # replay below fires 11m after the last sample.
    assert 300 + 60 + seconds(rule['for']) <= 15 * 60


def test_first_routed_notification_meets_the_fifteen_minute_budget():
    rule = _rule()
    # SCA-8627 F1: the detection budget includes the notification wait, so the rule
    # keeps a 1m group wait instead of the warning default. 11m detection (promtool
    # replay, last sample to firing) + one evaluation interval of scheduling margin
    # + the group wait must stay inside 15m.
    detection = 5 * 60 + 60 + seconds(rule['for'])
    assert detection == 11 * 60
    evaluation_margin = 60
    wait = seconds(rule['notification_settings']['group_wait'])
    assert rule['notification_settings']['group_wait'] == '1m'
    assert detection + evaluation_margin + wait <= 15 * 60


# --- replay of the absence branch -------------------------------------------------


def _alert(rule):
    return {'alert': 'IntegrationScrapeAbsent', 'expr': f'({_expr(rule)}) > 0', 'for': rule['for']}


def _up(namespace, instance, values, revision='r1'):
    return {
        'series': (
            f'up{{project_id="based-hardware",cluster="__run__",'
            f'job="omi-cloud-run-application-metrics",namespace="{namespace}",'
            f'revision_name="{revision}",instance="{instance}"}}'
        ),
        'values': values,
    }


def test_absence_and_recovery_replay(tmp_path):
    executable = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not executable:
        pytest.skip('Set PROMTOOL_BIN to replay the committed Grafana query with Prometheus.')
    rule = _rule()
    (tmp_path / 'rules.yaml').write_text(yaml.safe_dump({'groups': [{'name': 'integration', 'rules': [_alert(rule)]}]}))
    other_service = _up('backend', 'i-backend', '1x40')
    # promtool starts at t=0. Five repeats put the last successful scrape at t=5m.
    before_loss = '1x5 stale'
    integration = _up('backend-integration', 'i-1', before_loss)
    integration_peer = _up('backend-integration', 'i-2', before_loss)

    def case(name, inputs, checks):
        return {
            'name': name,
            'interval': '1m',
            'input_series': inputs,
            'alert_rule_test': [
                {
                    'alertname': 'IntegrationScrapeAbsent',
                    'eval_time': at,
                    'exp_alerts': [{'exp_labels': {}, 'exp_annotations': {}}] if firing else [],
                }
                for at, firing in checks
            ],
        }

    cases = [
        # Another service staying healthy does not satisfy the Integration namespace.
        # Last sample 5m, absent_over_time(5m) reads 1 at 11m, +5m pending: fires at 16m.
        case(
            'integration scrape disappears while another service stays healthy',
            [integration, integration_peer, other_service],
            [('15m', False), ('16m', True), ('30m', True)],
        ),
        # A mixed revision rollout keeps at least one revision scraped.
        case(
            'mixed revisions, one still scraped',
            [integration, _up('backend-integration', 'i-2', '1x40', revision='r2'), other_service],
            [('16m', False), ('30m', False)],
        ),
        # Targets exist but every scrape fails, so the up series stay present at 0.
        case(
            'all instances present but down',
            [
                _up('backend-integration', 'i-1', '0x40'),
                _up('backend-integration', 'i-2', '0x40'),
                other_service,
            ],
            [('4m', False), ('5m', True)],
        ),
        # The scrape returns before the pending period elapses: never fires.
        case(
            'scrape recovers inside the pending period',
            [_up('backend-integration', 'i-1', f'{before_loss} _x3 1x20'), other_service],
            [('16m', False), ('30m', False)],
        ),
        # The scrape returns after the rule fired: the alert resolves.
        case(
            'scrape returns after firing',
            [_up('backend-integration', 'i-1', f'{before_loss} _x10 1x20'), other_service],
            [('16m', True), ('18m', False), ('30m', False)],
        ),
        # A healthy namespace is quiet even with peers present.
        case(
            'healthy',
            [_up('backend-integration', 'i-1', '1x40'), other_service],
            [('5m', False), ('15m', False), ('30m', False)],
        ),
    ]
    fixture = {'rule_files': ['rules.yaml'], 'evaluation_interval': '1m', 'tests': cases}
    (tmp_path / 'cases.yaml').write_text(yaml.safe_dump(fixture))
    subprocess.run([executable, 'test', 'rules', 'cases.yaml'], cwd=tmp_path, check=True)


# --- replay of the gate and the pending period -----------------------------------


def _evaluate(rule, a, instances):
    frames = {'A': {(): [float(a)]}}
    # Cloud Monitoring returns no series for a service with no instances: keep the
    # frame present but empty so the evaluator sees the expectation as missing.
    frames['B'] = {(): [float(instances)]} if instances is not None else {}
    return evaluate(rule, frames)


def _run(rule, rows):
    samples = [(tick * STEP, _evaluate(rule, a, instances)) for tick, (a, instances) in enumerate(rows)]
    end = (len(rows) - 1) * STEP
    return episodes(rule, samples, 0, end, STEP), end + STEP


def test_replay_fires_within_fifteen_minutes_of_scrape_loss():
    rule = _rule()
    # A stays 0 while the scrape is present, then reads 1 once the [5m] window no
    # longer holds a sample; the rule adds its 5m pending period on top.
    rows = [(0, 66)] * 5 + [(1, 66)] * 16
    result, end = _run(rule, rows)
    assert result['episodes'] == 1
    started = end - result['total_duration_seconds']
    assert started == 300 + seconds(rule['for'])
    assert started <= 15 * 60


def test_replay_keeps_scale_to_zero_and_a_disabled_service_quiet():
    rule = _rule()
    # Instances drop to zero as the scrape goes away: the service is not expected.
    assert _run(rule, [(0, 66)] * 5 + [(1, 0)] * 16)[0]['episodes'] == 0
    # Cloud Run reports no instances at all for a scaled-to-zero or disabled service.
    assert _run(rule, [(0, 66)] * 5 + [(1, None)] * 16)[0]['episodes'] == 0
    # A service that was never running has no scrape and no expectation.
    assert _run(rule, [(1, None)] * 21)[0]['episodes'] == 0
    assert _run(rule, [(1, 0)] * 21)[0]['episodes'] == 0


def test_replay_fires_only_while_instances_are_expected():
    rule = _rule()
    # Instances running and the scrape present: quiet.
    assert _run(rule, [(0, 66)] * 21)[0]['episodes'] == 0
    # Instances running but every scrape failing (up=0): fires after the pending period.
    assert _run(rule, [(1, 66)] * 6)[0]['episodes'] == 1
    # A short absence that recovers before the pending period elapses never fires.
    assert _run(rule, [(0, 66)] * 5 + [(1, 66)] * 3 + [(0, 66)] * 13)[0]['episodes'] == 0
