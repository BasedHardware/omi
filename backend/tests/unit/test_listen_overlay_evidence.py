"""Private-render and evidence-mode boundaries; no network or live cluster."""

import copy
import importlib.util
import json
from pathlib import Path
import re
import sys
from unittest.mock import Mock, patch
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / '.github/scripts'
# A cold producer start measures ~1.5-2.2 s wall, 0.65 s of it CPU (macOS, 2026-12-13),
# because it boots an interpreter and imports yaml plus the listen runtime. CI's shard
# runs one pytest process per core, so the spawn competes with the whole suite: run
# 49126037264 attempt 1 shard 5/8 tripped a 5 s bound here and the same commit passed
# on attempt 2. The budget only has to bound a hang, and this file spawns the producer
# 16 times in one pytest process, so it also has to stay inside test.sh's 300 s
# per-file wall: 16 x 15 s = 240 s. That is still 7x the measured cold start.
SCRIPT_START_SECONDS = 15
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('listen_overlay_evidence', SCRIPTS / 'listen_overlay_evidence.py')
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


def test_evidence_resolves_the_live_slot_and_refuses_an_unfinished_rollout():
    service = next(url for url, target in evidence.ROUTE_TARGETS.items() if target == evidence.SLOT_B)
    from scripts.listen_canary_routes import RULE_PATHS

    rule = {'paths': sorted(RULE_PATHS), 'service': service}
    route = {
        'name': 'custom-domains-49a4',
        'fingerprint': 'test',
        'hostRules': [{'hosts': ['api.omi.me'], 'pathMatcher': 'api'}],
        'pathMatchers': [{'name': 'api', 'pathRules': [rule]}],
    }
    reader = Mock()
    reader.run.side_effect = [b'', json.dumps(route).encode()]
    assert evidence.active_target(reader) == evidence.SLOT_B
    rule['routeAction'] = {'weightedBackendServices': []}
    reader.run.side_effect = [b'', json.dumps(route).encode()]
    with pytest.raises(evidence.Refused, match='listen_route'):
        evidence.active_target(reader)
    reader.run.side_effect = [b'configmap/listen-weighted-rollout']
    with pytest.raises(evidence.Refused, match='unfinished_weighted_rollout'):
        evidence.active_target(reader)


def test_slot_b_deploy_argv_uses_the_slot_overlay_before_private_overrides():
    chart = ROOT / 'backend/charts/backend-listen'
    values = chart / 'prod_omi_backend_listen_values.yaml'
    args = evidence.helm_args(
        chart, values, 'a' * 7, 'based-hardware', 'based-hardware', ['-f', '<private>'], target=evidence.SLOT_B
    )
    assert args[5] == evidence.SLOT_B
    assert args[-6:] == [
        '-f',
        str(ROOT / 'backend/deploy/listen-canary-slot-b.values.yaml'),
        '--set',
        'autoscaling.enabled=true',
        '-f',
        '<private>',
    ]


def deployment(secret='kept-private', *, resource_version='10'):
    return {
        'apiVersion': 'apps/v1',
        'kind': 'Deployment',
        'metadata': {
            'name': evidence.TARGET,
            'namespace': evidence.NS,
            'uid': 'uid',
            'generation': 3,
            'resourceVersion': resource_version,
        },
        'spec': {
            'replicas': 2,
            'template': {
                'spec': {
                    'nodeSelector': {'pool': 'listen'},
                    'containers': [
                        {
                            'name': 'listen',
                            'envFrom': [{'configMapRef': {'name': 'public-config'}}],
                            'env': [
                                {'name': 'STT_CAP_DISPATCH_ENFORCEMENT', 'value': 'true'},
                                {'name': 'PRIVATE_TOKEN', 'value': secret},
                            ],
                        }
                    ],
                    'initContainers': [{'name': 'init', 'env': [{'name': 'MODE', 'value': 'ready'}]}],
                }
            },
        },
    }


def indexed(doc):
    return evidence.documents(yaml.safe_dump(doc))


@pytest.fixture(scope='module')
def exporter_deployments():
    chart = ROOT / 'backend/charts/monitoring/neg-coverage-exporter'
    rendered = subprocess.check_output(
        [
            'helm',
            'template',
            'prod-omi-neg-coverage-exporter',
            str(chart),
            '--namespace',
            'prod-omi-monitoring',
            '-f',
            str(chart / 'prod-values.yaml'),
            '--set-string',
            'image.digest=sha256:' + 'a' * 64,
            '--set-string',
            'image.tag=',
        ],
        text=True,
        timeout=15,
    )
    return {
        ('Deployment', doc['metadata']['name'], 'prod-omi-monitoring'): doc
        for doc in yaml.safe_load_all(rendered)
        if doc and doc['kind'] == 'Deployment'
    }


