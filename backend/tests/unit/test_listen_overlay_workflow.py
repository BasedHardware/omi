"""Every step is classified; evidence never reaches an existing writer."""

from pathlib import Path
import json
import os
import re
import subprocess
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
EXACT_CONTROL = 'Verify exact listen control SHA'
EXPECTED = [
    'Validate Environment Input',
    'Checkout',
    EXACT_CONTROL,
    'Validate image-only Listen admission',
    'Bind shared record token lease rollout inputs',
    'Admit checked-out production source and image identity',
    'Checkout trusted overlay evidence controls',
    'Verify staged evidence scripts before Python',
    'Reconstruct evidence runtime before credentials',
    'Install Helm',
    'Google Auth (prod WIF)',
    'Google Auth',
    'Set up gcloud',
    'Get GKE credentials',
    'Resolve the production Listen slot',
    'Authenticate digest inspection for the protected Listen route',
    'Produce private-overlay effect receipt without mutation',
    'Upload only the sanitized overlay receipt',
    'Remove evidence private files',
    'Show Helm release history',
    'Resolve backend-listen image tag',
    'Bind the forward Listen digest source for the index gate',
    'Login to GCR for the listen-edge image read',
    'Set up Docker Buildx for the listen-edge image read',
    'Admit listen-edge image digest',
    'Materialize private listen-edge values (prod only)',
    'Checkout immutable Firestore gate controls',
    'Verify serving Firestore indexes',
    'Install private-env parser before secret injection',
    'Write private listen values to Secret Manager (no roll)',
    'Apply the listen private-env ExternalSecret (no roll)',
    'Force-sync and verify private listen env against live (no roll)',
    'Carry forward config this workflow does not own',
    'Apply non-secret backend runtime config',
    'Ensure dev parity-pack bucket (development only)',
    'Resolve optional listen env overrides',
    'Helm diff (dry run)',
    'Upgrade backend-secrets Helm chart',
    'Prove private listen env is unchanged',
    'Enforce prod listen LB connection draining timeout',
    'Load the pinned artifact action for in-job requests',
    'Run the protected weighted Listen rollout',
    'Upload the weighted Listen terminal receipt',
    'Upgrade backend-listen Helm chart',
    'Roll back backend-listen Helm release',
    'Replace only the admitted Listen image',
    'Verify rollout',
    'Verify admitted Listen digest on every serving pod',
    'Reconcile prod listen NEG zones on the LB backend',
    'Upgrade listen-edge Helm chart',
    'Show listen-edge pod status',
    'Remove private listen-edge values file',
    'Show pod status',
]
SAFE = {
    'Validate Environment Input',
    'Checkout',
    EXACT_CONTROL,
    'Admit checked-out production source and image identity',
    'Google Auth (prod WIF)',
    'Google Auth',
    'Set up gcloud',
    'Get GKE credentials',
}
NATIVE = {
    'Resolve backend-listen image tag',
    'Checkout immutable Firestore gate controls',
    'Verify serving Firestore indexes',
}
# One-time private-env migration (prod, no roll): only ever runs in its own mode, never in evidence.
MIGRATE = {
    'Install private-env parser before secret injection',
    'Write private listen values to Secret Manager (no roll)',
    'Apply the listen private-env ExternalSecret (no roll)',
    'Force-sync and verify private listen env against live (no roll)',
}
DIGEST_READ = 'Authenticate digest inspection for the protected Listen route'
FORWARD_SOURCE = 'Bind the forward Listen digest source for the index gate'
FORWARD_LISTEN_MODE = "${{ (github.event.inputs.mode || 'deploy') == 'deploy' || inputs.mode == 'weighted' }}"

EVIDENCE = {
    'Checkout trusted overlay evidence controls',
    'Verify staged evidence scripts before Python',
    'Reconstruct evidence runtime before credentials',
    'Produce private-overlay effect receipt without mutation',
    'Upload only the sanitized overlay receipt',
    'Remove evidence private files',
}


