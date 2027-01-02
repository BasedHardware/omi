"""Batch GPU capacity alerts remain independent of the retired floor."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

BACKEND = Path(__file__).resolve().parents[2]
MONITORING = BACKEND / 'charts/monitoring'
WEEK = 7 * 288  # five-minute samples


def test_capacity_alerts_page_only_for_a_stockout():
    rules = {rule['uid']: rule for rule in json.loads((MONITORING / 'alerts/batch-gpu-capacity.json').read_text())}
    assert {uid: rule['for'] for uid, rule in rules.items()} == {
        'omi-batch-gpu-ramp-pending': '30m',
        'omi-batch-gpu-fresh-wait-rising': '15m',
    }
    for uid, rule in rules.items():
        # The fresh-wait slope fired 8 times in a 5-day replay, so agents read it, muted.
        slope = uid == 'omi-batch-gpu-fresh-wait-rising'
        labels = rule['labels']
        assert (labels['tier'], labels['audience']) == (('agent', 'agent') if slope else ('page', 'human')), uid
        assert rule['notification_settings']['mute_time_intervals'] == (['omi-tier-silent'] if slope else []), uid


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
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    test = {
        'interval': '5m',
        'input_series': series,
        'promql_expr_test': [
            {'expr': expr, 'eval_time': at, 'exp_samples': [{'labels': '{}', 'value': value}]}
            for at, value in checks.items()
        ],
    }
    fixture = tmp_path / 'tests.yaml'
    fixture.write_text(yaml.safe_dump({'evaluation_interval': '5m', 'tests': [test]}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True, cwd=tmp_path)
