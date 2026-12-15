#!/usr/bin/env python3
"""Protected, read-only listen render evidence. Never print captured data/errors."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import tempfile
import time
import copy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import listen_runtime
import yaml

NS = 'prod-omi-backend'
TARGET = 'prod-omi-backend-listen'
SLOT_A = TARGET
SLOT_B = TARGET + '-slot-b'
SLOT_B_OVERLAY = 'backend/deploy/listen-canary-slot-b.values.yaml'
BACKEND_PREFIX = 'https://www.googleapis.com/compute/v1/projects/based-hardware/global/backendServices/'
ROUTE_TARGETS = {
    BACKEND_PREFIX + 'custom-domains-api-omi-me-backend-listen-49a4-be': SLOT_A,
    BACKEND_PREFIX + 'custom-domains-api-omi-me-backend-listen-slot-b-49a4-be': SLOT_B,
}
WORKFLOW = '.github/workflows/gcp_backend_listen_helm.yml'
SHA = re.compile(r'[0-9a-f]{40}')
HASH = re.compile(r'[0-9a-f]{64}')
NAME = re.compile(r'[A-Za-z0-9_.:/-]{1,180}')
KEY = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
EFFECTS = {'same', 'added', 'removed', 'changed'}
ALLOWED_KINDS = {'Deployment', 'HorizontalPodAutoscaler', 'Service', 'ServiceAccount', 'Ingress',
                 'PodDisruptionBudget', 'PodMonitoring', 'Role', 'RoleBinding', 'ClusterRole',
                 'ClusterRoleBinding', 'ConfigMap', 'Pod'}
MAX_BYTES = 16 * 1024 * 1024
MAX_RECEIPT = 256 * 1024
DISPATCH_DEFAULTS = {'mode': 'evidence', 'environment': 'prod', 'branch': 'main', 'expected_sha': '',
                     'image_tag': '', 'helm_revision': '', 'gateway_feature_mode': 'chart-default',
                     'chat_agent_route': 'chart-default', 'allow_direct_model_exception': 'chart-default',
                     'stt_service_models': '', 'translation_service_models': '', 'listen_edge_image_digest': '',
                     'break_glass_lock': 'false'}
BINDING_FIELDS = {'chart_tree', 'values_sha256', 'producer_sha256', 'env_helper_sha256', 'workflow_sha256',
                  'helm_sha256', 'helm_version', 'python_version', 'yaml_version', 'yaml_sha256', 'cluster_context',
                  'runtime_manifest_sha256'}


class Refused(Exception):
    """Only a fixed code may leave this module."""


def require(ok, code):
    if not ok:
        raise Refused(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, 'duplicate_key')
        out[k] = v
    return out


def json_read(data):
    require(len(data) <= MAX_BYTES, 'input_bound')
    return json.loads(data, object_pairs_hook=unique)


class Loader(yaml.SafeLoader):
    pass


def mapping(loader, node):
    return unique([(loader.construct_object(k), loader.construct_object(v, deep=True)) for k, v in node.value])


Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)


def documents(data):
    require(len(data.encode()) <= MAX_BYTES, 'render_bound')
    docs = [d for d in yaml.load_all(data, Loader=Loader) if d is not None]
    require(len(docs) <= 128, 'document_bound')
    indexed = {}
    for d in docs:
        require(isinstance(d, dict) and d.get('kind') in ALLOWED_KINDS, 'unsupported_document')
        m = d.get('metadata', {})
        name, namespace = m.get('name'), m.get('namespace', NS)
        require(isinstance(name, str) and re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,252}', name)
                and namespace == NS, 'document_target')
        require(isinstance(d.get('apiVersion'), str) and NAME.fullmatch(d['apiVersion']), 'document_api')
        ident = (d['apiVersion'], d['kind'], namespace, name)
        require(ident not in indexed, 'duplicate_document')
        indexed[ident] = d
    return indexed


def slot_values(root, target):
    if target == SLOT_B:
        return ['-f', str(Path(root) / SLOT_B_OVERLAY),
                '--set', 'autoscaling.enabled=true']
    return []


def helm_args(chart, values, image, project, runtime_project, overrides, environment='prod', target=None):
    """The deploy and evidence paths MUST consume this identical ordered argv."""
    require(environment in {'prod', 'dev'} and all(re.fullmatch('[a-z][a-z0-9-]+', v)
                                                  for v in (project, runtime_project)), 'project_binding')
    require(re.fullmatch(r'[0-9a-f]{7,40}|sha256:[0-9a-f]{64}', image or ''), 'image_invalid')
    require(all(isinstance(x, str) and '\n' not in x and '\0' not in x for x in overrides), 'argv_invalid')
    # Overrides are produced by the existing named env/privateEnv validator.
    require(len(overrides) % 2 == 0 and all(overrides[i] in {'--set-string', '-f'}
                                        for i in range(0, len(overrides), 2)), 'argv_invalid')
    namespace = f'{environment}-omi-backend'
    target = target or f'{environment}-omi-backend-listen'
    require(target == f'{environment}-omi-backend-listen' or (environment == 'prod' and target == SLOT_B),
            'overlay_target')
    pin = f'image.digest={image}' if image.startswith('sha256:') else f'image.tag={image}'
    slot_args = slot_values(Path(chart).parents[2], target) if target == SLOT_B else []
    return ['helm', '-n', namespace, 'upgrade', '--install', target, str(chart), '-f', str(values),
            '--set', f'image.repository=gcr.io/{project}/backend', '--set', f'gcpProjectId={project}',
            '--set', f'runtimeGcpProjectId={runtime_project}', '--set-string', pin,
            *slot_args, *overrides]


def image_pin(reference, project):
    """The tag or digest of one full Listen reference in the deploy's own repository."""
    match = re.fullmatch(r'gcr\.io/([a-z][a-z0-9-]+)/backend(?::([0-9a-f]{7,40})|@(sha256:[0-9a-f]{64}))',
                         reference or '')
    require(match is not None and match.group(1) == project, 'image_invalid')
    return match.group(2) or match.group(3)


class Reader:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.deadline = clock() + 120
        self.calls = 0
        self.bytes = 0

    def run(self, args):
        self.calls += 1
        require(self.calls <= 34 and self.clock() < self.deadline, 'read_bound')
        # Private files, not PIPE/communicate: a producer cannot fill memory or log output.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = subprocess.Popen(args, stdout=out, stderr=err, start_new_session=True)
            end = min(self.deadline, self.clock() + 10)
            try:
                while p.poll() is None:
                    require(self.clock() < end, 'read_timeout')
                    require(self.bytes + os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size <= MAX_BYTES,
                            'read_output_bound')
                    time.sleep(.01)
                require(p.returncode == 0, 'read_failed')
                size = os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size
                self.bytes += size
                require(self.bytes <= MAX_BYTES, 'read_output_bound')
                out.seek(0)
                return out.read()
            finally:
                try:
                    if p.poll() is None:
                        os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    # macOS can return EPERM for the group after the child exits
                    # between poll and killpg. Never suppress denial for a live child.
                    if p.poll() is None:
                        raise
                finally:
                    p.wait()

    def obj(self, kind, name, namespace):
        require(kind in ALLOWED_KINDS and NAME.fullmatch(name), 'live_target')
        args = ['kubectl', 'get', kind, name, '--ignore-not-found=true', '-o', 'json']
        if kind not in {'ClusterRole', 'ClusterRoleBinding'}:
            args += ['-n', namespace]
        data = self.run(args)
        return json_read(data) if data.strip() else None

    def reference_objects(self, keys):
        """Snapshot only named release resources in at most two bounded calls."""
        result = {}
        for cluster_scoped in (False, True):
            group = [key for key in keys if (key[1] in {'ClusterRole', 'ClusterRoleBinding'}) == cluster_scoped]
            if not group:
                continue
            resources = []
            for api, kind, namespace, name in group:
                require(kind in ALLOWED_KINDS and re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,252}', name)
                        and re.fullmatch(r'(?:[a-z0-9][a-z0-9.-]*/)?v[a-z0-9]+', api)
                        and namespace == NS, 'live_target')
                parts = api.split('/')
                suffix = '.' + parts[1] + '.' + parts[0] if len(parts) == 2 else ''
                resources.append(kind + suffix + '/' + name)
            scope = [] if cluster_scoped else ['-n', NS]
            data = json_read(self.run(['kubectl', *scope, 'get', *resources, '-o', 'json']))
            docs = data['items'] if data.get('kind') == 'List' else [data]
            for doc in docs:
                meta = doc['metadata']
                key = (doc['apiVersion'], doc['kind'], meta.get('namespace', NS) if cluster_scoped else meta['namespace'],
                       meta['name'])
                require(key in group and key not in result, 'reference_live_document')
                result[key] = doc
        require(result.keys() == set(keys), 'reference_live_document_missing')
        return result


