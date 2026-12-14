"""Paid recovery must target the actual sweep owner, with deployable time budgets."""

from pathlib import Path
import os
import subprocess
import sys

import pytest
import yaml

from scripts.render_backend_runtime_env import _render_env_vars, _render_cloud_run_state, _render_flags
from scripts.runtime_env_validation.workflows import _extract_workflow_cloud_run_targets
from utils.cloud_tasks import DISPATCH_DEADLINE_SECONDS

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def fast_safe_yaml(monkeypatch):
    monkeypatch.setattr(yaml, 'safe_load', lambda stream: yaml.load(stream, Loader=yaml.CSafeLoader))


@pytest.mark.parametrize('environment,suffix', [('prod', 'hhibjajaja'), ('dev', 'dt5lrfkkoa')])
def test_recovery_targets_integration_with_declared_platform_timeout(environment, suffix, monkeypatch):
    manifest = yaml.safe_load((ROOT / 'backend/deploy/runtime_env.yaml').read_text())
    config = manifest['environments'][environment]
    services = config['cloud_run']['services']
    integration = services['backend-integration']
    audience = integration['env']['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE']
    assert audience == {'value': f'https://backend-integration-{suffix}-uc.a.run.app', 'category': 'service_auth'}
    assert _render_env_vars({'BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE': audience}) == (
        f'BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE={audience["value"]}'
    )
    if environment == 'prod':
        queue = integration['env']['BATCH_PIPELINE_RECOVERY_TASKS_QUEUE']
        assert queue == {'value': 'batch-quarantine-recovery', 'category': 'reliability'}
        assert queue['value'] != integration['env']['SYNC_TASKS_QUEUE']['value']
        assert integration['env']['BATCH_PIPELINE_SERVING_ENABLED']['value'] == 'true'
        sync = services['backend-sync']['env']
        backfill = services['backend-sync-backfill']['env']
        assert sync['BATCH_PIPELINE_SERVING_ENABLED']['value'] == 'true'
        assert backfill['BATCH_PIPELINE_SERVING_ENABLED']['value'] == 'false'
        for host in (sync, backfill):
            assert host['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE'] == audience
            assert host['BATCH_PIPELINE_RECOVERY_TASKS_QUEUE'] == queue
    for host in services.values():
        if host['env'].get('BATCH_PIPELINE_SERVING_ENABLED', {}).get('value') != 'true':
            continue
        assert host['env']['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE']['value'] == audience['value']
        assert integration['env']['BATCH_PIPELINE_RECOVERY_MODE']['value'] == 'on'
    timeout = integration['flags']['--timeout']
    assert int(timeout.removesuffix('s')) >= DISPATCH_DEADLINE_SECONDS > 300
    assert f'--timeout={timeout}' in _render_flags(integration['flags'])
    monkeypatch.setenv('CLOUD_RUN_VPC_NETWORK', 'synthetic-network')
    monkeypatch.setenv('CLOUD_RUN_VPC_SUBNET', 'synthetic-subnet')
    # Verify the manifest reaches the deploy action and its validator state.
    for service in services.values():
        for binding in service['env'].values():
            if 'env_var' in binding:
                monkeypatch.setenv(binding['env_var'], str(binding.get('default', 'synthetic-value')))
    for job in config['cloud_run'].get('jobs', {}).values():
        for binding in job.get('env', {}).values():
            if 'env_var' in binding:
                monkeypatch.setenv(binding['env_var'], str(binding.get('default', 'synthetic-value')))
    assert _render_cloud_run_state(config)['services']['backend-integration']['flags']['--timeout'] == timeout
    if environment == 'prod':
        rendered_services = _render_cloud_run_state(config)['services']
        rendered = rendered_services['backend-integration']['env']
        assert (
            next(e['value'] for e in rendered if e['name'] == 'BATCH_PIPELINE_RECOVERY_TASKS_QUEUE') == queue['value']
        )
        for name in ('backend-sync', 'backend-sync-backfill'):
            host_env = {entry['name']: entry['value'] for entry in rendered_services[name]['env'] if 'value' in entry}
            assert host_env['BATCH_PIPELINE_RECOVERY_TASK_AUDIENCE'] == audience['value']
            assert host_env['BATCH_PIPELINE_RECOVERY_TASKS_QUEUE'] == queue['value']
    workflow = yaml.safe_load((ROOT / '.github/workflows/gcp_backend.yml').read_text())
    targets = _extract_workflow_cloud_run_targets(workflow, env=environment, manifest=manifest, workflow_root=ROOT)
    assert targets['services']['backend-integration']['flags']['--timeout'] == timeout


