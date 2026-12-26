"""Evaluate the provisioned Pusher expressions with the local 15s scrape cadence."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import yaml

SOURCE = Path(__file__).resolve().parents[2] / 'charts/monitoring/alerts/pusher.json'
RPS, CLIENT, SERVER, LOSS = 'dew91uem0dnggb', 'cew923rcn3ncwb', 'aew926uoh6o00c', 'omi-pusher-http-telemetry-missing'


def pod(name, upgrades=0, client=0, server=0, *, job='pusher-metrics', up='1x20', ready='1x20', errors=''):
    labels = f'namespace="prod-omi-backend",pod="prod-omi-pusher-{name}"'
    target = f'{labels},job="{job}",instance="{name}"'
    rows = []
    if ready:
        rows.append({'series': f'kube_pod_status_ready{{{labels},condition="true"}}', 'values': ready})
    if up:
        rows.append({'series': f'up{{{target}}}', 'values': up})
    for index, rps in enumerate([upgrades, 0, 0, client, server], start=1):
        if rps is None:
            continue
        rows.append(
            {
                'series': f'omi_pusher_http_requests_total{{{target},status_class="{index}xx"}}',
                'values': errors if index == 5 and errors else f'0+{15 * rps}x20',
            }
        )
    return rows


def tests():
    queries = {r['uid']: r['data'][0]['model']['expr'] for r in json.loads(SOURCE.read_text())}

    def case(name, series, rps=None, client=None, server=None):
        checks = []
        for uid, expected in [(RPS, rps), (CLIENT, client), (SERVER, server), (LOSS, int(rps is None))]:
            samples = [] if expected is None else [{'labels': '{}', 'value': expected}]
            checks.append({'expr': queries[uid], 'eval_time': '5m', 'exp_samples': samples})
        return {'name': name, 'interval': '15s', 'input_series': series, 'promql_expr_test': checks}

    old = pod('abc12-old01', upgrades=3)
    new = pod('bcd23-new01', upgrades=4)
    noise = pod('abc12-old01', 50, 50, 50, job='prod-omi-pusher-bulk', ready=None)
    noise += pod('abc12-old01', 50, 50, 50, job='backend-listen-metrics', ready=None)
    noise += pod('canary-123-abc12-test1', 50, 50, 50)
    resumed = pod('bcd23-new01')
    for row in resumed[1:]:
        row['values'] = '_x18 ' + row['values'].replace('x20', 'x2')
    # Three successful scrapes after startup. Losing the first 5xx sample
    # still leaves two fresh samples, so only the success count catches it.
    newly_ready = [{**new[0], 'values': '_x18 1x2'}] + resumed[1:]
    failed_startup = [newly_ready[0], {**newly_ready[1], 'values': '_x15 0x2 1x2'}] + newly_ready[2:]
    missing_sample = newly_ready[:-1] + [{**newly_ready[-1], 'values': '_x19 0x1'}]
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
        case('newly ready pod has all its scrapes', old + newly_ready, 3, 0, 0),
        case('failed startup scrapes before a complete new pod', old + failed_startup, 3, 0, 0),
        case('successful new pod scrape missing one 5xx sample', old + missing_sample),
        case('scrape up without HTTP counters', old + new[:2]),
        case('missing server class', old + pod('bcd23-new01', server=None)),
        case('sparse class despite fresh last scrape', old + pod('bcd23-new01', errors='_x16 0x3')),
        case('stale series still has a five minute rate', old + pod('bcd23-new01', errors='0+15x16 _x4')),
        case('only one sample', old + pod('bcd23-new01', errors='_x20 0')),
        case('failed scrape', old + pod('bcd23-new01', up='1x19 0')),
        case('stale ready pod inventory', old + pod('bcd23-new01', ready='1x10 _x10')),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'pusher-http.yml'
        path.write_text(yaml.safe_dump({'tests': tests()}))
        subprocess.run([args.promtool, 'test', 'rules', str(path)], check=True, timeout=30)


if __name__ == '__main__':
    main()
