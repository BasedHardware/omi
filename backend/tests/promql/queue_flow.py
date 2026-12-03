"""Replay the two historic no-drain signatures through the generated PromQL."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
from scripts.generate_batch_census_alerts import rules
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
    # Parse every generated Grafana expression as well as executing the replay.
    other = [{'alert': 'Check' + str(i), 'expr': r['data'][0]['model']['expr']} for i, r in enumerate(rules())]
    groups = recording_rules()['spec']['groups'] + [{'name': 'grafana', 'rules': alerts + other}]
    return {'groups': groups}, {
        'rule_files': ['rules.yml'],
        'evaluation_interval': '1m',
        'tests': [{'interval': '1m', 'input_series': samples, 'alert_rule_test': checks}],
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
