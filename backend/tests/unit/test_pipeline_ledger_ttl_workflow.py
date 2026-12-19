"""Pin the credential-free plan and narrowly scoped Firestore TTL writer."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = yaml.safe_load((ROOT / '.github/workflows/gcp_backend.yml').read_text())
FIELD = 'projects/based-hardware/databases/omi-uc1/collectionGroups/pipeline_ledger/fields/expires_at'
VALID_RELEASE_SHA = 'a' * 40


def _ttl_dispatch_inputs(**overrides):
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


def _run_ttl_dispatch_gate(tmp_path, inputs, release_sha=VALID_RELEASE_SHA):
    event = tmp_path / 'event.json'
    event.write_text(json.dumps({'inputs': inputs}), encoding='utf-8')
    step = WORKFLOW['jobs']['plan-pipeline-ledger-ttl']['steps'][0]
    return subprocess.run(
        ['bash', '-c', step['run']],
        env={**os.environ, 'GITHUB_EVENT_PATH': str(event), 'RELEASE_SHA': release_sha},
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_ttl_plan_is_main_scoped_and_has_no_google_credentials():
    job = WORKFLOW['jobs']['plan-pipeline-ledger-ttl']
    condition = ' '.join(job['if'].split())
    assert "github.event_name == 'workflow_dispatch'" in condition
    assert "github.repository == 'BasedHardware/omi'" in condition
    assert "github.ref == 'refs/heads/main'" in condition
    assert "inputs.mode == 'plan-pipeline-ledger-ttl'" in condition
    assert "inputs.mode == 'enable-pipeline-ledger-ttl'" in condition
    assert job['permissions'] == {'actions': 'read', 'contents': 'read'}
    assert all('google-github-actions/auth@' not in step.get('uses', '') for step in job['steps'])
    assert 'id-token' not in job['permissions']
    assert WORKFLOW[True]['workflow_dispatch']['inputs']['mode']['options'][-2:] == [
        'plan-pipeline-ledger-ttl',
        'enable-pipeline-ledger-ttl',
    ]


def test_ttl_dispatch_gate_accepts_the_exact_release_surface(tmp_path):
    result = _run_ttl_dispatch_gate(tmp_path, _ttl_dispatch_inputs())
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    'override',
    [
        {'environment': 'development'},
        {'deploy_targets': 'all'},
        {'cloud_run_service': 'backend'},
        {'break_glass_lock': 'true'},
        {'skip_eligibility_proof': 'true'},
        {'deploy_gateway': 'true'},
        {'release_branch': 'topic'},
        {'service_images': 'backend=image'},
        {'break_glass_confirm': 'true'},
        {'break_glass_reason': 'reason'},
        {'requested_by': '   '},
    ],
)
def test_ttl_dispatch_gate_rejects_every_other_production_surface(tmp_path, override):
    result = _run_ttl_dispatch_gate(tmp_path, _ttl_dispatch_inputs(**override))
    assert result.returncode != 0


@pytest.mark.parametrize(
    'release_sha',
    ['', 'a' * 39, 'A' * 40, '0' * 40],
)
def test_ttl_dispatch_gate_rejects_noncanonical_release_sha(tmp_path, release_sha):
    result = _run_ttl_dispatch_gate(tmp_path, _ttl_dispatch_inputs(), release_sha)
    assert result.returncode != 0
    assert '::error::TTL requires a non-zero, lowercase full release_sha.' in result.stdout


def test_ttl_enable_is_prod_gated_and_writes_only_the_admitted_field():
    job = WORKFLOW['jobs']['enable-pipeline-ledger-ttl']
    assert job['needs'] == 'plan-pipeline-ledger-ttl'
    assert job['if'] == "inputs.mode == 'enable-pipeline-ledger-ttl'"
    assert job['environment'] == 'prod'
    assert job['permissions'] == {'id-token': 'write'}

    auth_steps = [step for step in job['steps'] if step.get('uses', '').startswith('google-github-actions/auth@')]
    assert len(auth_steps) == 1
    assert auth_steps[0]['with']['workload_identity_provider'].endswith(
        '/workloadIdentityPools/omi-gha-deploy-prod/providers/github'
    )
    assert auth_steps[0]['with']['service_account'] == 'omi-ci-deployer-prod@based-hardware.iam.gserviceaccount.com'

    scripts = [
        step.get('run', '') for step in job['steps'] if 'gcloud firestore fields ttls update' in step.get('run', '')
    ]
    assert len(scripts) == 1
    script = scripts[0]
    assert 'target=(--project=based-hardware --database=omi-uc1 --collection-group=pipeline_ledger)' in script
    assert 'gcloud firestore fields ttls update expires_at "${target[@]}" --enable-ttl --quiet' in script
    assert f'.name == "{FIELD}"' in script
    assert '.ttlConfig.state == "ACTIVE"' in script
