"""SCA-5987: the recorded batch L4 floor follows measured demand and fails safe to 10 / 6."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.diff_prod_adapter import (
    BATCH_PIPELINE_GPU_STAGE_RULE,
    SCHEDULED_FLOOR_OFF_PEAK,
    SCHEDULED_FLOOR_PEAK,
    SCHEDULED_FLOOR_RULE,
    SCHEDULED_FLOOR_RULE_AUTO,
    SCHEDULED_FLOOR_STATIC,
)

BACKEND = Path(__file__).resolve().parents[2]
MONITORING = BACKEND / 'charts/monitoring'
STACK_VALUES = MONITORING / 'kube-prometheus-stack/prod_omi_monitoring_values.yaml'
DEMAND = 'omi:batch_gpu_demand_replicas:5m'
FLOOR = 'omi:batch_gpu_auto_floor_replicas'
WEEK = 7 * 288  # five-minute samples


def _values():
    return yaml.safe_load(STACK_VALUES.read_text())


def _expressions():
    (group,) = _values()['additionalPrometheusRulesMap']['omi-batch-gpu-auto-floor']['groups']
    return {rule['record']: rule['expr'] for rule in group['rules']}


def _compact(expression):
    return re.sub(r'\s+', '', expression)


def _run_promtool(tmp_path, rules, tests):
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    (tmp_path / 'rules.yaml').write_text(
        yaml.safe_dump({'groups': [{'name': 'floor', 'interval': '5m', 'rules': rules}]})
    )
    fixture = tmp_path / 'tests.yaml'
    fixture.write_text(yaml.safe_dump({'rule_files': ['rules.yaml'], 'evaluation_interval': '5m', 'tests': tests}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True, cwd=tmp_path)


def _rules(*, without=()):
    return [{'record': name, 'expr': expr} for name, expr in _expressions().items() if name not in without]


def _is(expr, at, value, labels=''):
    samples = [] if value is None else [{'labels': labels, 'value': value}]
    return {'expr': expr, 'eval_time': at, 'exp_samples': samples}


def test_prometheus_operator_selects_a_record_only_group():
    values = _values()
    # The chart labels the rendered PrometheusRule with its release, which its default
    # ruleSelector matches. An override of the selector could drop the group silently.
    assert not {key for key in values['prometheus']['prometheusSpec'] if key.startswith('rule')}
    rule_file = values['additionalPrometheusRulesMap']['omi-batch-gpu-auto-floor']
    assert set(rule_file) == {'groups'}
    (group,) = rule_file['groups']
    # The 288-sample warm-up is 24 h only at this interval.
    assert group['interval'] == '5m'
    assert all(set(rule) == {'record', 'expr'} for rule in group['rules'])


def test_demand_is_the_hpa_signal_over_its_target():
    # One signal: a change to the HPA rule or its target must reach the floor too.
    hpa = BATCH_PIPELINE_GPU_STAGE_RULE['metricsQuery'].split('\nor\ncount by (namespace)', 1)[0]
    hpa = hpa.replace('<<.LabelMatchers>>', 'namespace="prod-omi-backend"')
    target = yaml.safe_load((BACKEND / 'charts/batch-pipeline-worker/values.yaml').read_text())['autoscaling'][
        'targetChainBusyPerWorker'
    ]
    assert _compact(_expressions()[DEMAND]) == _compact(f'sum({hpa}) / {target} >= 0')


def test_schedule_and_fail_safe_match_the_adapter_static_floor():
    expressions = _expressions()
    window = _compact(SCHEDULED_FLOOR_STATIC.split('* (', 1)[1].rsplit(')', 1)[0])
    for name in ('omi:batch_gpu_demand_replicas_peak:5m', 'omi:batch_gpu_demand_replicas_offpeak:5m', FLOOR):
        assert window in _compact(expressions[name]), name
    assert expressions['omi:batch_gpu_auto_floor_peak'].endswith(f'or vector({SCHEDULED_FLOOR_PEAK})')
    assert expressions['omi:batch_gpu_auto_floor_offpeak'].endswith(f'or vector({SCHEDULED_FLOOR_OFF_PEAK})')
    # SCA-5987 holds the adapter auto-floor cutover until 2027-01-06T13:00Z (SCA-11838).
    assert f'{FLOOR}[15m]' in SCHEDULED_FLOOR_RULE_AUTO['metricsQuery']
    assert FLOOR not in SCHEDULED_FLOOR_RULE['metricsQuery']


def test_demand_does_not_depend_on_the_replica_count(tmp_path):
    def fleet(pods):
        # 2 worker_flight seconds and 1.4 GPU leaf seconds a second, split over the fleet.
        series = []
        for pod in range(pods):
            scope = f'namespace="prod-omi-backend",pod="{pod}",job="batch-pipeline-worker-metrics"'
            series.append({'series': f'up{{{scope}}}', 'values': '1x120'})
            for stage, rate in (('worker_flight', 2), ('vad', 0.4), ('asr', 0.8), ('diarize', 0.2)):
                name = f'omi_batch_pipeline_stage_seconds_sum{{{scope},stage="{stage}"}}'
                series.append({'series': name, 'values': f'0+{rate * 30 / pods}x120'})
        return series

    demand = 'round(omi:batch_gpu_demand_replicas:5m, 0.01)'
    _run_promtool(
        tmp_path,
        _rules(),
        [
            {'interval': '30s', 'input_series': fleet(pods), 'promql_expr_test': [_is(demand, '30m', 2.5)]}
            for pods in (2, 4)
        ]
        # No scrape: no demand sample, never a zero or NaN one; the static floor holds (Thu 00:30Z).
        + [
            {
                'interval': '30s',
                'input_series': [{'series': 'other', 'values': '1x120'}],
                'promql_expr_test': [_is(DEMAND, '30m', None), _is(FLOOR, '30m', 10, FLOOR)],
            }
        ],
    )


def test_floor_warms_up_then_follows_demand_inside_the_clamp(tmp_path):
    # promtool time 0 is Thursday 1970-01-01 00:00Z.
    demand = {'series': DEMAND, 'values': ''}
    peak, offpeak = 'omi:batch_gpu_auto_floor_peak', 'omi:batch_gpu_auto_floor_offpeak'

    def case(values, *checks):
        return {
            'interval': '5m',
            'input_series': [{**demand, 'values': values}],
            'promql_expr_test': [_is(name, at, value, name) for name, at, value in checks],
        }

    _run_promtool(
        tmp_path,
        _rules(without=[DEMAND]),
        [
            case(
                f'8.2x{2 * WEEK}',
                (peak, '27h', 10),  # 23 h of peak samples: static
                (peak, '29h', 9),  # 8.2, up to 9
                (offpeak, '60h', 6),  # 4 + 4 + 8 h off-peak: static
                (offpeak, '72h', 8),  # 9 clamped to 8
                (FLOOR, '7d4h', 8),  # Thu 04:00Z, off-peak
                (FLOOR, '7d8h', 9),  # Thu 08:00Z, peak
                (FLOOR, '9d3h55m', 9),  # Sat 03:55Z
                (FLOOR, '9d4h', 8),  # Sat 04:00Z
            ),
            case('5x864', (peak, '72h', 5), (offpeak, '72h', 5)),
            case('0x864', (peak, '72h', 4), (offpeak, '72h', 3)),
            case('40x864', (peak, '72h', 14), (offpeak, '72h', 8)),
            # A day without telemetry keeps the floor the earlier days measured.
            case('5x864 _x288', (peak, '95h', 5)),
        ],
    )


def test_capacity_alerts_page_only_for_a_stockout_or_a_spend_decision():
    rules = {rule['uid']: rule for rule in json.loads((MONITORING / 'alerts/batch-gpu-capacity.json').read_text())}
    assert {uid: rule['for'] for uid, rule in rules.items()} == {
        'omi-batch-gpu-ramp-pending': '30m',
        'omi-batch-gpu-fresh-wait-rising': '15m',
        'omi-batch-gpu-floor-at-cap': '2h',
    }
    for uid, rule in rules.items():
        # The fresh-wait slope fired 8 times in a 5-day replay, so agents read it, muted.
        slope = uid == 'omi-batch-gpu-fresh-wait-rising'
        labels = rule['labels']
        assert (labels['tier'], labels['audience']) == (('agent', 'agent') if slope else ('page', 'human')), uid
        assert rule['notification_settings']['mute_time_intervals'] == (['omi-tier-silent'] if slope else []), uid
    cap = rules['omi-batch-gpu-floor-at-cap']
    recorded = 'omi:batch_gpu_auto_floor_peak'
    assert recorded in cap['data'][0]['model']['expr']
    # The alert threshold is the clamp's upper bound; moving one without the other silences it.
    upper = re.search(r', 4, (\d+)\)', _expressions()[recorded])[1]
    assert cap['data'][1]['model']['expression'] == f'$A >= {upper}'


def test_ramp_alert_counts_only_primary_workers_in_the_weekday_ramp(tmp_path):
    rules = json.loads((MONITORING / 'alerts/batch-gpu-capacity.json').read_text())
    expr = next(rule for rule in rules if rule['uid'] == 'omi-batch-gpu-ramp-pending')['data'][0]['model']['expr']
    pods = ('b54956966-85phc', 'borrow-b54956966-85phc', 't4-b54956966-85phc')
    series = [
        {
            'series': 'kube_pod_status_phase{namespace="prod-omi-backend",phase="Pending",'
            f'pod="prod-omi-batch-pipeline-worker-{pod}"}}',
            'values': f'1x{WEEK}',
        }
        for pod in pods
    ]
    checks = {'7h55m': 0, '8h': 1, '15h55m': 1, '16h': 0, '60h': 0, '104h': 1}  # Thu, Thu, Thu, Thu, Sat, Mon
    _run_promtool(
        tmp_path,
        _rules(),
        [
            {
                'interval': '5m',
                'input_series': series,
                'promql_expr_test': [_is(expr, at, value, '{}') for at, value in checks.items()],
            }
        ],
    )
