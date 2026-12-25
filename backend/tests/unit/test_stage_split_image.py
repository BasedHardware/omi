from copy import deepcopy
import hashlib
import json
from unittest.mock import Mock

import pytest

from scripts import cloud_run_split_canary as canary
from scripts import stage_split_image
from scripts.integration_canary_metrics import Refused
from scripts.stage_split_image import STAMP, ops_memory, require_inherited_env, stage_body

BASE, SHADOW, CANDIDATE = 'backend-base', 'backend-shadow', 'backend-new'
SOURCE = 'a' * 40
IMAGE = 'gcr.io/based-hardware/backend:aaaaaaa'


@pytest.fixture
def split():
    plan = {'donor': SHADOW, 'inverse': {BASE: 90, SHADOW: 10}}
    traffic = [
        {'revisionName': BASE, 'percent': 90},
        {'revisionName': SHADOW, 'percent': 10, 'tag': 'shadow'},
    ]
    ready = [{'type': 'Ready', 'status': 'True'}]
    service = {
        'metadata': {
            'name': 'backend',
            'namespace': '123',
            'uid': 'service',
            'resourceVersion': 'version',
            'generation': 8,
            'annotations': {'run.googleapis.com/ingress': 'all'},
        },
        'spec': {'traffic': traffic, 'template': {'metadata': {'name': BASE}}},
        'status': {'traffic': deepcopy(traffic), 'observedGeneration': 8, 'conditions': ready},
    }
    donor = {
        'metadata': {
            'name': SHADOW,
            'namespace': '123',
            'uid': 'shadow-uid',
            'resourceVersion': 'immutable',
            'labels': {'serving.knative.dev/service': 'backend'},
            'annotations': {'autoscaling.knative.dev/maxScale': '100'},
        },
        'spec': {
            'containers': [
                {
                    'name': 'backend',
                    'ports': [{'containerPort': 8080}],
                    'image': 'old',
                    'resources': {'limits': {'cpu': '2', 'memory': '4Gi'}},
                    'env': [{'name': STAMP, 'value': 'b' * 40}, {'name': 'LEASE_MODE', 'value': 'shadow'}],
                },
                {
                    'name': 'collector',
                    'image': 'collector@sha256:' + 'c' * 64,
                    'resources': {'limits': {'cpu': '0.25', 'memory': '512Mi'}},
                },
            ],
            'serviceAccountName': 'backend-identity',
        },
        'status': {'conditions': ready},
    }
    return service, donor, plan


def test_split_clone_preserves_donor_config_and_traffic(split):
    service, donor, plan = split
    body = stage_body(service, donor, plan, CANDIDATE, IMAGE, SOURCE, '3Gi')

    assert 'status' not in body
    assert body['metadata']['resourceVersion'] == 'version'
    assert body['metadata']['annotations'] == service['metadata']['annotations']
    assert body['spec']['traffic'] == service['spec']['traffic']
    template = body['spec']['template']
    assert template['metadata']['name'] == CANDIDATE
    assert template['metadata']['annotations'] == donor['metadata']['annotations']
    expected = deepcopy(donor['spec'])
    expected['containers'][0]['image'] = IMAGE
    expected['containers'][0]['env'][0]['value'] = SOURCE
    expected['containers'][0]['resources']['limits']['memory'] = '3Gi'
    expected['containers'][1]['resources']['limits']['cpu'] = '0.08'
    assert template['spec'] == expected
    assert donor['spec']['containers'][0]['env'][0]['value'] == 'b' * 40


@pytest.mark.parametrize('mismatch', ['observed_generation', 'tag', 'percent', 'latest'])
def test_split_clone_refuses_changes_to_admitted_traffic(split, mismatch):
    service, donor, plan = split
    if mismatch == 'observed_generation':
        service['status']['observedGeneration'] = 7
    elif mismatch == 'tag':
        service['status']['traffic'][1]['tag'] = 'different'
    elif mismatch == 'latest':
        service['spec']['traffic'][0]['latestRevision'] = True
    else:
        service['status']['traffic'][0]['percent'] = 80
        service['status']['traffic'][1]['percent'] = 20
    with pytest.raises(Refused):
        stage_body(service, donor, plan, CANDIDATE, IMAGE, SOURCE, '3Gi')


def inherited_entries():
    return [
        {'name': STAMP, 'value': SOURCE},
        {'name': 'LEASE_MODE', 'value': 'shadow'},
        {'name': 'SERVICE_TOKEN', 'valueFrom': {'secretKeyRef': {'name': 'service-token', 'key': 'latest'}}},
    ]


