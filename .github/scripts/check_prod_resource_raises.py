"""Compare production config with the PR merge base. No cloud access.

Declare cost-delta-usd-day: 12.50 and expires: YYYY-MM-DD on separate PR
lines, or as annotations on the changed manifest. Dates use UTC.
"""

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

import yaml

from economic_diff import ROOT, changed

CHART = re.compile(
    r'((?:backend/charts|backend(?:-go)?/deploy)/.+?)/(?:templates/|[^/]*values[^/]*\.ya?ml$|Chart\.yaml$)'
)
NONPROD = re.compile(r'(?:^|[/_.-])(?:dev|development|staging|test|rollback)(?:$|[/_.-])')
ACTION = '.github/actions/deploy-backend-stack/action.yml'
WORKFLOWS = ('.github/workflows/*.yml', '.github/workflows/*.yaml')
UNITS = {
    '': 1,
    'm': Decimal('0.001'),
    **{u + 'i': 1024**i for i, u in enumerate('KMGT', 1)},
    **{u: 1000**i for i, u in enumerate('KMGT', 1)},
}
REPLICA_FIELDS = {'replicaCount', 'replicas', 'maxTotalReplicas', 'minReplicas', 'maxReplicas'}
COUNTS = {
    'min_instances',
    'max_instances',
    'minInstanceCount',
    'maxInstanceCount',
    'minReplicas',
    'maxReplicas',
    'minNodeCount',
    'maxNodeCount',
    'initialNodeCount',
    'nodeCount',
    'totalMinNodeCount',
    'totalMaxNodeCount',
    'min_node_count',
    'max_node_count',
    'node_count',
    'initial_node_count',
    'min_nodes',
    'max_nodes',
    'run.googleapis.com/minScale',
    'run.googleapis.com/maxScale',
    'autoscaling.knative.dev/minScale',
    'autoscaling.knative.dev/maxScale',
    'retentionDurationSeconds',
    'retentionPeriod',
    'soft_delete_seconds_max',
    'daysSinceCustomTime',
    'daysSinceNoncurrentTime',
    'numNewerVersions',
    'age',
    'retention',
    'ttl',
    'retention_days',
    'retention_seconds',
    'ttl_days',
    'ttl_seconds',
    'ttl_hours',
    'retention_period',
}


def quantity(raw):
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([KMGT]i?|m|s)?', str(raw))
    if not match:
        raise ValueError(f'unsupported resource quantity {raw!r}')
    return Decimal(match[1]) * UNITS.get(match[2] or '', 1)


COST = re.compile(r'\d+(?:\.\d+)?')


def lease(cost, expires, today):
    if not COST.fullmatch(str(cost)):
        return False
    try:
        end = date.fromisoformat(str(expires))
    except ValueError:
        return False
    return today <= end <= today + timedelta(days=14)


def declaration_fields(body):
    return re.findall(r'(?m)^[ \t]*(cost-delta-usd-day|expires):[ \t]*(\S+)[ \t]*$', body)


def declared(body, today):
    fields = declaration_fields(body)
    return len(fields) == 2 and lease(dict(fields).get('cost-delta-usd-day'), dict(fields).get('expires'), today)


def mapping(value):
    # GMP RunMonitoring.spec.targetLabels.metadata is a list of label names.
    return value if isinstance(value, dict) else {}


def cloud_run_flags(doc):
    """Read deploy action flags and literal gcloud run service/job commands in workflows."""
    jobs = mapping(doc.get('jobs'))
    for job, config in [('', doc.get('runs')), *jobs.items()]:
        environment = mapping(config).get('environment')
        if isinstance(environment, dict):
            environment = environment.get('name')
        if environment in ('dev', 'development', 'staging', 'test'):
            continue
        for index, step in enumerate(mapping(config).get('steps') or []):
            if not isinstance(step, dict):
                continue
            key = (str(job), str(step.get('id') or step.get('name') or index))
            flags = mapping(step.get('with')).get('flags')
            if isinstance(flags, str) and (
                not job or step.get('uses', '').startswith('google-github-actions/deploy-cloudrun@')
            ):
                yield key, flags
            script = step.get('run')
            if not isinstance(script, str):
                continue
            # Join shell continuations before splitting commands. A different
            # tool's --cpu or --memory on the next line is outside this gate.
            script = re.sub(r'\\\r?\n', ' ', script)
            for command in re.finditer(
                r'(?m)^\s*gcloud\s+(?:(?:alpha|beta)\s+)?run\s+(?:(?:jobs|services)\s+)?'
                r'(?:deploy|update|create)\s+("[^"\n]+"|[^\s;]+)([^\n;]*)',
                script,
            ):
                yield (*key, command[1]), command[2]