def active_target(reader):
    journal = reader.run(
        ['kubectl', '-n', NS, 'get', 'configmap', 'listen-weighted-rollout', '--ignore-not-found', '-o', 'name'])
    require(not journal.strip(), 'unfinished_weighted_rollout')
    snapshot = json_read(reader.run(['gcloud', 'compute', 'url-maps', 'describe', 'custom-domains-49a4',
                                     '--global', '--project=based-hardware', '--format=json']))
    require(snapshot.get('name') == 'custom-domains-49a4' and snapshot.get('fingerprint'), 'listen_route')
    hosts = [row for row in snapshot['hostRules'] if 'api.omi.me' in row['hosts']]
    require(len(hosts) == 1 and hosts[0]['hosts'] == ['api.omi.me'], 'listen_route')
    matchers = [row for row in snapshot['pathMatchers'] if row['name'] == hosts[0]['pathMatcher']]
    require(len(matchers) == 1 and not (matchers[0].get('routeRules') and matchers[0].get('pathRules')),
            'listen_route')
    paths = {'/v3/listen', '/v4/listen', '/v4/web/listen'}
    # Keep these in sync with PATHS and RULE_PATHS in backend/scripts/listen_canary_routes.py.
    reviewed_paths = paths | {'/v4/live-words'}
    if matchers[0].get('routeRules'):
        # Route rules (SCA-9172): every rule a Listen path reaches is one exact Listen path, all routed alike.
        def reaches(m):
            return m.get('fullPathMatch') in reviewed_paths or any(
                'prefixMatch' in m and path.startswith(m['prefixMatch']) for path in reviewed_paths)
        reach = [row for row in matchers[0]['routeRules'] if any(reaches(m) for m in row['matchRules'])]
        require(all(len(row['matchRules']) == 1 and set(row['matchRules'][0]) == {'fullPathMatch'}
                    for row in reach), 'listen_route')
        found = [row['matchRules'][0]['fullPathMatch'] for row in reach]
        routing = {json.dumps({k: v for k, v in row.items() if k not in ('matchRules', 'priority', 'description')},
                              sort_keys=True) for row in reach}
        require(paths <= set(found) and len(found) == len(set(found)) and len(routing) == 1, 'listen_route')
        rules = [{**reach[0], 'paths': found}]
    else:
        rules = [row for row in matchers[0]['pathRules'] if paths.intersection(row['paths'])]
    require(len(rules) == 1 and paths <= set(rules[0]['paths']) <= reviewed_paths
            and len(rules[0]['paths']) == len(set(rules[0]['paths']))
            and not rules[0].get('urlRedirect')
            and 'weightedBackendServices' not in rules[0].get('routeAction', {})
            and rules[0].get('service') in ROUTE_TARGETS, 'listen_route')
    return ROUTE_TARGETS[rules[0]['service']]


def version(doc):
    if doc is None:
        return None
    m = doc['metadata']
    require(isinstance(m.get('uid'), str) and re.fullmatch('[A-Za-z0-9-]+', m['uid'])
            and isinstance(m.get('resourceVersion'), str) and m['resourceVersion'].isdigit()
            and (m.get('generation') is None or type(m['generation']) is int and m['generation'] > 0),
            'live_identity_missing')
    return {k: m.get(k) for k in ('uid', 'generation', 'resourceVersion')}


def image_only_version(doc):
    if doc is None or doc['kind'] != 'HorizontalPodAutoscaler':
        return version(doc)
    meta = doc['metadata']
    require(doc['apiVersion'] == 'autoscaling/v2'
            and isinstance(meta.get('uid'), str) and re.fullmatch('[A-Za-z0-9-]+', meta['uid'])
            and not meta.get('deletionTimestamp') and isinstance(doc.get('spec'), dict) and doc['spec'],
            'live_identity_missing')
    # Status writes advance resourceVersion. HPA generation tracking is feature gated.
    return {'uid': meta['uid'], 'spec_sha256': sha(canonical(doc['spec']))}


def release_revision(reader):
    rows = json_read(reader.run(['helm', '-n', NS, 'history', TARGET, '--max', '1', '--output', 'json']))
    require(isinstance(rows, list) and len(rows) == 1 and rows[0].get('status') == 'deployed'
            and type(rows[0].get('revision')) is int and rows[0]['revision'] > 0, 'release_revision_unknown')
    return rows[0]['revision']


def effect(old, new):
    return 'same' if old == new else 'added' if old is None else 'removed' if new is None else 'changed'


def env(container, *, normalize_fieldrefs=False):
    result = {}
    require(isinstance(container.get('env', []), list), 'env_invalid')
    for row in container.get('env', []):
        name = row.get('name')
        require(isinstance(name, str) and KEY.fullmatch(name) and name not in result, 'env_invalid')
        require(set(row) <= {'name', 'value', 'valueFrom'} and not ('value' in row and 'valueFrom' in row), 'env_invalid')
        value = {k: v for k, v in row.items() if k != 'name'} or {'value': ''}
        if normalize_fieldrefs:
            source = value.get('valueFrom')
            if isinstance(source, dict) and set(source) == {'fieldRef'}:
                field = source['fieldRef']
                if isinstance(field, dict) and field.get('apiVersion') == 'v1':
                    # ObjectFieldSelector defaults apiVersion to v1 at the API boundary.
                    value = {'valueFrom': {'fieldRef': {k: v for k, v in field.items() if k != 'apiVersion'}}}
        result[name] = value
    return result


def containers(doc):
    if doc is None:
        return {}
    pod = doc['spec']['template']['spec']
    result = {}
    for category in ('containers', 'initContainers'):
        for c in pod.get(category, []):
            name = c.get('name')
            require(isinstance(name, str) and NAME.fullmatch(name), 'container_invalid')
            ident = f'{category}/{name}'
            require(ident not in result, 'container_duplicate')
            result[ident] = c
    require(0 < len(result) <= 16, 'container_bound')
    return result


def body(doc):
    if doc is None:
        return None
    # Server-owned metadata/status do not describe rendered behavior.
    return {k: v for k, v in doc.items() if k not in {'metadata', 'status'}} | {
        'metadata': {k: v for k, v in doc.get('metadata', {}).items()
                     if k not in {'uid', 'resourceVersion', 'generation', 'creationTimestamp', 'managedFields'}}}


def compare(desired, live, baseline, private_names, *, references=False, image_only=False):
    """No raw value crosses the comparison boundary, including public-looking data."""
    require(set(desired) == set(baseline), 'overlay_document_set')
    deployments = [k for k in desired if k[1] == 'Deployment']
    require(len(deployments) == 1 and deployments[0][3] == TARGET, 'deployment_coverage')
    ident = deployments[0]
    want, before = containers(desired[ident]), containers(live.get(ident))
    public = containers(baseline[ident])
    require(set(want) == set(before) == set(public), 'container_set_changed')
    main_container = 'containers/' + desired[ident]['spec']['template']['spec']['containers'][0]['name']
    require(set(private_names) <= set(env(want[main_container])), 'private_key_coverage')
    def without_env(doc):
        result = copy.deepcopy(body(doc))
        if doc is not None and doc['kind'] == 'Deployment':
            pod = result['spec']['template']['spec']
            for category in ('containers', 'initContainers'):
                for c in pod.get(category, []):
                    c.pop('env', None)
        return result
    require(without_env(desired[ident]) == without_env(baseline[ident]), 'overlay_non_env_effect')
    rows = []
    for c in sorted(want):
        have_env = env(before[c], normalize_fieldrefs=references)
        want_env = env(want[c], normalize_fieldrefs=references)
        names = sorted(set(have_env) | set(want_env))
        for name in names:
            rows.append({'container': c, 'key': name, 'effect': effect(have_env.get(name), want_env.get(name)),
                         'private': c == main_container and name in private_names})
    require(len(rows) <= 2048, 'key_bound')
    # Mandatory live preservation is checked privately, never disclosed as a value.
    matches = [env(c).get('STT_CAP_DISPATCH_ENFORCEMENT') for c in want.values()
               if 'STT_CAP_DISPATCH_ENFORCEMENT' in env(c)]
    if references:
        require('STT_CAP_DISPATCH_ENFORCEMENT' in private_names and len(matches) == 1, 'required_policy_changed')
    else:
        require(matches == [{'value': 'true'}], 'required_policy_changed')
    docs = []
    for key in sorted(set(desired) | set(live)):
        d, old = desired.get(key), live.get(key)
        if key != ident:
            require(d == baseline.get(key), 'overlay_non_env_effect')
        docs.append({'apiVersion': key[0], 'kind': key[1], 'namespace': key[2], 'name': key[3],
                     'effect': effect(without_env(old), without_env(d)),
                     'live_version': image_only_version(old) if image_only else version(old),
                     'changes': changed_paths(without_env(old), without_env(d))})
    # Full deployment/HPA bodies are compared in memory, not an env-only projection.
    return {'documents': docs, 'containers': sorted(want), 'env': rows,
            'document_count': len(docs), 'env_key_count': len(rows), 'complete': True,
            'policy_preserved': True, 'private_keys': sorted(private_names), 'private_container': main_container}


def compare_reference_render(desired, predecessor, inverse, live, private_keys, secret_name, image):
    """Prove the reconnect addition against a pinned Helm predecessor and live references."""
    require(set(desired) == set(predecessor) == set(inverse) == set(live), 'reference_document_set')
    require(all(live[key] is not None for key in desired), 'reference_live_document_missing')
    require(inverse == predecessor, 'reference_inverse_differs')
    deployments = [key for key in desired if key[1] == 'Deployment']
    require(len(deployments) == 1 and deployments[0][3] == TARGET, 'deployment_coverage')
    target = deployments[0]
    corrected = copy.deepcopy(desired)
    primary = corrected[target]['spec']['template']['spec']['containers'][0]
    primary_name = 'containers/' + primary['name']
    reconnect = 'LISTEN_BATCH_RECONNECT_ENABLED'
    require(env(primary).get(reconnect) == {'value': 'true'}, 'reference_reconnect_value')
    primary['env'] = [row for row in primary['env'] if row['name'] != reconnect]
    require(corrected == predecessor, 'reference_render_differs')

    expected = containers(predecessor[target])
    observed = containers(live[target])
    require(expected.keys() == observed.keys(), 'container_set_changed')
    require(all(env(expected[name], normalize_fieldrefs=True) == env(observed[name], normalize_fieldrefs=True)
                for name in expected), 'reference_live_env_drift')
    require(expected[primary_name]['image'] == observed[primary_name]['image'] == image, 'reference_image_changed')
    require(all(reconnect not in env(container) for container in observed.values()), 'reference_reconnect_present')

    require_private_references(observed[primary_name], private_keys, secret_name)
    return primary['name']


