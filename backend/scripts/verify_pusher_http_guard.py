#!/usr/bin/env python3
"""Read the production Pusher HTTP rollout guard, with readiness and container diagnostics."""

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
    IncompletePodTelemetry,
    METRIC,
    NAMESPACE,
    PROJECT,
    REGION,
    SCRAPE_INTERVAL_SECONDS,
    SETTLE_SECONDS,
    STATUS_CLASSES,
    WINDOW_MINUTES,
    WINDOW_SECONDS,
    WORKLOAD,
    PodCohortError,
    Prometheus,
    http_query,
    pod_creation_times,
    pod_matcher,
    rollout_template,
    scalar,
    scrape_age,
    selector_for,
    status_counts,
    status_counts_by_pod,
    vector,
    window_pods,
)

from pusher_release_receipt import DIGEST_RE, ReceiptError, ReceiptNotReady, validate_live_identity

MAX_COUNTER_WAIT_SECONDS = 5 * 60
MAX_STARTUP_SECONDS = 2 * MAX_COUNTER_WAIT_SECONDS


def restarts_query(pods):
    return (
        'sum(increase(kubernetes_io:container_restart_count'
        f'{{project_id="{PROJECT}",cluster_name="{CLUSTER}",namespace_name="{NAMESPACE}",'
        f'container_name="pusher",{pod_matcher(pods, "pod_name")}}}[{WINDOW_MINUTES}m]))'
    )


READ_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError)


@dataclass(frozen=True)
class GuardResult:
    verdict: str
    source: str = 'http'
    requests: float | None = None
    errors_5xx: float | None = None
    error_rate: float | None = None
    oldest_scrape_age_seconds: float | None = None
    ready_replicas: int | None = None
    desired_replicas: int | None = None
    container_restarts: float | None = None
    container_errors: int | None = None
    findings: tuple[str, ...] = ()


def departed_http_query(selector):
    """Counters a pod reported inside the window, however much of it the pod served."""
    window = f'{METRIC}{{{selector}}}[{WINDOW_MINUTES}m]'
    return f'sum by (pod, status_class) (increase({window}) and count_over_time({window}) >= 1)'


def departed_counts(rows, pods):
    """Score every departed pod that reported inside the window; one with no sample there is skipped."""
    if {row['metric']['pod'] for row in rows} - pods:
        raise IncompletePodTelemetry('Pusher telemetry names a pod outside the window-start cohort')
    by_pod = status_counts_by_pod(rows)
    if any(counts.keys() != STATUS_CLASSES for counts in by_pod.values()):
        raise IncompletePodTelemetry('Pusher HTTP counters do not cover the serving pods and status classes')
    return {status: sum(counts[status] for counts in by_pod.values()) for status in STATUS_CLASSES}


def evaluate_http(query, pods, *, max_5xx_rate, departed=frozenset()):
    selector = selector_for(pods)
    try:
        rows = vector(query(http_query(selector)))
        if not rows:
            return GuardResult('UNAVAILABLE', findings=('Pusher HTTP request series are missing',))
        departed_rows = vector(query(departed_http_query(selector_for(departed)))) if departed else []
    except READ_ERRORS:
        return GuardResult('UNAVAILABLE', findings=('Managed Prometheus HTTP query failed',))

    try:
        by_class = status_counts(rows, pods)
        if departed:
            for status, count in departed_counts(departed_rows, departed).items():
                by_class[status] += count
    except IncompletePodTelemetry as error:
        return GuardResult('UNAVAILABLE', findings=(str(error),))
    except READ_ERRORS:
        return GuardResult('FAIL', findings=('Pusher HTTP request telemetry is malformed',))
    requests = sum(by_class.values())
    if requests <= 0:
        return GuardResult('UNAVAILABLE', requests=requests, findings=('Pusher HTTP request denominator is zero',))

    errors = by_class['5xx']
    error_rate = errors / requests
    result = GuardResult('PASS', requests=requests, errors_5xx=errors, error_rate=error_rate)
    if error_rate > max_5xx_rate:
        return replace(result, verdict='FAIL', findings=('Pusher HTTP 5xx rate exceeds the rollout cap',))

    try:
        return replace(result, oldest_scrape_age_seconds=scrape_age(query, selector, pods))
    except READ_ERRORS:
        return replace(result, verdict='UNAVAILABLE', findings=('Pusher scrape coverage is incomplete or stale',))


