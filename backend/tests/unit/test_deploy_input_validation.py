"""SCA-8631: a rejected deploy dispatch never reaches a registry write or an attestation.

The production batch-worker provenance job builds, pushes and signs an image before the
deploy job runs. SCA-8610's first cut gave it a narrower guard than the deploy job, so a
preserve-live rollback dispatch with a baseline, a rollback receipt and no explicit prior
digest pushed and attested an image, then failed in the deploy job. Both jobs now run
``.github/scripts/validate_deploy_inputs.sh`` from the workflow SHA, and this test pins
that contract: the exact rejected dispatch fails, valid neighbours still pass, and the
validator runs before the first push and attestation.
"""

import os
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / '.github/scripts/validate_deploy_inputs.sh'
WORKFLOW = ROOT / '.github/workflows/gcp_diarizer.yml'

FULL_SHA = 'a' * 40
DIGEST = 'sha256:' + 'b' * 64

BASE_ENV = {
    'GITHUB_REF': 'refs/heads/main',
    'DEPLOY_ENVIRONMENT': 'prod',
    'SERVICE': 'batch-pipeline-worker',
    'SOURCE_REF': 'main',
    'MODE': 'standard',
    'PRESERVE_LIVE': 'false',
    'LIVE_BASELINE': '',
    'ENV_BASELINE': '',
    'ROLLBACK_RECEIPT': '',
    'CANDIDATE_DIGEST': '',
    'BREAK_GLASS_LOCK': 'false',
    'DRY_RUN': 'false',
    'DEPTH_OPERATION': 'plan',
    'TARGET_DEPTH': '',
    'EXPECTED_CURRENT_DEPTH': '',
    'EXPECTED_WORKER_DIGEST': '',
    'EXPECTED_WORKER_UID': '',
    'EXPECTED_WORKER_RESOURCE_VERSION': '',
    'ENV_CHANGE': '',
    'RELEASE_VERSION': '',
}


def validate(**overrides):
    env = {**BASE_ENV, 'PATH': os.environ.get('PATH', '/usr/bin:/bin'), **overrides}
    return subprocess.run(
        ['bash', str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_rollback_dispatch_without_prior_digest_is_rejected():
    # The SCA-8631 regression: baseline + rollback receipt + no image digest. The deploy
    # job rejected it only for the missing prior digest, after provenance had already
    # pushed and attested the new image.
    result = validate(
        PRESERVE_LIVE='true',
        LIVE_BASELINE='{"target": "sha256:' + 'c' * 64 + '"}',
        ROLLBACK_RECEIPT='{"safe": true}',
        CANDIDATE_DIGEST='',
        SOURCE_REF=FULL_SHA,
    )
    assert result.returncode == 1
    assert 'explicit prior digest' in result.stderr


def test_valid_forward_preserve_live_still_builds():
    result = validate(
        PRESERVE_LIVE='true',
        LIVE_BASELINE='{"target": "sha256:' + 'c' * 64 + '"}',
    )
    assert result.returncode == 0, result.stderr


def test_valid_rollback_with_prior_digest_still_passes():
    result = validate(
        PRESERVE_LIVE='true',
        LIVE_BASELINE='{"target": "sha256:' + 'c' * 64 + '"}',
        ROLLBACK_RECEIPT='{"safe": true}',
        CANDIDATE_DIGEST=DIGEST,
        SOURCE_REF=FULL_SHA,
    )
    assert result.returncode == 0, result.stderr


def test_rollback_receipt_without_preserve_live_is_rejected():
    result = validate(ROLLBACK_RECEIPT='{"safe": true}', CANDIDATE_DIGEST=DIGEST, SOURCE_REF=FULL_SHA)
    assert result.returncode == 1
    assert 'Rollback requires preserve-live' in result.stderr


def test_rollback_requires_full_merged_source_sha():
    result = validate(
        PRESERVE_LIVE='true',
        LIVE_BASELINE='{"target": "sha256:' + 'c' * 64 + '"}',
        ROLLBACK_RECEIPT='{"safe": true}',
        CANDIDATE_DIGEST=DIGEST,
        SOURCE_REF='main',
    )
    assert result.returncode == 1
    assert 'full merged source SHA' in result.stderr


def _job(name):
    return yaml.safe_load(WORKFLOW.read_text())['jobs'][name]


def _named_steps(job):
    return [step for step in job['steps'] if 'name' in step]


def test_validator_runs_before_the_first_registry_write_and_attestation():
    steps = _named_steps(_job('batch-worker-provenance'))
    names = [step['name'] for step in steps]
    validate_index = names.index('Validate deploy inputs before any registry write')
    assert validate_index < names.index('Build and push batch worker image')
    assert validate_index < names.index('Attest batch worker build provenance')
    step = steps[validate_index]
    assert step.get('continue-on-error') not in (True, 'true')
    assert 'validate_deploy_inputs.sh' in step['run']


def test_both_jobs_run_the_one_shared_validator_from_the_workflow_sha():
    for job_name in ('batch-worker-provenance', 'deploy'):
        steps = _named_steps(_job(job_name))
        runners = [step for step in steps if 'validate_deploy_inputs.sh' in step.get('run', '')]
        assert len(runners) == 1, job_name
        # The script comes from the trusted workflow checkout, never the deployed source.
        assert 'bash .github/deploy-inputs/.github/scripts/validate_deploy_inputs.sh' in runners[0]['run']
        checkouts = [step for step in steps if step['name'] == 'Checkout deploy input validation']
        assert len(checkouts) == 1, job_name
        assert checkouts[0]['with']['ref'] == '${{ github.workflow_sha }}'
        assert checkouts[0]['with']['sparse-checkout'] == '/.github/scripts/validate_deploy_inputs.sh'


def test_deploy_job_validates_before_any_image_writing_step():
    steps = _named_steps(_job('deploy'))
    names = [step['name'] for step in steps]
    validate_index = names.index('Validate Environment Input')
    for name in (
        'Deploy Diarizer to GKE cluster using Helm',
        'Dry-run worker image preserving live runtime',
        'Deploy worker image preserving live runtime',
    ):
        assert validate_index < names.index(name), name


def test_t4_apply_cannot_publish_from_a_different_mode():
    result = validate(T4_OPERATION='apply')
    assert result.returncode == 1
    assert 'T4 apply requires worker-t4-repin' in result.stderr
    for job_name in ('batch-worker-provenance', 'deploy'):
        runner = next(s for s in _job(job_name)['steps'] if 'validate_deploy_inputs.sh' in s.get('run', ''))
        assert runner['env']['T4_OPERATION'] == "${{ inputs.t4_operation || 'plan' }}"
    assert "inputs.mode != 'worker-t4-repin'" in _job('batch-worker-provenance')['if']


def test_t4_repin_admits_only_its_exact_digest_before_rehearsal_and_apply():
    steps = {s.get('name'): s for s in _job('deploy')['steps']}
    proof = steps['Admit producer-proof contract']
    assert proof['env']['MODE'] == '${{ inputs.mode }}'
    assert '$MODE\" == worker-t4-repin' in proof['run']
    assert 'target=(--image "${IMAGE_REPOSITORY}@${IMAGE_DIGEST}")' in proof['run']
    for name in ('Dry-run the dormant T4 image repin', 'Repin only the dormant T4 worker'):
        assert "steps.proof.outcome == 'success'" in steps[name]['if']