def require_private_references(container, private_keys, secret_name):
    require(isinstance(private_keys, list) and 0 < len(private_keys) == len(set(private_keys))
            and isinstance(secret_name, str) and NAME.fullmatch(secret_name), 'reference_inventory')
    private_env = env(container)
    for key in private_keys:
        require(isinstance(key, str) and KEY.fullmatch(key), 'reference_inventory')
        require(private_env.get(key) == {'valueFrom': {
            'secretKeyRef': {'name': secret_name, 'key': key, 'optional': False}
        }},
                'reference_binding_changed')


BACKEND_IMAGE_TAG = re.compile(r'gcr\.io/based-hardware/backend:[0-9a-f]{7,40}')
BACKEND_IMAGE_DIGEST = re.compile(r'gcr\.io/based-hardware/backend@sha256:[0-9a-f]{64}')
REQUIRED_LISTEN_ANCESTORS = (
    '34831db99152f11ddca1dacdca1bf3df360d55e1',
    '786756540c9dcbb5b0aafab91e8945ef164b6658',
    'dae68540142ce5da252f54ad18f408b386cdcc45',
)
RECONNECT_ACTIVATION = '7dbac4f66e69d1da18ab230ba2a4de36a5a7d8bc'
IMAGE_PATH = '/spec/template/spec/containers/0/image'


def image_only_manifest(previous, old_image, new_image):
    """Render forward from the stored Helm bytes; allow exactly one scalar replacement."""
    require(all(BACKEND_IMAGE_TAG.fullmatch(image) or BACKEND_IMAGE_DIGEST.fullmatch(image)
                for image in (old_image, new_image)), 'image_only_image')
    original = documents(previous)
    deployments = [key for key in original if key[1] == 'Deployment']
    require(len(deployments) == 1 and deployments[0][3] == TARGET, 'deployment_coverage')
    target = deployments[0]
    expected = copy.deepcopy(original)
    primary = expected[target]['spec']['template']['spec']['containers'][0]
    require(primary['name'] == 'backend-listen' and primary['image'] == old_image, 'image_only_predecessor')
    primary['image'] = new_image
    line = re.compile(r'^([ \t]*image:[ \t]*)(["\']?)' + re.escape(old_image) + r'\2([ \t]*)$', re.M)
    rendered, count = line.subn(lambda match: match[1] + match[2] + new_image + match[2] + match[3], previous)
    require(count == 1 and documents(rendered) == expected, 'image_only_render_diff')
    return rendered, expected, target


def image_only_patch(live, old_image, new_image):
    meta = version(live)
    containers_ = live['spec']['template']['spec']['containers']
    require(containers_[0]['name'] == 'backend-listen' and containers_[0]['image'] == old_image, 'image_only_live_predecessor')
    return [
        {'op': 'test', 'path': '/metadata/uid', 'value': meta['uid']},
        {'op': 'test', 'path': '/metadata/resourceVersion', 'value': meta['resourceVersion']},
        {'op': 'test', 'path': IMAGE_PATH, 'value': old_image},
        {'op': 'replace', 'path': IMAGE_PATH, 'value': new_image},
    ]


def image_only_plan(reader, revision, old_image, new_image, *, attestation=None, rollback=False,
                    forward_source=None, root=Path('.')):
    require(release_revision(reader) == revision, 'reference_revision_mismatch')
    previous = reader.run(['helm', '-n', NS, 'get', 'manifest', TARGET, '--revision', str(revision)]).decode()
    installed = documents(previous)
    targets = [key for key in installed if key[1] == 'Deployment' and key[3] == TARGET]
    require(len(targets) == 1, 'deployment_coverage')
    target = targets[0]
    primary = installed[target]['spec']['template']['spec']['containers'][0]
    installed_image = primary['image']
    if 'LISTEN_BATCH_RECONNECT_ENABLED' in env(primary):
        require(forward_source is not None, 'image_only_predecessor')
        try:
            reader.run(['git', '-C', str(root), 'merge-base', '--is-ancestor',
                        RECONNECT_ACTIVATION, forward_source])
        except Refused:
            raise Refused('image_only_reconnect_ancestry') from None
    if attestation is not None:
        reference = attestation['from']
        forward = old_image if rollback else new_image
        baseline_render, _, _ = image_only_manifest(previous, installed_image, reference)
        rendered, desired, _ = image_only_manifest(previous, installed_image, new_image)
        inverse = rendered
        forward_render = rendered
        if rollback:
            forward_render, _, _ = image_only_manifest(previous, installed_image, forward)
        else:
            inverse, _, _ = image_only_manifest(previous, installed_image, attestation['inverse'])
    elif installed_image == old_image:
        rendered, desired, _ = image_only_manifest(previous, old_image, new_image)
    else:
        # A rollback restores the stored image; Helm history did not move.
        require(forward_source is None and installed_image == new_image, 'image_only_predecessor')
        rolled, _, _ = image_only_manifest(previous, new_image, old_image)
        previous, rendered, desired = rolled, previous, installed
    live = reader.reference_objects(sorted(desired))
    deployment = live[target]
    expected_env = containers(desired[target])
    observed_env = containers(deployment)
    require(expected_env.keys() == observed_env.keys()
            and all(env(expected_env[name], normalize_fieldrefs=True) ==
                    env(observed_env[name], normalize_fieldrefs=True) for name in expected_env),
            'reference_live_env_drift')

    def preview(image):
        patch = image_only_patch(deployment, old_image, image)
        command = ['kubectl', '-n', NS, 'patch', 'deployment', TARGET, '--type=json', '-p',
                   canonical(patch).decode(), '-o', 'json']
        admitted = json_read(reader.run([*command, '--dry-run=server']))
        expected_live = copy.deepcopy(deployment)
        expected_live['spec']['template']['spec']['containers'][0]['image'] = image
        require(body(admitted) == body(expected_live), 'image_only_admission_diff')
        return command, expected_live

    def other_workloads():
        return [body(reader.obj('ConfigMap', 'prod-omi-backend-config', NS)),
                body(reader.obj('Deployment', 'neg-coverage-exporter', 'prod-omi-monitoring'))]

    outside = other_workloads()
    require(all(doc is not None for doc in outside), 'image_only_scope_missing')
    command, expected_live = preview(new_image)
    if attestation is not None and not rollback:
        preview(attestation['inverse'])
        serving_pods(reader, deployment, 'backend-listen', attestation['baseline'], check_endpoints=True)
    require(other_workloads() == outside, 'image_only_scope_moved')
    require({k: image_only_version(v) for k, v in reader.reference_objects(sorted(desired)).items()} ==
            {k: image_only_version(v) for k, v in live.items()}, 'live_moved')
    require(release_revision(reader) == revision, 'release_revision_moved')
    proof = {'path': IMAGE_PATH, 'before': old_image, 'after': new_image,
             'before_manifest_sha256': sha(previous.encode()), 'after_manifest_sha256': sha(rendered.encode())}
    if attestation is not None:
        template = copy.deepcopy(deployment['spec']['template'])
        template['spec']['containers'][0]['image'] = reference
        proof.update(before=reference, after=forward, before_manifest_sha256=sha(baseline_render.encode()),
                     after_manifest_sha256=sha(forward_render.encode()),
                     inverse_manifest_sha256=sha(inverse.encode()), template_sha256=sha(canonical(template)),
                     attestation_sha256=sha(canonical(attestation)))
    return command, expected_live, desired, live, proof


def validate_image_only(attestation, image):
    require(isinstance(attestation, dict) and set(attestation) == {'from', 'baseline', 'inverse', 'source_sha'},
            'image_only_attestation')
    reference, inverse = attestation['from'], attestation['inverse']
    require(isinstance(reference, str)
            and (BACKEND_IMAGE_TAG.fullmatch(reference) or BACKEND_IMAGE_DIGEST.fullmatch(reference)),
            'image_only_predecessor')
    baseline = attestation['baseline']
    require(isinstance(baseline, dict) and 0 < len(baseline) <= 32
            and all(BACKEND_IMAGE_DIGEST.fullmatch(digest) and type(count) is int and count > 0
                    for digest, count in baseline.items()), 'image_only_baseline')
    require(isinstance(image, str) and BACKEND_IMAGE_DIGEST.fullmatch(image)
            and isinstance(inverse, str) and inverse in baseline and inverse != image and reference != image
            and isinstance(attestation['source_sha'], str) and SHA.fullmatch(attestation['source_sha']),
            'image_only_attestation')


def admit_image_only_digest(reader, image, attestation, control_sha, root, *, rollback=False):
    validate_image_only(attestation, image)
    source = attestation['source_sha']
    git = ['git', '-C', str(root)]
    require(reader.run([*git, 'cat-file', '-t', source]).strip() == b'commit', 'image_only_source')
    reader.run([*git, 'merge-base', '--is-ancestor', source, control_sha])
    for revision in REQUIRED_LISTEN_ANCESTORS:
        reader.run([*git, 'merge-base', '--is-ancestor', revision, source])
    if not rollback:
        observed = reader.run(['docker', 'buildx', 'imagetools', 'inspect', image,
                               '--format', '{{ index .Image.Config.Labels "org.opencontainers.image.revision" }}'])
        require(observed.decode().strip() == source, 'image_only_image_source')
    inverse = attestation['inverse']
    digest = reader.run(['gcloud', 'container', 'images', 'describe', inverse,
                         '--format=value(image_summary.digest)']).decode().strip()
    require(inverse.endswith('@' + digest) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest),
            'image_only_inverse_missing')


