"""Replay the two historic no-drain signatures through the generated PromQL."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
from scripts.generate_batch_census_alerts import age_rules, rules
from scripts.queue_flow_rules import recording_rules


def fixture():
    # December 3 investigation: memory +111k/day, zero deliveries from Oct 22;
    # result_ready +78k/day, gated releases zero from Nov 14. Begin just after
    # the last completion. No consumer series exists on a replacement process.
    alerts = []
    checks = []
    samples = []
    for queue, daily, hours, uid in (
        ('memory_outbox', 111000, 3, 'omi-flow-no-drain-3'),
        ('batch_backlog_release', 78000, 1, 'omi-flow-no-drain-1-page'),
    ):
        rule = next(r for r in rules() if r['uid'] == uid)
        alert = 'QueueStalled' + str(hours)
        alerts.append({'alert': alert, 'expr': rule['data'][0]['model']['expr'], 'for': rule['for']})
        samples.append(
            {
                'series': f'omi_queue_rows_total{{queue="{queue}",event="in",project_id="based-hardware",namespace="prod-omi-backend"}}',
                'values': f'0+{daily / 1440}x240',
            }
        )
        checks.append({'eval_time': f'{hours}h', 'alertname': alert, 'exp_alerts': [{'exp_labels': {'queue': queue}}]})
    # A retrying consumer does not produce a done series. Another queue with
    # equal actual arrivals and completions, and a queue with zero admissions,
    # must remain quiet on the very same template.
    for q, events in [('enrichment_outbox', [('in', 7), ('done', 7)]), ('conversation_erasure', [('in', 0)])]:
        for event, rate in events:
            samples.append(
                {
                    'series': f'omi_queue_rows_total{{queue="{q}",event="{event}",project_id="based-hardware",namespace="prod-omi-backend"}}',
                    'values': f'0+{rate}x240',
                }
            )
    default = next(r for r in rules() if r['uid'] == 'omi-flow-no-drain-6')
    alerts.append({'alert': 'QueueDefault', 'expr': default['data'][0]['model']['expr']})
    checks.append({'eval_time': '3h', 'alertname': 'QueueDefault', 'exp_alerts': []})
    snapshot = next(r for r in rules() if r['uid'] == 'omi-census-snapshot-blind')
    snapshot_expr = snapshot['data'][0]['model']['expr']
    snapshot_threshold = snapshot['data'][1]['model']['expression'].removeprefix('$A > ')
    snapshot_alert = {
        'alert': 'CensusSnapshotBlind',
        'expr': f'({snapshot_expr}) > {snapshot_threshold}',
        'for': snapshot['for'],
    }
    alerts.append(snapshot_alert)
    # Parse every generated Grafana expression as well as executing the replay.
    other = [
        {'alert': 'Check' + str(i), 'expr': r['data'][0]['model']['expr']} for i, r in enumerate(rules() + age_rules())
    ]
    groups = recording_rules()['spec']['groups'] + [{'name': 'grafana', 'rules': alerts + other}]
    # Two disjoint producers, one 1-second native drain per second and one
    # 10-second logged drain per second. The merged median lands on 1 second.
    age_checks = []
    labels = 'queue="memory_outbox",disposition="done",project_id="based-hardware"'
    for bound, native, logged in [('1.0', 60, 0), ('10.0', 60, 60), ('+Inf', 60, 60)]:
        samples.extend(
            [
                {
                    'series': f'omi_queue_drain_age_seconds_bucket{{{labels},le="{bound}",namespace="prod-omi-backend"}}',
                    'values': f'0+{native}x240',
                },
                {
                    'series': f'logging_googleapis_com:user_omi_queue_drain_age_bucket_rows_sum{{{labels},upper="{bound}",monitored_resource="cloud_run_revision"}}',
                    'values': f'0+{logged}x240',
                },
            ]
        )
    for quantile, expected in [(0.5, 1), (0.9, 8.2), (0.99, 9.82)]:
        age_checks.append(
            {
                'eval_time': '2h',
                'expr': f'round(100 * histogram_quantile({quantile}, sum by(queue,le)(omi_queue_drain_age_bucket_rate_1h)))',
                'exp_samples': [{'labels': '{queue="memory_outbox"}', 'value': round(100 * expected)}],
            }
        )
    snapshot_series = (
        'omi_batch_pipeline_census_snapshot_timestamp_seconds{project_id="based-hardware",'
        'location="us-central1",cluster="__run__",job="omi-cloud-run-application-metrics",'
        'namespace="backend-sync"}'
    )
    snapshot_tests = [
        {
            # A fresh clock in a different service must not mask a silent publisher.
            'interval': '1m',
            'input_series': [{'series': snapshot_series.replace('backend-sync', 'backend'), 'values': '840+0x16'}],
            'alert_rule_test': [
                {'eval_time': '16m', 'alertname': 'CensusSnapshotBlind', 'exp_alerts': [{'exp_labels': {}}]}
            ],
        },
        {
            'interval': '1m',
            'input_series': [
                {
                    'series': snapshot_series,
                    'values': '840+0x16',
                }
            ],
            'alert_rule_test': [{'eval_time': '16m', 'alertname': 'CensusSnapshotBlind', 'exp_alerts': []}],
        },
        {
            'interval': '1m',
            'input_series': [
                {
                    'series': snapshot_series,
                    'values': '0+0x15',
                }
            ],
            'alert_rule_test': [{'eval_time': '15m', 'alertname': 'CensusSnapshotBlind', 'exp_alerts': []}],
        },
        {
            'interval': '1m',
            'input_series': [
                {
                    'series': snapshot_series,
                    'values': '1+0x16',
                }
            ],
            'alert_rule_test': [
                {'eval_time': '16m', 'alertname': 'CensusSnapshotBlind', 'exp_alerts': [{'exp_labels': {}}]}
            ],
        },
        {
            'interval': '1m',
            'input_series': [
                {
                    'series': snapshot_series,
                    'values': '0+0x16',
                }
            ],
            'alert_rule_test': [
                {'eval_time': '16m', 'alertname': 'CensusSnapshotBlind', 'exp_alerts': [{'exp_labels': {}}]}
            ],
        },
        {
            'interval': '1m',
            'input_series': [],
            'alert_rule_test': [
                {'eval_time': '16m', 'alertname': 'CensusSnapshotBlind', 'exp_alerts': [{'exp_labels': {}}]}
            ],
        },
        {
            # One-second samples let the expression test inspect both sides
            # of the exact 900-second comparison boundary.
            'interval': '1s',
            'input_series': [
                {
                    'series': snapshot_series,
                    'values': '0+0x901',
                }
            ],
            'alert_rule_test': [
                {
                    'eval_time': '16m',
                    'alertname': 'CensusSnapshotBlind',
                    'exp_alerts': [{'exp_labels': {}}],
                },
            ],
            'promql_expr_test': [
                {
                    'eval_time': '15m',
                    'expr': f'(({snapshot_expr}) > {snapshot_threshold})',
                    'exp_samples': [],
                },
                {
                    'eval_time': '15m1s',
                    'expr': f'(({snapshot_expr}) > {snapshot_threshold})',
                    'exp_samples': [{'labels': '{}', 'value': 901}],
                },
            ],
        },
    ]
    return {'groups': groups}, {
        'rule_files': ['rules.yml'],
        'evaluation_interval': '1m',
        'tests': [
            {'interval': '1m', 'input_series': samples, 'alert_rule_test': checks, 'promql_expr_test': age_checks}
        ]
        + snapshot_tests,
    }


def replay(promtool):
    definitions, cases = fixture()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / 'rules.yml').write_text(yaml.safe_dump(definitions))
        (root / 'fixtures.yml').write_text(yaml.safe_dump(cases))
        subprocess.run([promtool, 'test', 'rules', 'fixtures.yml'], cwd=root, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', default='promtool')
    replay(parser.parse_args().promtool)