@pytest.mark.parametrize(
    ('rollback', 'fault'),
    [
        (rollback, fault)
        for rollback in (False, True)
        for fault in (None, 'admission', 'sibling', 'reconnect', 'ambiguous', 'missing-exporter', 'hpa-spec')
    ]
    + [(True, 'reversed'), (False, 'reconnect-ancestry'), (False, 'reconnect-drift')],
)
def test_image_only_reference_render_and_server_dry_run(rollback, fault, exporter_deployments):
    old = 'gcr.io/based-hardware/backend:96f0631'
    new = 'gcr.io/based-hardware/backend:6790e95'
    before, after = (new, old) if rollback else (old, new)
    installed = deployment()
    primary = installed['spec']['template']['spec']['containers'][0]
    primary.update(name='backend-listen', image=old)
    primary['env'] += [
        {'name': 'SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'value': 'false'},
    ]
    if fault in {'reconnect', 'reconnect-ancestry', 'reconnect-drift'}:
        primary['env'].append({'name': 'LISTEN_BATCH_RECONNECT_ENABLED', 'value': 'true'})
    if fault == 'ambiguous':
        installed['spec']['template']['spec']['initContainers'][0]['image'] = old
    target = next(iter(indexed(installed)))
    hpa = {
        'apiVersion': 'autoscaling/v2',
        'kind': 'HorizontalPodAutoscaler',
        'metadata': {'name': evidence.TARGET, 'namespace': evidence.NS},
        'spec': {'minReplicas': 32, 'maxReplicas': 60},
    }
    hpa_key = next(iter(indexed(hpa)))
    raw = yaml.safe_dump_all([installed, hpa])
    live = copy.deepcopy(installed)
    live['spec']['template']['spec']['containers'][0]['image'] = before
    if fault == 'reconnect-drift':
        live['spec']['template']['spec']['containers'][0]['env'][-1]['value'] = 'false'
    admitted = copy.deepcopy(live)
    admitted['spec']['template']['spec']['containers'][0]['image'] = after
    if fault == 'admission':
        admitted['spec']['template']['spec']['nodeSelector']['pool'] = 'another-pool'
    calls = []
    scopes = []

    class Reader:
        def run(self, argv):
            calls.append(argv)
            if argv[0] == 'helm':
                return raw.encode()
            if argv[0] == 'git':
                assert argv[3:] == ['merge-base', '--is-ancestor', evidence.RECONNECT_ACTIVATION, 'b' * 40]
                if fault == 'reconnect-ancestry':
                    raise evidence.Refused('read_failed')
                return b''
            assert argv[-1] == '--dry-run=server'
            return json.dumps(admitted).encode()

        def reference_objects(self, keys):
            assert set(keys) == {target, hpa_key}
            live_hpa = copy.deepcopy(hpa)
            self.hpa_reads = getattr(self, 'hpa_reads', 0) + 1
            live_hpa['metadata'].update(uid='hpa-uid', resourceVersion=str(self.hpa_reads))
            live_hpa['status'] = {'currentReplicas': 32, 'observedGeneration': self.hpa_reads}
            if fault == 'hpa-spec' and self.hpa_reads == 2:
                live_hpa['spec']['maxReplicas'] = 61
            return {target: live, hpa_key: live_hpa}

        def obj(self, kind, name, namespace):
            key = (kind, name, namespace)
            scopes.append(key)
            if key == ('ConfigMap', 'prod-omi-backend-config', 'prod-omi-backend'):
                return {'data': len(scopes) if fault == 'sibling' else 'unchanged'}
            return None if fault == 'missing-exporter' else exporter_deployments.get(key)

    with patch.object(evidence, 'release_revision', return_value=936):
        if fault:
            forward_source = 'b' * 40 if fault in {'reversed', 'reconnect-ancestry', 'reconnect-drift'} else None
            reasons = {
                'reversed': 'image_only_predecessor',
                'reconnect-ancestry': 'image_only_reconnect_ancestry',
                'reconnect-drift': 'reference_live_env_drift',
                'missing-exporter': 'image_only_scope_missing',
                'hpa-spec': 'live_moved',
            }
            with pytest.raises(evidence.Refused, match=reasons.get(fault)):
                evidence.image_only_plan(Reader(), 936, before, after, forward_source=forward_source)
            return
        command, _, desired, observed, proof = evidence.image_only_plan(Reader(), 936, before, after)
    coverage = evidence.compare(desired, observed, desired, set(), image_only=True)
    hpa_doc = next(doc for doc in coverage['documents'] if doc['kind'] == hpa['kind'])
    assert hpa_doc['live_version'] == {'uid': 'hpa-uid', 'spec_sha256': evidence.sha(evidence.canonical(hpa['spec']))}
    assert len(calls) == 2 and calls[-1] == [*command, '--dry-run=server']
    assert json.loads(command[8]) == [
        {'op': 'test', 'path': '/metadata/uid', 'value': 'uid'},
        {'op': 'test', 'path': '/metadata/resourceVersion', 'value': '10'},
        {'op': 'test', 'path': evidence.IMAGE_PATH, 'value': before},
        {'op': 'replace', 'path': evidence.IMAGE_PATH, 'value': after},
    ]
    expected = raw.replace(old, new)
    assert proof['before_manifest_sha256'] == evidence.sha((expected if rollback else raw).encode())
    assert proof['after_manifest_sha256'] == evidence.sha((raw if rollback else expected).encode())
    assert desired == evidence.documents(raw if rollback else expected)
    assert (
        scopes
        == [
            ('ConfigMap', 'prod-omi-backend-config', 'prod-omi-backend'),
            ('Deployment', 'neg-coverage-exporter', 'prod-omi-monitoring'),
        ]
        * 2
    )


@pytest.mark.parametrize(
    'drift', [None, 'second-key', 'secret', 'live-env', 'field-path', 'field-version', 'image', 'inverse', 'missing']
)
def test_reference_render_proves_only_reconnect_without_exporting_references(drift):
    image = 'gcr.io/based-hardware/backend:96f0631'
    before = deployment()
    main = before['spec']['template']['spec']['containers'][0]
    main['image'] = image
    main['env'][1] = {
        'name': 'PRIVATE_TOKEN',
        'valueFrom': {'secretKeyRef': {'name': 'test-secret', 'key': 'PRIVATE_TOKEN', 'optional': False}},
    }
    policy = main['env'][0]['name']
    main['env'][0] = {
        'name': policy,
        'valueFrom': {'secretKeyRef': {'name': 'test-secret', 'key': policy, 'optional': False}},
    }
    main['env'].append(
        {
            'name': 'ROLLOUT_POD_TEMPLATE_HASH',
            'valueFrom': {'fieldRef': {'fieldPath': "metadata.labels['pod-template-hash']"}},
        }
    )
    wanted, live, inverse = (copy.deepcopy(before) for _ in range(3))
    field = live['spec']['template']['spec']['containers'][0]['env'][-1]['valueFrom']['fieldRef']
    field['apiVersion'] = 'v2' if drift == 'field-version' else 'v1'
    if drift == 'field-path':
        field['fieldPath'] = 'metadata.name'
    wanted_main = wanted['spec']['template']['spec']['containers'][0]
    wanted_main['env'].append({'name': 'LISTEN_BATCH_RECONNECT_ENABLED', 'value': 'true'})
    if drift == 'second-key':
        wanted_main['env'].append({'name': 'EXTRA', 'value': 'true'})
    elif drift == 'secret':
        wanted_main['env'][1]['valueFrom']['secretKeyRef']['name'] = 'other-secret'
    elif drift == 'live-env':
        live['spec']['template']['spec']['initContainers'][0]['env'][0]['value'] = 'false'
    elif drift == 'image':
        wanted_main['image'] = 'gcr.io/based-hardware/backend:1234567'
    elif drift == 'inverse':
        inverse['spec']['replicas'] += 1
    observed = indexed(live) if drift != 'missing' else {}
    private_keys = [policy, 'PRIVATE_TOKEN']
    args = (indexed(wanted), indexed(before), indexed(inverse), observed, private_keys, 'test-secret', image)
    if drift is None:
        assert evidence.compare_reference_render(*args) == 'listen'
        coverage = evidence.compare(args[0], args[3], args[0], set(private_keys), references=True)
        assert [(row['key'], row['effect']) for row in coverage['env'] if row['effect'] != 'same'] == [
            ('LISTEN_BATCH_RECONNECT_ENABLED', 'added')
        ]
    else:
        with pytest.raises(evidence.Refused):
            evidence.compare_reference_render(*args)


@pytest.mark.parametrize('fault', [None, 'shadow-pod', 'digest', 'foreign-owner', 'not-ready'])
def test_reference_image_must_be_running_on_all_ready_pods(fault):
    image = 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64
    live = deployment()
    live['spec'].update(replicas=1, selector={'matchLabels': {'app': 'listen'}})
    live['status'] = {
        'observedGeneration': 3,
        'replicas': 1,
        'updatedReplicas': 1,
        'readyReplicas': 1,
        'availableReplicas': 1,
    }
    pod = {
        'metadata': {
            'name': 'listen-pod',
            'uid': 'pod-uid',
            'resourceVersion': '12',
            'ownerReferences': [{'kind': 'ReplicaSet', 'name': 'listen-rs', 'uid': 'rs-uid', 'controller': True}],
        },
        'status': {
            'conditions': [{'type': 'Ready', 'status': 'False' if fault == 'not-ready' else 'True'}],
            'containerStatuses': [
                {'name': 'listen', 'ready': True, 'imageID': image if fault != 'digest' else image[:-1] + 'b'}
            ],
        },
    }
    replica_set = {
        'metadata': {
            'uid': 'rs-uid',
            'ownerReferences': [
                {'kind': 'Deployment', 'controller': True, 'uid': 'foreign' if fault == 'foreign-owner' else 'uid'}
            ],
        }
    }
    with patch.object(
        evidence.Reader,
        'run',
        side_effect=[
            json.dumps({'items': [pod, pod] if fault == 'shadow-pod' else [pod]}).encode(),
            json.dumps(replica_set).encode(),
        ],
    ):
        if fault is None:
            assert evidence.serving_pods(evidence.Reader(), live, 'listen', image) == {
                'listen-pod': {'uid': 'pod-uid', 'generation': None, 'resourceVersion': '12'}
            }
        else:
            with pytest.raises(evidence.Refused):
                evidence.serving_pods(evidence.Reader(), live, 'listen', image)


def test_reference_snapshot_batches_durable_objects_without_widening_scope():
    docs = [
        {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': 'listen', 'namespace': evidence.NS}},
        deployment(),
    ]
    keys = [(doc['apiVersion'], doc['kind'], evidence.NS, doc['metadata']['name']) for doc in docs]
    with patch.object(evidence.Reader, 'run', return_value=json.dumps({'kind': 'List', 'items': docs}).encode()) as run:
        assert evidence.Reader().reference_objects(keys) == dict(zip(keys, docs))
        run.assert_called_once_with(
            [
                'kubectl',
                '-n',
                evidence.NS,
                'get',
                'Service/listen',
                'Deployment.v1.apps/' + evidence.TARGET,
                '-o',
                'json',
            ]
        )
    with patch.object(evidence.Reader, 'run', return_value=json.dumps(docs[0]).encode()):
        with pytest.raises(evidence.Refused, match='reference_live_document_missing'):
            evidence.Reader().reference_objects(keys)


def test_private_value_never_leaves_complete_comparison():
    before = deployment('old-private-value')
    wanted = deployment('new-private-value')
    base = deployment('chart-value')
    result = evidence.compare(indexed(wanted), indexed(before), indexed(base), {'PRIVATE_TOKEN'})
    encoded = json.dumps(result)
    for forbidden in ('old-private-value', 'new-private-value', 'chart-value', 'public-config'):
        assert forbidden not in encoded
    assert result['complete'] is True
    assert result['containers'] == ['containers/listen', 'initContainers/init']
    assert {(r['key'], r['effect']) for r in result['env']} == {
        ('MODE', 'same'),
        ('PRIVATE_TOKEN', 'changed'),
        ('STT_CAP_DISPATCH_ENFORCEMENT', 'same'),
    }
    assert result['documents'][0]['changes'] == []


@pytest.mark.parametrize('change', ['container', 'init-container', 'duplicate-env', 'policy', 'private-annotation'])
def test_incomplete_or_privacy_widening_render_refuses(change):
    live, wanted, base = deployment(), deployment(), deployment()
    pod = wanted['spec']['template']['spec']
    if change == 'container':
        pod['containers'].append({'name': 'unexpected'})
    elif change == 'init-container':
        pod['initContainers'] = []
    elif change == 'duplicate-env':
        pod['containers'][0]['env'].append({'name': 'PRIVATE_TOKEN', 'value': 'do-not-echo'})
    elif change == 'policy':
        pod['containers'][0]['env'][0]['value'] = 'false'
    else:
        wanted['metadata']['annotations'] = {'wrong': 'do-not-echo'}
    with pytest.raises(evidence.Refused):
        evidence.compare(indexed(wanted), indexed(live), indexed(base), {'PRIVATE_TOKEN'})


@pytest.mark.parametrize('kind', ['Secret', 'ExternalSecret', 'UnknownWriter'])
def test_unsupported_documents_never_become_partial_coverage(kind):
    with pytest.raises(evidence.Refused, match='unsupported_document'):
        evidence.documents(yaml.safe_dump({'apiVersion': 'v1', 'kind': kind, 'metadata': {'name': 'do-not-export'}}))


def test_duplicate_documents_and_duplicate_yaml_keys_refuse():
    data = yaml.safe_dump(deployment())
    with pytest.raises(evidence.Refused, match='duplicate_document'):
        evidence.documents(data + '\n---\n' + data)
    with pytest.raises(evidence.Refused, match='duplicate_key'):
        evidence.documents('kind: Service\nkind: Secret\n')


def test_full_hpa_replica_node_and_envfrom_effects_are_covered_without_values():
    old, desired = deployment(), deployment()
    desired['spec']['replicas'] = 3
    desired['spec']['template']['spec']['nodeSelector'] = {'pool': 'changed-private-looking-pool'}
    desired['spec']['template']['spec']['containers'][0]['envFrom'] = []
    result = evidence.compare(indexed(desired), indexed(old), indexed(desired), {'PRIVATE_TOKEN'})
    paths = result['documents'][0]['changes']
    assert '/spec/replicas' in paths
    assert '/spec/template/spec/nodeSelector/pool' in paths
    assert '/spec/template/spec/containers' in paths
    assert 'changed-private-looking-pool' not in json.dumps(result)
    hpa_before = {'spec': {'behavior': {'scaleDown': {'stabilizationWindowSeconds': 60}}, 'metrics': [1]}}
    hpa_after = copy.deepcopy(hpa_before)
    hpa_after['spec']['metrics'] = [2]
    assert evidence.changed_paths(hpa_before, hpa_after) == ['/spec/metrics']


def test_canonical_argv_preserves_override_order_and_uses_exact_same_deploy_prefix():
    args = evidence.helm_args(
        'chart',
        'values',
        'a' * 7,
        'based-hardware',
        'based-hardware',
        ['--set-string', 'env[0].value=off', '-f', '/private/file'],
    )
    assert args[-4:] == ['--set-string', 'env[0].value=off', '-f', '/private/file']
    dry = [*args, '--dry-run=client', '--output=json']
    assert dry[:-2] == args
    assert args[:6] == ['helm', '-n', evidence.NS, 'upgrade', '--install', evidence.TARGET]


def test_version_binds_uid_generation_and_resource_version():
    assert evidence.version(deployment()) == {'uid': 'uid', 'generation': 3, 'resourceVersion': '10'}
    doc = deployment()
    del doc['metadata']['resourceVersion']
    with pytest.raises(evidence.Refused):
        evidence.version(doc)


def test_rendered_key_union_includes_removed_and_added_keys():
    old, desired = deployment(), deployment()
    old['spec']['template']['spec']['containers'][0]['env'].append({'name': 'REMOVED', 'value': 'x'})
    desired['spec']['template']['spec']['containers'][0]['env'].append({'name': 'ADDED', 'value': 'y'})
    result = evidence.compare(indexed(desired), indexed(old), indexed(desired), {'PRIVATE_TOKEN'})
    assert ('REMOVED', 'removed') in {(r['key'], r['effect']) for r in result['env']}
    assert ('ADDED', 'added') in {(r['key'], r['effect']) for r in result['env']}


@pytest.mark.parametrize('references', [False, True, 'image-only', 'digest', 'observed'])
@pytest.mark.parametrize(
    'fault, break_glass_lock, blank_inputs',
    [
        (None, 'false', 'empty'),
        (None, False, 'empty'),
        (None, False, 'omitted'),
        (None, False, 'null'),
        ('unknown-input', 'false', 'omitted'),
        ('nonempty-revision', 'false', 'null'),
        ('dispatch-binding', True, 'empty'),
        ('dispatch-binding', 0, 'empty'),
        ('live-movement', 'false', 'empty'),
        ('wrong-source', 'false', 'empty'),
        ('wrong-image', 'false', 'empty'),
        ('wrong-attempt', 'false', 'empty'),
        ('helm-movement', 'false', 'empty'),
        ('missing-runtime', 'false', 'empty'),
        ('foreign-image-reference', 'false', 'empty'),
    ],
)
def test_complete_producer_uses_only_bounded_reads_and_refuses_changed_binding(
    tmp_path, fault, break_glass_lock, blank_inputs, references
):
    digest_only = references == 'digest'
    observed = references == 'observed'
    image_only = references in {'image-only', 'digest', 'observed'}
    private_file = tmp_path / 'private.yaml'
    private_file.write_text('privateEnv:\n  PRIVATE_TOKEN: "never-publish-this-value"\n')
    event_file = tmp_path / 'event.json'
    inputs = dict(evidence.DISPATCH_DEFAULTS, expected_sha='b' * 40, image_tag='b' * 7)
    event_file.write_text(json.dumps({'inputs': {**inputs, 'evidence_request_id': 'a' * 32, 'control_sha': ''}}))
    req = {
        'schema': 1,
        'request_id': 'a' * 32,
        'created': 100,
        'expires': 1000,
        'candidate_sha': 'b' * 40,
        'control_sha': 'c' * 40,
        'target': evidence.TARGET,
        'namespace': evidence.NS,
        'bindings': {
            k: (
                'b' * 40
                if k == 'chart_tree'
                else (
                    'gke_based-hardware_us-central1_prod-omi-gke'
                    if k == 'cluster_context'
                    else '3.1.0' if k.endswith('version') else 'd' * 64
                )
            )
            for k in evidence.BINDING_FIELDS
        },
        'state': 'requested',
        'consumer_sha256': 'f' * 64,
        'release_actor': 'release-owner',
        'approvers': ['release-owner'],
        'helm_args': [],
        'dispatch_inputs': inputs,
        'overlay_updated_at': '2026-11-15T15:00:00Z',
        'overlay_state': 'present',
        'image': 'gcr.io/based-hardware/backend@sha256:' + 'e' * 64,
        'image_tag': 'b' * 7,
    }
    environment = {
        'GITHUB_REPOSITORY': 'BasedHardware/omi',
        'GITHUB_EVENT_NAME': 'workflow_dispatch',
        'GITHUB_REF': 'refs/heads/main',
        'GITHUB_WORKFLOW_SHA': 'c' * 40,
        'GITHUB_EVENT_PATH': str(event_file),
        'GITHUB_RUN_ID': '123',
        'GITHUB_RUN_ATTEMPT': '2' if fault == 'wrong-attempt' else '1',
    }

    predecessor = deployment('prior-private-value')
    if references:
        req.update(reference_helm_revision=1, overlay_updated_at='', overlay_state='references')
        private_file.write_text('')
        primary = predecessor['spec']['template']['spec']['containers'][0]
        primary['image'] = 'gcr.io/based-hardware/backend:' + req['image_tag']
        if image_only:
            primary.update(name='backend-listen', image='gcr.io/based-hardware/backend:96f0631')
            if digest_only:
                inverse = 'gcr.io/based-hardware/backend@sha256:' + 'e' * 64
                req.update(
                    image_only={
                        'from': primary['image'],
                        'baseline': {inverse: 16, 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64: 24},
                        'inverse': inverse,
                        'source_sha': 'b' * 40,
                    },
                    image_tag='',
                    image='gcr.io/based-hardware/backend@sha256:' + 'f' * 64,
                )
                inputs['image_tag'] = ''
                event_file.write_text(json.dumps({'inputs': {**inputs, 'evidence_request_id': 'a' * 32}}))
            else:
                req['image_only_from'] = primary['image']
                if observed:
                    # Ordinary request from a caller that cannot read Helm release state.
                    del req['reference_helm_revision']
        for row in primary['env']:
            key = row['name']
            row.clear()
            row.update(name=key, valueFrom={'secretKeyRef': {'name': 'test-secret', 'key': key, 'optional': False}})
    candidate = copy.deepcopy(predecessor)
    candidate['spec']['template']['spec']['containers'][0]['env'].append(
        {'name': 'LISTEN_BATCH_RECONNECT_ENABLED', 'value': 'true'}
    )

    class Fake:
        calls = 0
        bytes = 0

        def __init__(self):
            self.commands = []
            self.objects = 0

        def run(self, args):
            self.commands.append(args)
            self.calls += 1
            if args[0] == 'git':
                if 'merge-base' in args:
                    return b''
                if 'cat-file' in args:
                    assert digest_only
                    return b'commit'
                return (('0' if fault == 'wrong-source' else 'b') * 40).encode()
            if args[0] == 'docker':
                assert digest_only and args[4] == req['image']
                return b'b' * 40
            if args[0] == 'gcloud':
                if digest_only:
                    assert args[4] == req['image_only']['inverse']
                return ('sha256:' + ('0' if fault == 'wrong-image' else 'e') * 64).encode()
            if 'history' in args:
                n = getattr(self, 'histories', 0) + 1
                self.histories = n
                return json.dumps(
                    [{'status': 'deployed', 'revision': 2 if fault == 'helm-movement' and n > 1 else 1}]
                ).encode()
            if 'get' in args:
                if 'hooks' in args:
                    return b''
                return yaml.safe_dump(predecessor).encode()
            if image_only and args[0] == 'kubectl':
                assert args[-1] == '--dry-run=server'
                admitted = copy.deepcopy(predecessor)
                admitted['spec']['template']['spec']['containers'][0]['image'] = json.loads(args[8])[-1]['value']
                return json.dumps(admitted).encode()
            assert args[0] == 'helm' and args[-2:] == ['--dry-run=client', '--output=json']
            value = 'never-publish-this-value' if '-f' in args[-4:] else 'chart-private-default'
            return json.dumps(
                {
                    'manifest': yaml.safe_dump(candidate if references else deployment(value)),
                    'hooks': [],
                    'info': {'notes': 'never-publish-notes'},
                    'ignored': 'never-publish-extra',
                }
            ).encode()

        def obj(self, *args):
            self.objects += 1
            observed = copy.deepcopy(predecessor)
            if fault == 'live-movement' and self.objects > 1:
                observed['metadata']['resourceVersion'] = '11'
            return observed

        def reference_objects(self, keys):
            return {key: self.obj() for key in keys}

    req['helm_args'] = evidence.helm_args(
        '<candidate>/backend/charts/backend-listen',
        '<candidate>/backend/charts/backend-listen/prod_omi_backend_listen_values.yaml',
        'b' * 7,
        'based-hardware',
        'based-hardware',
        [] if references else ['-f', '<private-overlay>'],
    )
    if image_only:
        req['helm_args'] = ['helm', '-n', evidence.NS, 'get', 'manifest', evidence.TARGET, '--revision', '1']
    if observed:
        req['helm_args'] = ['helm', '-n', evidence.NS, 'get', 'manifest', evidence.TARGET]
    if fault == 'missing-runtime':
        del req['bindings']['runtime_manifest_sha256']
    # The digest input is not one of the bound dispatch inputs: it may only repeat the request's image.
    event = json.loads(event_file.read_text())
    event['inputs']['break_glass_lock'] = break_glass_lock
    event['inputs']['image_reference'] = (
        'gcr.io/based-hardware/backend@sha256:' + '9' * 64
        if fault == 'foreign-image-reference'
        else req['image'] if digest_only else ''
    )
    if blank_inputs == 'omitted':
        event['inputs'] = {key: value for key, value in event['inputs'].items() if value != ''}
    elif blank_inputs == 'null':
        event['inputs'] = {key: None if value == '' else value for key, value in event['inputs'].items()}
    if fault == 'unknown-input':
        event['inputs']['evidence_unknown'] = ''
    elif fault == 'nonempty-revision':
        event['inputs']['helm_revision'] = '42'
    event_file.write_text(json.dumps(event))
    values = tmp_path / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml'
    values.parent.mkdir(parents=True)
    values.write_text(
        'privateSecretEnv:\n  secretName: test-secret\n'
        '  keys: [STT_CAP_DISPATCH_ENFORCEMENT, PRIVATE_TOKEN]\nenv: []\n'
        if references
        else 'privateEnv: {}\nenv: []\n'
    )
    reader = Fake()
    overrides = [] if references else ['-f', str(private_file)]
    with patch.object(evidence, 'bindings', return_value=req['bindings']), patch.object(
        evidence, 'serving_pods', return_value={'pod': 'bound'}
    ) as pods:
        if fault:
            match = (
                '^dispatch_binding$' if fault in {'dispatch-binding', 'unknown-input', 'nonempty-revision'} else None
            )
            with pytest.raises(evidence.Refused, match=match):
                evidence.produce(req, reader, environment, tmp_path, private_file, overrides, 200)
        else:
            result = evidence.produce(req, reader, environment, tmp_path, private_file, overrides, 200)
            assert result['run_attempt'] == '1'
            assert result['coverage']['env_key_count'] == (4 if references and not image_only else 3)
            if image_only:
                assert pods.call_count == 1
                assert result['image_diff']['path'] == evidence.IMAGE_PATH
                if digest_only:
                    assert result['image_diff']['before'] == req['image_only']['from']
                    assert result['image_diff']['after'] == req['image']
                    assert result['inverse'] == [req['image'], req['image_only']['inverse']]
                    assert result['image_only'] == req['image_only']
                    assert pods.call_args.args[-1] == req['image_only']['baseline']
                    assert pods.call_args.kwargs == {'check_endpoints': True}
                    for required in evidence.REQUIRED_LISTEN_ANCESTORS:
                        assert any(cmd[-3:] == ['--is-ancestor', required, 'b' * 40] for cmd in reader.commands)
                else:
                    assert result['image_diff']['before'] == req['image_only_from']
                    # Forward to the admitted digest the apply path patches in, not the tag.
                    assert result['image_diff']['after'] == req['image']
                    assert result['inverse'] == [req['image'], req['image_only_from']]
                    assert result['helm_revision'] == 1
                    assert ('reference_helm_revision' in result) is not observed
                    assert result['read_count'] <= 32
            elif references:
                assert pods.call_count == 2
                assert result['inverse'] == [
                    'helm',
                    '-n',
                    evidence.NS,
                    'rollback',
                    evidence.TARGET,
                    '1',
                    '--wait',
                    '--timeout',
                    '70m',
                ]
                assert 'test-secret' not in json.dumps(result)
            assert 'never-publish-this-value' not in json.dumps(result)
            assert 'prior-private-value' not in json.dumps(result)
            assert 'never-publish-notes' not in json.dumps(result)
            assert 'never-publish-extra' not in json.dumps(result)
    for args in reader.commands:
        assert not (args[0] == 'kubectl' and 'apply' in args)
        if args[0] == 'helm' and 'upgrade' in args:
            assert '--dry-run=client' in args
    if fault == 'missing-runtime':
        assert reader.commands == []


def test_evidence_is_retired_once_the_candidate_declares_private_secret_env(tmp_path):
    values = tmp_path / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml'
    values.parent.mkdir(parents=True)
    values.write_text('privateSecretEnv:\n  secretName: s\n  keys: [STT_CAP_DISPATCH_COHORT]\nenv: []\n')
    request = {'state': 'requested'}
    with patch.object(evidence, 'validate_request'), pytest.raises(evidence.Refused) as caught:
        evidence.produce(request, None, {}, tmp_path, tmp_path / 'unused', [], 200)
    assert 'evidence_retired_private_secret_env' in str(caught.value)


def test_real_subprocess_output_is_capped_and_private_error_is_never_echoed(tmp_path):
    reader = evidence.Reader()
    # Keep the writer alive after flushing so this exercises the live output bound.
    with pytest.raises(evidence.Refused, match='read_output_bound'):
        reader.run(
            [
                sys.executable,
                '-c',
                'import sys, time; sys.stdout.write("x" * (20 * 1024 * 1024)); sys.stdout.flush(); time.sleep(5)',
            ]
        )
    request = tmp_path / 'invalid.json'
    request.write_text('{"private_payload":"never-log-this-canary",broken}')
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / 'listen_overlay_evidence.py'),
            'produce',
            '--request',
            str(request),
            '--output',
            str(tmp_path / 'receipt.json'),
        ],
        capture_output=True,
        timeout=SCRIPT_START_SECONDS,
        text=True,
    )
    assert result.returncode == 3
    assert result.stdout == ''
    assert result.stderr.strip() == 'LISTEN_OVERLAY_EVIDENCE_REFUSED'
    assert not (tmp_path / 'receipt.json').exists()