ATTESTED_INTENT = {'revision', 'image_diff', 'image', 'image_only', 'control_sha', 'operation'}
# An ordinary image_only_from deploy: the verified receipt's from->to digest proof,
# its observed Helm revision, and the candidate, image source and control commits.
ORDINARY_INTENT = {'revision', 'image_diff', 'image', 'source_sha', 'candidate_sha', 'control_sha', 'operation'}
ORDINARY_PROOF = {'path', 'before', 'after', 'before_manifest_sha256', 'after_manifest_sha256'}


def image_only_intent(environ):
    intent = json_read(environ['IMAGE_ONLY_PROOF'].encode())
    require(isinstance(intent, dict) and set(intent) - {'target'} in (ATTESTED_INTENT, ORDINARY_INTENT)
            and intent.get('target', SLOT_A) == TARGET
            and type(intent['revision']) is int and intent['revision'] > 0
            and intent['control_sha'] == environ['GITHUB_SHA']
            and intent['operation'] in {'deploy', 'rollback'}, 'image_only_proof')
    if 'image_only' not in intent:
        proof, image = intent['image_diff'], intent['image']
        require(intent['operation'] == 'deploy' and isinstance(proof, dict) and set(proof) == ORDINARY_PROOF
                and proof['path'] == IMAGE_PATH and isinstance(image, str) and BACKEND_IMAGE_DIGEST.fullmatch(image)
                and proof['after'] == image and isinstance(proof['before'], str) and proof['before'] != image
                and (BACKEND_IMAGE_TAG.fullmatch(proof['before']) or BACKEND_IMAGE_DIGEST.fullmatch(proof['before']))
                and all(isinstance(proof[key], str) and HASH.fullmatch(proof[key])
                        for key in ('before_manifest_sha256', 'after_manifest_sha256')), 'image_only_proof')
        require(all(isinstance(intent[key], str) and SHA.fullmatch(intent[key]) and intent[key] != '0' * 40
                    for key in ('source_sha', 'candidate_sha'))
                and intent['source_sha'] == environ['EXPECTED_SHA'], 'image_only_source')
        return intent
    validate_image_only(intent['image_only'], intent['image'])
    require(intent['image_only']['source_sha'] == environ['EXPECTED_SHA'], 'image_only_source')
    return intent


def admit_ordinary_digest(reader, intent, root):
    """The forward digest is built from the image source, which the reviewed control contains."""
    source, candidate, control = (intent[key] for key in ('source_sha', 'candidate_sha', 'control_sha'))
    git = ['git', '-C', str(root)]
    require(reader.run([*git, 'cat-file', '-t', source]).strip() == b'commit', 'image_only_source')
    reader.run([*git, 'merge-base', '--is-ancestor', source, candidate])
    reader.run([*git, 'merge-base', '--is-ancestor', candidate, control])
    for revision in REQUIRED_LISTEN_ANCESTORS:
        reader.run([*git, 'merge-base', '--is-ancestor', revision, source])
    observed = reader.run(['docker', 'buildx', 'imagetools', 'inspect', intent['image'],
                           '--format', '{{ index .Image.Config.Labels "org.opencontainers.image.revision" }}'])
    require(observed.decode().strip() == source, 'image_only_image_source')
    # The inverse stays pullable: the predecessor reference still names a registry digest.
    before = intent['image_diff']['before']
    digest = reader.run(['gcloud', 'container', 'images', 'describe', before,
                         '--format=value(image_summary.digest)']).decode().strip()
    require(re.fullmatch(r'sha256:[0-9a-f]{64}', digest)
            and (BACKEND_IMAGE_TAG.fullmatch(before) or before.endswith('@' + digest)), 'image_only_inverse_missing')


def apply_image_only(reader, environ):
    require(environ.get('GITHUB_REPOSITORY') == 'BasedHardware/omi'
            and environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and environ.get('GITHUB_REF') == 'refs/heads/main'
            and environ.get('GITHUB_RUN_ATTEMPT') == '1', 'image_only_workflow')
    require(not 13 <= time.gmtime().tm_hour < 22, 'image_only_peak')
    intent = image_only_intent(environ)
    require(reader.run(['kubectl', 'config', 'current-context']).decode().strip() ==
            'gke_based-hardware_us-central1_prod-omi-gke', 'cluster_binding')
    if 'image_only' not in intent:
        return apply_ordinary_image_only(reader, environ, intent)
    attestation, image, proof = (intent[key] for key in ('image_only', 'image', 'image_diff'))
    rollback = intent['operation'] == 'rollback'
    if not rollback:
        require(attestation['source_sha'] == environ['BACKEND_LISTEN_SOURCE_SHA'], 'image_only_source')
    admit_image_only_digest(reader, image, attestation, intent['control_sha'], Path('.'), rollback=rollback)
    before, after = (image, attestation['inverse']) if rollback else (attestation['from'], image)
    command, expected, _, _, observed_proof = image_only_plan(
        reader, intent['revision'], before, after, attestation=attestation, rollback=rollback)
    require(proof == observed_proof, 'image_only_proof_changed')
    require(not 13 <= time.gmtime().tm_hour < 22, 'image_only_peak')
    observed = json_read(reader.run(command))
    require(body(observed) == body(expected), 'image_only_live_diff')
    return {'image_diff': proof, 'image_only': attestation, 'operation': intent['operation']}


def apply_ordinary_image_only(reader, environ, intent):
    image, proof = intent['image'], intent['image_diff']
    require(intent['source_sha'] == environ['BACKEND_LISTEN_SOURCE_SHA'], 'image_only_source')
    admit_ordinary_digest(reader, intent, Path('.'))
    command, expected, _, _, observed_proof = image_only_plan(
        reader, intent['revision'], proof['before'], image, forward_source=intent['source_sha'])
    require(proof == observed_proof, 'image_only_proof_changed')
    require(not 13 <= time.gmtime().tm_hour < 22, 'image_only_peak')
    observed = json_read(reader.run(command))
    require(body(observed) == body(expected), 'image_only_live_diff')
    return {'image_diff': proof, 'operation': 'deploy', 'revision': intent['revision']}


def verify_image_only(reader, environ):
    intent = image_only_intent(environ)
    deployment = reader.obj('Deployment', TARGET, NS)
    image = intent['image_only']['inverse'] if intent['operation'] == 'rollback' else intent['image']
    require(release_revision(reader) == intent['revision']
            and deployment['spec']['template']['spec']['containers'][0]['image'] == image,
            'image_only_live_diff')
    pods = serving_pods(reader, deployment, 'backend-listen', image, check_endpoints=True)
    return {'ready_pods': len(pods), 'image': image}


def serving_pods(reader, deployment, primary, image, *, check_endpoints=False, strict_owner=False):
    """Read only the selected Ready pods and bind the running image digest."""
    meta, spec, status = deployment['metadata'], deployment['spec'], deployment['status']
    replicas = spec['replicas']
    require(type(replicas) is int and replicas > 0 and status.get('observedGeneration') == meta['generation']
            and all(status.get(field) == replicas for field in
                    ('replicas', 'updatedReplicas', 'readyReplicas', 'availableReplicas')), 'reference_not_ready')
    selector = spec['selector']
    labels = selector.get('matchLabels')
    require(set(selector) == {'matchLabels'} and isinstance(labels, dict) and labels
            and all(re.fullmatch(r'[A-Za-z0-9./_-]+', k) and re.fullmatch(r'[A-Za-z0-9._-]+', v)
                    for k, v in labels.items()), 'reference_selector_unknown')
    selected = ','.join(f'{key}={value}' for key, value in sorted(labels.items()))
    pods = json_read(reader.run(['kubectl', '-n', NS, 'get', 'pods', '--selector', selected, '-o', 'json']))['items']
    require(len(pods) == replicas, 'reference_pod_count')
    versions = {}
    counts = Counter()
    owners = set()
    for pod in pods:
        pod_meta = pod['metadata']
        ready = [condition for condition in pod['status']['conditions']
                 if condition.get('type') == 'Ready' and condition.get('status') == 'True']
        primary_status = [row for row in pod['status']['containerStatuses'] if row['name'] == primary]
        require(not pod_meta.get('deletionTimestamp') and len(ready) == 1 and len(primary_status) == 1
                and primary_status[0].get('ready') is True, 'reference_pod_not_ready')
        image_id = primary_status[0]['imageID'].removeprefix('docker-pullable://')
        require(image_id in image if isinstance(image, dict) else image_id == image, 'reference_serving_digest')
        counts[image_id] += 1
        owner = [row for row in pod_meta['ownerReferences']
                 if row.get('kind') == 'ReplicaSet' and row.get('controller') is True]
        require(len(owner) == 1, 'reference_pod_owner')
        if strict_owner:
            label = pod_meta.get('labels', {}).get('pod-template-hash')
            require(pod_meta['namespace'] == NS and isinstance(label, str)
                    and owner[0]['name'] == TARGET + '-' + label, 'image_only_pod_identity')
            strict_controller(pod_meta, 'apps/v1', 'ReplicaSet', owner[0]['name'], owner[0]['uid'])
        owners.add((owner[0]['name'], owner[0]['uid']))
        versions[pod_meta['name']] = version(pod)
    require(len(owners) == 1 and len(versions) == replicas, 'reference_pod_owner')
    name, uid = owners.pop()
    require(isinstance(name, str) and NAME.fullmatch(name), 'reference_pod_owner')
    if strict_owner:
        replica_sets = json_read(reader.run(
            ['kubectl', '-n', NS, 'get', 'replicasets', '--selector', selected, '-o', 'json']))['items']
        active = [rs for rs in replica_sets if rs['spec']['replicas'] > 0 or rs['status'].get('replicas', 0) > 0]
        require(len(active) == 1, 'image_only_replicaset_ambiguous')
        replica_set = active[0]
        require(replica_set.get('apiVersion') == 'apps/v1' and replica_set.get('kind') == 'ReplicaSet'
                and replica_set['metadata']['name'] == name, 'image_only_replicaset_identity')
        strict_controller(replica_set['metadata'], 'apps/v1', 'Deployment', TARGET, meta['uid'])
    else:
        replica_set = json_read(reader.run(['kubectl', '-n', NS, 'get', 'replicaset', name, '-o', 'json']))
    require(replica_set and replica_set['metadata']['uid'] == uid and any(
        owner.get('kind') == 'Deployment' and owner.get('uid') == meta['uid'] and owner.get('controller') is True
        for owner in replica_set['metadata'].get('ownerReferences', [])), 'reference_replicaset_owner')
    if isinstance(image, dict):
        require(counts == image, 'image_only_baseline_changed')
    if check_endpoints:
        slices = json_read(reader.run(['kubectl', '-n', NS, 'get', 'endpointslices', '-l',
                                      f'kubernetes.io/service-name={TARGET}', '-o', 'json']))['items']
        ready = set()
        for item in slices:
            for endpoint in item['endpoints']:
                conditions = endpoint.get('conditions', {})
                if conditions.get('ready') is not True or conditions.get('terminating') is True:
                    continue
                ref = endpoint.get('targetRef', {})
                require(ref.get('kind') == 'Pod' and ref.get('namespace') == NS,
                        'image_only_endpoint_owner')
                ready.add((ref['name'], ref['uid']))
        require(ready == {(name, meta['uid']) for name, meta in versions.items()}, 'image_only_endpoint_coverage')
    return (versions, replica_set) if strict_owner else versions