def qualify(doc):
    job = doc['jobs']['helm-upgrade']
    assert job['permissions'] == {'contents': 'read', 'id-token': 'write'}
    assert job['if'] == "${{ inputs.mode != 'canary-permissions' && !startsWith(inputs.mode, 'listend-dark-') }}"
    assert [s['name'] for s in job['steps']] == EXPECTED
    guard = job['steps'][2]
    assert guard['if'] == "${{ inputs.control_sha != '' }}"
    assert '"$DEPLOY_MODE" != deploy' in guard['run']
    for step in job['steps']:
        if step['name'] in SAFE:
            continue
        if step['name'] == DIGEST_READ:
            assert step['run'] == 'gcloud auth configure-docker gcr.io --quiet'
            assert "inputs.mode == 'image-only'" in step['if']
            assert "inputs.mode == 'evidence' && fromJSON(inputs.evidence_request).image_only != null" in step['if']
            continue
        if step['name'] in NATIVE:
            if step['name'] == 'Resolve backend-listen image tag':
                assert step['if'] == FORWARD_LISTEN_MODE
                assert step['run'].count('BACKEND_LISTEN_SOURCE_SHA') == 1
            else:
                assert step['if'] == "${{ env.BACKEND_LISTEN_SOURCE_SHA != '' }}"
            continue
        expr = step.get('if', '')
        if step['name'] in MIGRATE:
            assert expr == "${{ inputs.mode != 'evidence' && inputs.mode == 'private-env-migrate' }}"
            continue
        if step['name'] in EVIDENCE:
            assert "inputs.mode == 'evidence'" in expr
        else:
            assert expr.startswith("${{ inputs.mode != 'evidence' &&") or expr == "${{ inputs.mode != 'evidence' }}"
    for name, other in doc['jobs'].items():
        if name == 'canary-permission-readback':
            assert other.get('if') == (
                "${{ github.event_name == 'workflow_dispatch' && inputs.mode == 'canary-permissions' }}"
            )
            assert 'needs' not in other and 'outputs' not in other
        elif name in {'admit-listend-dark', 'apply-listend-dark'}:
            # SCA-8046: the dark listend jobs run only for their own dispatch modes.
            assert "github.event_name == 'workflow_dispatch'" in other['if']
            assert 'listend-dark-' in other['if']
        elif name not in {'helm-upgrade', 'runtime-reconstruction'}:
            assert "inputs.mode == 'deploy'" in other.get('if', '')
    assert job['environment'] == "${{ github.event.inputs.environment == 'prod' && 'prod' || 'development' }}"
    assert doc['concurrency']['cancel-in-progress'] is False


def test_all_steps_and_downstream_jobs_refuse_evidence_writers():
    doc = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    qualify(doc)
    for step in doc['jobs']['helm-upgrade']['steps']:
        if step['name'] not in SAFE | EVIDENCE | NATIVE | {DIGEST_READ}:
            # First conjunction is false regardless of success(), always(), or cancellation.
            assert "inputs.mode != 'evidence'" in step['if']
    clean = next(s for s in doc['jobs']['helm-upgrade']['steps'] if s['name'] == 'Remove evidence private files')
    assert {step['name'] for step in doc['jobs']['helm-upgrade']['steps'] if 'always()' in step.get('if', '')} == {
        'Remove evidence private files',
        'Upload the weighted Listen terminal receipt',
        'Show listen-edge pod status',
        'Remove private listen-edge values file',
        'Show pod status',
    }
    assert 'always()' in clean['if']
    assert clean['run'].startswith('rm -rf -- "$RUNNER_TEMP/listen-overlay-evidence"')


