"""Pin the credential-free plan and narrowly scoped Firestore TTL writer."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = yaml.safe_load((ROOT / '.github/workflows/gcp_backend.yml').read_text())
FIELD = 'projects/based-hardware/databases/omi-uc1/collectionGroups/pipeline_ledger/fields/expires_at'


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
