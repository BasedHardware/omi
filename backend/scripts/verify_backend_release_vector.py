#!/usr/bin/env python3
"""Read-only verification of a converged Cloud Run and backend-listen release vector.

Serving verification treats the service-level ``latestReadyRevisionName``
pointer as converged once it names the expected revision. Right after a
promotion the Cloud Run control plane can leave that aggregate pointer on the
previous revision for minutes even though the promoted revision is itself
Ready and serves 100% of traffic (gcp_backend.yml runs 40788118426 and
40795861405 both failed and rolled back on that lag). When the pointer
mismatch is the only serving error, the verifier polls a bounded window for
the pointer to converge instead of failing the deploy; every other mismatch
-- traffic, image, revision readiness -- still fails immediately.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.cloud_run_scope import SELECTABLE, selected

CLOUD_RUN_SERVICES = ('backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration')
LISTENER_SERVICE = 'backend-listen'
MIN_CLOUD_RUN_TIMEOUT_SECONDS = 300
DEFAULT_LATEST_READY_WAIT_SECONDS = 300.0
DEFAULT_LATEST_READY_POLL_INTERVAL_SECONDS = 10.0
# Every gcloud/kubectl query is a bounded subprocess call so a stalled query
# fails the verification instead of holding the deploy (and its deployment
# lock) open past the caller's wait budget.
QUERY_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class DeploymentExpectation:
    commit_sha: str
    deploy_run_id: str
    deploy_run_attempt: str
    project: str
    region: str
    environment: str
    namespace: str
    image: str
    revisions: Mapping[str, str]
    listener_deployment: str
    listener_service: str
    # Per-service immutable refs for services a deploy moved onto a role image
    # (deploy-backend-stack service_images); every other service expects `image`.
    service_images: Mapping[str, str] = field(default_factory=dict)

    def image_for(self, service: str) -> str:
        return self.service_images.get(service, self.image)


def build_expectation(
    *,
    commit_sha: str,
    deploy_run_id: str,
    deploy_run_attempt: str,
    project: str,
    region: str,
    environment: str,
    short_sha: str | None = None,
    expected_image: str | None = None,
    service_images: Mapping[str, str] | None = None,
    integration_only: bool = False,
    cloud_run_service: str = 'all',
) -> DeploymentExpectation:
    """Derive an immutable desired release vector from deploy-run metadata.

    ``short_sha`` is the exact abbreviated SHA the deploy workflow used to tag
    the image and build the revision suffix (``git rev-parse --short=7 HEAD``).
    Git documents ``--short=N`` as a prefix of *at least* N characters: when the
    N-character prefix is ambiguous Git extends it, so the deployed revision can
    carry 8+ characters while a naive ``commit_sha[:7]`` truncation would expect
    exactly seven and reject a correctly deployed release. Passing the
    workflow's computed short SHA keeps the verifier aligned with what was
    actually deployed; when omitted it falls back to the seven-character prefix
    for local/manual invocations.
    """
    scope = selected(cloud_run_service)
    if integration_only and cloud_run_service not in ('all', 'backend-integration'):
        raise ValueError('integration-only selector mismatch')
    normalized_sha = commit_sha.strip().lower()
    if len(normalized_sha) < 7 or any(char not in '0123456789abcdef' for char in normalized_sha):
        raise ValueError('commit SHA must be a hexadecimal value with at least seven characters')
    if not deploy_run_id.isdigit() or not deploy_run_attempt.isdigit():
        raise ValueError('deploy run ID and attempt must be decimal integers')
    if environment not in {'dev', 'prod'}:
        raise ValueError("environment must be 'dev' or 'prod'")
    if short_sha is not None:
        normalized_short = short_sha.strip().lower()
        if len(normalized_short) < 7 or any(char not in '0123456789abcdef' for char in normalized_short):
            raise ValueError('short SHA must be a hexadecimal value with at least seven characters')
        if not normalized_sha.startswith(normalized_short):
            raise ValueError('short SHA must be a prefix of the commit SHA')
        resolved_short_sha = normalized_short
    else:
        resolved_short_sha = normalized_sha[:7]
    if expected_image is not None and not expected_image.strip():
        raise ValueError('expected image must not be empty')
    service_images = dict(service_images or {})
    if integration_only and (
        environment != 'prod'
        or len(normalized_sha) != 40
        or project != 'based-hardware'
        or region != 'us-central1'
        or set(service_images) - {'backend-integration'}
    ):
        raise ValueError('integration-only requires the exact production source and service scope')
    if integration_only and not re.fullmatch(
        r'gcr\.io/based-hardware/(backend|backend-workers)@sha256:[0-9a-f]{64}',
        service_images.get('backend-integration', expected_image or ''),
    ):
        raise ValueError('integration-only requires an immutable admitted image')
    unknown = sorted(set(service_images) - {*CLOUD_RUN_SERVICES, LISTENER_SERVICE})
    if unknown:
        raise ValueError(f'service images name unknown services: {unknown}')
    if any('@sha256:' not in ref for ref in service_images.values()):
        raise ValueError('service images must be digest references')
    suffix = f'{resolved_short_sha}-{deploy_run_id}-{deploy_run_attempt}'
    return DeploymentExpectation(
        commit_sha=normalized_sha,
        deploy_run_id=deploy_run_id,
        deploy_run_attempt=deploy_run_attempt,
        project=project,
        region=region,
        environment=environment,
        namespace=f'{environment}-omi-backend',
        image=(
            expected_image.strip() if expected_image is not None else f'gcr.io/{project}/backend:{resolved_short_sha}'
        ),
        revisions={
            service: f'{service}-{suffix}' for service in (('backend-integration',) if integration_only else scope)
        },
        listener_deployment=f'{environment}-omi-backend-listen',
        listener_service=f'{environment}-omi-backend-listen',
        service_images=service_images,
    )


def build_read_only_commands(
    expectation: DeploymentExpectation,
    *,
    include_listener: bool = True,
    include_revision_documents: bool = False,
) -> dict[str, list[str]]:
    commands = {
        f'cloud_run/{service}': [
            'gcloud',
            'run',
            'services',
            'describe',
            service,
            f'--project={expectation.project}',
            f'--region={expectation.region}',
            '--format=json',
        ]
        for service in expectation.revisions
    }
    if include_revision_documents:
        commands.update(
            {
                f'cloud_run_revision/{service}': [
                    'gcloud',
                    'run',
                    'revisions',
                    'describe',
                    expectation.revisions[service],
                    f'--project={expectation.project}',
                    f'--region={expectation.region}',
                    '--format=json',
                ]
                for service in expectation.revisions
            }
        )
    if include_listener:
        commands.update(
            {
                'gke/deployment': [
                    'kubectl',
                    '-n',
                    expectation.namespace,
                    'get',
                    'deployment',
                    expectation.listener_deployment,
                    '-o',
                    'json',
                ],
                'gke/service': [
                    'kubectl',
                    '-n',
                    expectation.namespace,
                    'get',
                    'service',
                    expectation.listener_service,
                    '-o',
                    'json',
                ],
                'gke/endpointslices': [
                    'kubectl',
                    '-n',
                    expectation.namespace,
                    'get',
                    'endpointslice',
                    '-l',
                    f'kubernetes.io/service-name={expectation.listener_service}',
                    '-o',
                    'json',
                ],
            }
        )
    return commands


def assert_commands_are_read_only(commands: Mapping[str, Sequence[str]]) -> None:
    for name, command in commands.items():
        rendered = ' '.join(command)
        allowed = (
            rendered.startswith('gcloud run services describe ')
            or rendered.startswith('gcloud run revisions describe ')
            or rendered.startswith('kubectl -n ')
        )
        is_query = rendered.startswith('gcloud run ') or ' get ' in f' {rendered} '
        if not allowed or not is_query:
            raise ValueError(f'{name} is not a read-only acceptance command: {rendered}')
        if any(term in f' {rendered} ' for term in (' apply ', ' delete ', ' patch ', ' create ', ' update ')):
            raise ValueError(f'{name} contains a mutating command: {rendered}')


def collect_documents(commands: Mapping[str, Sequence[str]]) -> dict[str, Mapping[str, Any]]:
    documents: dict[str, Mapping[str, Any]] = {}
    for name, command in commands.items():
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=QUERY_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'{name} query timed out after {QUERY_TIMEOUT_SECONDS}s') from None
        except OSError:
            raise RuntimeError(f'{name} query could not start') from None
        if completed.returncode != 0:
            raise RuntimeError(f'{name} query failed: exit status {completed.returncode}')
        try:
            parsed = json.loads(completed.stdout)
        except json.JSONDecodeError:
            raise RuntimeError(f'{name} did not return JSON') from None
        if not isinstance(parsed, Mapping):
            raise RuntimeError(f'{name} returned a non-object JSON document')
        documents[name] = parsed
    return documents


def evaluate(
    expectation: DeploymentExpectation,
    documents: Mapping[str, Mapping[str, Any]],
    *,
    require_serving_traffic: bool = True,
    include_listener: bool = True,
    verify_backfill_zero_traffic: bool = False,
    expected_serving_percent: int = 100,
) -> list[str]:
    errors: list[str] = []
    for service, expected_revision in expectation.revisions.items():
        document = documents.get(f'cloud_run/{service}')
        if document is None:
            errors.append(f'cloud_run/{service}: result missing')
        else:
            errors.extend(
                evaluate_cloud_run_service(
                    service,
                    expected_revision,
                    expectation.image_for(service),
                    document,
                    expected_environment=expectation.environment,
                    require_serving_traffic=require_serving_traffic,
                    expected_serving_percent=expected_serving_percent,
                    expected_revision_document=documents.get(f'cloud_run_revision/{service}'),
                    require_resolved_candidate_traffic=verify_backfill_zero_traffic
                    and service == 'backend-sync-backfill',
                )
            )
    if include_listener:
        for key, evaluator in (
            ('gke/deployment', evaluate_listener_deployment),
            ('gke/service', evaluate_listener_service),
            ('gke/endpointslices', evaluate_listener_endpoints),
        ):
            document = documents.get(key)
            if document is None:
                errors.append(f'{key}: result missing')
            else:
                errors.extend(evaluator(expectation, document))
    return errors


def _latest_ready_error(service: str, expected_revision: str) -> str:
    return f'cloud_run/{service}: latest ready revision is not {expected_revision}'


def evaluate_backfill_candidate_env(
    revision: Mapping[str, Any], expected_revision: str, binding_sha256: str
) -> list[str]:
    service = 'backend-sync-backfill'
    metadata = _mapping(revision.get('metadata'))
    labels = _mapping(metadata.get('labels'))
    if metadata.get('name') != expected_revision or labels.get('serving.knative.dev/service') != service:
        return [f'cloud_run/{service}: candidate revision identity mismatch']

    containers = _list(_mapping(revision.get('spec')).get('containers'))
    # The GMP attachment names the backfill ingress backend-1.
    ingress = [_mapping(container) for container in containers if _mapping(container).get('name') == 'backend-1']
    if len(ingress) != 1:
        return [f'cloud_run/{service}: candidate ingress container missing or ambiguous']
    env = _list(ingress[0].get('env'))
    errors = []
    for name, expected_value in (
        ('SYNC_TASKS_HANDLER_URL', binding_sha256),
        ('SYNC_TASKS_OIDC_AUDIENCE', binding_sha256),
        ('SYNC_TASKS_QUEUE', 'sync-backfill-fresh'),
        ('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false'),
        ('BATCH_PROJECTION_OUTBOX', 'false'),
    ):
        entries = [_mapping(entry) for entry in env if _mapping(entry).get('name') == name]
        if len(entries) != 1 or 'valueFrom' in entries[0] or not isinstance(entries[0].get('value'), str):
            errors.append(f'cloud_run/{service}: {name} must be present as a single literal')
            continue
        value = entries[0]['value']
        if name in ('SYNC_TASKS_HANDLER_URL', 'SYNC_TASKS_OIDC_AUDIENCE'):
            value = hashlib.sha256(value.encode('utf-8')).hexdigest()
        if value != expected_value:
            errors.append(f'cloud_run/{service}: {name} differs from the approved backfill value')
    return errors


def _candidate_traffic_percent(traffic: Any, expected_revision: str, latest_ready: Any) -> int:
    if not isinstance(traffic, list) or not traffic:
        raise ValueError('traffic status is unavailable')

    total = 0
    candidate_percent = 0
    for entry in traffic:
        target = _mapping(entry)
        latest = target.get('latestRevision', False)
        if latest is True:
            if 'revisionName' in target:
                raise ValueError('traffic target is ambiguous')
            revision = latest_ready
        else:
            revision = target.get('revisionName')
        percent = target.get('percent')
        # Cloud Run can omit or serialize zero as null for tag-only targets.
        if percent is None and isinstance(target.get('tag'), str) and target['tag']:
            percent = 0
        if (
            not isinstance(revision, str)
            or not revision
            or any(character.isspace() for character in revision)
            or type(latest) is not bool
            or type(percent) is not int
            or not 0 <= percent <= 100
        ):
            raise ValueError('traffic target is ambiguous')
        total += percent
        if revision == expected_revision:
            candidate_percent += percent
    if total != 100:
        raise ValueError('traffic allocation is incomplete')
    return candidate_percent


def evaluate_candidate_zero_traffic(
    service: str, expected_revision: str, status: Mapping[str, Any], spec: Mapping[str, Any] | None = None
) -> list[str]:
    latest_ready = status.get('latestReadyRevisionName')
    try:
        observed_percent = _candidate_traffic_percent(status.get('traffic'), expected_revision, latest_ready)
    except ValueError as exc:
        return [f'cloud_run/{service}: serving {exc}']

    errors = []
    if observed_percent > 0:
        errors.append(f'cloud_run/{service}: expected revision carries traffic before promotion')
    if spec is not None and 'traffic' in spec:
        try:
            desired_percent = _candidate_traffic_percent(spec['traffic'], expected_revision, latest_ready)
        except ValueError as exc:
            errors.append(f'cloud_run/{service}: configured {exc}')
        else:
            if desired_percent != observed_percent:
                errors.append(f'cloud_run/{service}: configured and serving candidate traffic disagree')
    return errors


def evaluate_cloud_run_service(
    service: str,
    expected_revision: str,
    expected_image: str,
    document: Mapping[str, Any],
    *,
    expected_environment: str,
    require_serving_traffic: bool = True,
    expected_revision_document: Mapping[str, Any] | None = None,
    require_resolved_candidate_traffic: bool = False,
    expected_serving_percent: int = 100,
) -> list[str]:
    status = _mapping(document.get('status'))
    spec = _mapping(document.get('spec'))
    template_spec = _mapping(_mapping(spec.get('template')).get('spec'))
    containers = _list(template_spec.get('containers'))
    image = _mapping(containers[0]).get('image') if containers else None
    traffic = _list(status.get('traffic'))
    expected_traffic = [entry for entry in traffic if _mapping(entry).get('revisionName') == expected_revision]
    errors: list[str] = []
    if status.get('latestCreatedRevisionName') != expected_revision:
        errors.append(f'cloud_run/{service}: latest created revision is not {expected_revision}')
    if require_serving_traffic:
        if status.get('latestReadyRevisionName') != expected_revision:
            errors.append(_latest_ready_error(service, expected_revision))
            # A promotion that already shifted traffic can leave the
            # service-level latestReadyRevisionName aggregate on the previous
            # revision for minutes while the expected revision itself is Ready.
            # The revision's own Ready condition is the witness that gates the
            # bounded poll in main(); a pointer mismatch on a not-Ready
            # revision stays an immediate failure.
            if _revision_ready_status(expected_revision_document) != 'True':
                errors.append(f'cloud_run/{service}: expected revision is not Ready')
    else:
        if _revision_ready_status(expected_revision_document) != 'True':
            errors.append(f'cloud_run/{service}: expected revision is not Ready')
    if image != expected_image:
        errors.append(f'cloud_run/{service}: template image is not {expected_image}')
    if require_serving_traffic:
        try:
            percent = _candidate_traffic_percent(traffic, expected_revision, status.get('latestReadyRevisionName'))
        except ValueError:
            percent = None
        if percent != expected_serving_percent:
            errors.append(
                f'cloud_run/{service}: expected revision does not receive {expected_serving_percent}% traffic'
            )
    if not require_serving_traffic and require_resolved_candidate_traffic:
        errors.extend(evaluate_candidate_zero_traffic(service, expected_revision, status, spec))
    elif not require_serving_traffic:
        for entry in expected_traffic:
            allocation = _effective_candidate_traffic_percent(_mapping(entry).get('percent'))
            if allocation is None:
                errors.append(f'cloud_run/{service}: candidate traffic allocation is ambiguous')
            elif allocation > 0:
                errors.append(f'cloud_run/{service}: expected revision carries traffic before promotion')
    timeout = template_spec.get('timeoutSeconds')
    if not isinstance(timeout, int) or timeout < MIN_CLOUD_RUN_TIMEOUT_SECONDS:
        errors.append(f'cloud_run/{service}: timeoutSeconds must be at least {MIN_CLOUD_RUN_TIMEOUT_SECONDS}')
    if _container_env(containers).get('OMI_ENV_STAGE') != expected_environment:
        errors.append(f'cloud_run/{service}: OMI_ENV_STAGE must be {expected_environment}')
    return errors


def evaluate_listener_deployment(expectation: DeploymentExpectation, document: Mapping[str, Any]) -> list[str]:
    metadata = _mapping(document.get('metadata'))
    spec = _mapping(document.get('spec'))
    status = _mapping(document.get('status'))
    template_spec = _mapping(_mapping(spec.get('template')).get('spec'))
    containers = _list(template_spec.get('containers'))
    image = _mapping(containers[0]).get('image') if containers else None
    desired = spec.get('replicas')
    errors: list[str] = []
    if metadata.get('name') != expectation.listener_deployment:
        errors.append(f'gke/deployment: name is not {expectation.listener_deployment}')
    if image != expectation.image_for(LISTENER_SERVICE):
        errors.append(f'gke/deployment: template image is not {expectation.image_for(LISTENER_SERVICE)}')
    if not template_spec.get('serviceAccountName'):
        errors.append('gke/deployment: service account is missing')
    if not isinstance(desired, int) or desired < 1 or status.get('availableReplicas') != desired:
        errors.append('gke/deployment: desired replicas are not all available')
    if not isinstance(desired, int) or desired < 1 or status.get('updatedReplicas') != desired:
        errors.append('gke/deployment: desired replicas are not all updated')
    if status.get('observedGeneration') != metadata.get('generation'):
        errors.append('gke/deployment: controller has not observed the latest generation')
    if _container_env(containers).get('OMI_ENV_STAGE') != expectation.environment:
        errors.append(f'gke/deployment: OMI_ENV_STAGE must be {expectation.environment}')
    return errors


def evaluate_listener_service(expectation: DeploymentExpectation, document: Mapping[str, Any]) -> list[str]:
    metadata = _mapping(document.get('metadata'))
    spec = _mapping(document.get('spec'))
    ports = _list(spec.get('ports'))
    errors: list[str] = []
    if metadata.get('name') != expectation.listener_service:
        errors.append(f'gke/service: name is not {expectation.listener_service}')
    if spec.get('type') != 'ClusterIP':
        errors.append('gke/service: type must be ClusterIP')
    if not any(_mapping(port).get('port') == 8080 for port in ports):
        errors.append('gke/service: port 8080 is missing')
    if not _mapping(spec.get('selector')):
        errors.append('gke/service: selector is missing')
    return errors


def evaluate_listener_endpoints(expectation: DeploymentExpectation, document: Mapping[str, Any]) -> list[str]:
    for item in _list(document.get('items')):
        labels = _mapping(_mapping(item).get('metadata')).get('labels')
        if _mapping(labels).get('kubernetes.io/service-name') != expectation.listener_service:
            continue
        for endpoint in _list(_mapping(item).get('endpoints')):
            conditions = _mapping(_mapping(endpoint).get('conditions'))
            addresses = _list(_mapping(endpoint).get('addresses'))
            if conditions.get('ready') is True and addresses:
                return []
    return ['gke/endpointslices: no ready endpoint for backend-listen service']


def partition_latest_ready_lag(
    expectation: DeploymentExpectation, errors: Sequence[str]
) -> tuple[list[str], list[str]]:
    """Split serving errors into pointer-lag services and every other error.

    Only an exact latest-ready pointer error counts as lag; mixed results keep
    the other errors so the caller fails immediately instead of polling.
    """
    pointer_errors = {
        _latest_ready_error(service, revision): service for service, revision in expectation.revisions.items()
    }
    lagging: list[str] = []
    others: list[str] = []
    for error in errors:
        service = pointer_errors.get(error)
        if service is None:
            others.append(error)
        else:
            lagging.append(service)
    return lagging, others


@dataclass(frozen=True)
class LatestReadyPoll:
    documents: Mapping[str, Mapping[str, Any]]
    converged: bool
    timed_out: bool
    elapsed_seconds: float


def poll_latest_ready_convergence(
    expectation: DeploymentExpectation,
    documents: Mapping[str, Mapping[str, Any]],
    lagging: Sequence[str],
    *,
    wait_seconds: float,
    interval_seconds: float,
    include_listener: bool = True,
    expected_serving_percent: int = 100,
    collector: Callable[[Mapping[str, Sequence[str]]], dict[str, Mapping[str, Any]]] | None = None,
) -> LatestReadyPoll:
    """Wait a bounded window for lagging latestReadyRevisionName pointers to converge.

    Callers reach this only when the pointer mismatch is the sole serving error,
    so each lagging service's expected revision is already proven Ready (its own
    revision document) and serving 100% of traffic. Each round re-reads just the
    lagging services and re-runs the full serving evaluation: a converged
    pointer passes, and any new non-pointer mismatch aborts the poll
    immediately. When the window expires with pointer-only errors still
    standing, the poll reports ``timed_out`` and the caller fails verification.
    Each query carries its own subprocess timeout, so a stalled gcloud fails
    closed instead of holding the deploy past the window.
    """
    resolve = collector or collect_documents
    poll_commands = build_read_only_commands(expectation, include_listener=False, include_revision_documents=True)
    wanted = {
        name: command
        for name, command in poll_commands.items()
        if name
        in {f'cloud_run/{service}' for service in lagging} | {f'cloud_run_revision/{service}' for service in lagging}
    }
    started = time.monotonic()
    deadline = started + wait_seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return LatestReadyPoll(
                documents, converged=False, timed_out=True, elapsed_seconds=time.monotonic() - started
            )
        time.sleep(min(interval_seconds, remaining))
        documents = {**documents, **resolve(wanted)}
        errors = evaluate(
            expectation, documents, include_listener=include_listener, expected_serving_percent=expected_serving_percent
        )
        lagging_now, others = partition_latest_ready_lag(expectation, errors)
        if not others and not lagging_now:
            return LatestReadyPoll(
                documents, converged=True, timed_out=False, elapsed_seconds=time.monotonic() - started
            )
        if others:
            return LatestReadyPoll(
                documents, converged=False, timed_out=False, elapsed_seconds=time.monotonic() - started
            )


def _latest_ready_timeout_errors(
    expectation: DeploymentExpectation,
    documents: Mapping[str, Mapping[str, Any]],
    *,
    wait_seconds: float,
) -> list[str]:
    errors: list[str] = []
    for service, expected_revision in expectation.revisions.items():
        status = _mapping(_mapping(documents.get(f'cloud_run/{service}')).get('status'))
        observed = status.get('latestReadyRevisionName')
        if observed == expected_revision:
            continue
        errors.append(
            f'cloud_run/{service}: latest ready revision is still {observed!r}, not {expected_revision}, '
            f'after waiting {wait_seconds:g}s; the expected revision is Ready and serves 100% of traffic, '
            'so the service-level latestReadyRevisionName pointer did not converge'
        )
    return errors


def evidence(
    expectation: DeploymentExpectation,
    documents: Mapping[str, Mapping[str, Any]],
    errors: Sequence[str],
    *,
    require_serving_traffic: bool = True,
    include_listener: bool = True,
    latest_ready_poll: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cloud_run: dict[str, dict[str, Any]] = {}
    for service in expectation.revisions:
        document = documents.get(f'cloud_run/{service}', {})
        status = _mapping(document.get('status'))
        template_spec = _mapping(_mapping(_mapping(document.get('spec')).get('template')).get('spec'))
        containers = _list(template_spec.get('containers'))
        cloud_run[service] = {
            'expected_revision': expectation.revisions[service],
            'latest_created_revision': status.get('latestCreatedRevisionName'),
            'latest_ready_revision': status.get('latestReadyRevisionName'),
            'image': _mapping(containers[0]).get('image') if containers else None,
            'timeout_seconds': template_spec.get('timeoutSeconds'),
            'traffic': [
                {'revision': _mapping(entry).get('revisionName'), 'percent': _mapping(entry).get('percent')}
                for entry in _list(status.get('traffic'))
            ],
        }
        revision_document = documents.get(f'cloud_run_revision/{service}')
        if revision_document is not None:
            revision_status = _mapping(_mapping(revision_document).get('status'))
            ready_condition = next(
                (
                    condition
                    for condition in _list(revision_status.get('conditions'))
                    if _mapping(condition).get('type') == 'Ready'
                ),
                {},
            )
            cloud_run[service]['expected_revision_ready'] = {
                'status': _mapping(ready_condition).get('status'),
                'reason': _mapping(ready_condition).get('reason'),
            }
    report = {
        'scope': 'backend deploy (read-only)',
        'release_vector': {
            'schema_version': 1,
            'commit_sha': expectation.commit_sha,
            'deploy_run_id': expectation.deploy_run_id,
            'deploy_run_attempt': expectation.deploy_run_attempt,
            'environment': expectation.environment,
            'immutable_image': expectation.image,
            'cloud_run_revisions': dict(expectation.revisions),
            'require_serving_traffic': require_serving_traffic,
        },
        'cloud_run': cloud_run,
        'result': 'pass' if not errors else 'fail',
        'errors': list(errors),
    }
    if expectation.service_images:
        # Only a role-image opt-in records per-service refs; the default vector is unchanged.
        report['release_vector']['service_images'] = dict(expectation.service_images)
    if latest_ready_poll is not None:
        report['latest_ready_lag_poll'] = dict(latest_ready_poll)
    if include_listener:
        deployment = documents.get('gke/deployment', {})
        deployment_spec = _mapping(deployment.get('spec'))
        deployment_status = _mapping(deployment.get('status'))
        template_spec = _mapping(_mapping(deployment_spec.get('template')).get('spec'))
        containers = _list(template_spec.get('containers'))
        report['release_vector']['backend_listen'] = {
            'deployment': expectation.listener_deployment,
            'image': expectation.image_for(LISTENER_SERVICE),
        }
        report['gke_listener'] = {
            'deployment': expectation.listener_deployment,
            'image': _mapping(containers[0]).get('image') if containers else None,
            'service_account': template_spec.get('serviceAccountName'),
            'desired_replicas': deployment_spec.get('replicas'),
            'available_replicas': deployment_status.get('availableReplicas'),
            'updated_replicas': deployment_status.get('updatedReplicas'),
        }
    else:
        report['release_vector']['backend_listen_required'] = False
    return report


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _revision_ready_status(revision_document: Mapping[str, Any] | None) -> Any:
    revision_status = _mapping(_mapping(revision_document).get('status'))
    ready_condition = next(
        (
            condition
            for condition in _list(revision_status.get('conditions'))
            if _mapping(condition).get('type') == 'Ready'
        ),
        None,
    )
    return _mapping(ready_condition).get('status')


def _container_env(containers: Sequence[Any]) -> dict[str, str]:
    if not containers:
        return {}
    return {
        str(_mapping(entry).get('name')): str(_mapping(entry).get('value'))
        for entry in _list(_mapping(containers[0]).get('env'))
        if _mapping(entry).get('name') and 'value' in _mapping(entry)
    }


def _effective_candidate_traffic_percent(percent: Any) -> float | None:
    """Effective default-domain allocation for a candidate traffic target.

    Cloud Run omits ``percent`` (serialized as ``null``) on a tagged, no-allocation
    candidate revision, which carries 0% of serving traffic until promotion. A real
    non-negative numeric percent is its allocation; any other shape (bool, string,
    negative) is ambiguous and must not be trusted as zero, so it returns ``None``
    for the caller to reject. Only ``revisionName``-pinned targets reach this path;
    ``latestRevision`` remainder targets never match the candidate name.
    """
    if percent is None:
        return 0.0
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or percent < 0:
        return None
    return float(percent)


def preflight_listen_slot_a() -> None:
    from scripts.listen_canary_routes import INCUMBENT, PROJECT, URL_MAP, active_backend

    route = collect_documents(
        {
            'Listen URL map': [
                'gcloud',
                'compute',
                'url-maps',
                'describe',
                URL_MAP,
                '--global',
                f'--project={PROJECT}',
                '--format=json',
            ],
        }
    )['Listen URL map']
    try:
        active = active_backend(route, allow_listend=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('production all-targets deploy requires a stable, reviewed Listen route') from exc
    if active != INCUMBENT:
        raise ValueError('production all-targets deploy writes Listen slot A while slot B is serving')


def main() -> int:
    if sys.argv[1:] == ['--preflight-listen-slot-a']:
        try:
            preflight_listen_slot_a()
        except (RuntimeError, ValueError) as exc:
            print(f'ERROR: {exc}', file=sys.stderr)
            return 1
        return 0

    parser = argparse.ArgumentParser(
        description=__doc__, epilog='Use --preflight-listen-slot-a alone before a production all-targets deploy.'
    )
    parser.add_argument('--commit-sha', required=True)
    parser.add_argument(
        '--short-sha',
        help=(
            'exact abbreviated SHA the deploy workflow used to tag the image and '
            'revision suffix; must be a prefix of --commit-sha. Matches the workflow '
            'git rev-parse --short=7 HEAD, which Git may extend past seven characters.'
        ),
    )
    parser.add_argument('--deploy-run-id', required=True)
    parser.add_argument('--deploy-run-attempt', required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--region', default='us-central1')
    parser.add_argument('--environment', choices=('dev', 'prod'), required=True)
    parser.add_argument(
        '--expected-image',
        help='immutable image reference recorded by a release-ring deployment',
    )
    parser.add_argument(
        '--service-image',
        action='append',
        default=[],
        metavar='SERVICE=REF',
        help='digest a deploy moved SERVICE onto (deploy-backend-stack service_images); repeatable',
    )
    parser.add_argument(
        '--candidate',
        action='store_true',
        help='verify a ready no-traffic candidate release vector before promotion',
    )
    parser.add_argument(
        '--cloud-run-only',
        action='store_true',
        help='verify only Cloud Run; candidate mode accepts no traffic and serving mode requires 100%% traffic',
    )
    parser.add_argument(
        '--latest-ready-wait-seconds',
        type=float,
        default=DEFAULT_LATEST_READY_WAIT_SECONDS,
        help=(
            'serving mode: seconds to wait for a lagging service-level latestReadyRevisionName '
            'pointer to converge when the expected revision is Ready and serves 100%% of traffic; '
            '0 disables the wait'
        ),
    )
    parser.add_argument(
        '--latest-ready-poll-interval-seconds',
        type=float,
        default=DEFAULT_LATEST_READY_POLL_INTERVAL_SECONDS,
        help='serving mode: seconds between latestReadyRevisionName convergence polls',
    )
    parser.add_argument('--expected-serving-percent', type=int, choices=range(1, 101), default=100)
    parser.add_argument('--evidence-path', type=Path)
    parser.add_argument('--integration-only', action='store_true')
    parser.add_argument('--cloud-run-service', choices=('all', *SELECTABLE), default='all')
    parser.add_argument(
        '--backfill-binding-sha256', help='approved handler URL and OIDC audience hash for prod backfill'
    )
    args = parser.parse_args()
    try:
        if args.expected_serving_percent != 100 and (
            args.candidate or args.integration_only or args.environment != 'prod' or args.cloud_run_service == 'all'
        ):
            raise ValueError('a serving share requires a named production promotion')
        if args.cloud_run_service != 'all' and not args.cloud_run_only:
            raise ValueError('selected-service vector requires Cloud Run-only mode')
        if args.integration_only and (not args.cloud_run_only or args.environment != 'prod'):
            raise ValueError('integration-only vector requires production Cloud Run-only mode')
        if args.integration_only and any(not item.startswith('backend-integration=') for item in args.service_image):
            raise ValueError('integration-only vector contains an unrelated image override')
        if args.latest_ready_wait_seconds < 0:
            raise ValueError('latest-ready wait must not be negative')
        if args.latest_ready_poll_interval_seconds <= 0:
            raise ValueError('latest-ready poll interval must be positive')
        expectation = build_expectation(
            commit_sha=args.commit_sha,
            short_sha=args.short_sha,
            deploy_run_id=args.deploy_run_id,
            deploy_run_attempt=args.deploy_run_attempt,
            project=args.project,
            region=args.region,
            environment=args.environment,
            expected_image=args.expected_image,
            service_images=dict(item.split('=', 1) for item in args.service_image),
            integration_only=args.integration_only,
            cloud_run_service=args.cloud_run_service,
        )
        if args.backfill_binding_sha256 is not None and (
            not args.candidate
            or args.environment != 'prod'
            or 'backend-sync-backfill' not in expectation.revisions
            or not re.fullmatch(r'[0-9a-f]{64}', args.backfill_binding_sha256)
        ):
            raise ValueError('backfill binding hash requires a production backfill candidate and a SHA-256 hex digest')
        commands = build_read_only_commands(
            expectation,
            include_listener=not args.cloud_run_only,
            include_revision_documents=True,
        )
        assert_commands_are_read_only(commands)
        documents = collect_documents(commands)
        require_serving_traffic = not args.candidate
        include_listener = not args.cloud_run_only
        errors = evaluate(
            expectation,
            documents,
            require_serving_traffic=require_serving_traffic,
            include_listener=include_listener,
            verify_backfill_zero_traffic=args.backfill_binding_sha256 is not None,
            expected_serving_percent=args.expected_serving_percent,
        )
        if args.backfill_binding_sha256 is not None:
            errors.extend(
                evaluate_backfill_candidate_env(
                    documents.get('cloud_run_revision/backend-sync-backfill', {}),
                    expectation.revisions['backend-sync-backfill'],
                    args.backfill_binding_sha256,
                )
            )
        latest_ready_poll: dict[str, Any] | None = None
        if require_serving_traffic and errors and args.latest_ready_wait_seconds > 0:
            lagging, others = partition_latest_ready_lag(expectation, errors)
            if lagging and not others:
                poll = poll_latest_ready_convergence(
                    expectation,
                    documents,
                    lagging,
                    wait_seconds=args.latest_ready_wait_seconds,
                    interval_seconds=args.latest_ready_poll_interval_seconds,
                    include_listener=include_listener,
                    expected_serving_percent=args.expected_serving_percent,
                )
                documents = poll.documents
                errors = evaluate(
                    expectation,
                    documents,
                    require_serving_traffic=True,
                    include_listener=include_listener,
                    expected_serving_percent=args.expected_serving_percent,
                )
                latest_ready_poll = {
                    'services': sorted(lagging),
                    'wait_seconds': args.latest_ready_wait_seconds,
                    'poll_interval_seconds': args.latest_ready_poll_interval_seconds,
                    'converged': poll.converged,
                    'timed_out': poll.timed_out,
                    'elapsed_seconds': round(poll.elapsed_seconds, 3),
                }
                if poll.timed_out:
                    errors.extend(
                        _latest_ready_timeout_errors(
                            expectation, documents, wait_seconds=args.latest_ready_wait_seconds
                        )
                    )
    except (RuntimeError, ValueError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1
    rendered = json.dumps(
        evidence(
            expectation,
            documents,
            errors,
            require_serving_traffic=not args.candidate,
            include_listener=not args.cloud_run_only,
            latest_ready_poll=latest_ready_poll,
        ),
        indent=2,
        sort_keys=True,
    )
    print(rendered)
    if args.evidence_path:
        args.evidence_path.parent.mkdir(parents=True, exist_ok=True)
        args.evidence_path.write_text(f'{rendered}\n', encoding='utf-8')
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