@pytest.mark.parametrize('terminal', [None, 1])
def test_reader_cleanup_permission_denial_is_ignored_only_after_terminal_poll(monkeypatch, terminal):
    ticks = iter([0, 0, 0, 11])
    reader = evidence.Reader(clock=lambda: next(ticks))
    polls = iter([None, None, terminal])
    waited, killed = [], []

    class Child:
        pid = 123456

        def poll(self):
            return next(polls)

        def wait(self):
            waited.append(True)
            return terminal

    def denied(pid, sig):
        killed.append((pid, sig))
        raise PermissionError('synthetic owned-group denial')

    monkeypatch.setattr(evidence.subprocess, 'Popen', lambda *args, **kwargs: Child())
    monkeypatch.setattr(evidence.os, 'killpg', denied)
    expected = PermissionError if terminal is None else evidence.Refused
    with pytest.raises(expected):
        reader.run(['offline-synthetic-child'])
    assert killed == [(Child.pid, evidence.signal.SIGKILL)]
    assert waited == [True]


def mixed_baseline():
    prefix = 'gcr.io/based-hardware/backend'
    inverse = prefix + '@sha256:' + 'b' * 64
    return {
        'from': prefix + ':96f0631',
        'baseline': {prefix + '@sha256:' + 'a' * 64: 24, inverse: 16},
        'inverse': inverse,
        'source_sha': 'c' * 40,
    }