def chart_baseline(request):
    return 'image_only' in request and 'reference_helm_revision' not in request


def observed_revision(request):
    """Ordinary image-only evidence: the protected run observes the deployed Helm revision itself."""
    return 'image_only_from' in request and 'reference_helm_revision' not in request


def reference_scope(request):
    return 'reference_helm_revision' in request or chart_baseline(request) or observed_revision(request)


# The caller cannot read Helm release state, so it binds the current revision, not a number.
def observed_helm_args():
    return ['helm', '-n', NS, 'get', 'manifest', TARGET]


def baseline_helm_args(root, reference):
    chart = Path(root) / 'backend/charts/backend-listen'
    repository, separator, image = reference.rpartition('@' if '@' in reference else ':')
    pin = 'image.digest' if separator == '@' else 'image.tag'
    return ['helm', 'template', TARGET, str(chart), '-n', NS,
            '-f', str(chart / 'prod_omi_backend_listen_values.yaml'),
            '--set', f'image.repository={repository}', '--set', 'gcpProjectId=based-hardware',
            '--set', 'runtimeGcpProjectId=based-hardware', '--set-string', f'{pin}={image}', *slot_values(root, TARGET)]


def quantity(value):
    # The chart uses decimal CPU and binary memory. API serialization can
    # change the spelling (1.5Gi -> 1536Mi) while retaining the exact value.
    match = re.fullmatch(r'([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))([munkKMGTPE]i?|[eE][+-]?[0-9]{1,2})?',
                         str(value))
    require(match is not None, 'image_only_quantity')
    number, suffix = match.groups()
    if not suffix:
        return str(Fraction(number))
    if suffix.endswith('i'):
        require(suffix[0] in 'KMGTPE', 'image_only_quantity')
        multiplier = 1024 ** ('KMGTPE'.index(suffix[0]) + 1)
    else:
        exponents = {'n': -9, 'u': -6, 'm': -3, 'k': 3, 'M': 6, 'G': 9, 'T': 12, 'P': 15, 'E': 18}
        exponent = int(suffix[1:]) if len(suffix) > 1 else exponents.get(suffix)
        require(exponent is not None, 'image_only_quantity')
        multiplier = Fraction(10) ** exponent
    return str(Fraction(number) * multiplier)


def normalized_template(template):
    """Apply the apps/v1 PodTemplate defaults used by this chart, preserving all other fields."""
    result = copy.deepcopy(template)
    metadata = result.setdefault('metadata', {})
    if metadata.get('creationTimestamp') is None:
        metadata.pop('creationTimestamp', None)
    pod = result['spec']
    for key, value in {'dnsPolicy': 'ClusterFirst', 'restartPolicy': 'Always',
                       'schedulerName': 'default-scheduler', 'terminationGracePeriodSeconds': 30,
                       'securityContext': {}}.items():
        pod.setdefault(key, value)
    # API conversion serializes the deprecated alias alongside the canonical field.
    if 'serviceAccount' in pod:
        require(pod.pop('serviceAccount') == pod.get('serviceAccountName'), 'image_only_service_account')
    for category in ('containers', 'initContainers'):
        for container in pod.get(category, []):
            image = container['image']
            tag = image.rsplit('/', 1)[-1].rsplit(':', 1)
            container.setdefault('imagePullPolicy', 'Always' if '@' not in image and
                                 (len(tag) == 1 or tag[-1] == 'latest') else 'IfNotPresent')
            container.setdefault('terminationMessagePath', '/dev/termination-log')
            container.setdefault('terminationMessagePolicy', 'File')
            for limits in container.setdefault('resources', {}).values():
                for key, value in limits.items():
                    limits[key] = quantity(value)
            for port in container.get('ports', []):
                port.setdefault('protocol', 'TCP')
            env(container)  # Reject duplicate/invalid entries without changing list order.
            for entry in container.get('env', []):
                if 'valueFrom' not in entry:
                    entry.setdefault('value', '')
                elif 'fieldRef' in entry['valueFrom']:
                    entry['valueFrom']['fieldRef'].setdefault('apiVersion', 'v1')
            for key in ('livenessProbe', 'readinessProbe', 'startupProbe'):
                if key in container:
                    probe = container[key]
                    for field, value in {'timeoutSeconds': 1, 'periodSeconds': 10,
                                         'successThreshold': 1, 'failureThreshold': 3}.items():
                        probe.setdefault(field, value)
                    if 'httpGet' in probe:
                        probe['httpGet'].setdefault('scheme', 'HTTP')
                        probe['httpGet'].setdefault('path', '/')
            for hook in container.get('lifecycle', {}).values():
                if 'httpGet' in hook:
                    hook['httpGet'].setdefault('scheme', 'HTTP')
                    hook['httpGet'].setdefault('path', '/')
    for volume in pod.get('volumes', []):
        for key in ('configMap', 'secret', 'projected', 'downwardAPI'):
            if key in volume:
                volume[key].setdefault('defaultMode', 0o644)
    return canonical(result)


def deployment_spec(render):
    target = ('apps/v1', 'Deployment', NS, TARGET)
    require([key for key in render if key[1] == 'Deployment'] == [target], 'deployment_coverage')
    return render[target]['spec']


def strict_controller(meta, api, kind, name, uid):
    controllers = [owner for owner in meta.get('ownerReferences', []) if owner.get('controller') is True]
    require(len(controllers) == 1 and all(controllers[0].get(key) == value for key, value in
            {'apiVersion': api, 'kind': kind, 'name': name, 'uid': uid}.items()), 'image_only_controller')


def compare_live_baseline(reader, expected, inverse, count):
    deployment = reader.obj('Deployment', TARGET, NS)
    require(deployment is not None, 'image_only_deployment_missing')
    meta, spec = deployment['metadata'], deployment['spec']
    require(deployment.get('apiVersion') == 'apps/v1' and deployment.get('kind') == 'Deployment'
            and (meta['name'], meta['namespace']) == (TARGET, NS) and not meta.get('deletionTimestamp')
            and meta.get('labels', {}).get('app.kubernetes.io/managed-by') == 'Helm'
            and meta.get('annotations', {}).get('meta.helm.sh/release-name') == TARGET
            and meta.get('annotations', {}).get('meta.helm.sh/release-namespace') == NS,
            'image_only_release_owner')
    revision = meta['annotations'].get('deployment.kubernetes.io/revision')
    require(isinstance(revision, str) and re.fullmatch('[1-9][0-9]*', revision), 'image_only_deployment_revision')
    require(spec['selector'] == expected['selector'] and spec['replicas'] == count
            and expected.get('replicas', count) == count, 'image_only_deployment_scope')
    want = normalized_template(expected['template'])
    require(normalized_template(spec['template']) == want, 'image_only_deployment_template')

    pods, replica_set = serving_pods(reader, deployment, 'backend-listen', inverse, check_endpoints=True,
                                     strict_owner=True)
    rs_meta, rs_spec, rs_status = (replica_set[key] for key in ('metadata', 'spec', 'status'))
    template = copy.deepcopy(rs_spec['template'])
    pod_hash = template['metadata']['labels'].pop('pod-template-hash', None)
    require(isinstance(pod_hash, str) and re.fullmatch('[a-z0-9]{1,32}', pod_hash)
            and rs_meta['name'] == TARGET + '-' + pod_hash
            and rs_meta.get('labels', {}).get('pod-template-hash') == pod_hash
            and not rs_meta.get('deletionTimestamp') and rs_meta['namespace'] == NS
            and rs_meta.get('annotations', {}).get('deployment.kubernetes.io/revision') == revision,
            'image_only_replicaset_revision')
    selector = {'matchLabels': dict(spec['selector']['matchLabels'], **{'pod-template-hash': pod_hash})}
    require(rs_spec['selector'] == selector and rs_spec['replicas'] == count
            and rs_status.get('observedGeneration') == rs_meta['generation']
            and all(rs_status.get(key) == count for key in ('replicas', 'readyReplicas', 'availableReplicas')),
            'image_only_replicaset_scope')
    require(normalized_template(template) == want, 'image_only_replicaset_template')
    return version(deployment), rs_meta['name'], version(replica_set), pods


