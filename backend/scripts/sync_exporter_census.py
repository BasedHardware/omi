"""Protected, reversible addition of the batch census to the production sync exporter."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml

RELEASE = 'prod-omi-cloud-run-sync-metrics-exporter'
CONTEXT = 'gke_based-hardware_us-central1_prod-omi-gke'
NAMESPACE = 'prod-omi-monitoring'
CHART = 'prometheus-stackdriver-exporter-4.8.3'
DECLARED = Path(__file__).resolve().parents[1] / (
    'charts/monitoring/prometheus-stackdriver-exporter/prod_sync_omi_cloud_run_metrics_exporter.yaml'
)
CENSUS = 'prometheus.googleapis.com/omi_batch_pipeline_census_'
PREFIX = '--monitoring.metrics-prefixes='
WAIT = ['--no-hooks', '--wait', '--timeout', '10m']


def require(ok, message):
    if not ok:
        raise SystemExit(f'Sync exporter held: {message}')


def helm(*args, stdin=None):
    # Keep release values and manifests in memory and out of Actions logs.
    return subprocess.run(
        ['helm', '--kube-context', CONTEXT, '--namespace', NAMESPACE, *args],
        input=stdin,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def history():
    rows = json.loads(helm('history', RELEASE, '--max', '2', '-o', 'json'))
    latest = rows[-1]
    require(latest['status'] == 'deployed' and latest['chart'] == CHART, 'unexpected chart or release status')
    return rows


def documents(manifest):
    return [doc for doc in yaml.safe_load_all(manifest) if doc is not None]


def snapshot(revision):
    flags = ['--revision', str(revision)]
    values = json.loads(helm('get', 'values', RELEASE, *flags, '--all', '-o', 'json'))
    return values, documents(helm('get', 'manifest', RELEASE, *flags))


def exporter(docs):
    deployments = [d for d in docs if d['kind'] == 'Deployment' and d['metadata']['name'] == RELEASE]
    require(len(deployments) == 1, 'expected one sync Deployment')
    containers = deployments[0]['spec']['template']['spec']['containers']
    require(
        len(containers) == 1 and containers[0]['name'] == 'prometheus-stackdriver-exporter', 'unexpected containers'
    )
    return containers[0]


def prefixes(values):
    items = values['stackdriver']['metrics']['prefixes']
    require(isinstance(items, list) and items and all(isinstance(x, str) and x for x in items), 'bad prefix list')
    require(len(set(items)) == len(items), 'duplicate prefix')
    return items


def candidate(baseline):
    # Never pass the repository values file to Helm. Other declared families may not be live.
    require(CENSUS in prefixes(yaml.safe_load(DECLARED.read_text())), 'census no longer declared')
    values, manifest = copy.deepcopy(baseline)
    items = prefixes(values)
    require(CENSUS not in items, 'census already in baseline')
    args = exporter(manifest)['args']
    require(
        [arg for arg in args if arg.startswith(PREFIX)] == [PREFIX + item for item in items],
        'Helm arguments differ from effective values',
    )
    args.insert(args.index(PREFIX + items[-1]) + 1, PREFIX + CENSUS)
    items.append(CENSUS)
    return values, manifest


def verify_live(manifest):
    command = ['kubectl', '--context', CONTEXT, '--namespace', NAMESPACE]
    subprocess.run([*command, 'rollout', 'status', f'deployment/{RELEASE}', '--timeout=5m'], check=True)
    live = json.loads(subprocess.check_output([*command, 'get', 'deployment', RELEASE, '-o', 'json']))
    expected = exporter(manifest)
    actual = exporter([live])
    require(all(actual[key] == expected[key] for key in ('image', 'command', 'args')), 'Deployment drift')


def verify_pair(rows, base, marker):
    require(
        len(rows) == 2
        and int(rows[0]['revision']) == base
        and rows[0]['status'] == 'superseded'
        and rows[0]['chart'] == CHART
        and rows[1]['description'] == marker,
        'missing paired Helm revisions',
    )


def reconcile(mode, revision):
    require(mode in ('preflight', 'apply', 'rollback'), 'invalid mode')
    rows = history()
    current = int(rows[-1]['revision'])
    rollback = mode == 'rollback'
    base = current - 1 if rollback else current
    require(revision == ('' if mode == 'preflight' else str(base)), 'stale baseline revision')
    marker = f'sync-census from {base}'
    if rollback:
        verify_pair(rows, base, marker)

    # The inverse is Helm's stored revision, including the original chart, values and manifest.
    baseline = snapshot(base)
    forward = candidate(baseline)
    if rollback:
        require(snapshot(current) == forward, 'rollback would change more than the census prefix')
        command = ['rollback', RELEASE, str(base), *WAIT]
    else:
        chart = str(Path(os.environ['RUNNER_TEMP']) / f'{CHART}.tgz')
        for values, expected in (baseline, forward):
            rendered = helm(
                'template', RELEASE, chart, '--is-upgrade', '--no-hooks', '-f', '-', stdin=json.dumps(values)
            )
            require(documents(rendered) == expected, 'render differs outside the census change')
        override = 'stackdriver.metrics.prefixes=' + json.dumps(prefixes(forward[0]))
        command = [
            'upgrade',
            RELEASE,
            chart,
            '--reuse-values',
            '--set-json',
            override,
            '--description',
            marker,
            '--atomic',
            *WAIT,
        ]

    verify_live(forward[1] if rollback else baseline[1])
    require(history() == rows, 'release changed during comparison')
    print(f'PREFLIGHT baseline={base} current={current} forward=+{CENSUS} inverse=-{CENSUS} other_drift=0', flush=True)
    if mode == 'preflight':
        return
    helm(*command)
    after = history()
    if not rollback:
        verify_pair(after, base, marker)
        require(snapshot(base) == baseline, 'stored inverse changed')
    expected = baseline if rollback else forward
    require(int(after[-1]['revision']) == current + 1 and snapshot(current + 1) == expected, 'unexpected Helm readback')
    verify_live(expected[1])
    print(f'SERVING sync exporter {mode} revision={current + 1} baseline={base}')


if __name__ == '__main__':
    reconcile(*sys.argv[1:])