@pytest.mark.parametrize('fault', [None, 'wrong-counts', 'missing-endpoint', 'foreign-pod'])
def test_mixed_baseline_matches_ready_service_endpoints(fault):
    attestation = mixed_baseline()
    counts = attestation['baseline']
    live = deployment()
    live['spec'].update(replicas=40, selector={'matchLabels': {'app': 'listen'}})
    live['status'] = {
        'observedGeneration': 3,
        **dict.fromkeys(('replicas', 'updatedReplicas', 'readyReplicas', 'availableReplicas'), 40),
    }
    pods = []
    endpoints = []
    for digest, count in counts.items():
        for _ in range(count):
            name = f'listen-pod-{len(pods)}'
            pods.append(
                {
                    'metadata': {
                        'name': name,
                        'uid': name,
                        'resourceVersion': '12',
                        'ownerReferences': [
                            {'kind': 'ReplicaSet', 'name': 'listen-rs', 'uid': 'rs-uid', 'controller': True}
                        ],
                    },
                    'status': {
                        'conditions': [{'type': 'Ready', 'status': 'True'}],
                        'containerStatuses': [
                            {'name': 'backend-listen', 'ready': True, 'imageID': 'docker-pullable://' + digest}
                        ],
                    },
                }
            )
            endpoints.append(
                {
                    'conditions': {'ready': True},
                    'targetRef': {'kind': 'Pod', 'namespace': evidence.NS, 'name': name, 'uid': name},
                }
            )
    if fault == 'wrong-counts':
        pods[0]['status']['containerStatuses'][0]['imageID'] = attestation['inverse']
    if fault == 'foreign-pod':
        endpoints[0]['targetRef']['uid'] = 'foreign'
    if fault == 'missing-endpoint':
        endpoints[0]['conditions']['terminating'] = True
    replica_set = {
        'metadata': {'uid': 'rs-uid', 'ownerReferences': [{'kind': 'Deployment', 'controller': True, 'uid': 'uid'}]}
    }
    with patch.object(
        evidence.Reader,
        'run',
        side_effect=[
            json.dumps({'items': pods}).encode(),
            json.dumps(replica_set).encode(),
            json.dumps({'items': [{'endpoints': endpoints}]}).encode(),
        ],
    ):
        if fault:
            with pytest.raises(evidence.Refused):
                evidence.serving_pods(evidence.Reader(), live, 'backend-listen', counts, check_endpoints=True)
        else:
            assert (
                len(evidence.serving_pods(evidence.Reader(), live, 'backend-listen', counts, check_endpoints=True))
                == 40
            )