def resources(source, *, retention=False, kubernetes=False, overlay=False):
    """Key quantities by workload and rule identity, independent of YAML/list order."""
    result = {}

    def walk(value, path, annotated=False):
        if isinstance(value, list):
            for index, item in enumerate(value):
                name = index
                if isinstance(item, dict):
                    name = item.get('name', index)
                    if isinstance(item.get('condition'), dict) and isinstance(item.get('action'), dict):
                        condition = item['condition']
                        name = (
                            item['action'].get('type'),
                            tuple(sorted(condition.get('matchesPrefix', []))),
                            tuple(sorted(condition.get('matchesSuffix', []))),
                        )
                walk(item, (*path, str(name)), annotated)
            return
        if not isinstance(value, dict):
            return
        annotations = mapping(value.get('metadata')).get('annotations') or value.get('annotations')
        if isinstance(annotations, dict) and 'cost-delta-usd-day' in annotations:
            annotated = (annotations['cost-delta-usd-day'], annotations.get('expires'))
        for key, child in value.items():
            if key in ('dev', 'development', 'staging', 'env', 'secrets'):
                continue
            label = (*path, str(key))
            field = str(key).removeprefix('--').replace('-', '_')
            if path[-2:] in (('resources', 'requests'), ('resources', 'limits')):
                if field in ('cpu', 'memory', 'gpu') or field.endswith('/gpu'):
                    result[label] = quantity(child), annotated
            elif isinstance(child, dict) and key in ('max_instances', 'min_instances'):
                for bound in ('floor', 'ceiling'):
                    result[(*label, bound)] = quantity(child[bound]), annotated
            elif isinstance(child, (dict, list)):
                walk(child, label, annotated)
            elif path[2:] == ('spec',) and (
                (path[0] in ('Deployment', 'StatefulSet') and key == 'replicas')
                or (path[0] == 'HorizontalPodAutoscaler' and key in ('minReplicas', 'maxReplicas'))
            ):
                result[label] = quantity(child), annotated
            elif overlay:
                if key in REPLICA_FIELDS and child is not None:
                    result[label] = quantity(child), annotated
            elif kubernetes:
                continue
            elif (
                child is not None
                and not isinstance(child, bool)
                and (
                    key in COUNTS
                    or field in COUNTS
                    or (field in ('min', 'max', 'count') and any(k in path for k in ('node_pools', 'nodePools')))
                    or (field in ('minInstances', 'maxInstances') and 'cloud_run' in path)
                    or (
                        field in ('cpu', 'memory')
                        and (
                            'cloud_run' in path or 'limits' in path or path[0] == 'Service' or str(key).startswith('--')
                        )
                    )
                    or (
                        retention
                        and (
                            field.endswith(('_days', '_seconds', '_hours', '_hours_after_projection'))
                            or 'max_age_days' in path
                        )
                    )
                )
            ):
                result[label] = quantity(child), annotated
            elif retention and isinstance(child, bool) and (key == 'versioning' or 'versioning' in path):
                result[label] = int(child), annotated

    for doc in yaml.safe_load_all(source or ''):
        if not isinstance(doc, dict) or doc.get('environment') in ('dev', 'staging'):
            continue
        kind = doc.get('kind', '')
        name = mapping(doc.get('metadata')).get('name', '')
        if kind in ('Deployment', 'StatefulSet', 'HorizontalPodAutoscaler'):
            # Kubernetes defaults omitted replica counts and HPA floors to one.
            spec = mapping(doc.get('spec'))
            spec.setdefault('minReplicas' if kind == 'HorizontalPodAutoscaler' else 'replicas', 1)
            doc['spec'] = spec
        # Workflow artifact retention-days is unrelated to Firestore or GCS.
        if not isinstance(doc.get('jobs'), dict) or overlay or kubernetes:
            walk(doc, (kind, name))
        if kubernetes or overlay:
            continue
        if 'collection_groups' in doc:
            for group in doc['collection_groups']:
                result[('ttl policy', group)] = 0, False
        for step, flags in cloud_run_flags(doc):
            # Resolve the production arm of the deploy action. Dynamic maxima
            # are live-preserved, and ops-memory is compared in ops/prod.yaml.
            flags = re.sub(r"\$\{\{\s*inputs\.runtime_env == 'prod' && '([^']*)' \|\| '[^']*'\s*\}\}", r'\1', flags)
            for field, raw in re.findall(
                r'--(cpu|memory|min-instances|max-instances|min|max)(?:=|\s+)["\']?([\d.]+[A-Za-z]*)', flags
            ):
                result[(*step, field)] = quantity(raw), False
    return result


