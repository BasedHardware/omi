"""FinOps deploy-workflow invariants preventing recurring GCP spend leaks.

Enforces three lessons from the Dec 2026 FinOps cleanup:
1. Every Cloud Run service call to attach_cloud_run_gmp_sidecar.py passes
   --config-env (no per-deploy Secret Manager version bloat).
2. Non-prod Cloud Run deploy paths keep request-based CPU throttling enabled
   for desktop-backend and sync/integration/backfill services.
3. Active workflows never probe or provision the retired dev monitoring host
   monitor.omiapi.com.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS_DIR = ROOT / '.github' / 'workflows'
ACTIONS_DIR = ROOT / '.github' / 'actions'
YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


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
                    yield path.relative_to(
                        ROOT
                    ).as_posix(), f'{job_name}/{step.get("name") or step.get("id") or "<unnamed>"}', step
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
    """Every Cloud Run service GMP sidecar step must pass --config-env instead of minting Secret versions."""
    checked = 0
    violations = []
    invoke_re = re.compile(r'python3?\b[^\n]*attach_cloud_run_gmp_sidecar\.py')
    for rel_path, step_label, step in _iter_workflow_steps('attach_cloud_run_gmp_sidecar.py'):
        run = step.get('run')
        if not isinstance(run, str) or not invoke_re.search(run):
            continue
        if '--job' in run:
            # Cloud Run Jobs currently do not support --config-env in attach_cloud_run_gmp_sidecar.py.
            continue
        checked += 1
        if '--config-env' not in run:
            violations.append(f'{rel_path} [{step_label}]: missing --config-env')
        if '--config-secret' in run:
            violations.append(f'{rel_path} [{step_label}]: must not use --config-secret')
    assert checked >= 6, f'expected at least 6 service GMP sidecar steps, found {checked}'
    assert not violations, '\n'.join(violations)


def test_non_prod_cloud_run_deploys_preserve_cpu_throttling():
    """Dev desktop-backend and non-prod sync/integration/backfill must keep request-based CPU throttling."""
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

    backend_action = (ACTIONS_DIR / 'deploy-backend-stack' / 'action.yml').read_text(encoding='utf-8')
    assert "${{ inputs.runtime_env == 'prod' && '--no-cpu-throttling' || '--cpu-throttling' }}" in backend_action
    assert 'if [[ "${{ inputs.runtime_env }}" != prod ]]; then args+=(--cpu-throttling); fi' in backend_action


def test_no_workflow_targets_retired_dev_monitor_host():
    """monitor.omiapi.com (dev Grafana) is retired; workflows must never curl or provision it."""
    offenders = []
    for path in sorted(WORKFLOWS_DIR.glob('*.yml')):
        text = path.read_text(encoding='utf-8')
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith('#'):
                continue
            if re.search(r'monitor\.omiapi\.com', line):
                offenders.append(f'{path.relative_to(ROOT)}:{lineno}: {line.strip()}')
    assert not offenders, 'retired monitor.omiapi.com referenced in workflows:\n' + '\n'.join(offenders)