def run_guard(query, pods, readiness, container_error_count, *, max_5xx_rate=0.01, departed=frozenset()):
    primary = evaluate_http(query, pods - departed, max_5xx_rate=max_5xx_rate, departed=departed)
    if primary.verdict != 'UNAVAILABLE':
        return primary

    fallback = replace(primary, source='http-with-container-readiness-diagnostics')
    try:
        ready, desired = readiness()
        restarts = scalar(vector(query(restarts_query(pods))))
        errors = container_error_count()
    except READ_ERRORS:
        return replace(fallback, findings=(*fallback.findings, 'Pusher readiness or container diagnostics are missing'))

    findings = []
    if desired <= 0 or ready != desired:
        findings.append('Pusher Ready replicas do not match desired replicas')
    if restarts != 0:
        findings.append('Pusher containers restarted during the HTTP evidence window')
    if errors != 0:
        findings.append('Pusher container ERROR logs were observed during the HTTP evidence window')
    return replace(
        fallback,
        verdict='FAIL' if findings else 'UNAVAILABLE',
        ready_replicas=ready,
        desired_replicas=desired,
        container_restarts=restarts,
        container_errors=errors,
        findings=(*fallback.findings, *findings),
    )


def command_json(args):
    return json.loads(subprocess.run(args, check=True, capture_output=True, text=True, timeout=30).stdout)


def read_live_identity(image=None):
    kubectl = ['kubectl', '--context', f'gke_{PROJECT}_{REGION}_{CLUSTER}', '-n', NAMESPACE]
    deployment = command_json([*kubectl, 'get', 'deployment', WORKLOAD, '-o', 'json'])
    pods = command_json([*kubectl, 'get', 'pods', '-l', f'app.kubernetes.io/instance={WORKLOAD}', '-o', 'json'])
    if image is None:
        image = next(
            container['image']
            for container in deployment['spec']['template']['spec']['containers']
            if container['name'] == 'pusher'
        )
    repository, _, digest = image.partition('@')
    if not repository or not DIGEST_RE.fullmatch(digest):
        raise PodCohortError('Pusher candidate image digest is missing or invalid')
    return validate_live_identity(deployment, pods, namespace=NAMESPACE, repository=repository, digest=digest)


def container_error_count(project, end, pods):
    started = datetime.fromtimestamp(end - WINDOW_SECONDS, timezone.utc).isoformat()
    finished = datetime.fromtimestamp(end, timezone.utc).isoformat()
    pod_pattern = '|'.join(sorted(pods))
    log_filter = (
        'resource.type="k8s_container" '
        f'resource.labels.project_id="{PROJECT}" '
        f'resource.labels.cluster_name="{CLUSTER}" '
        f'resource.labels.namespace_name="{NAMESPACE}" '
        'resource.labels.container_name="pusher" '
        f'resource.labels.pod_name=~"^({pod_pattern})$" '
        f'timestamp>="{started}" timestamp<="{finished}" severity>=ERROR'
    )
    entries = command_json(
        ['gcloud', 'logging', 'read', log_filter, f'--project={project}', '--limit=1', '--format=json']
    )
    if not isinstance(entries, list):
        raise ValueError('Pusher container log query returned invalid evidence')
    return len(entries)