@pytest.mark.parametrize('operation', ['deploy', 'rollback'])
@pytest.mark.parametrize('fault', [None, 'proof', 'peak', 'tag-inverse', 'missing-ancestor'])
def test_protected_digest_apply_rechecks_proof_and_patches_only_the_pinned_image(operation, fault):
    attestation = mixed_baseline()
    image = 'gcr.io/based-hardware/backend@sha256:' + 'e' * 64
    initial = deployment()
    initial['spec']['template']['spec']['containers'][0].update(name='backend-listen', image=attestation['from'])
    manifest = yaml.safe_dump(initial).encode()
    target = next(iter(indexed(initial)))

    class Fake:
        def __init__(self):
            self.live = copy.deepcopy(initial)
            self.writes = []

        def run(self, args):
            if args[0] == 'helm':
                return manifest
            if args[:2] == ['kubectl', 'config']:
                return b'gke_based-hardware_us-central1_prod-omi-gke'
            if args[0] == 'git':
                if 'cat-file' in args:
                    return b'commit'
                if fault == 'missing-ancestor' and evidence.REQUIRED_LISTEN_ANCESTORS[-1] in args:
                    raise evidence.Refused('read_failed')
                return b''
            if args[0] == 'docker':
                assert operation == 'deploy' and args[4] == image
                return attestation['source_sha'].encode()
            if args[0] == 'gcloud':
                assert args[4] == attestation['inverse']
                return args[4].split('@')[1].encode()
            assert args[:5] == ['kubectl', '-n', evidence.NS, 'patch', 'deployment']
            patch = json.loads(args[8])
            before, after = (entry['value'] for entry in patch[-2:])
            assert self.live['spec']['template']['spec']['containers'][0]['image'] == before
            updated = copy.deepcopy(self.live)
            updated['spec']['template']['spec']['containers'][0]['image'] = after
            if args[-1] != '--dry-run=server':
                self.live = updated
                self.writes.append(after)
            return json.dumps(updated).encode()

        def reference_objects(self, keys):
            assert keys == [target]
            return {target: self.live}

        def obj(self, kind, name, namespace):
            return self.live

    reader = Fake()
    with patch.object(evidence, 'release_revision', return_value=936), patch.object(
        evidence, 'serving_pods', return_value={f'listen-{n}': {} for n in range(40)}
    ) as pods, patch.object(evidence.time, 'gmtime') as clock:
        clock.return_value.tm_hour = 14 if fault == 'peak' else 22
        _, _, _, _, proof = evidence.image_only_plan(reader, 936, attestation['from'], image, attestation=attestation)
        if operation == 'rollback':
            reader.live['spec']['template']['spec']['containers'][0]['image'] = image
        if fault == 'proof':
            proof['inverse_manifest_sha256'] = '0' * 64
        if fault == 'tag-inverse':
            attestation['inverse'] = attestation['from']
        intent = {
            'revision': 936,
            'image_diff': proof,
            'image': image,
            'image_only': attestation,
            'control_sha': 'd' * 40,
            'operation': operation,
        }
        env = {
            'IMAGE_ONLY_PROOF': json.dumps(intent),
            'GITHUB_REPOSITORY': 'BasedHardware/omi',
            'GITHUB_EVENT_NAME': 'workflow_dispatch',
            'GITHUB_REF': 'refs/heads/main',
            'GITHUB_RUN_ATTEMPT': '1',
            'GITHUB_SHA': intent['control_sha'],
            'EXPECTED_SHA': attestation['source_sha'],
        }
        if operation == 'deploy':
            env['BACKEND_LISTEN_SOURCE_SHA'] = env['EXPECTED_SHA']
        pods.reset_mock()
        if fault:
            with pytest.raises(evidence.Refused):
                evidence.apply_image_only(reader, env)
            assert not reader.writes
        else:
            expected = image if operation == 'deploy' else attestation['inverse']
            assert evidence.apply_image_only(reader, env)['operation'] == operation
            assert reader.writes == [expected]
            assert pods.call_count == (1 if operation == 'deploy' else 0)
            assert evidence.verify_image_only(reader, env) == {'image': expected, 'ready_pods': 40}