def produce_chart_baseline(request, reader, environ, root, private_spec, now):
    attestation = request['image_only']
    reference, inverse = attestation['from'], attestation['inverse']
    require(set(attestation['baseline']) == {inverse}, 'image_only_ambiguous_digest')
    count = attestation['baseline'][inverse]
    require(request['helm_args'] == baseline_helm_args('<candidate>', reference), 'request_argv_mismatch')
    if BACKEND_IMAGE_TAG.fullmatch(reference):
        digest = reader.run(['gcloud', 'container', 'images', 'describe', reference,
                             '--format=value(image_summary.digest)']).decode().strip()
        require(inverse == 'gcr.io/based-hardware/backend@' + digest, 'image_only_predecessor_digest')
    else:
        require(reference == inverse, 'image_only_predecessor_digest')

    revision = release_revision(reader)
    rendered = deployment_spec(documents(reader.run(baseline_helm_args(root, reference)).decode()))
    deployed = deployment_spec(documents(reader.run(
        ['helm', '-n', NS, 'get', 'manifest', TARGET, '--revision', str(revision)]).decode()))
    primary = rendered['template']['spec']['containers'][0]
    require(primary['name'] == 'backend-listen' and primary['image'] == reference, 'image_only_predecessor')
    require('STT_CAP_DISPATCH_ENFORCEMENT' in private_spec['keys'], 'required_policy_changed')
    require_private_references(primary, private_spec['keys'], private_spec['secretName'])
    require(deployed['selector'] == rendered['selector']
            and normalized_template(deployed['template']) == normalized_template(rendered['template']),
            'image_only_helm_template')
    snapshot = compare_live_baseline(reader, rendered, inverse, count)
    require(compare_live_baseline(reader, rendered, inverse, count) == snapshot, 'image_only_snapshot_moved')
    require(release_revision(reader) == revision, 'release_revision_moved')
    if BACKEND_IMAGE_TAG.fullmatch(reference):
        digest = reader.run(['gcloud', 'container', 'images', 'describe', reference,
                             '--format=value(image_summary.digest)']).decode().strip()
        require(inverse == 'gcr.io/based-hardware/backend@' + digest, 'image_only_predecessor_digest')

    deployment, replica_set_name, replica_set, _ = snapshot
    receipt = {key: request[key] for key in ('schema', 'request_id', 'expires', 'candidate_sha', 'control_sha',
                                           'target', 'namespace', 'bindings', 'dispatch_inputs', 'image')}
    receipt.update(created=now, run_id=environ['GITHUB_RUN_ID'], run_attempt=environ['GITHUB_RUN_ATTEMPT'],
                   request_sha256=sha(canonical(request)), helm_revision=revision,
                   baseline={'image_digest': inverse, 'deployment_template_matches': True,
                             'replica_set_template_matches': True, 'deployment_version': deployment,
                             'replica_set_name': replica_set_name, 'replica_set_version': replica_set},
                   read_count=reader.calls, read_bytes=reader.bytes)
    require(len(canonical(receipt)) <= MAX_RECEIPT, 'receipt_bound')
    return receipt


def changed_paths(old, new, prefix=''):
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        paths = []
        for key in sorted(set(old) | set(new)):
            require(isinstance(key, str) and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,180}', key), 'unsafe_field_name')
            paths.extend(changed_paths(old.get(key), new.get(key), prefix + '/' + key))
        require(len(paths) <= 4096, 'field_bound')
        return paths
    return [prefix or '/']


