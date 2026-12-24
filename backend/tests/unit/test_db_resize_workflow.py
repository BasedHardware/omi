"""Pin the prod-jobs Cloud SQL tier allowlist and its single gcloud write."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = yaml.safe_load((ROOT / '.github/workflows/gcp_backend.yml').read_text())
JOB = WORKFLOW['jobs']['db-resize']


def _inputs(**overrides):
    inputs = {
        'environment': 'prod',
        'deploy_targets': 'cloud-run-only',
        'cloud_run_service': 'all',
        'break_glass_lock': 'false',
        'skip_eligibility_proof': 'false',
        'deploy_gateway': 'false',
        'release_branch': '',
        'service_images': '',
        'break_glass_confirm': '',
        'break_glass_reason': '',
        'requested_by': 'unit-test',
    }
    inputs.update(overrides)
    return inputs


def _run_gate(tmp_path, target, inputs=None):
    event = tmp_path / 'event.json'
    event.write_text(json.dumps({'inputs': inputs or _inputs()}), encoding='utf-8')
    return subprocess.run(
        ['bash', '-c', JOB['steps'][0]['run']],
        env={**os.environ, 'GITHUB_EVENT_PATH': str(event), 'TARGET': target},
        capture_output=True,
        text=True,
        timeout=10,
    )


@pytest.mark.parametrize('tier', ['db-custom-2-8192', 'db-custom-4-16384', 'db-custom-8-32768'])
def test_gate_accepts_each_allowlisted_tier(tmp_path, tier):
    result = _run_gate(tmp_path, f'prod-jobs:{tier}')
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    'target',
    [
        '',
        'prod-jobs',
        'prod-jobs:',
        'prod-jobs:db-custom-16-65536',
        'prod-jobs:db-custom-4-16384 --activation-policy=NEVER',
        'prod-db:db-custom-4-16384',
        'PROD-JOBS:db-custom-4-16384',
        ' prod-jobs:db-custom-4-16384',
    ],
)
def test_gate_rejects_every_other_target(tmp_path, target):
    result = _run_gate(tmp_path, target)
    assert result.returncode != 0


@pytest.mark.parametrize(
    'override',
    [
        {'environment': 'development'},
        {'deploy_targets': 'all'},
        {'cloud_run_service': 'backend'},
        {'break_glass_lock': 'true'},
        {'skip_eligibility_proof': 'true'},
        {'service_images': 'backend=image'},
        {'requested_by': '   '},
    ],
)
def test_gate_rejects_other_dispatch_surfaces(tmp_path, override):
    result = _run_gate(tmp_path, 'prod-jobs:db-custom-4-16384', _inputs(**override))
    assert result.returncode != 0


def test_gate_runs_before_auth_and_the_only_write_is_the_tier_patch():
    condition = ' '.join(JOB['if'].split())
    assert "github.ref == 'refs/heads/main'" in condition
    assert "inputs.mode == 'db-resize'" in condition
    assert JOB['environment'] == 'prod'
    assert JOB['permissions'] == {'id-token': 'write'}
    assert JOB.get('needs') is None

    steps = JOB['steps']
    auth = [i for i, step in enumerate(steps) if step.get('uses', '').startswith('google-github-actions/auth@')]
    assert auth == [1]
    assert steps[1]['with']['service_account'] == 'omi-ci-deployer-prod@based-hardware.iam.gserviceaccount.com'

    gcloud_lines = [line.strip() for step in steps for line in step.get('run', '').splitlines() if 'gcloud ' in line]
    writes = [line for line in gcloud_lines if 'instances describe' not in line]
    assert writes == ['gcloud sql instances patch "${target[@]}" --tier="$tier" --quiet']


def test_no_other_job_runs_in_db_resize_mode():
    for name, job in WORKFLOW['jobs'].items():
        if name == 'db-resize':
            continue
        assert 'db-resize' not in str(job.get('if', '')), name
    assert 'db-resize' in WORKFLOW[True]['workflow_dispatch']['inputs']['mode']['options']