@pytest.mark.parametrize(
    'fault',
    [
        None,
        'proof',
        'peak',
        'rollback',
        'wrong-source',
        'image-label',
        'mixed-intent',
        'stored-forward',
        'missing-ancestor',
        'tag-forward',
        'revision-moved',
    ],
)
def test_ordinary_image_only_apply_binds_observed_revision_and_digests(fault):
    """SCA-4091: an ordinary image_only_from deploy, no attestation, no caller Helm read."""
    old = 'gcr.io/based-hardware/backend@sha256:' + '1' * 64
    image = 'gcr.io/based-hardware/backend@sha256:' + 'e' * 64
    source, candidate, control = 'a' * 40, 'b' * 40, 'd' * 40
    initial = deployment()
    initial['spec']['template']['spec']['containers'][0].update(name='backend-listen', image=old)
    initial['spec']['template']['spec']['containers'][0]['env'].append(
        {'name': 'LISTEN_BATCH_RECONNECT_ENABLED', 'value': 'true'},
    )
    stored = copy.deepcopy(initial)
    target = next(iter(indexed(initial)))

    class Fake:
        def __init__(self):
            self.live = copy.deepcopy(initial)
            self.writes = []
            self.commands = []

        def run(self, args):
            self.commands.append(args)
            if args[0] == 'helm':
                return yaml.safe_dump(stored).encode()
            if args[:2] == ['kubectl', 'config']:
                return b'gke_based-hardware_us-central1_prod-omi-gke'
            if args[0] == 'git':
                if 'cat-file' in args:
                    return b'commit'
                if fault == 'missing-ancestor' and evidence.REQUIRED_LISTEN_ANCESTORS[-1] in args:
                    raise evidence.Refused('read_failed')
                return b''
            if args[0] == 'docker':
                assert args[4] == image
                return (('0' * 40) if fault == 'image-label' else source).encode()
            if args[0] == 'gcloud':
                assert args[4] == old
                return old.split('@')[1].encode()
            assert args[:5] == ['kubectl', '-n', evidence.NS, 'patch', 'deployment']
            patch_ = json.loads(args[8])
            before, after = (entry['value'] for entry in patch_[-2:])
            assert self.live['spec']['template']['spec']['containers'][0]['image'] == before
            updated = copy.deepcopy(self.live)
            updated['spec']['template']['spec']['containers'][0]['image'] = after
            if args[-1] != '--dry-run=server':
                self.live = updated
                self.writes.append(after)
            return json.dumps(updated).encode()

        def reference_objects(self, keys):
            assert keys == [target]
            return {target: self.live}

        def obj(self, kind, name, namespace):
            return self.live

    reader = Fake()
    revisions = iter([936] * 3 + [937 if fault == 'revision-moved' else 936] * 8)
    with patch.object(evidence, 'release_revision', side_effect=lambda _reader: next(revisions)), patch.object(
        evidence, 'serving_pods', return_value={f'listen-{n}': {} for n in range(40)}
    ), patch.object(evidence.time, 'gmtime') as clock:
        clock.return_value.tm_hour = 14 if fault == 'peak' else 22
        # The evidence receipt's proof, produced by the same plan.
        _, _, _, _, proof = evidence.image_only_plan(reader, 936, old, image, forward_source=source)
        assert set(proof) == evidence.ORDINARY_PROOF and (proof['before'], proof['after']) == (old, image)
        if fault == 'proof':
            proof['after_manifest_sha256'] = '0' * 64
        if fault == 'stored-forward':
            stored['spec']['template']['spec']['containers'][0]['image'] = image
        intent = {
            'revision': 936,
            'image_diff': proof,
            'image': image,
            'source_sha': source,
            'candidate_sha': candidate,
            'control_sha': control,
            'operation': 'rollback' if fault == 'rollback' else 'deploy',
        }
        if fault == 'mixed-intent':
            intent['image_only'] = mixed_baseline()
        if fault == 'tag-forward':
            intent['image'] = proof['after'] = 'gcr.io/based-hardware/backend:' + source[:7]
        env = {
            'IMAGE_ONLY_PROOF': json.dumps(intent),
            'GITHUB_REPOSITORY': 'BasedHardware/omi',
            'GITHUB_EVENT_NAME': 'workflow_dispatch',
            'GITHUB_REF': 'refs/heads/main',
            'GITHUB_RUN_ATTEMPT': '1',
            'GITHUB_SHA': control,
            'EXPECTED_SHA': 'c' * 40 if fault == 'wrong-source' else source,
            'BACKEND_LISTEN_SOURCE_SHA': source,
        }
        if fault:
            with pytest.raises(evidence.Refused):
                evidence.apply_image_only(reader, env)
            assert not reader.writes
            return
        assert evidence.apply_image_only(reader, env) == {'image_diff': proof, 'operation': 'deploy', 'revision': 936}
        assert reader.writes == [image]
        assert evidence.verify_image_only(reader, env) == {'image': image, 'ready_pods': 40}
    git = [args[3:] for args in reader.commands if args[0] == 'git']
    assert ['merge-base', '--is-ancestor', source, candidate] in git
    assert ['merge-base', '--is-ancestor', candidate, control] in git
    assert git.count(['merge-base', '--is-ancestor', evidence.RECONNECT_ACTIVATION, source]) == 2
    for required in evidence.REQUIRED_LISTEN_ANCESTORS:
        assert ['merge-base', '--is-ancestor', required, source] in git


def test_ordinary_image_only_request_needs_no_pinned_revision():
    request = {
        'schema': 1,
        'request_id': 'a' * 32,
        'created': 100,
        'expires': 1000,
        'state': 'requested',
        'consumer_sha256': 'f' * 64,
        'candidate_sha': 'b' * 40,
        'control_sha': 'c' * 40,
        'target': evidence.TARGET,
        'namespace': evidence.NS,
        'bindings': {
            k: (
                'b' * 40
                if k == 'chart_tree'
                else (
                    'gke_based-hardware_us-central1_prod-omi-gke'
                    if k == 'cluster_context'
                    else '3.1.0' if k.endswith('version') else 'd' * 64
                )
            )
            for k in evidence.BINDING_FIELDS
        },
        'dispatch_inputs': dict(evidence.DISPATCH_DEFAULTS, expected_sha='b' * 40, image_tag='b' * 7),
        'image': 'gcr.io/based-hardware/backend@sha256:' + 'e' * 64,
        'image_tag': 'b' * 7,
        'helm_args': evidence.observed_helm_args(),
        'overlay_updated_at': '',
        'overlay_state': 'references',
        'release_actor': 'release-owner',
        'approvers': ['release-owner'],
        'image_only_from': 'gcr.io/based-hardware/backend@sha256:' + '1' * 64,
    }
    evidence.validate_request(request, 200)
    assert evidence.observed_revision(request) and not evidence.chart_baseline(request)
    for change in (
        {'overlay_state': 'empty', 'overlay_updated_at': '2026-11-15T15:00:00Z'},
        {'image_only_from': request['image']},
        {'image_only_from': 'gcr.io/other/backend:abcdef1'},
    ):
        with pytest.raises(evidence.Refused):
            evidence.validate_request({**request, **change}, 200)


@pytest.mark.parametrize(
    'reference,pin',
    [
        ('gcr.io/based-hardware/backend:abcdef1', 'abcdef1'),
        ('gcr.io/based-hardware/backend@sha256:' + 'a' * 64, 'sha256:' + 'a' * 64),
    ],
)
def test_image_reference_argv_equals_the_pin_argv(tmp_path, reference, pin):
    def argv(*image):
        out = tmp_path / f'{len(list(tmp_path.iterdir()))}.argv'
        subprocess.run(
            [sys.executable, str(SCRIPTS / 'listen_overlay_evidence.py'), 'argv', '--output', str(out), *image],
            check=True,
            capture_output=True,
            timeout=SCRIPT_START_SECONDS,
        )
        return out.read_text()

    assert argv('--image-reference', reference) == argv('--image-tag', pin)
    assert evidence.image_pin(reference, 'based-hardware') == pin