def window_end(rollout_completed_at, receipt, project, serving_identity, cohort=None):
    if rollout_completed_at is None:
        return int(time.time()) - SETTLE_SECONDS

    recorded = datetime.fromisoformat(receipt['recorded_at']).timestamp()
    earliest = int(max(rollout_completed_at, recorded)) + 1
    created = pod_creation_times(receipt['live_identity'])
    deadline = earliest + MAX_COUNTER_WAIT_SECONDS
    # Each stretch of readiness failures gets its own wait: the cluster autoscaler
    # replaces serving pods throughout the evidence window (SCA-10870, SCA-11671).
    ready_deadline = earliest + MAX_COUNTER_WAIT_SECONDS
    for offset in range(0, MAX_STARTUP_SECONDS + 1, SCRAPE_INTERVAL_SECONDS):
        start = earliest + offset
        # Probe settled instants. GMP can report up before it exports the counters.
        time.sleep(max(0, start + SETTLE_SECONDS - time.time()))
        try:
            identity = serving_identity()
        except ReceiptNotReady:
            if start >= ready_deadline:
                raise
            continue
        ready_deadline = start + MAX_COUNTER_WAIT_SECONDS
        # Retain pods across scale-downs, including those too new for an earlier start.
        created.update(pod_creation_times(identity))
        pods = {pod for pod, timestamp in created.items() if timestamp <= start}
        expression = f'sum by (pod, status_class) ({METRIC}{{{selector_for(pods)}}})'
        # Each reader has a 30s deadline, shorter than the interval between probes.
        counters = status_counts_by_pod(vector(Prometheus(project).query(expression, start)))
        if counters.keys() - pods:
            raise PodCohortError('Unexpected Pusher pod in startup counters')
        missing = {pod for pod in pods if pod not in counters or counters[pod].keys() != STATUS_CLASSES}
        if missing:
            # A new replica gets its own discovery time, but cannot extend an
            # older missing pod's deadline or keep the rollout waiting forever.
            oldest = min(created[pod] for pod in missing)
            deadline = max(earliest, oldest) + MAX_COUNTER_WAIT_SECONDS
            if start >= deadline:
                break
            continue
        end = start + WINDOW_SECONDS
        if cohort is not None:
            cohort.update(pods)
        time.sleep(max(0, end + SETTLE_SECONDS - time.time()))
        return end
    raise PodCohortError('Pusher HTTP counters did not cover every serving pod within the startup deadline')


def settled_identity(serving_identity):
    """Read the serving identity once the Deployment is fully ready again.

    Cluster-autoscaler scale-down deletes serving pods throughout the evidence
    window. The deleted pod drains for minutes while its replacement takes about
    a minute to pass startup, so one read can land on a Deployment that is one
    replica short (SCA-10870, SCA-11671). Wait out that gap, but never longer
    than the startup wait, so a Deployment that stays short still fails.
    """
    waited = 0
    while True:
        try:
            return serving_identity()
        except ReceiptNotReady:
            if waited >= MAX_COUNTER_WAIT_SECONDS:
                raise
            time.sleep(SCRAPE_INTERVAL_SECONDS)
            waited += SCRAPE_INTERVAL_SECONDS


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', default=PROJECT)
    parser.add_argument('--max-5xx-rate', type=float, default=0.01)
    parser.add_argument('--rollout-completed-at', type=int)
    parser.add_argument('--deployment-receipt', type=Path)
    args = parser.parse_args()
    if not 0 <= args.max_5xx_rate <= 1:
        parser.error('5xx cap must be in [0,1]')
    if (args.rollout_completed_at is None) != (args.deployment_receipt is None):
        parser.error('rollout completion and the deployment receipt must be provided together')

    try:
        receipt = json.loads(args.deployment_receipt.read_text()) if args.deployment_receipt else None
        image = '{repository}@{digest}'.format(**receipt['image']) if receipt else None

        def serving_identity():
            identity = read_live_identity(image)
            template = rollout_template(identity)
            if receipt and template != rollout_template(receipt.get('live_identity') or {}):
                raise PodCohortError('Pusher serving pod template changed during the rollout evidence window')
            return identity

        cohort = set()
        end = window_end(args.rollout_completed_at, receipt, args.project, serving_identity, cohort)
        if receipt:
            identity = settled_identity(serving_identity)
        else:
            # The read-only check has no recorded window-start cohort, so a retried
            # read could not score a pod that left during the retry. Keep one read.
            identity = serving_identity()
        live = window_pods(identity, end - WINDOW_SECONDS)
        # The autoscaler deletes serving pods during the window. A pod that served
        # part of it is still scored, on whatever it reported before it left.
        departed = cohort - live
        pods = live | departed
        prometheus = Prometheus(args.project)
        result = run_guard(
            lambda expression: prometheus.query(expression, end),
            pods,
            lambda: (identity['ready_replicas'], identity['replicas']),
            lambda: container_error_count(args.project, end, pods),
            max_5xx_rate=args.max_5xx_rate,
            departed=frozenset(departed),
        )
    except (PodCohortError, ReceiptError) as error:
        result = GuardResult('UNAVAILABLE', findings=(f'Pusher cohort or template mismatch: {error}',))
    except READ_ERRORS:
        result = GuardResult('UNAVAILABLE', findings=('Pusher serving cohort or rollout evidence is unavailable',))
    print(json.dumps(asdict(result), indent=2, sort_keys=True))
    return 0 if result.verdict == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
