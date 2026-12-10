"""FinOps deploy-workflow invariants preventing recurring GCP spend leaks.

Enforces three lessons from the Dec 2026 FinOps cleanup:
1. Every Cloud Run service call to attach_cloud_run_gmp_sidecar.py (workflows,
   composite actions, and backend/deploy/staging/deploy.sh) passes --config-env
   and never --config-secret (no per-deploy Secret Manager version bloat).
2. Non-prod desktop-backend deploys keep request-based CPU throttling enabled.
3. Active workflows never probe or provision the retired dev monitoring host
   monitor.omiapi.com.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts import select_backend_unit_tests as _selector

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS_DIR = ROOT / '.github' / 'workflows'
ACTIONS_DIR = ROOT / '.github' / 'actions'
STAGING_DEPLOY_SH = ROOT / 'backend' / 'deploy' / 'staging' / 'deploy.sh'
YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

EXPECTED_SERVICE_ATTACH_STEPS = {
    (
        '.github/actions/deploy-backend-stack/action.yml',
        'Attach Managed Prometheus sidecar to ${{ inputs.service }} candidate',
    ),
    (
        '.github/actions/deploy-backend-stack/action.yml',
        'Attach Managed Prometheus to sync and integration candidates',
    ),
    (
        '.github/actions/deploy-projection-pump/action.yml',
        'Attach revision-aware Managed Prometheus to the projection pump candidate',
    ),
    (
        '.github/workflows/desktop_backend_auto_dev.yml',
        'deploy/Attach Managed Prometheus sidecar to development candidate',
    ),
    (
        '.github/workflows/desktop_backend_prod.yml',
        'deploy/Attach Managed Prometheus sidecar to production candidate',
    ),
}


def _iter_workflow_steps(required_substring: str):
    for path in sorted(WORKFLOWS_DIR.glob('*.yml')):
        text = path.read_text(encoding='utf-8')
        if required_substring not in text:
            continue
        data = yaml.load(text, Loader=YAML_LOADER) or {}
        for job_name, job in (data.get('jobs') or {}).items():
            if not isinstance(job, dict):
                continue
            for step in job.get('steps') or []:
                if isinstance(step, dict):
                    label = f'{job_name}/{step.get("name") or step.get("id") or "<unnamed>"}'
                    yield path.relative_to(ROOT).as_posix(), label, step
    for path in sorted(ACTIONS_DIR.glob('*/action.yml')):
        text = path.read_text(encoding='utf-8')
        if required_substring not in text:
            continue
        data = yaml.load(text, Loader=YAML_LOADER) or {}
        runs = data.get('runs') or {}
        for step in runs.get('steps') or []:
            if isinstance(step, dict):
                yield path.relative_to(ROOT).as_posix(), step.get('name') or step.get('id') or '<unnamed>', step


def test_cloud_run_service_gmp_sidecar_steps_use_config_env():
    """Every Cloud Run service GMP sidecar attachment must pass --config-env instead of minting Secret versions."""
    found_attach_steps: set[tuple[str, str]] = set()
    violations: list[str] = []
    invoke_re = re.compile(r'python3?\b[^\n]*attach_cloud_run_gmp_sidecar\.py')
    for rel_path, step_label, step in _iter_workflow_steps('attach_cloud_run_gmp_sidecar.py'):
        run = step.get('run')
        if not isinstance(run, str) or not invoke_re.search(run):
            continue
        if '--job' in run or '--prepare-config' in run:
            continue
        found_attach_steps.add((rel_path, step_label))
        if '--config-env' not in run:
            violations.append(f'{rel_path} [{step_label}]: missing --config-env')
        if '--config-secret' in run:
            violations.append(f'{rel_path} [{step_label}]: must not use --config-secret')
    assert found_attach_steps == EXPECTED_SERVICE_ATTACH_STEPS, (
        f'unexpected service GMP attach set:\n'
        f'  missing: {sorted(EXPECTED_SERVICE_ATTACH_STEPS - found_attach_steps)}\n'
        f'  extra:   {sorted(found_attach_steps - EXPECTED_SERVICE_ATTACH_STEPS)}'
    )
    assert not violations, '\n'.join(violations)


def test_staging_deploy_script_uses_config_env_for_gmp_sidecar():
    """backend/deploy/staging/deploy.sh must keep --config-env on its sidecar attachment."""
    joined = re.sub(r'\\\n\s*', ' ', STAGING_DEPLOY_SH.read_text(encoding='utf-8'))
    lines = [
        line.strip()
        for line in joined.splitlines()
        if 'attach_cloud_run_gmp_sidecar.py' in line and not line.lstrip().startswith('#')
    ]
    assert lines, 'expected attach_cloud_run_gmp_sidecar.py invocation in backend/deploy/staging/deploy.sh'
    for line in lines:
        assert '--config-env' in line, f'staging deploy.sh sidecar call missing --config-env:\n{line}'
        assert '--config-secret' not in line, f'staging deploy.sh sidecar call must not use --config-secret:\n{line}'


def test_non_prod_desktop_backend_deploy_preserves_cpu_throttling():
    """Dev desktop-backend deploy must keep request-based CPU throttling enabled."""
    desktop_dev = (WORKFLOWS_DIR / 'desktop_backend_auto_dev.yml').read_text(encoding='utf-8')
    assert '--no-cpu-throttling' not in desktop_dev, 'desktop_backend_auto_dev.yml must not disable CPU throttling'
    desktop_data = yaml.load(desktop_dev, Loader=YAML_LOADER)
    attach_steps = [
        step
        for job in (desktop_data.get('jobs') or {}).values()
        if isinstance(job, dict)
        for step in (job.get('steps') or [])
        if isinstance(step, dict) and 'attach_cloud_run_gmp_sidecar.py' in str(step.get('run') or '')
    ]
    assert attach_steps, 'expected desktop_backend_auto_dev.yml to invoke attach_cloud_run_gmp_sidecar.py'
    for step in attach_steps:
        assert '--cpu-throttling' in step['run']
        assert '--config-env' in step['run']


def test_no_workflow_targets_retired_dev_monitor_host():
    """monitor.omiapi.com (dev Grafana) is retired; workflows must never curl or provision it."""
    offenders = []
    for path in sorted(WORKFLOWS_DIR.glob('*.yml')):
        text = path.read_text(encoding='utf-8')
        for lineno, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith('#'):
                continue
            if re.search(r'monitor\.omiapi\.com', line):
                offenders.append(f'{path.relative_to(ROOT)}:{lineno}: {line.strip()}')
    assert not offenders, 'retired monitor.omiapi.com referenced in workflows:\n' + '\n'.join(offenders)


def test_selector_runs_finops_contract_tests_for_guarded_deploy_paths():
    """Editing guarded deploy workflows/scripts must select this test file in CI."""
    this_test = 'tests/unit/test_dev_finops_deploy_contract.py'
    all_tests = [this_test]
    for path in (
        '.github/workflows/desktop_backend_prod.yml',
        '.github/workflows/desktop_backend_auto_dev.yml',
        '.github/actions/deploy-backend-stack/action.yml',
        'backend/deploy/staging/deploy.sh',
    ):
        selected = _selector.workflow_contract_tests_for_path(path, all_tests)
        assert this_test in selected, f'editing {path} did not select {this_test}'