@pytest.mark.parametrize(
    'reference',
    [
        '',
        'abcdef1',
        'sha256:' + 'a' * 64,
        'gcr.io/other-project/backend@sha256:' + 'a' * 64,
        'gcr.io/based-hardware/pusher@sha256:' + 'a' * 64,
        'gcr.io/based-hardware/backend:latest',
        'gcr.io/based-hardware/backend:sha256:' + 'a' * 64,
        'gcr.io/based-hardware/backend@abcdef1',
        'gcr.io/based-hardware/backend@sha256:' + 'a' * 63,
        'gcr.io/based-hardware/backend@sha256:' + 'a' * 64 + '\n',
    ],
)
def test_image_reference_refuses_anything_but_one_listen_reference(tmp_path, reference):
    with pytest.raises(evidence.Refused, match='image_invalid'):
        evidence.image_pin(reference, 'based-hardware')
    out = tmp_path / 'listen.argv'
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'listen_overlay_evidence.py'), 'argv', '--output', str(out)]
        + ['--image-reference', reference],
        capture_output=True,
        timeout=SCRIPT_START_SECONDS,
    )
    assert result.returncode != 0 and not out.exists()


def test_image_reference_and_image_tag_are_never_combined(tmp_path):
    out = tmp_path / 'listen.argv'
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'listen_overlay_evidence.py'), 'argv', '--output', str(out)]
        + ['--image-tag', 'abcdef1', '--image-reference', 'gcr.io/based-hardware/backend:abcdef1'],
        capture_output=True,
        timeout=SCRIPT_START_SECONDS,
    )
    assert result.returncode != 0 and not out.exists()


def test_chart_only_argv_keeps_backend_digest():
    digest = 'sha256:' + 'a' * 64
    argv = evidence.helm_args('chart', 'values', digest, 'based-hardware', 'based-hardware', [])
    assert f'image.digest={digest}' in argv
    assert not any(arg.startswith('image.tag=') for arg in argv)


def test_attested_evidence_workflow_allows_only_byte_equivalent_descendant(tmp_path):
    from unittest.mock import Mock

    reader = Mock()
    request = {'control_sha': 'a' * 40}
    environ = {'GITHUB_WORKFLOW_SHA': 'b' * 40}
    with pytest.raises(evidence.Refused, match='workflow_binding'):
        evidence.verify_evidence_workflow(request, reader, environ, tmp_path)
    reader.run.assert_not_called()

    request['image_only'] = {}
    evidence.verify_evidence_workflow(request, reader, environ, tmp_path)
    ancestry, diff = [call.args[0] for call in reader.run.call_args_list]
    assert ancestry[3:] == ['merge-base', '--is-ancestor', 'a' * 40, 'b' * 40]
    assert diff[3:9] == ['diff', '--quiet', '--no-ext-diff', 'a' * 40, 'b' * 40, '--']
    assert '.github/scripts/listen_runtime.py' in diff
    assert '.github/actions/deploy-backend-stack/action.yml' in diff


def test_evidence_bootstrap_refuses_added_script_before_python(tmp_path):
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    steps = next(
        job['steps']
        for job in workflow['jobs'].values()
        if any(step.get('name') == 'Verify staged evidence scripts before Python' for step in job.get('steps', []))
    )
    guard = next(step for step in steps if step.get('name') == 'Verify staged evidence scripts before Python')
    reconstruct = next(step for step in steps if step.get('name') == 'Reconstruct evidence runtime before credentials')
    assert steps.index(guard) < steps.index(reconstruct)

    def git(*args):
        return subprocess.check_output(['git', '-C', str(tmp_path), *args], text=True).strip()

    git('init', '-q')
    scripts = tmp_path / '.github/scripts'
    scripts.mkdir(parents=True)
    control = next(step for step in steps if step.get('name') == 'Checkout trusted overlay evidence controls')
    listen_scripts = [
        path.lstrip('/') for path in control['with']['sparse-checkout'].split() if path.startswith('/.github/scripts/')
    ]
    for name in listen_scripts:
        (tmp_path / name).write_text(f'# reviewed fixture {name}\n')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'reviewed')
    tree = subprocess.check_output(['git', '-C', str(tmp_path), 'ls-tree', 'HEAD', '--', *listen_scripts], text=True)
    reviewed = subprocess.check_output(['git', 'hash-object', '--stdin'], input=tree, text=True).strip()
    command = re.sub(r'(?<=reviewed_listen_scripts=)[0-9a-f]{40}', reviewed, guard['run'])
    assert command != guard['run']

    def commit(message):
        git('add', '.')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', message)

    def run_guard(cwd=tmp_path):
        import os

        return subprocess.run(
            ['bash', '-c', command],
            cwd=cwd,
            check=False,
            env={**os.environ, 'GITHUB_WORKFLOW_SHA': git('rev-parse', 'HEAD')},
        ).returncode

    def control_checkout():
        # What actions/checkout materialises: a no-cone sparse checkout of the listed files only.
        clone = tmp_path.parent / (tmp_path.name + '-control')
        subprocess.run(['rm', '-rf', str(clone)], check=True)
        subprocess.check_output(['git', 'clone', '-q', '--no-checkout', str(tmp_path), str(clone)])
        patterns = control['with']['sparse-checkout'].split()
        subprocess.check_output(['git', '-C', str(clone), 'sparse-checkout', 'set', '--no-cone', *patterns])
        subprocess.check_output(['git', '-C', str(clone), 'checkout', '-q', 'HEAD'])
        return clone

    assert run_guard() == 0
    # Another CI script beside the pinned ones neither moves the pin nor reaches the control checkout.
    (scripts / 'ui-author-approval.cjs').write_text('// unrelated\n')
    commit('unrelated CI script')
    assert run_guard(control_checkout()) == 0
    (scripts / 'ui-author-approval.cjs').unlink()
    commit('drop unrelated CI script')
    (scripts / 'yaml.py').write_text('# inert importable fixture\n')
    assert run_guard() != 0
    commit('added module')
    assert run_guard() != 0
    (scripts / 'yaml.py').unlink()
    (scripts / 'listen_runtime.py').write_text('# changed after review\n')
    commit('changed a pinned script')
    assert run_guard() != 0


