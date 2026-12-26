"""Exercise the installed SCA-10135 expressions with promtool, including a pinned control at 100%."""

import argparse
import subprocess
import tempfile
from pathlib import Path

import yaml

RULES = Path(__file__).resolve().parents[2] / 'charts/monitoring/wake-coalesce/recording-rules.yaml'


def fixture(pinned):
    inputs = []

    def add(metric, cohort, step, labels=''):
        series = f'omi_conversations_v3_{metric}{{project_id="based-hardware",namespace="backend-sync",c1_cohort="{cohort}"{labels}}}'
        values = f'0+{step}x60'
        if pinned:
            values = values + ' _x60' if cohort == 'passes' else '_x59 ' + values
        inputs.append({'series': series, 'values': values})

    for arm, volume, deliveries, wake, settle, backoff in [('on', 2, 8, 20, 60, 10), ('passes', 10, 50, 5, 30, 10)]:
        add('c1_conversations_total', arm, volume)
        add('deliveries_total', arm, deliveries)
        for kind, upper in [('', wake), ('settle', settle), ('backoff', backoff)]:
            metric = 'c1_finish_seconds_bucket' if kind else 'c1_wake_seconds_bucket'
            labels = f',delivery_class="{kind}"' if kind else ''
            for le in (upper, '+Inf'):
                add(metric, arm, volume, labels + f',le="{le}"')

    def check(name, value, labels=''):
        expr = f'omi_v3_wake_coalesce:{name}_1h'
        return {
            'expr': expr + labels,
            'eval_time': '2h' if pinned else '1h',
            'exp_samples': [{'labels': expr + labels, 'value': value}],
        }

    checks = [
        check('matched_conversations', 120),
        check('deliveries_per_conversation_ratio', 0.8),
        check('wake_p95_delta_seconds', 14.25),
        check('finish_delta_seconds', 28.5, '{delivery_class="settle"}'),
        check('finish_delta_seconds', 0, '{delivery_class="backoff"}'),
    ]
    tests = [{'interval': '1m', 'input_series': inputs, 'promql_expr_test': checks}]
    for arm in ('on', 'passes'):
        single = [s for s in inputs if f'c1_cohort="{arm}"' in s['series']]
        empty = [dict(c, exp_samples=[]) for c in checks]
        tests.append({'interval': '1m', 'input_series': single, 'promql_expr_test': empty})
    # A zero-initialized but idle finish class cannot pass the zero-delay guard.
    idle = [
        dict(s, values='0+0x120') if 'delivery_class="settle"' in s['series'] and 'c1_cohort="on"' in s['series'] else s
        for s in inputs
    ]
    tests.append(
        {
            'interval': '1m',
            'input_series': idle,
            'promql_expr_test': [dict(checks[3], exp_samples=[]), checks[4]],
        }
    )
    return {'rule_files': ['rules.yml'], 'evaluation_interval': '1m', 'tests': tests}


def replay(promtool):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for pinned in (False, True):
            source = RULES.read_text()
            if pinned:
                source = source.replace('c1_cohort="passes"}[1h]', 'c1_cohort="passes"}[1h] @ 3600')
            (root / 'rules.yml').write_text(yaml.safe_dump(yaml.safe_load(source)['spec']))
            (root / 'fixtures.yml').write_text(yaml.safe_dump(fixture(pinned)))
            subprocess.run([promtool, 'test', 'rules', 'fixtures.yml'], cwd=root, check=True, timeout=30)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', default='promtool')
    replay(parser.parse_args().promtool)
