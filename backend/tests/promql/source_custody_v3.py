"""Exercise the checked-in v3 custody alert expressions with real PromQL."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

BACKEND = Path(__file__).resolve().parents[2]
PREFIX = 'omi_conversations_v3_'


def series(metric, values, **labels):
    labels['project_id'] = 'based-hardware'
    label_set = ','.join(f'{name}="{value}"' for name, value in labels.items())
    return {'series': f'{PREFIX}{metric}{{{label_set}}}', 'values': values}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', type=Path, required=True)
    tool = parser.parse_args().promtool.resolve()
    rules = json.loads((BACKEND / 'charts/monitoring/alerts/conversations-v3-custody.json').read_text())
    ack, share, canary = (rule['data'][0]['model']['expr'] for rule in rules)
    baseline = rules[1]['data'][1]['model']['expr']

    def values(expr, expected, minute=30, labels='{}'):
        return {'expr': expr, 'eval_time': f'{minute}m', 'exp_samples': [{'labels': labels, 'value': expected}]}

    def case(name, inputs, *checks):
        return {'name': name, 'interval': '1m', 'input_series': inputs, 'promql_expr_test': list(checks)}

    landed = series('pendant_canary_total', '0x15 5x15', event='landed')
    user_traffic = [
        series('sources_landed_total', '0x15 100x15', source='omi', protection_level='enhanced'),
        series('sources_placed_total', '0x15 100x15', source='desktop', protection_level='enhanced'),
    ]
    tests = [
        case('no activity does not page', [], values(ack, 0), values(share, 0), values(canary, 0)),
        case(
            'acknowledgement without placement pages',
            [series('sources_acknowledged_unplaced_total', '0x22 1x8', protection_level='enhanced', reason='no_claim')],
            {
                'expr': f'({ack}) > bool 0',
                'eval_time': '30m',
                'exp_samples': [
                    {'labels': '{}', 'value': 0},
                    {'labels': '{protection_level="enhanced",reason="no_claim"}', 'value': 1},
                ],
            },
        ),
        case('canary has zero card samples', [landed], values(canary, 1)),
        case(
            'canary has a new card',
            [landed, series('pendant_canary_total', '0x15 1x15', event='card')],
            values(canary, 0),
        ),
        case(
            'desktop claims do not hide missing pendant claims',
            user_traffic,
            values(share, 1),
            values(baseline, -1),
        ),
        case(
            'healthy pendant share',
            [*user_traffic, series('sources_placed_total', '0x15 90x15', source='omi', protection_level='enhanced')],
            values(share, 0),
            values(baseline, 0.9, minute=10080 + 30),
        ),
    ]
    config = yaml.safe_load((BACKEND / 'deploy/cloud_run_gmp_sync.yaml').read_text())
    keep = next(r['regex'] for r in config['spec']['endpoints'][0]['metricRelabeling'] if r['action'] == 'keep')
    for metric in (
        'sources_acknowledged_unplaced_total',
        'source_unreadable_total',
        'sources_landed_total',
        'sources_placed_total',
        'source_orphans',
        'pendant_canary_total',
        'first_speech_to_visible_seconds_bucket',
        'first_speech_to_visible_seconds_count',
        'first_speech_to_visible_seconds_sum',
    ):
        assert re.fullmatch(keep, PREFIX + metric), metric
    with tempfile.TemporaryDirectory() as tmp:
        suite = Path(tmp) / 'v3-source-custody.yaml'
        suite.write_text(yaml.safe_dump({'evaluation_interval': '1m', 'tests': tests}))
        subprocess.run([str(tool), 'test', 'rules', str(suite)], check=True)


if __name__ == '__main__':
    main()