def expected_state():
    return {
        'services': {
            'backend': {
                'env': [
                    {'name': 'LEASE_MODE', 'value': 'shadow'},
                    {
                        'name': 'SERVICE_TOKEN',
                        'valueFrom': {'secretKeyRef': {'name': 'service-token', 'key': 'latest'}},
                    },
                ]
            }
        }
    }


def test_image_only_split_plan_accepts_its_own_rendered_runtime_env():
    require_inherited_env(inherited_entries(), expected_state())


@pytest.mark.parametrize(
    'mutate,reason',
    [
        (lambda state: state['services']['backend']['env'][0].update(value='other'), '~LEASE_MODE'),
        (lambda state: state['services']['backend']['env'].pop(), '+SERVICE_TOKEN'),
        (lambda state: state['services']['backend']['env'].append({'name': 'NEW', 'value': '1'}), '-NEW'),
        (
            lambda state: state['services']['backend']['env'][1]['valueFrom']['secretKeyRef'].update(key='3'),
            '~SERVICE_TOKEN',
        ),
    ],
)
def test_env_changing_split_plan_is_refused_before_promotion(mutate, reason):
    state = expected_state()
    mutate(state)
    with pytest.raises(Refused) as refused:
        require_inherited_env(inherited_entries(), state)
    assert 'split_plan_changes_runtime_env' in str(refused.value)
    assert reason in str(refused.value)


def test_split_plan_without_a_rendered_state_is_refused():
    with pytest.raises(Refused, match='split_plan_expected_state_incomplete'):
        require_inherited_env(inherited_entries(), {'services': {}})


def test_a_4gi_donor_yields_a_3gi_candidate_and_nothing_else_changes(split):
    service, donor, plan = split
    before = deepcopy(donor)
    template = stage_body(service, donor, plan, CANDIDATE, IMAGE, SOURCE, '3Gi')['spec']['template']

    assert donor == before  # the immutable donor revision is never edited
    ingress = template['spec']['containers'][0]
    assert ingress['resources']['limits'] == {'cpu': '2', 'memory': '3Gi'}
    collector = template['spec']['containers'][1]
    assert collector['resources']['limits'] == {'cpu': '0.08', 'memory': '512Mi'}
    # Reverting only the intended fields reproduces the donor byte for byte.
    collector['resources']['limits']['cpu'] = '0.25'
    ingress['resources']['limits']['memory'] = '4Gi'
    ingress['image'] = 'old'
    ingress['env'][0]['value'] = 'b' * 40
    assert json.dumps(template['spec'], sort_keys=True) == json.dumps(donor['spec'], sort_keys=True)


def test_split_collector_cpu_matches_the_fresh_deploy_sidecar_attach():
    from scripts import attach_cloud_run_gmp_sidecar

    assert (stage_split_image.COLLECTOR, stage_split_image.COLLECTOR_CPU) == (
        attach_cloud_run_gmp_sidecar.SIDECAR_NAME,
        attach_cloud_run_gmp_sidecar.BACKEND_COLLECTOR_CPU,
    )


def test_a_donor_without_exactly_one_collector_is_refused(split):
    service, donor, plan = split
    donor['spec']['containers'][1]['name'] = 'other'
    with pytest.raises(Refused, match='donor_collector_missing'):
        stage_body(service, donor, plan, CANDIDATE, IMAGE, SOURCE, '3Gi')


def test_memory_is_added_when_the_donor_declares_no_limit(split):
    service, donor, plan = split
    del donor['spec']['containers'][0]['resources']
    template = stage_body(service, donor, plan, CANDIDATE, IMAGE, SOURCE, '3Gi')['spec']['template']
    assert template['spec']['containers'][0]['resources'] == {'limits': {'memory': '3Gi'}}


def test_ops_memory_is_the_prod_file_value_rendered_by_the_config_train():
    from scripts import ops_train

    expected = next(s.memory for s in ops_train.load_ops('prod').services if s.name == 'backend')
    assert ops_memory() == expected


def test_ops_memory_refuses_when_the_renderer_fails(monkeypatch):
    monkeypatch.setattr(
        stage_split_image.subprocess, 'run', Mock(return_value=Mock(returncode=1, stdout='', stderr='ERROR'))
    )
    with pytest.raises(Refused, match='ops_memory_unreadable'):
        ops_memory()