@pytest.mark.parametrize('inventory', ['present', 'present_short', 'absent', 'denied', 'unexpected'])
def test_recovery_queue_provisioning_is_bounded_and_inventory_errors_fail_closed(tmp_path, inventory):
    action = yaml.safe_load((ROOT / '.github/actions/deploy-backend-stack/action.yml').read_text())
    steps = action['runs']['steps']
    index = next(
        i for i, step in enumerate(steps) if step['name'] == 'Configure production batch quarantine recovery queue'
    )
    step = steps[index]
    # The integration-only profile must leave the existing recovery queue alone;
    # ordinary production deploys retain the same bounded reconciliation below.
    assert (
        step['if']
        == "${{ inputs.cloud_run_service == 'all' && (inputs.integration_only != 'true' && (inputs.runtime_env == 'prod')) }}"
    )
    assert index < next(i for i, s in enumerate(steps) if s.get('id') == 'deploy-backend-integration')
    script = (
        step['run']
        .replace('${{ inputs.project_id }}', 'synthetic-project')
        .replace('${{ inputs.region }}', 'synthetic-region')
    )
    # A non-default cap proves a full deploy honors reviewed ops even after the next capacity change.
    scripts = tmp_path / 'control/backend/scripts'
    ops = scripts.parent / 'deploy/ops'
    scripts.mkdir(parents=True)
    ops.mkdir(parents=True)
    (scripts / 'ops_train.py').write_bytes((ROOT / 'backend/scripts/ops_train.py').read_bytes())
    config = yaml.safe_load((ROOT / 'backend/deploy/ops/prod.yaml').read_text())
    config['cloud_tasks']['batch-quarantine-recovery']['max_concurrent_dispatches'] = 37
    (ops / 'prod.yaml').write_text(yaml.safe_dump(config))
    trace = tmp_path / 'calls'
    fake = tmp_path / 'gcloud'
    fake.write_text('''#!/bin/bash
printf '%s\\n' "$*" >> "$TRACE"
if [[ "$3" == list ]]; then
  case "$INVENTORY" in
    present) echo projects/synthetic-project/locations/synthetic-region/queues/batch-quarantine-recovery ;;
    present_short) echo batch-quarantine-recovery ;;
    absent) ;;
    denied) exit 1 ;;
    unexpected) echo unexpected ;;
  esac
fi
''')
    fake.chmod(0o755)
    result = subprocess.run(
        ['bash', '-c', script],
        env={
            **os.environ,
            'PATH': f'{tmp_path}:{Path(sys.executable).parent}:/usr/bin:/bin',
            'DEPLOY_CONTROL_SCRIPTS': str(scripts),
            'TRACE': str(trace),
            'INVENTORY': inventory,
        },
        capture_output=True,
        text=True,
    )
    calls = trace.read_text().splitlines()
    assert (result.returncode == 0) is (inventory in {'present', 'present_short', 'absent'})
    assert len(calls) == (2 if inventory in {'present', 'present_short', 'absent'} else 1)
    if result.returncode == 0:
        operation = 'update' if inventory in {'present', 'present_short'} else 'create'
        assert calls[1].startswith(f'tasks queues {operation} batch-quarantine-recovery ')
        for option in [
            # 10-19 01:27Z raise; the 07:07Z train reset it to 4/4 and failed the 5% re-qualification.
            '--max-concurrent-dispatches=37',
            '--max-dispatches-per-second=8',
            '--max-attempts=5',
            '--min-backoff=5s',
            '--max-backoff=60s',
        ]:
            assert option in calls[1]


def test_prod_integration_pins_the_ramp_recovery_dispatch_batch(monkeypatch):
    """Set live to 64 during the 10-19 ramp; without the manifest value every train restores 16."""
    import importlib

    overlay = yaml.safe_load((ROOT / 'backend/deploy/runtime_env/prod.overlay.yaml').read_text())
    env = overlay['overlay']['cloud_run']['services']['backend-integration']['env']
    assert env['BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE']['value'] == '64'
    batch_pipeline = importlib.import_module('config.batch_pipeline')
    monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_DISPATCH_BATCH_SIZE', '64')
    assert batch_pipeline.recovery_dispatch_batch_size() == 64  # within the code bound, not clamped back to 16
