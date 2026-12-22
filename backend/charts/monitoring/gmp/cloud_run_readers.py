"""Replay the production GMP selectors, missing samples and paging holds in Prometheus."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

MONITORING = Path(__file__).resolve().parents[1]
RULES = {r['uid']: r for r in json.loads((MONITORING / 'alert-rules.json').read_text())}
STOCKS = 'omi-census-stocks-blind'
HELD = 'omi-pipeline-held-row-age'
CHAT = 'omi-slo-chat-critical'


def query(uid, ref='A'):
    return next(node['model']['expr'] for node in RULES[uid]['data'] if node['refId'] == ref)


def sample(metric, values, namespace='backend-sync', **labels):
    labels.update(
        project_id='based-hardware',
        location='us-central1',
        cluster='__run__',
        job='omi-cloud-run-application-metrics',
        namespace=namespace,
    )
    selector = ','.join(f'{key}="{value}"' for key, value in labels.items())
    return {'series': f'omi_{metric}{{{selector}}}', 'values': values}


def check(expr, value, labels='{}', when='30m'):
    expected = [] if value is None else [{'labels': labels, 'value': value}]
    return {'expr': expr, 'eval_time': when, 'exp_samples': expected}


def page(uid, when, labels=None):
    return {'alertname': uid, 'eval_time': when, 'exp_alerts': [] if labels is None else [{'exp_labels': labels}]}


def census():
    def metric(suffix, value, instance='a', **labels):
        return sample('batch_pipeline_census_' + suffix, f'{value}x30', instance=instance, **labels)

    def readings(state, instance='a', clock=900):
        labels = dict(machine='batch', state=state, instance=instance)
        return [
            metric('state_observed_at_seconds', clock, **labels),
            metric('state_units', 1, **labels),
            metric('state_oldest_age_seconds', -1, **labels),
        ]

    # SCA-10164: the labeled registry and the unlabeled count must produce
    # one deficit. Use the actual GMP selectors and require all three fields.
    registry = [metric('snapshot_timestamp_seconds', 900), metric('registered_stocks', 61)]
    for fresh, deficit in [(59, 2), (61, 0)]:
        yield {
            'name': f'61 registered, {fresh} fresh',
            'input_series': registry + [row for i in range(fresh) for row in readings(f's{i}')],
            'promql_expr_test': [check(query(STOCKS), deficit)],
            'alert_rule_test': [page(STOCKS, '14m'), page(STOCKS, '15m', {} if deficit else None)],
        }

    base = [metric('snapshot_timestamp_seconds', 900), metric('registered_stocks', 2)] + readings('committed')
    second = readings('ready_runnable')
    other = [metric('snapshot_timestamp_seconds', 800, 'b')] + readings('ready_runnable', 'b')
    for name, rows, value in [
        ('complete', base + second, 0),
        ('missing count', base + second[::2], 1),
        ('missing age', base + second[:2], 1),
        ('missing clock', base + second[1:], 1),
        ('wrong replica', base + second[:2] + other, 1),
        ('retained from preceding pass', base + readings('ready_runnable', clock=300), 1),
        ('expired at 1800s', base + readings('ready_runnable', clock=0), 1),
        ('missing registry', base[:1] + base[2:], None),
        ('missing snapshot', base[1:] + second, None),
        ('no stock readings', registry, None),
        ('silent publisher', [], None),
    ]:
        case = {'name': name, 'input_series': rows, 'promql_expr_test': [check(query(STOCKS), value)]}
        if name == 'missing count':
            case['alert_rule_test'] = [page(STOCKS, '14m'), page(STOCKS, '15m', {})]
        yield case


def age_reader():
    uid = 'omi-census-age-b-committed_hidden'
    for name, age, clock, expected in [
        ('over threshold', 7201, 600, 7201),
        ('at threshold', 7200, 600, 7200),
        ('empty stock', 0, 600, 0),
        ('undated on newest replica', -1, 600, None),
        ('missing age on newest replica', None, 600, None),
        ('expired', 7201, -1200, None),
    ]:
        rows = []
        for instance, observed, seconds in [('old', clock - 1, 9999), ('new', clock, age)]:
            labels = dict(instance=instance, machine='batch', state='committed_hidden')
            rows.append(sample('batch_pipeline_census_state_observed_at_seconds', f'{observed}x30', **labels))
            if seconds is not None:
                rows.append(sample('batch_pipeline_census_state_oldest_age_seconds', f'{seconds}x30', **labels))
        yield {
            'name': f'age reader {name}',
            'input_series': rows,
            'promql_expr_test': [check(query(uid), expected, when='10m')],
            'alert_rule_test': [page(uid, '9m'), page(uid, '10m', {} if expected and expected > 7200 else None)],
        }


def age_gaps():
    dashboard = json.loads((MONITORING / 'dashboards/general/batch-stuck-census.json').read_text())
    notice = next(p for p in dashboard['panels'] if p['id'] == 231)['targets'][0]['expr']
    rows, checks = [], [check(f'count({notice})', 27, when='0m')]
    # Exercise every actual expression. No data, then an undated stock,
    # a measured zero, then a breach. Only the dashboard emits gap markers.
    for uid in RULES:
        if not uid.startswith('omi-census-age-'):
            continue
        expr = query(uid)
        machine, state = re.search(r'machine="([^"]+)",state="([^"]+)"', expr).groups()
        labels = dict(machine=machine, state=state)
        rows.append(sample('batch_pipeline_census_state_observed_at_seconds', '0+60x3', **labels))
        rows.append(sample('batch_pipeline_census_state_oldest_age_seconds', '_ -1 0 2000000', **labels))
        for minute, value in enumerate([None, None, 0, 2000000]):
            checks.append(check(expr, value, when=f'{minute}m'))
    checks += [
        check(f'count({notice})', 27, when='1m'),
        check(notice, 0, '{stock="All monitored stocks"}', '2m'),
        check(notice, 0, '{stock="All monitored stocks"}', '3m'),
    ]
    yield {'name': 'all age inputs and notices', 'input_series': rows, 'promql_expr_test': checks}
    yield {
        'name': 'complete publisher loss',
        'input_series': [],
        'promql_expr_test': [check(f'sum({notice})', 27)],
    }
    rows = [row.copy() for row in rows]
    for row in rows:
        if 'oldest_age_seconds' in row['series'] and 'state="record_pending"' in row['series']:
            row['values'] = '_ -1 -1 0'
    yield {
        'name': 'one undated stock and recovery',
        'input_series': rows,
        'promql_expr_test': [
            check(notice, 1, '{stock="batch:record_pending"}', '2m'),
            check(notice, 0, '{stock="All monitored stocks"}', '3m'),
        ],
    }


def pipeline():
    for age in (21600, 21601):
        leg = {'leg': 'record_pending'}
        yield {
            'name': f'held age {age}',
            'input_series': [
                sample('batch_timeliness_observed_at_seconds', '0+60x30', 'backend-integration'),
                sample('batch_held_oldest_age_seconds', f'{age}x30', 'backend-integration', **leg),
                sample('batch_held_oldest_age_seconds', '4320001x30', 'backend-integration', leg='idle_backlog'),
            ],
            'alert_rule_test': [page(HELD, '9m'), page(HELD, '10m', leg if age > 21600 else None)],
            'promql_expr_test': [check(query('omi-batch-idle-50d'), 4320001)],
        }


def chat():
    for service, failures, fires in [('backend', 1, True), ('backend', 0, False), ('backend-sync', 1, False)]:
        yield {
            'name': f'chat failures per minute {failures} on {service}',
            'input_series': [
                sample('journey_accepted_total', '0+10x30', 'backend', journey='chat_response'),
                sample(
                    'journey_terminal_total', f'0+{failures}x30', service, journey='chat_response', outcome='failure'
                ),
            ],
            'alert_rule_test': [page(CHAT, '8m'), page(CHAT, '9m', {} if fires else None)],
            'promql_expr_test': [check(query('omi-slo-chat-warning'), int(fires))],
        }


def quiet_inputs():
    rows = [
        sample('sync_dispatch_attempts_total', '0+2x30', mode='enqueue_uncertain'),
        sample('sync_dispatch_attempts_total', '0+3x30', mode='normal'),
        sample('sync_transcription_job_total', '0+2x30', outcome='failed'),
        sample('sync_transcription_job_total', '0+8x30', outcome='success'),
        sample('client_device_signal_hour_start_seconds', '60x30', 'backend'),
        sample('client_device_signal_reporting_owners', '100x30', 'backend'),
    ]
    sync = 'omi-sync-total-failure-share-ceiling'
    checks = [
        check(f"round(100 * ({query('bfobs1syncenq01')}))", 40),
        check(f'round(100 * ({query(sync)}))', 20, '{namespace="backend-sync"}'),
        check(f'({query(sync, "B")}) >= bool 200', 1, '{namespace="backend-sync"}'),
    ]
    signals = set()
    for uid in RULES:
        if not (uid.startswith('omi-device-') and uid.endswith('-prom')):
            continue
        expr = query(uid)
        signal = re.search(r'signal="([^"]+)"', expr).group(1)
        signals.add(signal)
        rows.extend(
            [
                sample('client_device_signal_hourly_owners', '50x30', 'backend', signal=signal),
                sample('client_device_signal_baseline_owners', '2x30', 'backend', signal=signal),
            ]
        )
        checks.append(check(expr, 1))
    assert len(signals) == 8
    return {'name': 'positive sync and device signals', 'input_series': rows, 'promql_expr_test': checks}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--promtool', required=True, type=Path)
    args = parser.parse_args()
    alerts = []
    for uid in (STOCKS, HELD, CHAT, 'omi-census-age-b-committed_hidden'):
        condition = next(
            node['model']['expression'] for node in RULES[uid]['data'] if node['model'].get('type') == 'math'
        )
        alerts.append({'alert': uid, 'expr': condition.replace('$A', f'({query(uid)})'), 'for': RULES[uid]['for']})
    cases = [*census(), *age_reader(), *age_gaps(), *pipeline(), *chat(), quiet_inputs()]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / 'rules.yml').write_text(yaml.safe_dump({'groups': [{'name': 'pages', 'rules': alerts}]}))
        (root / 'tests.yml').write_text(
            yaml.safe_dump({'rule_files': ['rules.yml'], 'evaluation_interval': '1m', 'tests': cases})
        )
        subprocess.run([str(args.promtool.resolve()), 'test', 'rules', 'tests.yml'], cwd=root, check=True)
    print(f'{len(cases)} Cloud Run reader scenarios passed')


if __name__ == '__main__':
    main()