def staged_main(split, monkeypatch, *, live_memory, live_collector_cpu='0.08'):
    """Run stage then --verify through main() against a fake Cloud Run; return both exit codes."""
    service, donor, plan = split
    wire = canary.encode_plan(canary.plan_for('backend', f'{BASE}=90,{SHADOW}=10', SHADOW, split=True))
    puts = []
    ready = [{'type': 'Ready', 'status': 'True'}]
    digest = 'gcr.io/based-hardware/backend@sha256:' + 'd' * 64

    def fake(method, url, body=None, timeout=None):
        if method == 'PUT':
            puts.append(body)
            return {}
        if url.endswith('/revisions/' + SHADOW):
            return donor
        if url.endswith('/services/backend'):
            return service
        template = puts[-1]['spec']['template']
        spec = deepcopy(template['spec'])
        spec['containers'][0]['resources']['limits']['memory'] = live_memory
        spec['containers'][1]['resources']['limits']['cpu'] = live_collector_cpu
        return {
            'metadata': {
                'name': CANDIDATE,
                'namespace': '123',
                'uid': 'candidate-uid',
                'resourceVersion': 'immutable',
                'labels': {**template['metadata']['labels'], 'serving.knative.dev/service': 'backend'},
                'annotations': template['metadata']['annotations'],
            },
            'spec': spec,
            'status': {'conditions': ready, 'containerStatuses': [{'name': 'backend', 'imageDigest': digest}]},
        }

    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    monkeypatch.setenv('GOOGLE_APPLICATION_CREDENTIALS', 'adc')
    monkeypatch.setattr(stage_split_image, 'gcloud_json', fake)
    monkeypatch.setattr(stage_split_image, 'ops_memory', lambda: '3Gi')
    monkeypatch.setattr(stage_split_image, 'Registry', lambda: Mock(revision=lambda _: (SOURCE, 'label')))
    argv = ['--plan', wire, '--candidate', CANDIDATE, '--image', IMAGE, '--source', SOURCE]
    monkeypatch.setattr('sys.argv', ['stage_split_image.py', *argv])
    staged = stage_split_image.main()
    monkeypatch.setattr('sys.argv', ['stage_split_image.py', *argv, '--verify'])
    return staged, stage_split_image.main(), puts


def test_split_guards_accept_a_3gi_candidate_from_a_4gi_donor(split, monkeypatch):
    staged, verified, puts = staged_main(split, monkeypatch, live_memory='3Gi')
    assert (staged, verified) == (0, 0)
    assert puts[0]['spec']['template']['spec']['containers'][0]['resources']['limits']['memory'] == '3Gi'
    assert split[1]['spec']['containers'][0]['resources']['limits']['memory'] == '4Gi'


@pytest.mark.parametrize('live_cpu, verdict', [('0.08', 0), ('80m', 0), ('0.25', 1), ('250m', 1)])
def test_verify_accepts_either_spelling_of_the_collector_cpu_and_no_other_value(split, monkeypatch, live_cpu, verdict):
    staged, verified, _ = staged_main(split, monkeypatch, live_memory='3Gi', live_collector_cpu=live_cpu)
    assert (staged, verified) == (0, verdict)


def test_verify_refuses_a_candidate_that_still_carries_the_donor_memory(split, monkeypatch):
    staged, verified, _ = staged_main(split, monkeypatch, live_memory='4Gi')
    assert (staged, verified) == (0, 1)


def test_rollback_restores_the_4gi_donor_revision_by_name():
    # Revisions are immutable and traffic names them, so the admitted inverse brings the 4Gi donor back.
    wire = canary.encode_plan(canary.plan_for('backend', f'{BASE}=90,{SHADOW}=10', SHADOW, split=True))
    promoted = {BASE: 90, CANDIDATE: 10}  # the candidate holds the donor's share
    state = canary.TrafficState('uid', 'etag', promoted, promoted, ())
    transport = Mock(name='cloud')
    transport.name = 'projects/example/locations/us-central1/services/backend'
    transport.read.return_value = state
    receipt = dict(
        target=transport.name,
        binding=hashlib.sha256(wire.encode()).hexdigest(),
        candidate=CANDIDATE,
        uid='uid',
        etag='etag',
        tags=state.tags,
        final_map=promoted,
    )
    canary.restore_completed('backend', wire, transport, receipt, floor_check=lambda _: True)
    transport.replace.assert_called_once_with(state, {BASE: 90, SHADOW: 10})
