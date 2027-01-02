"""Evaluate the provisioned Pusher expressions with the local 15s scrape cadence."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import yaml

SOURCE = Path(__file__).resolve().parents[2] / 'charts/monitoring/alerts/pusher.json'
RPS, CLIENT, SERVER, LOSS = 'dew91uem0dnggb', 'cew923rcn3ncwb', 'aew926uoh6o00c', 'omi-pusher-http-telemetry-missing'


def pod(name, upgrades=0, client=0, server=0, *, job='pusher-metrics', up=None, ready='', errors='', start=0, end=20):
    # Inclusive 15s ticks. A pod starting at the evaluation tick has only one sample.
    ticks = end - start
    prefix = f'_x{start} ' if start else ''
    labels = f'namespace="prod-omi-backend",pod="prod-omi-pusher-{name}"'
    target = f'{labels},job="{job}",instance="{name}"'
    rows = []
    if ready is not None:
        rows.append(
            {'series': f'kube_pod_status_ready{{{labels},condition="true"}}', 'values': ready or f'{prefix}1x{ticks}'}
        )
    rows.append({'series': f'up{{{target}}}', 'values': up or f'{prefix}1x{ticks}'})
    for index, rps in enumerate([upgrades, 0, 0, client, server], start=1):
        if rps is None:
            continue
        rows.append(
            {
                'series': f'omi_pusher_http_requests_total{{{target},status_class="{index}xx"}}',
                'values': errors if index == 5 and errors else f'{prefix}0+{15 * rps}x{ticks}',
            }
        )
    return rows


def tests(rules):
    queries = {uid: rule['data'][0]['model']['expr'] for uid, rule in rules.items()}

    def case(name, series, rps=None, client=None, server=None, *, loss=None, times=('5m',)):
        if loss is None:
            loss = int(rps is None)
        checks = []
        for uid, expected in [(RPS, rps), (CLIENT, client), (SERVER, server), (LOSS, loss)]:
            samples = [] if expected is None else [{'labels': '{}', 'value': expected}]
            for at in times:
                checks.append({'expr': queries[uid], 'eval_time': at, 'exp_samples': samples})
        return {'name': name, 'interval': '15s', 'input_series': series, 'promql_expr_test': checks}

    old = pod('abc12-old01', upgrades=3)
    new = pod('bcd23-new01', upgrades=4)
    noise = pod('abc12-old01', 50, 50, 50, job='prod-omi-pusher-bulk', ready=None)
    noise += pod('abc12-old01', 50, 50, 50, job='backend-listen-metrics', ready=None)
    noise += pod('canary-123-abc12-test1', 50, 50, 50)
    # Each minute a different pod has only its first sample at evaluation time.
    staggered = pod('abc12-old01', upgrades=3, end=28)
    for start in (20, 24, 28):
        staggered += pod(f'bcd23-new{start}', start=start, end=28)
    # Three successful scrapes after startup. Losing the first 5xx sample
    # still leaves two fresh samples, so only the success count catches it.
    newly_ready = pod('bcd23-new01', start=18)
    resumed = [new[0]] + newly_ready[1:]
    failed_startup = [newly_ready[0], {**newly_ready[1], 'values': '_x15 0x2 1x2'}] + newly_ready[2:]
    missing_sample = newly_ready[:-1] + [{**newly_ready[-1], 'values': '_x19 0x1'}]
    ready_for_15s = [{**newly_ready[0], 'values': '0x18 1x1'}] + missing_sample[1:]
    duplicate = [
        {**row, 'series': row['series'].replace('instance="bcd23-new01"', 'instance="copy"')} for row in new[1:]
    ]
    return [
        case('two serving cohorts with upgrades only', old + new + noise, 7, 0, 0),
        case('idle with complete counters', pod('abc12-old01'), 0, 0, 0),
        case('client and server errors', old + pod('slot-b-bcd23-new01', 4, 2, 3), 12, 2, 3),
        case('no targets', []),
        case('no readiness inventory', pod('abc12-old01', ready=None)),
        case('ready pod missing from discovery', old + new[:1]),
        case('duplicate scrape of the same pod', old + new + duplicate),
        case('scrapes resume after a long gap on an existing pod', old + resumed),
        case('only pod has one startup sample and no rate yet', pod('abc12-old01', start=20), loss=0),
        case('staggered starts keep existing rates visible', staggered, 3, 0, 0, times=('5m', '6m', '7m')),
        case('newly ready pod has all its scrapes', old + newly_ready, 3, 0, 0),
        case('failed startup scrapes before a complete new pod', old + failed_startup, 3, 0, 0),
        case('incomplete pod ready for only 15s', old + ready_for_15s, 3, 0, 0),
        case('missing 5xx sample on a successful scrape at the 30s readiness boundary', old + missing_sample),
        case('scrape up without HTTP counters', old + new[:2]),
        case('missing server class', old + pod('bcd23-new01', server=None)),
        case('sparse class despite fresh last scrape', old + pod('bcd23-new01', errors='_x16 0x3')),
        case('stale series still has a five minute rate', old + pod('bcd23-new01', errors='0+15x16 _x4')),
        case('only one sample', old + pod('bcd23-new01', errors='_x20 0')),
        case('failed scrape', old + pod('bcd23-new01', up='1x19 0')),
        case('stale ready pod inventory', old + pod('bcd23-new01', ready='1x10 _x10')),
    ]


def loss_page(rule):
    # Model the Grafana last-value threshold at the live group's one-minute cadence.
    alert = {'alert': 'PusherHttpLoss', 'expr': f"({rule['data'][0]['model']['expr']}) > 0", 'for': rule['for']}
    pending = 'ALERTS{alertname="PusherHttpLoss",alertstate="pending"}'

    def gap(minutes):
        # Inventory disappears at minute 5 while all five counters keep arriving.
        ready = f'1x19 stale _x{4 * minutes - 1} 1'
        rows = pod('abc12-old01', ready=ready, end=4 * (5 + minutes))
        return {
            'name': f'{minutes}m inventory gap followed by recovery',
            'interval': '15s',
            'input_series': rows,
            'alert_rule_test': [
                {
                    'eval_time': f'{5 + elapsed}m',
                    'alertname': alert['alert'],
                    'exp_alerts': [{}] if 10 <= elapsed < minutes else [],
                }
                for elapsed in range(minutes + 1)
            ],
            'promql_expr_test': [
                {
                    'expr': pending,
                    'eval_time': f'{5 + elapsed}m',
                    'exp_samples': [{'labels': pending, 'value': 1}] if elapsed < minutes else [],
                }
                for elapsed in (min(minutes - 1, 9), minutes)
            ],
        }

    return alert, [gap(5), gap(8), gap(11)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True)
    args = parser.parse_args()
    rules = {r['uid']: r for r in json.loads(SOURCE.read_text())}
    alert, page_tests = loss_page(rules[LOSS])
    with tempfile.TemporaryDirectory() as directory:
        alerts = Path(directory) / 'alerts.yml'
        alerts.write_text(yaml.safe_dump({'groups': [{'name': 'pusher', 'rules': [alert]}]}))
        path = Path(directory) / 'pusher-http.yml'
        suite = {'rule_files': [alerts.name], 'evaluation_interval': '1m', 'tests': [*tests(rules), *page_tests]}
        path.write_text(yaml.safe_dump(suite))
        subprocess.run([args.promtool, 'test', 'rules', str(path)], check=True, timeout=30)


if __name__ == '__main__':
    main()