def test_canary_permission_readback_rejects_development_before_credentials():
    doc = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    readback = doc['jobs']['canary-permission-readback']
    assert readback['environment'] == "${{ github.event.inputs.environment == 'prod' && 'prod' || 'development' }}"
    first = readback['steps'][0]
    assert first['name'] == 'Require a pinned main dispatch'
    assert first['env']['DISPATCH_ENVIRONMENT'] == '${{ inputs.environment }}'
    env = {
        **os.environ,
        'EXPECTED_SHA': 'a' * 40,
        'GITHUB_SHA': 'a' * 40,
        'GITHUB_REF': 'refs/heads/main',
        'GITHUB_RUN_ATTEMPT': '1',
        'DISPATCH_BRANCH': 'main',
        'BREAK_GLASS': 'false',
    }
    result = subprocess.run(
        ['bash', '-c', first['run']],
        env={**env, 'DISPATCH_ENVIRONMENT': 'development'},
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 1
    assert 'Listen canary permission readback requires environment=prod' in result.stdout
    subprocess.run(['bash', '-c', first['run']], env={**env, 'DISPATCH_ENVIRONMENT': 'prod'}, check=True, timeout=5)


def test_new_unclassified_step_fails_closed_even_if_name_sounds_safe():
    doc = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    doc['jobs']['helm-upgrade']['steps'].append({'name': 'Read-only preview', 'run': 'kubectl apply -f x'})
    with pytest.raises(AssertionError):
        qualify(doc)


def test_evidence_uses_control_sha_and_exact_candidate_not_deploy_for_evidence():
    doc = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    steps = {s['name']: s for s in doc['jobs']['helm-upgrade']['steps']}
    assert steps['Checkout trusted overlay evidence controls']['with']['ref'] == '${{ github.workflow_sha }}'
    control = steps['Checkout trusted overlay evidence controls']['with']
    assert control['sparse-checkout-cone-mode'] is False
    listen_scripts = [
        line.strip().lstrip('/')
        for line in control['sparse-checkout'].splitlines()
        if line.strip().startswith('/.github/scripts/')
    ]
    # The control checkout carries exactly the scripts evidence mode runs or hashes, and the producer's own
    # control-diff list names the same set, so the two cannot drift apart.
    producer = (ROOT / '.github/scripts/listen_overlay_evidence.py').read_text()
    assert sorted(listen_scripts) == sorted(set(re.findall(r"'(\.github/scripts/[^']+)'", producer)))
    tree = subprocess.check_output(['git', 'ls-tree', 'HEAD', '--', *listen_scripts], cwd=ROOT, text=True)
    pin = subprocess.check_output(['git', 'hash-object', '--stdin'], input=tree, text=True).strip()
    guard_step = steps['Verify staged evidence scripts before Python']
    # Every evidence request, not only image-only ones, runs the pin before any staged Python.
    assert guard_step['if'] == "${{ inputs.mode == 'evidence' || inputs.mode == 'image-only' }}"
    guard = guard_step['run']
    assert f'reviewed_listen_scripts={pin}' in guard.splitlines()
    assert 'test "${staged[*]}" = "${listen_scripts[*]}"' in guard.splitlines()
    for step_name in ('Replace only the admitted Listen image', 'Verify admitted Listen digest on every serving pod'):
        assert '.github/listen-evidence-control/.github/scripts/listen_overlay_evidence.py' in steps[step_name]['run']
    assert "inputs.expected_sha" in steps['Checkout']['with']['ref']
    assert 'LISTEN_PRIVATE_VALUES_YAML' not in steps['Reconstruct evidence runtime before credentials'].get('env', {})
    receipt = steps['Produce private-overlay effect receipt without mutation']
    assert 'inputs.evidence_request }}' not in str(receipt.get('env', {}))
    assert 'inputs.evidence_request' not in receipt['run']
    upload = steps['Upload only the sanitized overlay receipt']['with']
    assert upload['path'] == '${{ runner.temp }}/listen-overlay-receipt.json'
    assert '*' not in upload['path']


def test_image_only_uses_index_gate_and_excludes_other_writers():
    doc = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    steps = {s['name']: s for s in doc['jobs']['helm-upgrade']['steps']}
    assert 'inputs.mode == \'image-only\'' in steps['Replace only the admitted Listen image']['if']
    assert list(steps).index('Verify serving Firestore indexes') < list(steps).index(
        'Replace only the admitted Listen image'
    )
    for name in (
        'Apply non-secret backend runtime config',
        'Upgrade backend-secrets Helm chart',
        'Upgrade backend-listen Helm chart',
        'Roll back backend-listen Helm release',
        'Reconcile prod listen NEG zones on the LB backend',
        'Upgrade listen-edge Helm chart',
    ):
        assert "inputs.mode == 'image-only'" not in steps[name]['if']
        assert "'deploy'" in steps[name]['if'] or "'rollback'" in steps[name]['if']
    assert "inputs.mode == 'deploy'" in doc['jobs']['deploy-neg-coverage-exporter']['if']


def test_native_index_gate_cannot_run_for_evidence_or_digest_rollback():
    doc = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    steps = doc['jobs']['helm-upgrade']['steps']
    writers = {s['name']: s['if'] for s in steps if 'echo "BACKEND_LISTEN_SOURCE_SHA=' in s.get('run', '')}
    assert writers == {
        'Resolve backend-listen image tag': FORWARD_LISTEN_MODE,
        FORWARD_SOURCE: (
            "${{ inputs.mode != 'evidence' && inputs.mode == 'image-only' "
            "&& fromJSON(inputs.evidence_request).operation == 'deploy' }}"
        ),
    }
    assert all('always()' not in step.get('if', '') for step in steps if step['name'] in NATIVE | {FORWARD_SOURCE})
    assert all('BACKEND_LISTEN_SOURCE_SHA' not in step.get('env', {}) for step in steps)
    assert 'BACKEND_LISTEN_SOURCE_SHA' not in doc.get('env', {})
    assert 'BACKEND_LISTEN_SOURCE_SHA' not in doc['jobs']['helm-upgrade'].get('env', {})


@pytest.mark.parametrize(
    'updates,typed,ref,attempt',
    [
        ({}, None, 'refs/heads/main', '1'),
        ({'mode': 'deploy'}, 'deploy', 'refs/heads/main', '1'),
        ({'mode': 'deploy'}, 'evidence', 'refs/heads/main', '1'),
        ({'mode': 'EVIDENCE'}, 'EVIDENCE', 'refs/heads/main', '1'),
        ({'mode': '$(touch injected)'}, None, 'refs/heads/main', '1'),
        ({'environment': '$(touch injected)'}, None, 'refs/heads/main', '1'),
        ({'expected_sha': '$(touch injected)'}, None, 'refs/heads/main', '1'),
        ({'control_sha': 'b' * 40}, None, 'refs/heads/main', '1'),
        ({'evidence_request': '{"bad":'}, None, 'refs/heads/main', '1'),
        ({'evidence_request': '{"image_only": {}, "overlay_state":"present"}'}, None, 'refs/heads/main', '1'),
        ({'branch': 'release'}, None, 'refs/heads/main', '1'),
        ({'break_glass_lock': False}, None, 'refs/heads/main', '1'),
        ({'break_glass_lock': True}, None, 'refs/heads/main', '1'),
        ({'break_glass_lock': 'true'}, None, 'refs/heads/main', '1'),
        ({'helm_revision': '42'}, None, 'refs/heads/main', '1'),
        ({'listen_edge_image_digest': 'sha256:' + 'a' * 64}, None, 'refs/heads/main', '1'),
        ({}, None, 'refs/heads/unreviewed', '1'),
        ({}, None, 'refs/heads/main', '2'),
    ],
)
def test_dispatch_validation_is_early_and_literal(tmp_path, updates, typed, ref, attempt):
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    first, checkout, *_ = workflow['jobs']['helm-upgrade']['steps']
    assert first['if'] == "github.event_name == 'workflow_dispatch'"
    assert checkout['name'] == 'Checkout'
    assert '${{' not in first['run']
    inputs = dict(
        mode='evidence',
        environment='prod',
        branch='main',
        expected_sha='a' * 40,
        evidence_request_id='a' * 32,
        control_sha='',
        helm_revision='',
        listen_edge_image_digest='',
        break_glass_lock='false',
        evidence_request='{"image_only": {}, "overlay_state":"references"}',
    )
    inputs.update(updates)
    event = tmp_path / 'event.json'
    event.write_text(json.dumps({'inputs': inputs}))
    result = subprocess.run(
        ['bash', '-c', first['run']],
        cwd=tmp_path,
        capture_output=True,
        env={
            **os.environ,
            'DISPATCH_MODE': typed or inputs['mode'],
            'DISPATCH_ENVIRONMENT': inputs['environment'],
            'GITHUB_EVENT_PATH': str(event),
            'GITHUB_ENV': str(tmp_path / 'github-env'),
            'GITHUB_REF': ref,
            'GITHUB_RUN_ATTEMPT': attempt,
        },
        timeout=5,
    )
    valid_inputs = updates in ({}, {'break_glass_lock': False})
    accepted = (valid_inputs and ref == 'refs/heads/main' and attempt == '1') or typed == 'deploy'
    assert (result.returncode == 0) == accepted
    assert not (tmp_path / 'injected').exists()
    assert result.stderr == b''
    if accepted:
        assert result.stdout == b''
    elif ref != 'refs/heads/main' or attempt != '1':
        assert result.stdout == b'::error::Listen evidence requires refs/heads/main and run attempt 1.\n'
    elif set(updates) & {
        'expected_sha',
        'control_sha',
        'evidence_request',
        'branch',
        'break_glass_lock',
        'helm_revision',
        'listen_edge_image_digest',
    }:
        field = next(iter(updates))
        assert result.stdout.decode() == f'::error::Invalid Listen evidence dispatch input: {field}.\n'
    else:
        assert result.stdout == b''


IMAGE_REFERENCE = 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64
OTHER_REFERENCE = 'gcr.io/based-hardware/backend@sha256:' + 'b' * 64


@pytest.mark.parametrize(
    'mode,updates,accepted',
    [
        ('deploy', {}, True),
        ('deploy', {'image_reference': IMAGE_REFERENCE}, True),
        ('deploy', {'image_reference': IMAGE_REFERENCE, 'image_tag': 'abc1234'}, False),
        ('deploy', {'image_reference': 'gcr.io/based-hardware/backend:abc1234'}, False),
        ('deploy', {'image_reference': 'sha256:' + 'a' * 64}, False),
        ('deploy', {'image_reference': IMAGE_REFERENCE.replace('backend', 'pusher')}, False),
        ('deploy', {'image_reference': IMAGE_REFERENCE[:-1]}, False),
        ('deploy', {'image_reference': IMAGE_REFERENCE + '\n'}, False),
        ('deploy', {'image_reference': IMAGE_REFERENCE + ' $(touch injected)'}, False),
        ('rollback', {}, True),
        ('rollback', {'image_reference': IMAGE_REFERENCE}, False),
        ('private-env-migrate', {'image_reference': IMAGE_REFERENCE}, False),
        (
            'image-only',
            {'image_reference': IMAGE_REFERENCE, 'evidence_request': json.dumps({'image': IMAGE_REFERENCE})},
            True,
        ),
        (
            'image-only',
            {'image_reference': OTHER_REFERENCE, 'evidence_request': json.dumps({'image': IMAGE_REFERENCE})},
            False,
        ),
        ('image-only', {'image_reference': IMAGE_REFERENCE}, False),
    ],
)
def test_image_reference_is_validated_before_checkout(tmp_path, mode, updates, accepted):
    _assert_image_reference_dispatch(tmp_path, mode, 'prod', updates, accepted)


@pytest.mark.parametrize('mode', ['deploy', 'rollback'])
def test_development_refuses_image_reference_and_keeps_its_other_dispatches(tmp_path, mode):
    # Only prod keeps a serving digest on a later chart-only run.
    _assert_image_reference_dispatch(tmp_path / 'plain', mode, 'development', {}, True)
    _assert_image_reference_dispatch(tmp_path / 'tag', mode, 'development', {'image_tag': 'abc1234'}, True)
    _assert_image_reference_dispatch(
        tmp_path / 'digest', mode, 'development', {'image_reference': IMAGE_REFERENCE}, False
    )


def _assert_image_reference_dispatch(tmp_path, mode, environment, updates, accepted):
    tmp_path.mkdir(parents=True, exist_ok=True)
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    first = workflow['jobs']['helm-upgrade']['steps'][0]
    assert first['env']['DISPATCH_IMAGE_REFERENCE'] == '${{ inputs.image_reference }}'
    inputs = dict(mode=mode, environment=environment, image_tag='', image_reference='', evidence_request='')
    inputs.update(updates)
    event = tmp_path / 'event.json'
    event.write_text(json.dumps({'inputs': inputs}))
    result = subprocess.run(
        ['bash', '-c', first['run']],
        cwd=tmp_path,
        capture_output=True,
        env={
            **os.environ,
            'DISPATCH_MODE': mode,
            'DISPATCH_ENVIRONMENT': environment,
            'DISPATCH_IMAGE_REFERENCE': inputs['image_reference'],
            'GITHUB_EVENT_PATH': str(event),
            'GITHUB_ENV': str(tmp_path / 'github-env'),
            'GITHUB_REF': 'refs/heads/main',
            'GITHUB_RUN_ATTEMPT': '1',
        },
        timeout=5,
    )
    assert (result.returncode == 0) == accepted
    github_env = tmp_path / 'github-env'
    if accepted and environment == 'prod' and mode in {'deploy', 'rollback'}:
        assert re.fullmatch(r'LISTEN_JOB_DEADLINE=\d+\.\d+\n', github_env.read_text())
    else:
        assert not github_env.exists()
    assert not (tmp_path / 'injected').exists()
    assert result.stdout == result.stderr == b''


@pytest.mark.parametrize('blank_inputs', ['empty', 'omitted', 'null'])
def test_evidence_takes_only_the_image_its_request_names(tmp_path, blank_inputs):
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    first = workflow['jobs']['helm-upgrade']['steps'][0]
    request = {'image_only': {}, 'overlay_state': 'references', 'image': IMAGE_REFERENCE}
    for reference, accepted in (('', True), (IMAGE_REFERENCE, True), (OTHER_REFERENCE, False)):
        inputs = dict(
            mode='evidence',
            environment='prod',
            branch='main',
            expected_sha='a' * 40,
            evidence_request_id='a' * 32,
            control_sha='',
            helm_revision='',
            listen_edge_image_digest='',
            break_glass_lock='false',
            image_tag='',
            image_reference=reference,
            evidence_request=json.dumps(request),
        )
        if blank_inputs == 'omitted':
            inputs = {key: value for key, value in inputs.items() if value != ''}
        elif blank_inputs == 'null':
            inputs = {key: None if value == '' else value for key, value in inputs.items()}
        event = tmp_path / 'event.json'
        event.write_text(json.dumps({'inputs': inputs}))
        result = subprocess.run(
            ['bash', '-c', first['run']],
            cwd=tmp_path,
            capture_output=True,
            env={
                **os.environ,
                'DISPATCH_MODE': 'evidence',
                'DISPATCH_ENVIRONMENT': 'prod',
                'DISPATCH_IMAGE_REFERENCE': reference,
                'GITHUB_EVENT_PATH': str(event),
                'GITHUB_REF': 'refs/heads/main',
                'GITHUB_RUN_ATTEMPT': '1',
            },
            timeout=5,
        )
        assert (result.returncode == 0) == accepted, reference


@pytest.mark.parametrize('blank_inputs', ['empty', 'omitted', 'null'])
def test_image_only_admission_binds_the_reference_to_its_proof(tmp_path, blank_inputs):
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    steps = {s['name']: s for s in workflow['jobs']['helm-upgrade']['steps']}
    admission = steps['Validate image-only Listen admission']['run']
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    inputs = dict(
        branch='main',
        expected_sha=head,
        break_glass_lock=False,
        gateway_feature_mode='chart-default',
        chat_agent_route='chart-default',
        allow_direct_model_exception='chart-default',
        image_tag='',
        helm_revision='',
        listen_edge_image_digest='',
        evidence_request_id='',
        stt_service_models='',
        translation_service_models='',
        control_sha='',
    )
    if blank_inputs == 'omitted':
        inputs = {key: value for key, value in inputs.items() if value != ''}
    elif blank_inputs == 'null':
        inputs = {key: None if value == '' else value for key, value in inputs.items()}
    event = tmp_path / 'image-only.json'
    inputs['evidence_request'] = json.dumps(dict(image=IMAGE_REFERENCE, control_sha=head, operation='deploy'))
    for reference, accepted in ((IMAGE_REFERENCE, True), (OTHER_REFERENCE, False)):
        inputs['image_reference'] = reference
        event.write_text(json.dumps({'inputs': inputs}))
        result = subprocess.run(
            ['bash', '-c', admission],
            cwd=ROOT,
            capture_output=True,
            env={
                **os.environ,
                'DEPLOY_ENV': 'prod',
                'GITHUB_EVENT_NAME': 'workflow_dispatch',
                'GITHUB_EVENT_PATH': str(event),
                'GITHUB_REF': 'refs/heads/main',
                'GITHUB_RUN_ATTEMPT': '1',
                'GITHUB_SHA': head,
            },
            timeout=5,
        )
        assert (result.returncode == 0) == accepted, result.stderr
