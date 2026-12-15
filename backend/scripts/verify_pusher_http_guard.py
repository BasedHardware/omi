#!/usr/bin/env python3
"""Read the production Pusher HTTP rollout guard, with a bootstrap fallback."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from pusher_request_guard import (
    CLUSTER,
    HTTP_QUERY,
    METRIC,
    NAMESPACE,
    PROJECT,
    REGION,
    SELECTOR,
    SETTLE_SECONDS,
    WINDOW_MINUTES,
    WORKLOAD,
    Prometheus,
    scalar,
    status_counts,
    vector,
)

FRESHNESS_QUERY = f'max(timestamp({METRIC}{{{SELECTOR}}}))'
RESTARTS_QUERY = (
    'sum(increase(kubernetes_io:container_restart_count'
    f'{{project_id="{PROJECT}",cluster_name="{CLUSTER}",namespace_name="{NAMESPACE}",'
    f'container_name="pusher",pod_name=~"{WORKLOAD}-.*"}}[{WINDOW_MINUTES}m]))'
)
READ_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError)


@dataclass(frozen=True)
class GuardResult:
    verdict: str
    source: str = 'http'
    requests: float | None = None
    errors_5xx: float | None = None
    error_rate: float | None = None
    latest_sample_age_seconds: float | None = None
    ready_replicas: int | None = None
    desired_replicas: int | None = None
    container_restarts: float | None = None
    container_errors: int | None = None
    findings: tuple[str, ...] = ()


def evaluate_http(query, *, end, max_5xx_rate, max_sample_age_seconds):
    try:
        rows = vector(query(HTTP_QUERY))
        if not rows:
            return GuardResult('UNAVAILABLE', findings=('Pusher HTTP request series are missing',))
    except READ_ERRORS:
        return GuardResult('UNAVAILABLE', findings=('Managed Prometheus HTTP query failed',))

    try:
        by_class = status_counts(rows)
    except READ_ERRORS:
        return GuardResult('FAIL', findings=('Pusher HTTP request telemetry is malformed',))
    requests = sum(by_class.values())
    if requests <= 0 or '5xx' not in by_class:
        return GuardResult(
            'UNAVAILABLE', requests=requests, findings=('Pusher HTTP request denominator is zero or incomplete',)
        )

    try:
        age = end - scalar(vector(query(FRESHNESS_QUERY)))
    except READ_ERRORS:
        return GuardResult('UNAVAILABLE', requests=requests, findings=('Pusher HTTP sample freshness is missing',))
    if age < 0:
        return GuardResult('FAIL', requests=requests, findings=('Pusher HTTP sample is from the future',))
    errors = by_class['5xx']
    result = GuardResult(
        'PASS', requests=requests, errors_5xx=errors, error_rate=errors / requests, latest_sample_age_seconds=age
    )
    if age > max_sample_age_seconds:
        return replace(result, verdict='UNAVAILABLE', findings=('Pusher HTTP telemetry is stale',))
    if result.error_rate > max_5xx_rate:
        return replace(result, verdict='FAIL', findings=('Pusher HTTP 5xx rate exceeds the rollout cap',))
    return result


def run_guard(query, readiness, container_error_count, *, end, max_5xx_rate=0.01, max_sample_age_seconds=120):
    primary = evaluate_http(query, end=end, max_5xx_rate=max_5xx_rate, max_sample_age_seconds=max_sample_age_seconds)
    if primary.verdict != 'UNAVAILABLE':
        return primary

    fallback = replace(primary, verdict='FAIL', source='container-readiness-fallback')
    try:
        ready, desired = readiness()
        restarts = scalar(vector(query(RESTARTS_QUERY)))
        errors = container_error_count()
    except READ_ERRORS:
        return replace(fallback, findings=(*fallback.findings, 'Pusher fallback telemetry is missing'))

    findings = []
    if desired <= 0 or ready != desired:
        findings.append('Pusher Ready replicas do not match desired replicas')
    if restarts != 0:
        findings.append('Pusher containers restarted during the fallback window')
    if errors != 0:
        findings.append('Pusher container ERROR logs were observed during the fallback window')
    return replace(
        fallback,
        verdict='FAIL' if findings else 'PASS',
        ready_replicas=ready,
        desired_replicas=desired,
        container_restarts=restarts,
        container_errors=errors,
        findings=(*fallback.findings, *findings),
    )


def command_json(args):
    return json.loads(subprocess.run(args, check=True, capture_output=True, text=True, timeout=30).stdout)


def deployment_readiness():
    deployment = command_json(
        [
            'kubectl',
            '--context',
            f'gke_{PROJECT}_{REGION}_{CLUSTER}',
            '-n',
            NAMESPACE,
            'get',
            'deployment',
            WORKLOAD,
            '-o',
            'json',
        ]
    )
    status = deployment['status']
    if status['observedGeneration'] != deployment['metadata']['generation']:
        raise ValueError('Pusher readiness has not caught up to the current generation')
    return status.get('readyReplicas', 0), deployment['spec']['replicas']


def container_error_count(project, end):
    started = datetime.fromtimestamp(end - WINDOW_MINUTES * 60, timezone.utc).isoformat()
    finished = datetime.fromtimestamp(end, timezone.utc).isoformat()
    log_filter = (
        'resource.type="k8s_container" '
        f'resource.labels.project_id="{PROJECT}" '
        f'resource.labels.cluster_name="{CLUSTER}" '
        f'resource.labels.namespace_name="{NAMESPACE}" '
        'resource.labels.container_name="pusher" '
        f'resource.labels.pod_name=~"^{WORKLOAD}-" '
        f'timestamp>="{started}" timestamp<="{finished}" severity>=ERROR'
    )
    entries = command_json(
        ['gcloud', 'logging', 'read', log_filter, f'--project={project}', '--limit=1', '--format=json']
    )
    if not isinstance(entries, list):
        raise ValueError('Pusher container log query returned invalid evidence')
    return len(entries)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', default=PROJECT)
    parser.add_argument('--max-5xx-rate', type=float, default=0.01)
    args = parser.parse_args()
    if not 0 <= args.max_5xx_rate <= 1:
        parser.error('5xx cap must be in [0,1]')

    end = int(time.time()) - SETTLE_SECONDS
    prometheus = Prometheus(args.project)
    result = run_guard(
        lambda expression: prometheus.query(expression, end),
        deployment_readiness,
        lambda: container_error_count(args.project, end),
        end=end,
        max_5xx_rate=args.max_5xx_rate,
    )
    print(json.dumps(asdict(result), indent=2, sort_keys=True))
    return 0 if result.verdict == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