def validate_request(request, now):
    fields = {'schema', 'request_id', 'created', 'expires', 'state', 'consumer_sha256', 'candidate_sha',
              'control_sha', 'target', 'namespace', 'bindings', 'dispatch_inputs', 'image', 'image_tag',
              'helm_args', 'overlay_updated_at', 'overlay_state', 'release_actor', 'approvers'}
    state = request.get('state')
    require(state in {'requested', 'bound'}, 'overlay_replayed')
    if state == 'bound':
        fields |= {'run_id', 'run_attempt'}
    reference_revision = request.get('reference_helm_revision')
    if 'reference_helm_revision' in request:
        fields.add('reference_helm_revision')
        require(type(reference_revision) is int and reference_revision > 0, 'reference_revision_unknown')
    if 'image_only' in request:
        fields.add('image_only')
        require('image_only_from' not in request, 'image_only_attestation')
        validate_image_only(request['image_only'], request['image'])
    if 'image_only_from' in request:
        fields.add('image_only_from')
        # Without a caller-pinned revision the protected run binds the one it observes.
        predecessor = request['image_only_from']
        require(isinstance(predecessor, str) and predecessor != request.get('image')
                and (BACKEND_IMAGE_TAG.fullmatch(predecessor) or BACKEND_IMAGE_DIGEST.fullmatch(predecessor)),
                'image_only_predecessor')
    if 'ledger_binding' in request:
        fields.add('ledger_binding')
        require(isinstance(request['ledger_binding'], str) and HASH.fullmatch(request['ledger_binding']),
                'overlay_ledger_binding')
    require(set(request) == fields, 'overlay_request_schema')
    require(request.get('schema') == 1 and re.fullmatch('[0-9a-f]{32}', request.get('request_id', '')), 'overlay_request')
    require(type(request.get('created')) is int and type(request.get('expires')) is int
            and request['created'] <= now < request['expires'] <= request['created'] + 900, 'overlay_expired')
    require(request.get('target') == TARGET and request.get('namespace') == NS, 'overlay_target')
    require(all(isinstance(request.get(k), str) and SHA.fullmatch(request[k]) and request[k] != '0'*40
                for k in ('candidate_sha', 'control_sha')), 'overlay_source')
    require(HASH.fullmatch(request.get('consumer_sha256', '')), 'overlay_consumer_binding')
    require(request.get('release_actor') and request.get('approvers'), 'overlay_release_identity_unknown')
    require(isinstance(request['release_actor'], str) and re.fullmatch(r'[A-Za-z0-9-]+', request['release_actor'])
            and isinstance(request['approvers'], list) and 0 < len(request['approvers']) <= 8
            and all(isinstance(x, str) and re.fullmatch(r'[A-Za-z0-9-]+', x) for x in request['approvers']),
            'overlay_release_identity_unknown')
    require(re.fullmatch(r'gcr.io/based-hardware/backend@sha256:[0-9a-f]{64}', request['image'])
            and (request['image_tag'] == '' if 'image_only' in request
                 else re.fullmatch(r'[0-9a-f]{7,40}', request['image_tag'])), 'overlay_image_binding')
    require((request['overlay_state'] == 'references' and request['overlay_updated_at'] == '')
            if reference_scope(request) else
            (request['overlay_state'] in {'present', 'empty'}
             and isinstance(request['overlay_updated_at'], str) and bool(request['overlay_updated_at'])),
            'overlay_version_unknown')
    bindings = request.get('bindings')
    require(isinstance(bindings, dict) and set(bindings) == BINDING_FIELDS, 'overlay_tool_binding')
    for key, value in bindings.items():
        require(isinstance(value, str), 'overlay_tool_binding')
        if key.endswith('_sha256'):
            require(HASH.fullmatch(value), 'overlay_tool_binding')
        elif key == 'chart_tree':
            require(SHA.fullmatch(value), 'overlay_tool_binding')
        elif key == 'cluster_context':
            require(value == 'gke_based-hardware_us-central1_prod-omi-gke', 'overlay_tool_binding')
        else:
            require(re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+(?:[a-z0-9.+-]{0,40})?', value), 'overlay_tool_binding')
    inputs = request.get('dispatch_inputs')
    require(isinstance(inputs, dict) and set(inputs) == set(DISPATCH_DEFAULTS)
            and all(isinstance(v, str) and len(v) <= 512 for v in inputs.values()), 'overlay_dispatch_binding')
    for key in ('mode', 'environment', 'branch', 'helm_revision', 'listen_edge_image_digest', 'break_glass_lock'):
        require(inputs[key] == DISPATCH_DEFAULTS[key], 'overlay_dispatch_binding')
    require(inputs['expected_sha'] == request['candidate_sha'] and inputs['image_tag'] == request['image_tag'],
            'overlay_dispatch_binding')
    require(inputs['gateway_feature_mode'] in {'chart-default', 'disabled', 'gateway'}
            and inputs['chat_agent_route'] in {'chart-default', 'direct', 'gateway'}
            and inputs['allow_direct_model_exception'] in {'chart-default', 'true', 'false'}, 'overlay_dispatch_binding')
    for key in ('stt_service_models', 'translation_service_models'):
        require(re.fullmatch('[A-Za-z0-9_.,+-]{0,512}', inputs[key]), 'overlay_dispatch_binding')
    if 'image_only_from' in request or 'image_only' in request:
        require(all(inputs[key] == DISPATCH_DEFAULTS[key] for key in DISPATCH_DEFAULTS
                    if key not in ('expected_sha', 'image_tag')), 'image_only_overrides')
    require(isinstance(request['helm_args'], list) and all(isinstance(v, str) and '\n' not in v and '\0' not in v
                                                         for v in request['helm_args']), 'overlay_argv_binding')


def bindings(root, reader):
    scripts = Path(__file__).resolve().parent
    helm = shutil.which('helm')
    require(helm is not None, 'tool_missing')
    runtime_root = Path(os.environ['RUNNER_TEMP']) / 'listen-runtime'
    raw = (scripts / 'listen_runtime_manifest.json').read_bytes()
    observed = listen_runtime.running(raw, runtime_root)
    require(Path(helm).resolve() == runtime_root / 'helm/linux-amd64/helm', 'runtime_helm_path')
    values = (root / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml').read_bytes()
    if TARGET == SLOT_B:
        values += b'\0' + (root / SLOT_B_OVERLAY).read_bytes()
    return {
        'chart_tree': reader.run(['git', '-C', str(root), 'rev-parse', 'HEAD:backend/charts/backend-listen']).decode().strip(),
        'values_sha256': sha(values),
        'producer_sha256': sha(Path(__file__).read_bytes()),
        'env_helper_sha256': sha((scripts / 'listen_helm_env_overrides.py').read_bytes()),
        'workflow_sha256': sha((scripts.parent / 'workflows/gcp_backend_listen_helm.yml').read_bytes()),
        **observed,
        'helm_version': reader.run(['helm', 'version', '--template', '{{.Version}}']).decode().strip(),
        'cluster_context': reader.run(['kubectl', 'config', 'current-context']).decode().strip(),
    }


def verify_evidence_workflow(request, reader, environ, root):
    workflow_head = environ.get('GITHUB_WORKFLOW_SHA', '')
    if workflow_head == request['control_sha']:
        return
    require('image_only' in request and SHA.fullmatch(workflow_head), 'workflow_binding')
    git = ['git', '-C', str(root)]
    reader.run([*git, 'merge-base', '--is-ancestor', request['control_sha'], workflow_head])
    # The runtime executes before this check. Release must independently
    # verify the same controls before approving the protected evidence job.
    reader.run([*git, 'diff', '--quiet', '--no-ext-diff', request['control_sha'], workflow_head, '--',
                '.github/workflows/gcp_backend_listen_helm.yml',
                '.github/scripts/listen_overlay_evidence.py', '.github/scripts/listen_runtime.py',
                '.github/scripts/listen_runtime_manifest.json', '.github/scripts/listen_helm_env_overrides.py',
                '.github/actions/deploy-backend-stack/action.yml'])



def produce(request, reader, environ, root, private_file, overrides, now):
    validate_request(request, now)
    require(request['state'] == 'requested', 'request_already_bound')
    from listen_helm_env_overrides import load_values

    candidate = load_values(root / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml')
    reference_revision = request.get('reference_helm_revision')
    private_spec = candidate.get('privateSecretEnv') or {}
    if reference_scope(request):
        require(private_spec.get('keys') and not candidate.get('privateEnv') and '-f' not in overrides,
                'reference_inventory')
    else:
        require(not private_spec.get('keys'), 'evidence_retired_private_secret_env')
    require(environ.get('GITHUB_REPOSITORY') == 'BasedHardware/omi'
            and environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and environ.get('GITHUB_REF') == 'refs/heads/main'
            and environ.get('GITHUB_RUN_ATTEMPT') == '1', 'workflow_binding')
    verify_evidence_workflow(request, reader, environ, root)
    require(reader.run(['git', '-C', str(root), 'rev-parse', 'HEAD']).decode().strip() == request['candidate_sha'],
            'candidate_binding')
    actual_bindings = bindings(root, reader)
    require(actual_bindings == request['bindings'], 'tool_binding')
    require(actual_bindings['cluster_context'] == 'gke_based-hardware_us-central1_prod-omi-gke', 'cluster_binding')
    event = json_read(Path(environ['GITHUB_EVENT_PATH']).read_bytes())
    inputs = event.get('inputs', {})
    require(isinstance(inputs, dict), 'dispatch_binding')
    bound_inputs = request['dispatch_inputs']
    extra_inputs = {'evidence_request_id', 'evidence_request', 'control_sha', 'image_reference'}
    require(inputs.keys() <= bound_inputs.keys() | extra_inputs, 'dispatch_binding')
    # GitHub can omit blank inputs or serialize them as null.
    inputs = {key: '' if value is None else value for key, value in inputs.items()}
    if inputs.get('break_glass_lock') is False:
        inputs['break_glass_lock'] = 'false'
    require(inputs.get('evidence_request_id') == request['request_id']
            and inputs.get('control_sha', '') == ''
            and {key: inputs.get(key, '') for key in bound_inputs} == bound_inputs,
            'dispatch_binding')
    # The digest input rides beside the bound inputs: blank, or exactly the image this request names.
    require(inputs.get('image_reference', '') in ('', request['image']), 'dispatch_binding')
    if chart_baseline(request):
        require(json_read(inputs['evidence_request'].encode()) == request, 'dispatch_request_binding')
    raw = private_file.read_bytes()
    require(len(raw) <= MAX_BYTES, 'overlay_bound')
    # Import the trusted existing validator, not candidate code.
    from listen_helm_env_overrides import load_private_env
    private = load_private_env(private_file) if raw else {}
    require(request['overlay_state'] == ('present' if raw else 'references' if reference_scope(request) else 'empty'),
            'overlay_state_mismatch')
    image_tag = request['image_tag']
    attestation = request.get('image_only')
    if attestation is not None:
        if chart_baseline(request):
            require(not overrides and not raw, 'reference_overlay_injected')
            # The installed chart may predate the forward image. Both must be
            # on the reviewed control history, with their own exact bindings.
            reader.run(['git', '-C', str(root), 'merge-base', '--is-ancestor',
                        request['candidate_sha'], request['control_sha']])
            admit_image_only_digest(reader, request['image'], attestation, request['control_sha'], root)
            changes = reader.run(['git', '-C', str(root), 'status', '--porcelain=v1',
                                  '--untracked-files=all', '--ignored', '--', 'backend/charts/backend-listen'])
            require(not changes, 'image_only_chart_moved')
            return produce_chart_baseline(request, reader, environ, root, private_spec, now)
        admit_image_only_digest(reader, request['image'], attestation, request['candidate_sha'], root)
    else:
        require(re.fullmatch(r'[0-9a-f]{7,40}', image_tag), 'image_invalid')
        image_source = reader.run(['git', '-C', str(root), 'rev-parse', '--verify', image_tag + '^{commit}']).decode().strip()
        require(SHA.fullmatch(image_source), 'image_source_invalid')
        reader.run(['git', '-C', str(root), 'merge-base', '--is-ancestor', image_source, request['candidate_sha']])
        image_digest = reader.run(['gcloud', 'container', 'images', 'describe',
                                  'gcr.io/based-hardware/backend:' + image_tag,
                                  '--format=value(image_summary.digest)']).decode().strip()
        require(request['image'] == 'gcr.io/based-hardware/backend@' + image_digest, 'image_digest_mismatch')
    overlay = {'state': request['overlay_state'], 'updatedAt': request['overlay_updated_at'], 'sha256': sha(raw)}
    if 'image_only_from' in request or attestation is not None:
        reference_args = (observed_helm_args() if observed_revision(request) else
                          [*observed_helm_args(), '--revision', str(reference_revision)])
        require(request['helm_args'] == reference_args and not overrides, 'request_argv_mismatch')
        if observed_revision(request):
            reference_revision = release_revision(reader)
        # Forward to the admitted digest, the same reference the apply path patches in.
        before, after = ((attestation['from'], request['image']) if attestation is not None else
                         (request['image_only_from'], request['image']))
        _, _, desired, live, proof = image_only_plan(
            reader, reference_revision, before, after, attestation=attestation,
            forward_source=image_source if attestation is None else None, root=root)
        deployment = next(live[key] for key in live if key[1] == 'Deployment')
        require_private_references(containers(deployment)['containers/backend-listen'],
                                   private_spec['keys'], private_spec['secretName'])
        if attestation is None:
            prior_digest = reader.run(['gcloud', 'container', 'images', 'describe', request['image_only_from'],
                                       '--format=value(image_summary.digest)']).decode().strip()
            require(re.fullmatch(r'sha256:[0-9a-f]{64}', prior_digest)
                    and (BACKEND_IMAGE_TAG.fullmatch(request['image_only_from'])
                         or request['image_only_from'].endswith('@' + prior_digest)), 'image_digest_mismatch')
            serving_pods(reader, deployment, 'backend-listen', 'gcr.io/based-hardware/backend@' + prior_digest)
        coverage = compare(desired, live, desired, set(private_spec['keys']), references=True, image_only=True)
        for doc in coverage['documents']:
            changed = doc['kind'] == 'Deployment' and doc['name'] == TARGET
            doc.update(effect='changed' if changed else 'same', changes=[IMAGE_PATH] if changed else [])
        require(all(row['effect'] == 'same' for row in coverage['env']), 'reference_live_env_drift')
        receipt = {key: request[key] for key in ('schema', 'request_id', 'expires', 'candidate_sha', 'control_sha',
                                                'target', 'namespace', 'bindings', 'dispatch_inputs', 'image', 'helm_args')}
        receipt.update(created=now, overlay=overlay, run_id=environ['GITHUB_RUN_ID'],
                       run_attempt=environ['GITHUB_RUN_ATTEMPT'], coverage=coverage, helm_revision=reference_revision,
                       reference_helm_revision=reference_revision, image_diff=proof,
                       inverse=[proof['after'], proof['before']], read_count=reader.calls, read_bytes=reader.bytes)
        if observed_revision(request):
            # Only the observed revision is bound; the request never named one.
            receipt.pop('reference_helm_revision')
        if attestation is not None:
            receipt.update(image_only=attestation, inverse=[proof['after'], attestation['inverse']])
        require(len(canonical(receipt)) <= MAX_RECEIPT, 'receipt_bound')
        return receipt
    args = helm_args(root / 'backend/charts/backend-listen',
                     root / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml',
                     request['image_tag'], 'based-hardware', 'based-hardware', overrides, target=TARGET)
    canonical_args = [str(x).replace(str(private_file), '<private-overlay>').replace(str(root), '<candidate>')
                      for x in args]
    require(canonical_args == request['helm_args'], 'request_argv_mismatch')
    # No arbitrary caller argv: only the existing helper's generated overrides.
    base_args = list(args)
    if '-f' in overrides:
        require(overrides[-2:] == ['-f', str(private_file)], 'private_argv_binding')
        base_args = args[:-2]
    helm_revision = release_revision(reader)
    require(not reference_revision or helm_revision == reference_revision, 'reference_revision_mismatch')
    current = documents(reader.run(['helm', '-n', NS, 'get', 'manifest', TARGET]).decode())
    if reference_revision:
        baseline = current
    else:
        base = json_read(reader.run([*base_args, '--dry-run=client', '--output=json']))
        baseline = documents(base['manifest'] + ''.join('\n---\n' + h['manifest'] for h in base.get('hooks', [])))
    keys = sorted(set(baseline) | set(current))
    live = reader.reference_objects(keys) if reference_revision else {k: reader.obj(k[1], k[3], k[2]) for k in keys}
    before = {k: version(v) for k, v in live.items()}
    full = json_read(reader.run([*args, '--dry-run=client', '--output=json']))
    require(isinstance(full.get('manifest'), str) and isinstance(full.get('hooks', []), list), 'partial_render')
    rendered_hooks = ''.join('\n---\n' + h['manifest'] for h in full.get('hooks', []))
    if reference_revision:
        desired = documents(full['manifest'])
        hooks = documents(rendered_hooks)
        require(not (hooks.keys() & desired.keys()) and all(
            hook['kind'] == 'Pod' and hook['metadata'].get('annotations', {}).get('helm.sh/hook') == 'test'
            for hook in hooks.values()), 'reference_hook_unsupported')
        prior_hooks = documents(reader.run(['helm', '-n', NS, 'get', 'hooks', TARGET,
                                             '--revision', str(reference_revision)]).decode())
        require(hooks == prior_hooks, 'reference_hooks_changed')
        inverse = documents(reader.run(['helm', '-n', NS, 'get', 'manifest', TARGET,
                                        '--revision', str(reference_revision)]).decode())
        primary = compare_reference_render(desired, current, inverse, live, private_spec['keys'],
                                           private_spec['secretName'], 'gcr.io/based-hardware/backend:' + image_tag)
        deployment = next(live[key] for key in live if key[1] == 'Deployment')
        pods = serving_pods(reader, deployment, primary, request['image'])
        coverage = compare(desired, live, desired, set(private_spec['keys']), references=True)
        require(serving_pods(reader, deployment, primary, request['image']) == pods, 'reference_pods_moved')
    else:
        desired = documents(full['manifest'] + rendered_hooks)
        coverage = compare(desired, live, baseline, set(private))
    if reference_revision:
        require({k: version(doc) for k, doc in reader.reference_objects(keys).items()} == before, 'live_moved')
    else:
        for k in keys:
            require(version(reader.obj(k[1], k[3], k[2])) == before[k], 'live_moved')
    require(release_revision(reader) == helm_revision, 'release_revision_moved')
    receipt = {'schema': 1, 'request_id': request['request_id'], 'created': now, 'expires': request['expires'],
               'candidate_sha': request['candidate_sha'], 'control_sha': request['control_sha'],
               'target': TARGET, 'namespace': NS, 'bindings': actual_bindings, 'dispatch_inputs': request['dispatch_inputs'],
               'image': request['image'], 'helm_args': canonical_args, 'overlay': overlay,
               'run_id': environ['GITHUB_RUN_ID'], 'run_attempt': environ['GITHUB_RUN_ATTEMPT'],
               'coverage': coverage, 'helm_revision': helm_revision, 'read_count': reader.calls, 'read_bytes': reader.bytes}
    if reference_revision:
        receipt['reference_helm_revision'] = reference_revision
        receipt['inverse'] = ['helm', '-n', NS, 'rollback', TARGET, str(reference_revision), '--wait', '--timeout', '70m']
    require(len(canonical(receipt)) <= MAX_RECEIPT, 'receipt_bound')
    return receipt


def main():
    global TARGET
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['argv', 'produce', 'job', 'apply-image-only', 'verify-image-only'])
    p.add_argument('--root', type=Path, default=Path('.'))
    p.add_argument('--overrides-file', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--request', type=Path)
    p.add_argument('--private-file', type=Path)
    p.add_argument('--image-tag')
    p.add_argument('--image-reference')
    p.add_argument('--project', default='based-hardware')
    p.add_argument('--runtime-project', default='based-hardware')
    p.add_argument('--environment', default='prod')
    p.add_argument('--release')
    a = p.parse_args()
    def interrupted(_signum, _frame):
        raise Refused('interrupted')
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    signal.signal(signal.SIGALRM, interrupted)
    if a.mode != 'argv':
        signal.alarm(120)
    try:
        reader = None
        if a.mode != 'argv':
            reader = Reader()
            TARGET = active_target(reader)
        if a.mode == 'apply-image-only':
            print(canonical(apply_image_only(reader, os.environ)).decode())
            return 0
        if a.mode == 'verify-image-only':
            print(canonical(verify_image_only(reader, os.environ)).decode())
            return 0
        require(a.output is not None, 'output_required')
        if a.image_reference is not None:
            # The deploy passes one full reference; helm_args sets the repository and takes the pin.
            require(a.mode == 'argv' and a.image_tag is None, 'image_invalid')
            a.image_tag = image_pin(a.image_reference, a.project)
        overrides = a.overrides_file.read_text().splitlines() if a.overrides_file else []
        if a.mode == 'job':
            from listen_helm_env_overrides import (check_private_env_against_chart, check_translation_endpoint,
                                                 load_private_env, load_values, resolve_env_override_argv)
            event = json_read(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes())
            request = json_read(event['inputs']['evidence_request'].encode())
            validate_request(request, int(time.time()))
            os.umask(0o077)
            private_root = Path(os.environ['RUNNER_TEMP']) / 'listen-overlay-evidence'
            private_root.mkdir(mode=0o700, exist_ok=False)
            with tempfile.TemporaryDirectory(prefix='private-', dir=private_root) as tmp:
                private_file = Path(tmp) / 'overlay.yaml'
                overlay_text = os.environ.pop('LISTEN_PRIVATE_VALUES_YAML', '')
                require(request['overlay_state'] != 'references' or not overlay_text, 'reference_overlay_injected')
                private_file.write_text(overlay_text)
                values = load_values(a.root / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml')
                names = {'gateway_feature_mode': 'OMI_LLM_GATEWAY_FEATURE_MODE',
                         'chat_agent_route': 'OMI_LLM_CHAT_AGENT_ROUTE',
                         'allow_direct_model_exception': 'OMI_LLM_GATEWAY_ALLOW_DIRECT_MODEL_EXCEPTION',
                         'stt_service_models': 'STT_SERVICE_MODELS',
                         'translation_service_models': 'TRANSLATION_SERVICE_MODELS'}
                named = {v: request['dispatch_inputs'].get(k, '') for k, v in names.items()}
                private = load_private_env(private_file) if private_file.stat().st_size else {}
                if 'image_only_from' not in request and 'image_only' not in request:
                    check_private_env_against_chart(private, values, named)
                    check_translation_endpoint(values, named, private)
                    overrides = resolve_env_override_argv(values, named)
                if private_file.stat().st_size:
                    overrides += ['-f', str(private_file)]
                result = produce(request, reader, os.environ, a.root.resolve(), private_file, overrides, int(time.time()))
            data = canonical(result).decode() + '\n'
        elif a.mode == 'argv':
            data = '\n'.join(helm_args(a.root / 'backend/charts/backend-listen',
                                      a.root / f'backend/charts/backend-listen/{a.environment}_omi_backend_listen_values.yaml',
                                      a.image_tag, a.project, a.runtime_project, overrides, a.environment, a.release)) + '\n'
        else:
            result = produce(json_read(a.request.read_bytes()), reader, os.environ, a.root.resolve(),
                             a.private_file, overrides, int(time.time()))
            data = canonical(result).decode() + '\n'
        fd = os.open(a.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(data)
        return 0
    except Exception as error:
        # Never stringify an exception from YAML/Helm/subprocess/private data.
        print('LISTEN_OVERLAY_EVIDENCE_REFUSED', file=__import__('sys').stderr)
        if isinstance(error, Refused) and len(error.args) == 1 and re.fullmatch(r'image_only_[a-z_]+', error.args[0]):
            print(error.args[0], file=sys.stderr)
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
