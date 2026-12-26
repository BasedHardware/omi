# LIFECYCLE: permanent
"""Fail-closed evidence gate for production raises. Uses the writer's credentials only.

No credential loading, fleet bus access, or production IO at import time. The CLI
is an operator diagnostic; writers call preflight in-process at the write boundary.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

import yaml

ROOT = Path(__file__).resolve().parents[3]
METRIC = re.compile(r'\bomi_[a-z0-9_]+\b')
# One Prometheus staleness window: a sample older than this cannot testify that a
# target is up now.
SCRAPE_STALE_SECONDS = 300
SHA = re.compile(r'[0-9a-f]{7,40}')
# OCI-built images are the norm for GKE roles; a Docker-only Accept list makes
# every one of them read as HTTP 404 MANIFEST_UNKNOWN (`transport_failed`).
IMAGE_ACCEPT = ', '.join(
    (
        'application/vnd.docker.distribution.manifest.v2+json',
        'application/vnd.docker.distribution.manifest.list.v2+json',
        'application/vnd.oci.image.manifest.v1+json',
        'application/vnd.oci.image.index.v1+json',
    )
)
RAMP_NAMES = frozenset(
    {
        'batch-pipeline',
        'first-summary',
        'batch-live-stt-retire',
        'legacy-sync',
        'batch-vendor-routing',
        'new-owner-cell1',
        'go-finalization',
        'go-finalization-bucket-percent',
        'go-batch-bucket-percent',
    }
)


# Import reachability overestimates which services evaluate a given key.
# A key may name runtimes that
# provably never evaluate it and whose serving builds handle everything it writes.
# Each exclusion needs reviewed call-path evidence and is bound to the reviewed set
# of reading files: a reader added or removed voids it, restoring the full roster
# until it is re-reviewed. Runtimes not listed stay in the roster; an exclusion
# naming a runtime the roster no longer has fails closed. Delete an entry once the
# key is default-on or every excluded runtime is current.
ROSTER_EXCLUSIONS: dict[str, dict[str, Any]] = {
    # Readers: record_language.speech_windows_only (admission drain) and
    # QuarantineRecovery, both run only by the batch serving loop
    # (utils/batch_pipeline/serving.py), enabled only on backend-integration.
    # The floor writes outcome no_recoverable_speech, which every excluded build
    # already handles; its floor fields are read only by
    # database/batch_pipeline_quarantine_recovery.py on that loop (SCA-6889).
    'speech_first_lid': {
        'readers': frozenset(
            {
                'backend/config/batch_language_recovery.py',
                'backend/config/reliability_experiments.py',
                'backend/utils/batch_pipeline/quarantine_recovery.py',
                'backend/utils/batch_pipeline/record_language.py',
                'backend/utils/batch_pipeline/recovery_disposition.py',
            }
        ),
        'runtimes': {
            'llm-gateway': (
                'uvicorn llm_gateway.main:app mounts gateway routers only; '
                'serving and recovery are outside its import closure'
            ),
            'pusher': (
                'pusher.main mounts routers.pusher only; a floor close projects '
                'transcript_segments [], so final_pass_batch never loads it'
            ),
            'record-seal-worker': (
                'record_seal_worker -> record_seal_repair_job repair_one seals before admission; '
                'never admits or recovers'
            ),
            'messaging-maintenance': (
                'python -m utils.messaging.maintenance; serving and recovery are outside its import closure'
            ),
        },
    },
}


def runtime_readers(reading_sites: list[str]) -> frozenset[str]:
    """The reading files runtime_roster maps (runtime .py, not tests or rollout tooling)."""
    return frozenset(
        site
        for site in reading_sites
        if site.endswith('.py') and not site.removeprefix('backend/').startswith(('tests/', 'scripts/rollout/'))
    )


def narrow_roster(key: str, roster: list[dict], reading_sites: list[str]) -> list[dict]:
    """Drop the key's reviewed non-evaluating runtimes.

    A changed reader set voids the exclusion (full roster); a stale runtime name fails closed.
    """
    exclusion = ROSTER_EXCLUSIONS.get(key)
    if not exclusion:
        return roster
    excluded = exclusion['runtimes']
    if runtime_readers(reading_sites) != exclusion['readers']:
        print(f'RAMP_PREFLIGHT NOTE roster_exclusion_void key={key} reason=readers_changed')
        return roster
    stale = sorted(set(excluded) - {runtime['name'] for runtime in roster})
    if stale:
        raise Unread('roster_exclusion', 'stale:' + ','.join(stale))
    for name in sorted(excluded):
        print(f'RAMP_PREFLIGHT NOTE roster_excluded key={key} runtime={name}')
    return [runtime for runtime in roster if runtime['name'] not in excluded]


# The introducing-commit search must find the reader change, not the gate's own
# files: a key name in the gate, its tests, its docs or the pipeline-lab harness would make a later gate
# commit the "reader" and refuse every runtime that does not serve it yet.
GATE_SEARCH_EXCLUDES = (
    ':(exclude)backend/scripts/rollout',
    ':(exclude)backend/tests',
    ':(exclude)backend/docs',
    ':(exclude)backend/testing/pipeline_lab',
)


class Unread(RuntimeError):
    def __init__(self, what: str, reason: str):
        self.what, self.reason = what, reason


def run(argv: list[str], *, timeout: float = 60) -> subprocess.CompletedProcess:
    """Single subprocess seam; never print subprocess stderr (may contain credentials)."""
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)


def read_json(request: urllib.request.Request, *, timeout: float = 60) -> dict:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def runtime_roster(
    reading_sites: list[str], inventory: dict, *, legacy: bool = False, image_paths: bool = False
) -> list[dict]:
    """Map flag readers (or a merge's image inputs) to installed consumers.

    Flow loads just this function and image_family from the merge. Keep the
    matcher pure and self-contained, including support for older inventories.
    """
    services = dict(inventory['services'])
    parent = 'batch-pipeline-worker'
    child = 'record-seal-worker'
    scoped = 'derived_services' in inventory or any(
        'source_paths' in spec or 'deploy_policy' in spec for spec in services.values()
    )
    if scoped and (parent not in services or child in services or set(inventory['derived_services']) != {child}):
        raise ValueError('missing or ambiguous record-seal owner')
    if parent in services and child not in services:
        seal = dict(services[parent])
        seal.pop('deployed_as', None)
        if scoped:
            derived = inventory['derived_services'][child]
            if (
                set(derived) != {'parent', 'deploy_policy', 'installed', 'source_paths'}
                or derived['parent'] != parent
                or derived['deploy_policy'] != seal['deploy_policy']
            ):
                raise ValueError('invalid record-seal parent')
            seal.update(derived)
        services[child] = seal

    if scoped and not legacy:
        readers = set()
        for name, spec in services.items():
            prefixes = spec['source_paths']
            if (
                not isinstance(prefixes, list)
                or not prefixes
                or any(not isinstance(p, str) or {'', '.', '..'}.intersection(p.split('/')) for p in prefixes)
                or not isinstance(spec.get('installed', True), bool)
                or not spec['deploy_policy']
                or spec['deploy_policy'] != spec['current_image']
            ):
                raise ValueError(f'invalid runtime scope for {name}')
        for site in reading_sites:
            if site.startswith(('backend/tests/', 'backend/scripts/rollout/')):
                continue
            if not image_paths and not site.endswith('.py'):
                continue
            matches = {
                name
                for name, spec in services.items()
                if any(site == p or site.startswith(p + '/') for p in spec['source_paths'])
            }
            # Only exact, reviewed tooling paths may skip fallback. A new import
            # of one still wins because the closure check requires a positive match.
            if not matches and site in inventory.get('non_runtime_files', []):
                continue
            # An unknown input (including a deletion no longer in the closure)
            # cannot establish that any sibling is unaffected.
            if not matches and site.startswith('backend/'):
                families = {
                    image['name']
                    for image in inventory.get('images', [])
                    if image.get('source_root') and site.startswith(image['source_root'] + '/')
                }
                matches = {
                    name for name, spec in services.items() if {spec.get('image'), spec['current_image']} & families
                } or set(services)
            readers.update(matches)
        return [
            {'name': name, **spec}
            for name, spec in sorted(services.items())
            if name in readers
            and spec.get('installed', True)
            and 'No pilot is installed' not in spec.get('image_built_elsewhere', '')
        ]

    families: set[str] = set()
    for site in reading_sites:
        path = site.removeprefix('backend/')
        if not path.endswith('.py') or path.startswith(('tests/', 'scripts/rollout/')):
            continue
        if path.startswith('diarizer/'):
            families.add('batch-pipeline-worker')
        else:
            families.add('backend')
            if path.startswith(('config/', 'database/', 'models/', 'utils/')):
                families.update(('pusher', 'batch-pipeline-worker'))
            elif path.startswith(('routers/', 'services/', 'pusher/', 'testing/parity_pack_v0/')):
                families.add('pusher')
            elif path.startswith('scripts/record_seal') or path == 'omi_logging.py':
                families.add('batch-pipeline-worker')
    return [
        {'name': name, **spec}
        for name, spec in sorted(services.items())
        if image_family(spec.get('current_image')) in families
        and 'No pilot is installed' not in spec.get('image_built_elsewhere', '')
        and spec.get('installed', True)
    ]


def image_family(image: str | None) -> str | None:
    # Include role-image migrations; moving one service to its admitted role
    # image must never silently remove it from the containment roster.
    if image in {
        'backend',
        'backend-api',
        'backend-workers',
        'backend-realtime',
        'backend-gateway',
    }:
        return 'backend'
    if image in {'pusher', 'backend-pusher'}:
        return 'pusher'
    return image


def serving_arms(service: dict) -> list[dict]:
    """Every arm that serves traffic, not only a single 100% revision.

    R-20261129-01 lets a deployer hold a split between two revisions (90/10 today),
    and a routing flag applies to both, so every arm has to be proved. A traffic
    entry with no revision name, or no traffic at all, is unreadable: the caller
    refuses rather than proving a subset.
    """
    traffic = [t for t in service.get('status', {}).get('traffic', []) if t.get('percent')]
    if not traffic or any(not t.get('revisionName') for t in traffic):
        return []
    return [{'revision': t['revisionName'], 'percent': t['percent']} for t in traffic]


class MixedWrite(ValueError):
    def __init__(self):
        super().__init__('RAMP_PREFLIGHT REFUSE mixed_write: run the narrowing change alone first, then the raise')


def _can_expose(rule: dict) -> bool:
    return rule.get('active') is True and (
        float(rule.get('rollout_percentage') or 0) > 0 or bool(rule.get('allow_uids'))
    )


def widens_exposure(current: dict | None, change: dict | None) -> bool:
    """Classify a flag rule or _ramp patch before any liveness IO. Reject mixed writes.

    Omitted fields are unchanged. Deleting an Omi rule returns control to
    PostHog and can widen exposure unless it is active at 100% with no denied
    UIDs or platform restrictions. A new rule starts inactive at zero percent with empty allow/deny sets.
    """
    before = current or {}
    if change is None:
        return not (
            before.get('active') is True
            and before.get('rollout_percentage') == 100
            and not before.get('deny_uids')
            and not before.get('platforms')
        )
    pairs = [
        (float((before.get('percents') or {}).get(name, 0)), float(percent))
        for name, percent in (change.get('percents') or {}).items()
    ]
    if 'rollout_percentage' in change:
        pairs.append((float(before.get('rollout_percentage') or 0), float(change['rollout_percentage'] or 0)))
    if 'active' in change:
        pairs.append((float(before.get('active') is True), float(change['active'] is True)))
    widening = any(new > old for old, new in pairs)
    narrowing = any(new < old for old, new in pairs)
    for field, additions_widen in (('allow_uids', True), ('deny_uids', False)):
        old = set(before.get(field) or ())
        new = set(change.get(field) or ()) if field in change else old
        added, removed = bool(new - old), bool(old - new)
        widening |= added if additions_widen else removed
        narrowing |= removed if additions_widen else added
    if 'platforms' in change:
        old_platforms = set(before.get('platforms') or ())
        new_platforms = set(change['platforms'] or ())
        # Empty admits every header, including missing and unknown values.
        widening |= bool(old_platforms and (not new_platforms or new_platforms - old_platforms)) and _can_expose(
            {**before, **change}
        )
        narrowing |= bool(new_platforms and (not old_platforms or old_platforms - new_platforms)) and _can_expose(
            before
        )
    if widening and narrowing:
        raise MixedWrite()
    return widening


def override_reason(reason: str, accept: str | None) -> str:
    if accept is None:
        return reason
    if len(accept.strip()) < 15 or any(ord(c) < 32 for c in accept):
        raise ValueError('--accept-not-live requires at least 15 characters and no control characters')
    return reason + ' accept_not_live:' + accept


class Prover:
    def __init__(
        self, repo: Path, ref: str, project: str, region: str, deadline_min: float, runner: Callable, fetch: Callable
    ):
        self.repo, self.ref, self.project, self.region = repo, ref, project, region
        self.deadline = time.monotonic() + deadline_min * 60
        self.runner, self.fetch = runner, fetch
        self.access_token: str | None = None
        self.image_commits: dict[str, str | None] = {}

    def timeout(self) -> float:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Unread('deadline', 'deadline_exceeded')
        return min(60, left)

    def command(self, argv: list[str], *, empty_ok: bool = False) -> str:
        try:
            result = self.runner(argv, timeout=self.timeout())
        except subprocess.TimeoutExpired:
            # A slow read is not a failing read: naming it `command_failed` made a
            # cold pickaxe look like a broken Git repository.
            raise Unread(argv[0], 'timeout') from None
        except (OSError, subprocess.SubprocessError):
            raise Unread(argv[0], 'command_failed') from None
        if result.returncode and not (empty_ok and result.returncode == 1):
            raise Unread(argv[0], 'command_failed')
        return result.stdout.strip()

    def git(self, *args: str, empty_ok: bool = False) -> str:
        return self.command(['git', '-C', str(self.repo), *args], empty_ok=empty_ok)

    def ancestor(self, older: str, newer: str) -> bool:
        try:
            result = self.runner(
                ['git', '-C', str(self.repo), 'merge-base', '--is-ancestor', older, newer], timeout=self.timeout()
            )
        except subprocess.TimeoutExpired:
            raise Unread('git', 'timeout') from None
        except (OSError, subprocess.SubprocessError):
            raise Unread('git', 'ancestry_failed') from None
        if result.returncode not in (0, 1):
            raise Unread('git', 'ancestry_failed')
        return result.returncode == 0

    def source(self, path: str) -> Any:
        return yaml.safe_load(self.git('show', f'{self.ref}:{path}'))

    def json_command(self, argv: list[str]) -> dict:
        return json.loads(self.command(argv))

    def token(self) -> str:
        if self.access_token is None:
            self.access_token = self.command(['gcloud', 'auth', 'print-access-token'])
        if not self.access_token:
            raise Unread('credentials', 'token_empty')
        return self.access_token

    def request(self, url: str, *, registry: bool = False) -> dict:
        auth = 'Bearer ' + self.token()
        accept = 'application/json'
        if registry:
            auth = 'Basic ' + base64.b64encode(('oauth2accesstoken:' + self.token()).encode()).decode()
            accept = IMAGE_ACCEPT
        request = urllib.request.Request(url, headers={'Authorization': auth, 'Accept': accept})
        try:
            return self.fetch(request, timeout=self.timeout())
        except urllib.error.HTTPError as error:
            # A registry refusal (wrong path, missing manifest, no pull right) is
            # evidence the read did not answer, not a network fault; keep the code.
            raise Unread('image' if registry else 'prometheus', f'http_{error.code}') from None
        except (OSError, ValueError, http.client.HTTPException):
            raise Unread('image' if registry else 'prometheus', 'transport_failed') from None

    def commit(self, value: str | None) -> str | None:
        if not value or not SHA.fullmatch(value):
            return None
        result = self.runner(
            ['git', '-C', str(self.repo), 'rev-parse', '--verify', value + '^{commit}'], timeout=self.timeout()
        )
        return result.stdout.strip() if result.returncode == 0 else None

    def image_commit(self, image: str) -> str | None:
        if image in self.image_commits:
            return self.image_commits[image]
        if '@sha256:' not in image:
            tag = image.rsplit(':', 1)[-1]
            return self.commit(tag)
        # GCR/Artifact Registry Docker config holds omi.release.tree; gcloud's
        # image_summary does not expose Docker labels. Read manifest+config using
        # the very same operator access token, with no docker credential loader.
        host, _, path = image.partition('/')
        repository, _, digest = path.partition('@')
        if not (host == 'gcr.io' or host.endswith('.gcr.io') or host.endswith('-docker.pkg.dev')):
            return None
        manifest = self.request(f'https://{host}/v2/{repository}/manifests/{digest}', registry=True)
        index = manifest if 'manifests' in manifest else None
        selected = None
        if index is not None:
            candidates = [
                m
                for m in manifest['manifests']
                if m.get('platform', {}).get('os') == 'linux' and m.get('platform', {}).get('architecture') == 'amd64'
            ]
            if len(candidates) != 1:
                return None
            selected = candidates[0]['digest']
            manifest = self.request(f'https://{host}/v2/{repository}/manifests/{selected}', registry=True)
        config_digest = manifest.get('config', {}).get('digest')
        if not config_digest:
            return None
        config = self.request(f'https://{host}/v2/{repository}/blobs/{config_digest}', registry=True)
        labels = config.get('config', {}).get('Labels') or {}
        sha = self.commit(labels.get('omi.release.sha') or labels.get('org.opencontainers.image.revision'))
        if sha is None:
            tree = labels.get('omi.release.tree')
            if tree and re.fullmatch(r'[0-9a-f]{40}', tree):
                witnesses = [
                    line.split()[0]
                    for line in self.git('log', '--format=%H %T', self.ref).splitlines()
                    if line.split()[1] == tree
                ]
                sha = witnesses[-1] if witnesses else None
        if sha is None:
            sha = self.attested_commit(index, selected, host, repository)
        self.image_commits[image] = sha
        return sha

    def attested_commit(self, index: dict | None, selected: str | None, host: str, repository: str) -> str | None:
        """Source revision from the image's own build provenance.

        Promoted GKE images are re-tagged digests with no `omi.release.*` labels,
        so labels cannot bind them. Buildx attaches an in-toto SLSA statement to
        the index that names the commit it built. A multi-arch index carries one
        attestation per platform, each annotated with the manifest digest it
        describes, so the statement must be the one for the selected manifest:
        a sibling platform's provenance is not evidence about this image, and an
        unattributed or mismatched statement stays unbound.
        """
        if not selected:
            return None
        for entry in (index or {}).get('manifests', []):
            annotations = entry.get('annotations') or {}
            if annotations.get('vnd.docker.reference.type') != 'attestation-manifest':
                continue
            if annotations.get('vnd.docker.reference.digest') != selected:
                continue
            attestation = self.request(f'https://{host}/v2/{repository}/manifests/{entry["digest"]}', registry=True)
            for layer in attestation.get('layers', []):
                if layer.get('mediaType') != 'application/vnd.in-toto+json':
                    continue
                statement = self.request(f'https://{host}/v2/{repository}/blobs/{layer["digest"]}', registry=True)
                subjects = [(subject.get('digest') or {}).get('sha256') for subject in statement.get('subject') or ()]
                if selected.split(':', 1)[-1] not in subjects:
                    continue
                vcs = (statement.get('predicate') or {}).get('runDetails', {}).get('metadata', {}).get(
                    'buildkit_metadata', {}
                ).get('vcs') or {}
                revision = vcs.get('revision')
                if isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}', revision):
                    sha = self.commit(revision)
                    if sha:
                        return sha
        return None

    @staticmethod
    def cloud_run_format(containers: str) -> str:
        # Project in gcloud itself: the subprocess must never return other env
        # values, including inline secrets. Keep the nested API response shape.
        return (
            f'--format=json({containers}[0].image,metadata.labels,'
            f'{containers}[0].env.filter("name=OMI_BACKEND_RELEASE_SHA"))'
        )

    def runtime_commits(self, runtime: dict) -> list[tuple[str | None, str]]:
        name, platform = runtime.get('deployed_as', runtime['name']), runtime['platform']
        gcloud = ['gcloud', 'run']
        options = ['--project', self.project, '--region', self.region]
        if platform == 'cloud-run':
            service = self.json_command(
                gcloud + ['services', 'describe', name, *options, '--format=json(status.traffic)']
            )
            arms = serving_arms(service)
            if not arms:
                return [(None, 'unknown')]
            commits = []
            for arm in arms:
                doc = self.json_command(
                    gcloud
                    + ['revisions', 'describe', arm['revision'], *options, self.cloud_run_format('spec.containers')]
                )
                container = doc['spec']['containers'][0]
                env_sha = next(
                    (e.get('value') for e in container.get('env', []) if e.get('name') == 'OMI_BACKEND_RELEASE_SHA'),
                    None,
                )
                image = container['image']
                sha = self.commit(env_sha) if env_sha else None
                if sha is None:
                    sha = self.image_commit(image)
                if sha is None:
                    sha = self.commit(doc.get('metadata', {}).get('labels', {}).get('commit-sha'))
                commits.append((sha, image))
            return commits
        if platform == 'cloud-run-job':
            doc = self.json_command(
                gcloud
                + [
                    'jobs',
                    'describe',
                    name,
                    *options,
                    self.cloud_run_format('spec.template.spec.template.spec.containers'),
                ]
            )
            container = doc['spec']['template']['spec']['template']['spec']['containers'][0]
            image = container['image']
            env_sha = next(
                (e.get('value') for e in container.get('env', []) if e.get('name') == 'OMI_BACKEND_RELEASE_SHA'), None
            )
            return [(self.commit(env_sha) if env_sha else self.image_commit(image), image)]
        if platform != 'gke':
            raise Unread(name, 'platform_unknown')
        pods = self.json_command(
            [
                'kubectl',
                '--context',
                f'gke_{self.project}_{self.region}_prod-omi-gke',
                '-n',
                'prod-omi-backend',
                'get',
                'pods',
                '-l',
                f'app.kubernetes.io/name={name}',
                '-o',
                'json',
            ]
        )['items']
        # Check every nonterminated replica, including old images during a roll.
        pods = [p for p in pods if p.get('status', {}).get('phase') not in ('Succeeded', 'Failed')]
        if not pods:
            return [(None, 'unknown')]
        commits = []
        for pod in pods:
            containers = pod['spec']['containers']
            selected = [
                c
                for c in containers
                if c.get('name') == name
                or c['image'].split('@')[0].rsplit('/', 1)[-1].split(':')[0]
                in {runtime['current_image'], runtime.get('image'), name}
            ]
            if not selected:
                commits.append((None, 'unknown'))
            # Cloud Run revisions carry OMI_BACKEND_RELEASE_SHA; GKE pods are
            # admitted the same way. Prefer it over image labels so an unlabeled
            # promotion digest does not read as unbound when the pod names its
            # own release.
            env_sha = next(
                (
                    e.get('value')
                    for c in selected
                    for e in c.get('env', []) or []
                    if e.get('name') == 'OMI_BACKEND_RELEASE_SHA'
                ),
                None,
            )
            bound = self.commit(env_sha) if env_sha else None
            for container in selected:
                commits.append((bound or self.image_commit(container['image']), container['image']))
        return commits

    def metric(self, query: str) -> list[list[float]]:
        end = time.time()
        params = urllib.parse.urlencode({'query': query, 'start': end - 1800, 'end': end, 'step': 60})
        data = self.request(
            f'https://monitoring.googleapis.com/v1/projects/{self.project}/location/global/'
            f'prometheus/api/v1/query_range?{params}'
        )
        if data.get('status') != 'success' or data.get('data', {}).get('resultType') != 'matrix':
            raise Unread('prometheus', 'invalid_matrix')
        values = [[float(point[1]) for point in series['values']] for series in data['data']['result']]
        if any(not math.isfinite(v) for series in values for v in series):
            raise Unread('prometheus', 'invalid_sample')
        return values

    def matrix(self, query: str, end: float) -> list[dict]:
        params = urllib.parse.urlencode({'query': query, 'start': end - 1800, 'end': end, 'step': 60})
        data = self.request(
            f'https://monitoring.googleapis.com/v1/projects/{self.project}/location/global/'
            f'prometheus/api/v1/query_range?{params}'
        )
        if data.get('status') != 'success' or data.get('data', {}).get('resultType') != 'matrix':
            raise Unread('prometheus', 'invalid_matrix')
        return data['data']['result']

    @staticmethod
    def series_key(metric: dict) -> tuple[tuple[str, Any], ...]:
        """Pair one series across queries; function results drop the metric name."""
        return tuple(sorted((name, value) for name, value in metric.items() if name != '__name__'))

    def metric_latest(self, query: str) -> list[dict]:
        """Latest (value, raw sample age_seconds) per series.

        The write-boundary gate asks whether a target is up now; a single zero
        sample inside the window is revision churn under R-20261129-01, and the
        coverage alerts already own sustained outages with a 30m `for`. Returning
        every sample would make the gate unpassable while a deployer holds 90/10.

        A target that disappears keeps its last value for a staleness window, so
        the sample's age is part of the answer: anything older than
        SCRAPE_STALE_SECONDS refuses even when that stale value is 1. The range
        reply cannot supply that age by itself: every point is stamped with the
        *evaluation* step and the engine reuses the last raw sample at each step,
        so a scrape that stopped an hour ago still looks fresh at the current one.
        `timestamp()` carries the raw sample time for the same series; that is the
        only stamp this gate trusts, and a series whose raw stamp cannot be paired
        has an unproved age and is reported stale.
        """
        end = time.time()
        results = self.matrix(query, end)
        stamps = {
            self.series_key(series.get('metric') or {}): float(series['values'][-1][1])
            for series in self.matrix(f'timestamp({query})', end)
            if series.get('values')
        }
        latest = []
        for series in results:
            points = series.get('values') or []
            metric = series.get('metric') or {}
            if not points:
                latest.append({'value': float('nan'), 'age': float('inf'), 'metric': metric})
                continue
            value = float(points[-1][1])
            if not math.isfinite(value):
                raise Unread('prometheus', 'invalid_sample')
            stamp = stamps.get(self.series_key(metric))
            age = end - stamp if stamp is not None and math.isfinite(stamp) else float('inf')
            latest.append({'value': value, 'age': age, 'metric': metric})
        return latest

    def expected_targets(self, runtime: dict) -> tuple[list[str], dict]:
        """Scrape targets the runtime currently advertises, plus its waiting pods.

        GKE roles are scraped per pod, so every pod that could serve a scrape is
        an expected target and a missing one has to be visible by name. A pod
        that has not started is not a scrape target: the scrape configuration
        discovers targets from running pods, so an unscheduled (or still
        starting) Pending pod has no address to scrape and its absence proves no
        coverage gap. Counting it as expected refuses a healthy job while the
        deployment waits for capacity (SCA-5183), which says nothing about the
        evidence the ramp depends on. Those pods are returned separately as
        capacity so the shortfall stays visible in the output.

        Only `Pending` is excused. `Unknown` means the kubelet stopped reporting
        for a pod that was serving, which is exactly when its `up` series stops
        too, so it stays an expected target and must prove coverage. A pod whose
        phase cannot be read likewise stays expected, so a malformed reply cannot
        launder a missing target.

        `observed` counts every matching pod that has not finished, including
        terminating ones, so the caller can tell "the runtime advertises no pod"
        from "every pod it advertises is on its way out" and refuse the latter.

        The Cloud Run job is a single synthetic exporter whose per-instance
        series describe ephemeral instances rather than targets, so it reports
        no names and its presence check is that the exporter answers now.
        """
        if runtime['platform'] != 'gke':
            return [], {'pods': 0, 'unscheduled': 0, 'starting': 0, 'observed': 0}
        name = runtime.get('deployed_as', runtime['name'])
        pods = self.json_command(
            [
                'kubectl',
                '--context',
                f'gke_{self.project}_{self.region}_prod-omi-gke',
                '-n',
                'prod-omi-backend',
                'get',
                'pods',
                '-l',
                f'app.kubernetes.io/name={name}',
                '-o',
                'json',
            ]
        )['items']
        targets = []
        unscheduled = starting = observed = 0
        for pod in pods:
            metadata = pod.get('metadata') or {}
            if not metadata.get('name'):
                continue
            phase = (pod.get('status') or {}).get('phase')
            if phase in ('Succeeded', 'Failed'):
                continue
            # Counted before the terminating filter: a runtime whose last pod is
            # terminating still has a pod the gate must answer for, and its own
            # scrape target is already gone.
            observed += 1
            if metadata.get('deletionTimestamp'):
                continue
            if phase == 'Pending':
                # A bound pod is starting (image pull, init containers); an
                # unbound one is waiting for capacity. Neither can carry a
                # scrape series, so neither is evidence that coverage is lost.
                if (pod.get('spec') or {}).get('nodeName'):
                    starting += 1
                else:
                    unscheduled += 1
                continue
            targets.append(metadata['name'])
        return targets, {
            'pods': unscheduled + starting,
            'unscheduled': unscheduled,
            'starting': starting,
            'observed': observed,
        }

    def check(self, key: str) -> tuple[bool, str, dict]:
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', key):
            raise Unread('key', 'key_invalid')
        # The reader roster and introducing commits must come from fresh main,
        # even when the caller selects another named ref for diagnosis.
        try:
            self.git('fetch', '--quiet', 'origin', 'main')
        except Unread:
            raise Unread('origin', 'fetch_failed') from None
        ramp = key in RAMP_NAMES
        # _ramp readers must all understand a new name (store rejects unknown
        # names). Bind both the runtime reader and that name's writer schema.
        needle = 'utils.rollout.runtime_percent' if ramp else key
        sites = self.git('grep', '-l', '-w', '-F', needle, self.ref, '--', 'backend/', empty_ok=True)
        paths = [line.split(':', 1)[1] for line in sites.splitlines()]
        inventory = self.source('backend/runtime_images.json')
        legacy = os.environ.get('SHIP_SCOPE_MODE') == 'legacy'
        roster = narrow_roster(key, runtime_roster(paths, inventory, legacy=legacy), paths)
        if not roster:
            return False, 'key_unread', {'key': key}
        commits = []
        schema_name = 'GO_BATCH_BUCKET_PERCENT' if key == 'go-batch-bucket-percent' else key
        for args in (
            (
                'log',
                '-1',
                '--format=%H',
                '-S' + schema_name,
                self.ref,
                '--',
                'backend/database/rollout_cohorts.py' if ramp else 'backend/',
                *(() if ramp else GATE_SEARCH_EXCLUDES),
            ),
            ('log', '-1', '--format=%H', '-S"key":"' + key + '"', self.ref, '--', 'config/feature-flags.yaml'),
        ):
            commit = self.git(*args)
            if commit:
                commits.append(commit)
        if ramp:
            reader = self.git(
                'log', '-1', '--format=%H', '-Swrite_ramp', self.ref, '--', 'backend/utils/rollout/runtime_percent.py'
            )
            if reader:
                commits.append(reader)
        commits = list(dict.fromkeys(commits))
        if not commits:
            raise Unread('introducing_commit', 'commit_missing')
        # On one named main lineage, the descendant is newer even if commit
        # timestamps are out of order.
        required = commits[0]
        for commit in commits[1:]:
            if self.ancestor(required, commit):
                required = commit
        serving = []
        for runtime in roster:
            for commit, image in self.runtime_commits(runtime):
                if commit is None:
                    if image == 'unknown':
                        return (
                            False,
                            'not_live',
                            {
                                'key': key,
                                'runtime': runtime['platform'] + '/' + runtime['name'],
                                'serving': 'unknown',
                                'requires': required[:7],
                            },
                        )
                    return (
                        False,
                        'commit_unbound',
                        {
                            'key': key,
                            'runtime': runtime['name'],
                            'image': (
                                image.split('@sha256:')[-1][:12] if '@sha256:' in image else image.rsplit(':', 1)[-1]
                            ),
                        },
                    )
                # Reader and registry introductions can be on parallel merged
                # branches. Every source commit must be present in the serving
                # image; selecting one by timestamp would leave the other unproved.
                missing = next((source for source in commits if not self.ancestor(source, commit)), None)
                if missing is not None:
                    return (
                        False,
                        'not_live',
                        {
                            'key': key,
                            'runtime': runtime['platform'] + '/' + runtime['name'],
                            'serving': commit[:7],
                            'requires': missing[:7],
                        },
                    )
                serving.append(commit)
        jobs = self.source('backend/charts/monitoring/expected-targets.prod.yaml')['scrape_jobs']
        checked = set()
        for runtime in roster:
            if runtime['platform'] == 'cloud-run-job':
                print(f"RAMP_PREFLIGHT NOTE scrape_not_applicable runtime={runtime['name']}")
                continue
            candidates = [
                entry
                for entry in jobs
                if (runtime['platform'] == 'cloud-run' and entry.get('source') == 'prometheus.googleapis.com/omi_')
                or (runtime['platform'] == 'gke' and entry['name'] == runtime['name'] + '-metrics')
            ]
            if len(candidates) != 1:
                return False, 'scrape_unknown', {'runtime': runtime['name']}
            entry = candidates[0]
            service = runtime.get('deployed_as', runtime['name']) if runtime['platform'] == 'cloud-run' else None
            target = (entry['name'], service)
            if target in checked:
                continue
            checked.add(target)
            # Routing scope only: an entry whose metrics are not this ramp's
            # evidence (declared, reviewed) cannot refuse the step. Absence of a
            # declaration keeps the entry in scope.
            if entry.get('ramp_coverage') == 'outside':
                print(
                    f"RAMP_PREFLIGHT NOTE scrape_out_of_scope job={entry['name']} runtime={runtime['name']}"
                    f" reason={entry.get('ramp_coverage_reason', '-')}"
                )
                continue
            # An entry may pin the live matcher when the scrape label differs from
            # its display name (parakeet already does); the name alone can query a
            # job that never exists and read every healthy scrape as dead.
            matcher = entry.get('job_matcher') or 'job=' + json.dumps(entry['name'])
            if service is not None:
                # Services share the scrape job with completed Cloud Run Jobs.
                # Require independent evidence for each deployed service.
                matcher += ',service_name=' + json.dumps(service)
            # Per target, never an aggregate: min(up{...}) collapses the series,
            # so a dead or stale sibling hides behind a healthy one and the age of
            # the aggregate says nothing about each expected target.
            samples = self.metric_latest('up{' + matcher + '}')
            if not samples and service is not None:
                # A scaled-to-zero service has no scrape target. Require explicit,
                # fresh zero counts: missing capacity evidence cannot excuse absence.
                counts = self.metric_latest(
                    'run_googleapis_com:container_instance_count{monitored_resource="cloud_run_revision",'
                    f'service_name={json.dumps(service)},location={json.dumps(self.region)}}}'
                )
                if counts and all(c['value'] == 0 and 0 <= c['age'] <= SCRAPE_STALE_SECONDS for c in counts):
                    print(f'RAMP_PREFLIGHT NOTE scrape_capacity service={service} running=0')
                    continue
            if not samples:
                return (
                    False,
                    'scrape_dead',
                    {'key': key, 'job': entry['name'], 'matcher': matcher, 'up': 'absent'},
                )
            fresh = [s for s in samples if s['value'] == 1 and s['age'] <= SCRAPE_STALE_SECONDS]
            expected, capacity = self.expected_targets(runtime)
            if capacity['pods']:
                print(
                    f"RAMP_PREFLIGHT NOTE scrape_capacity job={entry['name']} running={len(expected)}"
                    f" unscheduled={capacity['unscheduled']} starting={capacity['starting']}"
                )
            if not expected and capacity['observed']:
                # The runtime advertises pods but none of them is a target: they
                # are all waiting, or all terminating. A job keeps answering from
                # the last series of a pod that is gone, so the fresh samples
                # below say nothing here: there is no per-pod coverage to grant.
                return (
                    False,
                    'scrape_no_running_target',
                    {
                        'key': key,
                        'job': entry['name'],
                        'matcher': matcher,
                        'pods': capacity['observed'],
                        'unscheduled': capacity['unscheduled'],
                        'starting': capacity['starting'],
                        'series': len(samples),
                    },
                )
            if expected:
                # Presence per expected pod, matched on the scrape configuration's
                # `pod` label: `instance` carries the target address (IP:port), not
                # the pod name, so matching it refuses a healthy scrape. A target
                # whose series vanished, went down, or aged past the staleness
                # window is missing by name, so a healthy sibling cannot stand in
                # for it, and a series without a `pod` label proves no target.
                missing = [pod for pod in expected if not any(str(s['metric'].get('pod', '')) == pod for s in fresh)]
                if missing:
                    return (
                        False,
                        'scrape_targets_missing',
                        {
                            'key': key,
                            'job': entry['name'],
                            'matcher': matcher,
                            'expected': len(expected),
                            'missing': len(missing),
                            'series': len(samples),
                            'stale': sum(1 for s in samples if s['age'] > SCRAPE_STALE_SECONDS),
                        },
                    )
            else:
                down = sum(1 for s in samples if s['value'] != 1)
                if down:
                    return (
                        False,
                        'scrape_dead',
                        {
                            'key': key,
                            'job': entry['name'],
                            'matcher': matcher,
                            'down': down,
                            'stale': sum(1 for s in samples if s['age'] > SCRAPE_STALE_SECONDS),
                        },
                    )
            if not expected and not fresh:
                return (
                    False,
                    'scrape_targets_missing',
                    {
                        'key': key,
                        'job': entry['name'],
                        'matcher': matcher,
                        'expected': 1,
                        'missing': 1,
                        'series': len(samples),
                        'stale': sum(1 for s in samples if s['age'] > SCRAPE_STALE_SECONDS),
                    },
                )
        rows = self.source('config/feature-flags.yaml')['flags']
        row = next((r for r in rows if r['key'] == key), {})
        clean = (row.get('ramp') or {}).get('clean_metric') or ''
        metrics = METRIC.findall(clean)
        metric, series = '-', 0
        if ramp:
            metric = 'omi_runtime_percent'
            selector = metric + '{name=' + json.dumps(key) + '}'
            series = sum(sample['age'] <= SCRAPE_STALE_SECONDS for sample in self.metric_latest(selector))
        elif metrics:
            metric = metrics[0]
            series = sum(any(v != 0 for v in points) for points in self.metric(metric))
        elif 'ramp' in row:
            print(f'RAMP_PREFLIGHT NOTE metric_unparsed key={key}')
        if (ramp or metrics) and not series:
            window = {'max_sample_age_seconds': SCRAPE_STALE_SECONDS} if ramp else {'window': '30m'}
            return False, 'metric_dead', {'key': key, 'metric': metric, **window}
        oldest = serving[0]
        for commit in serving[1:]:
            if self.ancestor(commit, oldest):
                oldest = commit
        return (
            True,
            'pass',
            {'key': key, 'runtimes': len(roster), 'oldest_serving': oldest[:7], 'metric': metric, 'series': series},
        )


def preflight(
    key: str,
    raise_to: float | None = None,
    repo: Path = ROOT,
    *,
    ref: str = 'origin/main',
    project: str = 'based-hardware',
    region: str = 'us-central1',
    deadline_min: float = 15,
    accept_not_live: str | None = None,
    runner: Callable = run,
    fetch: Callable = read_json,
) -> tuple[bool, str, dict]:
    """Return (ok, token, detail), without changing configuration or credentials."""
    override_reason('', accept_not_live)
    try:
        if not math.isfinite(deadline_min) or deadline_min <= 0:
            raise Unread('deadline', 'deadline_invalid')
        result = Prover(Path(repo), ref, project, region, deadline_min, runner, fetch).check(key)
    except Unread as error:
        result = False, 'unread', {'what': error.what, 'reason': error.reason}
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        yaml.YAMLError,
        subprocess.SubprocessError,
    ):
        result = False, 'unread', {'what': 'evidence', 'reason': 'invalid_evidence'}
    ok, token, detail = result
    if not ok and accept_not_live is not None:
        return True, 'override', {**detail, 'key': key, 'reason': accept_not_live, 'failure': token}
    return result


def report(result: tuple[bool, str, dict]) -> int:
    ok, token, detail = result
    if token == 'override':
        detail = {'key': detail['key'], 'reason': detail['reason'], **detail}
    if token == 'unread':
        print(f"RAMP_PREFLIGHT UNREAD {detail['what']} reason={detail['reason']}")
    else:
        status = 'OVERRIDE' if token == 'override' else ('PASS' if ok else 'REFUSE ' + token)
        print('RAMP_PREFLIGHT ' + status + ' ' + ' '.join(f'{k}={v}' for k, v in detail.items()))
    return 0 if ok else (4 if token == 'unread' else 3)


def require(key: str, raise_to: float, accept_not_live: str | None = None) -> None:
    result = preflight(key, raise_to, accept_not_live=accept_not_live)
    code = report(result)
    if code:
        raise SystemExit(code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('key')
    parser.add_argument('--raise-to', type=float)
    parser.add_argument('--repo', type=Path, default=ROOT)
    parser.add_argument('--ref', default='origin/main')
    parser.add_argument('--project', default='based-hardware')
    parser.add_argument('--region', default='us-central1')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--accept-not-live')
    parser.add_argument('--deadline-min', type=float, default=15)
    args = parser.parse_args(argv)
    try:
        result = preflight(
            args.key,
            args.raise_to,
            args.repo,
            ref=args.ref,
            project=args.project,
            region=args.region,
            deadline_min=args.deadline_min,
            accept_not_live=args.accept_not_live,
        )
    except ValueError as error:
        parser.error(str(error))
    code = report(result)
    if args.json:
        print(json.dumps({'ok': result[0], 'token': result[1], 'detail': result[2]}))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