def increases(old, new, today):
    for key, (value, annotation) in new.items():
        before = old.get(key, (0, False))[0]
        if value > before and not (annotation and lease(*annotation, today)):
            yield f'{".".join(filter(None, key))} {before} -> {value}'
    for key in old.keys() - new.keys():
        if (
            key[0] == 'ttl policy'
            or key[-1] in ('age', 'daysSinceCustomTime', 'daysSinceNoncurrentTime')
            or ('retention' in key[-1] and key[-1].endswith(('_days', '_seconds', '_hours')))
        ):
            yield f'{".".join(filter(None, key))} removed retention bound'


def annotated_costs(old, new):
    """Costs from annotations that are new or changed, or that cover a raise in this diff."""
    for key, (value, annotation) in new.items():
        before, previous = old.get(key, (0, False))
        if annotation and (value > before or annotation != previous):
            yield str(annotation[0])


def render(chart):
    """Render chart defaults plus production overlays with inert build identifiers."""
    name = chart.name
    overlays = sorted(chart.glob('prod_omi_*_values.yaml'))
    primary = [
        f
        for f in overlays
        if f.stem == f'prod_omi_{name}_values'.replace('-', '_') or f.stem == f'prod_omi_{name}_values'
    ]
    primary.extend(f for f in (chart / 'values-prod.yaml', chart / 'prod-values.yaml') if f.is_file())
    variants = [primary]
    if name == 'pushd':
        variants = [primary + [chart / 'values-prod-serve.yaml']]
    if name == 'parakeet':
        variants += [[f] for f in overlays if '_lid_' in f.name]
    projection = chart / 'prod_projection_jobs_values.yaml'
    if projection.is_file():
        variants.append(primary + [projection])
    if name == 'diarizer':
        batch = chart / 'prod_omi_diarizer_batch_values.yaml'
        variants += [
            primary + [batch, f] for f in overlays if f.name.endswith(('_hpa_values.yaml', '_zero_values.yaml'))
        ]
    digest = 'sha256:' + '1' * 64
    release = 'prod-omi-' + ('batchshadow' if name == 'batchshadowd' else name)
    if name in ('batch-pipeline-worker', 'pushd', 'workerd', 'apid', 'batchshadowd', 'gatewayd'):
        image = 'image.digest=' + digest
    elif name in ('incluster-guards', 'redis-serving-probe', 'listend', 'messaging-maintenance'):
        image = 'image=fixture.invalid/ci@' + digest
    else:
        image = 'image.tag=ci'
    result = {}
    for files in variants:
        args = [arg for f in files for arg in ('-f', str(f))]
        if name == 'batchshadowd':
            # gcp_backend.yml enables prod-omi-batchshadow through release-values.yaml.
            args += ['--set', 'enabled=true']
        if name == 'backend-secrets':
            args += ['--set-string', 'gsa.name=ci@example.invalid,gke.projectID=fixture,gke.clusterName=fixture']
        if name == 'redis-serving-probe':
            args += ['--set', 'redisAddresses[0]=192.0.2.1,dnsResolverAddresses[0]=192.0.2.2']
        if name == 'pushd':
            # Simulate the same fully activated overlay as pushd/test-render.sh.
            args += [
                '--set',
                'appIntegrations.authorizationApproved=true,appIntegrations.headroomApproved=true',
                # Base charts before SCA-11601 PR-8b refuse live custody without it; newer charts ignore it.
                '--set-string',
                r'recordProducerProofCoverage=pusher\,pushd',
                '--set',
                'speakerLearning.readback=approved,speakerLearning.handlerUrl=https://sync.example/learn,'
                'speakerLearning.invokerServiceAccount=learn@example.com',
                # The chart refuses live developer webhooks. They change no resource request.
                '--set',
                'devWebhooks=shadow',
            ]
        output = subprocess.check_output(
            [
                'helm',
                'template',
                release,
                str(chart),
                '--namespace',
                'prod-omi-monitoring' if name == 'neg-coverage-exporter' else 'prod-omi-backend',
                '--set-string',
                image,
                *args,
            ],
            timeout=15,
            text=True,
        )
        variant = files[-1].name if files else name
        for key, entry in resources(output, kubernetes=True).items():
            result[(variant, *key)] = entry
    return result


