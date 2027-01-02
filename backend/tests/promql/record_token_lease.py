"""Run real PromQL backtests of the checked-in Grafana backlog warning."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import yaml

ALERT = 'RecordTokenLeaseBacklog'


def scenarios():
    def series(**outcomes):
        labels = 'job="{job}",phase="{phase}",outcome="{outcome}",instance="pod"'
        return [
            {
                'series': 'omi_go_batch_session_steps_total{'
                + labels.format(job='prod-omi-workerd', phase='recording_due', outcome=outcome)
                + '}',
                'values': values,
            }
            for outcome, values in outcomes.items()
        ]

    def case(name, rows, firing):
        return {
            'name': name,
            'interval': '1m',
            'input_series': rows,
            'alert_rule_test': [
                {
                    'eval_time': '70m',
                    'alertname': ALERT,
                    'exp_alerts': [{'exp_labels': {}, 'exp_annotations': {}}] if firing else [],
                }
            ],
        }

    other_phase = [dict(row, series=row['series'].replace('recording_due', 'seal')) for row in series(held='0+1x120')]
    restarted = [
        {'series': row['series'].replace('"pod"', f'"pod-{i}"'), 'values': values}
        for i, values in enumerate(('0+1x40 stale', '_x40 0+1x79'))
        for row in series(held='')
    ]
    return [
        case('due rows stay held and nothing closes', series(held='0+1x120'), True),
        case('held rows across a pod replacement still fire', restarted, True),
        case('rows that lost their audio pointer count as stuck', series(missing='0+1x120'), True),
        case('one close an hour shows the owner works', series(held='0+1x120', sealed='0+1x120'), False),
        case(
            'a close that stopped over an hour ago no longer hides the stall',
            series(held='0+1x120', sealed='5x120'),
            True,
        ),
        case('partial saves count as a close', series(held='0+1x120', partial='0+1x120'), False),
        case('live recordings alone stay quiet', series(live='0+1x120'), False),
        case('no due rows stays quiet', [], False),
        case('another phase never counts', other_phase, False),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True, type=Path)
    args = parser.parse_args()
    tool = args.promtool.resolve()
    backend = Path(__file__).resolve().parents[2]
    rules = json.loads((backend / 'charts/monitoring/alerts/record-token-lease.json').read_text())
    warning = next(rule for rule in rules if rule['uid'] == 'omi-record-token-lease-backlog')
    threshold = next(node for node in warning['data'] if node['refId'] == warning['condition'])
    evaluator = threshold['model']['conditions'][0]['evaluator']
    assert evaluator['type'] == 'gt' and len(evaluator['params']) == 1
    # Grafana applies its threshold to A. Prometheus alert expressions
    # instead fire on vector presence, so reproduce that final filter too.
    expression = '(' + warning['data'][0]['model']['expr'] + f") > {evaluator['params'][0]:g}"
    with tempfile.TemporaryDirectory(prefix='record-token-lease-promql-') as directory:
        root = Path(directory)
        (root / 'rules.yml').write_text(
            yaml.safe_dump(
                {
                    'groups': [
                        {
                            'name': 'record-token-lease',
                            'interval': '1m',
                            'rules': [{'alert': ALERT, 'expr': expression, 'for': warning['for']}],
                        }
                    ]
                }
            )
        )
        tests = scenarios()
        (root / 'tests.yml').write_text(
            yaml.safe_dump(
                {
                    'rule_files': ['rules.yml'],
                    'evaluation_interval': '1m',
                    'tests': tests,
                }
            )
        )
        subprocess.run([str(tool), 'test', 'rules', 'tests.yml'], cwd=root, check=True)
    print(f'{len(tests)} PromQL scenarios passed')


if __name__ == '__main__':
    main()