@pytest.mark.parametrize(
    'replicas,fault',
    [
        (1, None),
        (35, None),
        (2, 'helm'),
        (2, 'helm-revision'),
        (2, 'deployment'),
        (2, 'replicaset'),
        (2, 'extra-active'),
        (2, 'owner'),
        (2, 'revision'),
        (2, 'hash'),
        (2, 'digest'),
        (2, 'tag-moved'),
        (2, 'scope'),
        (2, 'snapshot'),
        (2, 'annotation'),
        (2, 'env-order'),
    ],
)
def test_r27_proof_is_read_only_and_checks_full_owner_templates(replicas, fault):
    old = 'gcr.io/based-hardware/backend:96f0631'
    inverse = 'gcr.io/based-hardware/backend@sha256:' + '1' * 64
    rendered = deployment('a-private-sentinel')
    expected = rendered['spec']
    expected.pop('replicas')  # Let the HPA choose the opening scope.
    expected['selector'] = {'matchLabels': {'app': 'listen'}}
    template = expected['template']
    template['metadata'] = {'labels': {'app': 'listen'}}
    primary = template['spec']['containers'][0]
    primary.update(
        name='backend-listen',
        image=old,
        resources={'requests': {'cpu': 1, 'memory': '1.5Gi'}},
        readinessProbe={'httpGet': {'path': '/health', 'port': 8080}},
        ports=[{'containerPort': 8080}],
    )
    primary['env'] = [
        {'name': 'EMPTY', 'value': ''},
        {'name': 'PRIVATE_TOKEN', 'value': 'a-private-sentinel'},
        {'name': 'HASH', 'valueFrom': {'fieldRef': {'fieldPath': "metadata.labels['pod-template-hash']"}}},
        {
            'name': 'STT_CAP_DISPATCH_ENFORCEMENT',
            'valueFrom': {
                'secretKeyRef': {'name': 'private-secret', 'key': 'STT_CAP_DISPATCH_ENFORCEMENT', 'optional': False}
            },
        },
    ]
    template['spec']['initContainers'][0]['image'] = 'example.com/init:v1'
    template['spec']['serviceAccountName'] = 'listen'
    live = copy.deepcopy(rendered)
    live['metadata'].update(
        labels={'app.kubernetes.io/managed-by': 'Helm'},
        annotations={
            'meta.helm.sh/release-name': evidence.TARGET,
            'meta.helm.sh/release-namespace': evidence.NS,
            'deployment.kubernetes.io/revision': '52',
        },
    )
    live['spec']['replicas'] = replicas
    live['status'] = {
        'observedGeneration': 3,
        **dict.fromkeys(('replicas', 'updatedReplicas', 'readyReplicas', 'availableReplicas'), replicas),
    }
    live_template = live['spec']['template']
    live_template['metadata']['creationTimestamp'] = None
    pod_spec = live_template['spec']
    pod_spec.update(
        serviceAccount='listen',
        restartPolicy='Always',
        dnsPolicy='ClusterFirst',
        securityContext={},
        terminationGracePeriodSeconds=30,
        schedulerName='default-scheduler',
    )
    live_primary = pod_spec['containers'][0]
    live_primary.update(
        imagePullPolicy='IfNotPresent', terminationMessagePath='/dev/termination-log', terminationMessagePolicy='File'
    )
    live_primary['resources']['requests'] = {'cpu': '1000m', 'memory': '1536Mi'}
    live_primary['ports'][0]['protocol'] = 'TCP'
    live_primary['env'][0].pop('value')
    live_primary['env'][2]['valueFrom']['fieldRef']['apiVersion'] = 'v1'
    live_primary['readinessProbe'].update(timeoutSeconds=1, periodSeconds=10, successThreshold=1, failureThreshold=3)
    live_primary['readinessProbe']['httpGet']['scheme'] = 'HTTP'

    rs_name = evidence.TARGET + '-aa123'
    rs_template = copy.deepcopy(live_template)
    rs_template['metadata']['labels']['pod-template-hash'] = 'aa123'
    rs = {
        'apiVersion': 'apps/v1',
        'kind': 'ReplicaSet',
        'metadata': {
            'name': rs_name,
            'namespace': evidence.NS,
            'uid': 'rs-uid',
            'generation': 4,
            'resourceVersion': '12',
            'labels': {'pod-template-hash': 'aa123'},
            'annotations': {'deployment.kubernetes.io/revision': '52'},
            'ownerReferences': [
                {
                    'apiVersion': 'apps/v1',
                    'kind': 'Deployment',
                    'name': evidence.TARGET,
                    'uid': 'uid',
                    'controller': True,
                }
            ],
        },
        'spec': {
            'replicas': replicas,
            'selector': {'matchLabels': {'app': 'listen', 'pod-template-hash': 'aa123'}},
            'template': rs_template,
        },
        'status': {
            'observedGeneration': 4,
            **dict.fromkeys(('replicas', 'readyReplicas', 'availableReplicas'), replicas),
        },
    }
    rs_items = [rs]
    pods, endpoints = [], []
    for i in range(replicas):
        name = 'pod-' + str(i)
        pods.append(
            {
                'metadata': {
                    'name': name,
                    'namespace': evidence.NS,
                    'uid': name,
                    'resourceVersion': '17',
                    'labels': {'pod-template-hash': 'aa123'},
                    'ownerReferences': [
                        {
                            'kind': 'ReplicaSet',
                            'name': rs_name,
                            'uid': 'rs-uid',
                            'apiVersion': 'apps/v1',
                            'controller': True,
                        }
                    ],
                },
                'status': {
                    'conditions': [{'type': 'Ready', 'status': 'True'}],
                    'containerStatuses': [{'name': 'backend-listen', 'ready': True, 'imageID': inverse}],
                },
            }
        )
        endpoints.append(
            {
                'conditions': {'ready': True},
                'targetRef': {'kind': 'Pod', 'namespace': evidence.NS, 'name': name, 'uid': name},
            }
        )

    installed = copy.deepcopy(rendered)
    if fault == 'helm':
        installed['spec']['template']['spec']['containers'][0]['command'] = ['changed']
    if fault == 'deployment':
        live_primary['readinessProbe']['httpGet']['scheme'] = 'HTTPS'
    if fault == 'replicaset':
        rs_template['spec']['terminationGracePeriodSeconds'] = 60
    if fault == 'extra-active':
        rs_items.append(copy.deepcopy(rs))
    if fault == 'owner':
        rs['metadata']['ownerReferences'].append({'controller': True, 'uid': 'another'})
    if fault == 'revision':
        rs['metadata']['annotations']['deployment.kubernetes.io/revision'] = '51'
    if fault == 'hash':
        rs_template['metadata']['labels']['pod-template-hash'] = 'injected'
    if fault == 'digest':
        pods[0]['status']['containerStatuses'][0]['imageID'] = inverse.replace('1', '2')
    if fault == 'scope':
        live['spec']['replicas'] += 1
    if fault == 'annotation':
        rs_template['metadata']['annotations'] = {'unexpected': 'changed'}
    if fault == 'env-order':
        live_primary['env'].reverse()

    request = dict.fromkeys(
        (
            'schema',
            'request_id',
            'expires',
            'candidate_sha',
            'control_sha',
            'target',
            'namespace',
            'bindings',
            'dispatch_inputs',
            'image',
        )
    )
    request['image_only'] = {'from': old, 'inverse': inverse, 'baseline': {inverse: replicas}}
    request['helm_args'] = evidence.baseline_helm_args('<candidate>', old)
    root = Path('/reviewed')
    history = ['helm', '-n', evidence.NS, 'history', evidence.TARGET, '--max', '1', '--output', 'json']
    allowed = {
        tuple(evidence.baseline_helm_args(root, old)): yaml.safe_dump(rendered).encode(),
        ('helm', '-n', evidence.NS, 'get', 'manifest', evidence.TARGET, '--revision', '73'): yaml.safe_dump(
            installed
        ).encode(),
        (
            'kubectl',
            'get',
            'Deployment',
            evidence.TARGET,
            '--ignore-not-found=true',
            '-o',
            'json',
            '-n',
            evidence.NS,
        ): evidence.canonical(live),
        ('kubectl', '-n', evidence.NS, 'get', 'pods', '--selector', 'app=listen', '-o', 'json'): evidence.canonical(
            {'items': pods}
        ),
        (
            'kubectl',
            '-n',
            evidence.NS,
            'get',
            'replicasets',
            '--selector',
            'app=listen',
            '-o',
            'json',
        ): evidence.canonical({'items': rs_items}),
        (
            'kubectl',
            '-n',
            evidence.NS,
            'get',
            'endpointslices',
            '-l',
            'kubernetes.io/service-name=' + evidence.TARGET,
            '-o',
            'json',
        ): evidence.canonical({'items': [{'endpoints': endpoints}]}),
        ('gcloud', 'container', 'images', 'describe', old, '--format=value(image_summary.digest)'): inverse.split('@')[
            1
        ].encode(),
    }
    calls = []

    def run(argv):
        calls.append(tuple(argv))
        if argv == history:
            revision = 74 if fault == 'helm-revision' and calls.count(tuple(argv)) > 1 else 73
            return evidence.canonical([{'status': 'deployed', 'revision': revision}])
        assert tuple(argv) in allowed, f'unexpected command: {argv}'
        if calls.count(tuple(argv)) > 1:
            if fault == 'snapshot' and argv[:3] == ['kubectl', 'get', 'Deployment']:
                changed = copy.deepcopy(live)
                changed['metadata']['resourceVersion'] = '99'
                return evidence.canonical(changed)
            if fault == 'tag-moved' and argv[0] == 'gcloud':
                return b'sha256:' + b'2' * 64
        return allowed[tuple(argv)]

    env = {'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1'}
    spec = {'keys': ['STT_CAP_DISPATCH_ENFORCEMENT'], 'secretName': 'private-secret'}
    reader = evidence.Reader()
    with patch.object(reader, 'run', side_effect=run):
        if fault:
            with pytest.raises(evidence.Refused):
                evidence.produce_chart_baseline(request, reader, env, root, spec, 100)
            return
        receipt = evidence.produce_chart_baseline(request, reader, env, root, spec, 100)
    assert receipt['helm_revision'] == 73
    assert receipt['baseline']['image_digest'] == inverse
    assert receipt['baseline']['deployment_template_matches'] is True
    assert receipt['baseline']['replica_set_template_matches'] is True
    for private in (b'a-private-sentinel', b'private-secret', b'readinessProbe', b'96f0631'):
        assert private not in evidence.canonical(receipt)