def rendered(ref, chart):
    def snapshot(directory):
        return render(directory) if (directory / 'Chart.yaml').is_file() else {}

    if not ref:
        return snapshot(ROOT / chart)
    if not subprocess.check_output(['git', 'ls-tree', ref, '--', chart], cwd=ROOT):
        return {}
    data = subprocess.check_output(['git', 'archive', ref, '--', chart], cwd=ROOT)
    with tempfile.TemporaryDirectory() as temp, tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(temp, filter='data')
        return snapshot(Path(temp) / chart)


def check(base, head, today, costs=None):
    """Yield undeclared raises. Append annotated costs to the optional costs list."""

    def compare(old, new):
        if costs is not None:
            costs.extend(annotated_costs(old, new))
        return increases(old, new, today)

    charts = set()
    for path, before, after in changed(
        base, head, 'backend/deploy', 'backend/charts', 'backend-go/deploy', ACTION, *WORKFLOWS
    ):
        chart = CHART.match(path)
        if chart:
            filename = Path(path).name
            if not NONPROD.search(path) or 'rollback' in filename:
                charts.add(chart[1])
            # Some production overlays (including rollback and bootstrap) are
            # activated only by release-time values. Compare their own ceilings
            # even if the default render suppresses the workload or its HPA.
            if '/templates/' not in path and 'values' in filename and re.search(r'(^|[-_])prod[-_.]', filename):
                old = resources(before, overlay=True)
                new = resources(after, overlay=True)
                for issue in compare(old, new):
                    yield f'{path}: {issue}'
            continue
        if NONPROD.search(path) or not path.endswith(('.yaml', '.yml', '.json')):
            continue
        retention = 'retention' in path or 'lifecycle' in path or 'bucket' in path
        old = resources(before, retention=retention)
        new = resources(after, retention=retention)
        for issue in compare(old, new):
            yield f'{path}: {issue}'
    for chart in sorted(charts):
        new = rendered(head, chart)
        if not new:
            continue
        old = rendered(base, chart)
        for issue in compare(old, new):
            yield f'{chart}: {issue}'


def pr_labels():
    env = os.environ.copy()
    if env.get('GITHUB_TOKEN') and not env.get('GH_TOKEN'):
        env['GH_TOKEN'] = env['GITHUB_TOKEN']
    if env.get('GITHUB_EVENT_NAME') == 'pull_request':
        # Event labels predate any approval added before a re-run.
        number = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())['pull_request']['number']
        command = ['gh', 'api', f"repos/{env['GITHUB_REPOSITORY']}/pulls/{number}"]
    else:
        command = ['gh', 'pr', 'view', '--json', 'labels']
    result = subprocess.run(command, capture_output=True, text=True, env=env)
    if result.returncode and not env.get('GITHUB_EVENT_NAME') and 'no pull requests found' in result.stderr:
        return None
    result.check_returncode()
    return {label['name'] for label in json.loads(result.stdout)['labels']}


def approval_ok(costs):
    if os.environ.get('GITHUB_EVENT_NAME') not in (None, 'pull_request'):
        return True
    if not any(COST.fullmatch(cost) and Decimal(cost) > 20 for cost in costs):
        return True
    message = "Above $20/day, David's approval is required. Re-run this job after the deploy-approved label is added."
    try:
        labels = pr_labels()
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError) as exc:
        print(f'Cannot read live PR labels: {exc}. {message}')
        return False
    if labels is None:
        print(f'Warning: no PR yet. {message}')
        return True
    if 'deploy-approved' not in labels:
        print(message)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='origin/main')
    parser.add_argument('--head')
    parser.add_argument('--pr-body-file', type=Path)
    args = parser.parse_args()
    today = datetime.now(timezone.utc).date()
    body = args.pr_body_file.read_text() if args.pr_body_file else ''
    costs = [value for key, value in declaration_fields(body) if key == 'cost-delta-usd-day']
    # A small body declaration must not hide a larger manifest annotation.
    errors = list(check(args.base, None if args.head == 'HEAD' else args.head, today, costs))
    if not approval_ok(costs):
        return 1
    if declared(body, today):
        return 0
    if errors:
        print(*errors, sep='\n')
        print(__doc__)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
