"""Backtest the Grafana stock, inflow and freshness rules and the Release gate with real PromQL."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import yaml

PREFIX = 'omi_batch_pipeline_privacy_post_window_dead_letter'


def _series(suffix, values, replica='leader'):
    labels = f'{{project_id="based-hardware",instance="{replica}"}}'
    return {'series': f'{PREFIX}{suffix}{labels}', 'values': values}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True, type=Path)
    tool = parser.parse_args().promtool.resolve()
    backend = Path(__file__).resolve().parents[2]
    rules = json.loads((backend / 'charts/monitoring/alerts/batch-privacy-erasure.json').read_text())
    runbook = backend / 'docs/listen_pusher_pipeline/changes/2026-11-24-batch-privacy-window.md'
    _, section = runbook.read_text().split('### Paired zero-stock gate', 1)
    _, gate, _ = section.split('```', 2)
    assert gate.startswith('promql\n')
    gate = gate.removeprefix('promql\n').strip()
    stock_expr = next(
        rule['data'][0]['model']['expr'] for rule in rules if rule['uid'] == 'omi-batch-privacy-erasure-dead-stock'
    )
    _, gate_stock = gate.rsplit('\nand\n', 1)
    assert ''.join(gate_stock.split()) == ''.join(
        f'(({stock_expr}) == 0)'.split()
    ), 'Release gate stock clause must match the Grafana stock rule'

    for rule in rules:
        query = rule['data'][0]
        assert query['datasourceUid'] == query['model']['datasource']['uid'] == 'gmp-cloud-run'
        assert 'project_id="based-hardware"' in query['model']['expr']

    names = ['BatchPrivacyInflow', 'BatchPrivacyStock', 'BatchPrivacyStale']
    alerts = []
    for name, rule in zip(names, rules, strict=True):
        query, condition = rule['data']
        assert condition['refId'] == rule['condition']
        assert condition['model']['type'] == 'threshold' and condition['model']['expression'] == query['refId']
        evaluator = condition['model']['conditions'][0]['evaluator']
        assert evaluator['type'] == 'gt'
        (threshold,) = evaluator['params']
        alerts.append({'alert': name, 'expr': f"({query['model']['expr']}) > {threshold:g}", 'for': rule['for']})

    def at(minute, *firing):
        return [
            {
                'eval_time': f'{minute}m',
                'alertname': name,
                'exp_alerts': [{'exp_labels': {}, 'exp_annotations': {}}] if name in firing else [],
            }
            for name in names
        ]

    def gate_at(minute, *, passes):
        return {
            'expr': gate,
            'eval_time': f'{minute}m',
            'exp_samples': [{'labels': '{}', 'value': 1}] if passes else [],
        }

    rows = [
        _series('s_total', '0 1x60'),  # one dead letter at minute 1
        _series('_units', '0 1x38 0x20'),  # 39 positive samples at minutes 1–39
        _series(
            '_observed_at_seconds',
            ' '.join(f'{minute * 60}x4' for minute in range(0, 41, 5)) + ' 2400x15',
        ),
        _series('_units', '9x60', 'old-leader'),
        _series('_observed_at_seconds', '0x37 2280x22', 'old-leader'),
        _series('_units', '8x60', 'units-only'),
        _series('_observed_at_seconds', '0+60x60', 'timestamp-only'),
    ]
    tests = [
        {
            'name': 'one dead letter, then resolution and sampler failure',
            'interval': '1m',
            'input_series': rows,
            'alert_rule_test': [
                *at(10, 'BatchPrivacyInflow', 'BatchPrivacyStock'),
                *at(35, 'BatchPrivacyStock'),
                *at(39, 'BatchPrivacyStock'),
                *at(40),
                *at(41),
                *at(54),
                *at(55),
                *at(59),
                *at(60, 'BatchPrivacyStale'),
            ],
            'promql_expr_test': [
                gate_at(39, passes=False),
                gate_at(40, passes=True),
                gate_at(41, passes=True),
                gate_at(54, passes=True),
                gate_at(55, passes=False),
                gate_at(56, passes=False),
            ],
        },
        {
            'name': 'unlabelled local replay cannot certify empty production stock',
            'interval': '1m',
            'input_series': [
                {'series': PREFIX + '_units', 'values': '0x10'},
                {'series': PREFIX + '_observed_at_seconds', 'values': '0+60x10'},
            ],
            'alert_rule_test': [*at(5, 'BatchPrivacyStale')],
            'promql_expr_test': [gate_at(5, passes=False)],
        },
        {
            'name': 'missing stock observation',
            'interval': '1m',
            'input_series': [],
            'alert_rule_test': [*at(0), *at(4), *at(5, 'BatchPrivacyStale')],
            'promql_expr_test': [gate_at(0, passes=False), gate_at(5, passes=False)],
        },
        {
            'name': 'only publisher never sampled',
            'interval': '1m',
            'input_series': [_series('_units', '0x20'), _series('_observed_at_seconds', '0x20')],
            'alert_rule_test': [*at(0), *at(4), *at(5, 'BatchPrivacyStale')],
            'promql_expr_test': [gate_at(0, passes=False), gate_at(4, passes=False), gate_at(5, passes=False)],
        },
        {
            'name': 'publisher replacement starts at zero, then samples within the hold',
            'interval': '1m',
            'input_series': [
                _series('_units', '0x19 stale', 'retiring'),
                _series('_observed_at_seconds', '0+60x19 stale', 'retiring'),
                _series('_units', '0x30', 'replacement'),
                _series('_observed_at_seconds', '0x21 1320x8', 'replacement'),
            ],
            'alert_rule_test': [*at(20), *at(21), *at(22), *at(25)],
            'promql_expr_test': [gate_at(20, passes=False), gate_at(22, passes=True)],
        },
    ]
    with tempfile.TemporaryDirectory(prefix='batch-privacy-dead-letter-promql-') as directory:
        root = Path(directory)
        (root / 'rules.yml').write_text(yaml.safe_dump({'groups': [{'name': 'batch-privacy', 'rules': alerts}]}))
        (root / 'tests.yml').write_text(
            yaml.safe_dump({'rule_files': ['rules.yml'], 'evaluation_interval': '1m', 'tests': tests})
        )
        subprocess.run([str(tool), 'test', 'rules', 'tests.yml'], cwd=root, check=True)


if __name__ == '__main__':
    main()
