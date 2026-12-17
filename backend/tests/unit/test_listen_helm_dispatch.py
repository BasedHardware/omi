from pathlib import Path
import json
import os
import re
import subprocess
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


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


IMAGE_REFERENCE = 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64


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
        ('evidence', {}, False),
        ('image-only', {}, False),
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
    inputs = dict(mode=mode, environment=environment, image_tag='', image_reference='')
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


def test_helm_has_no_evidence_or_image_only_dispatch():
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend_listen_helm.yml').read_text())
    inputs = workflow[True]['workflow_dispatch']['inputs']
    assert not {'evidence_request_id', 'evidence_request'}.intersection(inputs)
    assert not {'image-only', 'evidence'}.intersection(inputs['mode']['options'])
    assert inputs['mode']['default'] == 'deploy'
