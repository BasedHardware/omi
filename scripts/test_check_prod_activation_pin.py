import subprocess
import sys

import pytest

from check_prod_activation_pin import deletions, errors


@pytest.mark.parametrize('key', ['SYNC_ENABLED', 'SYNC_KILL_SWITCH', 'SAMPLE_RATE'])
def test_service_specific_deletion(key):
    before = f"""overlay:
  cloud_run:
    services:
      sync:
        env:
          {key}: {{value: 'true', category: {'ops_kill' if key == 'SAMPLE_RATE' else 'rollout'}}}
      listen:
        env:
          {key}: {{value: 'true'}}
"""
    assert not list(deletions(before, before.replace("'true'", "'false'")))
    after = before.replace('sync:', 'new:')
    assert f'{key} removed from sync.' in next(deletions(before, after))


@pytest.mark.parametrize(
    'group,field', [('autoscaling', 'minReplicas'), ('autoscaling', 'maxReplicas'), ('recordSealRepair', 'workers')]
)
def test_witness(group, field):
    chart = f'{group}:\n  {field}: 6'
    configs = [('values', chart, chart.replace('6', '4'))]
    pin = f"assert cfg['{field}'] == 6"
    updated = pin.replace('6', '4')
    assert list(errors(configs, [('test_chart.py', pin, updated)]))
    assert not list(errors(configs, [('test_chart.py', pin, updated + '\nassert replay(load).backlog == 0')]))
    assert not list(errors(configs, [('test_chart.py', 'assert unrelated == 6', 'assert unrelated == 4')]))


def test_historical_rewrite():
    rev = 'e621cea2a65655250d4833e86171ae611d4a4594'
    result = subprocess.run(
        [sys.executable, 'scripts/check_prod_activation_pin.py', '--base', rev + '^', '--head', rev],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1 and 'changes minReplicas from 6 to 4' in result.stdout, result.stdout + result.stderr


def test_both_limits_rewritten():
    chart = 'minReplicas: 6\nmaxReplicas: 12'
    configs = [('values', chart, chart.replace('6', '4').replace('12', '8'))]
    pin = "assert cfg['minReplicas'] == 6 and cfg['maxReplicas'] == 12"
    updated = pin.replace('6', '4').replace('12', '8')
    assert len(list(errors(configs, [('test_chart.py', pin, updated)]))) == 2


@pytest.mark.parametrize('root', ['overlay', 'environment_shared'])
def test_job_deletion(root):
    before = f"""{root}:
  cloud_run:
    jobs:
      email:
        env:
          MAIL_KILL_SWITCH: {{value: 'true'}}
"""
    assert 'MAIL_KILL_SWITCH removed from email' in next(deletions(before, before.replace('jobs:', 'services:')))


@pytest.mark.parametrize('replacement', ['', "assert cfg['maxReplicas'] == default", "assert cfg['maxReplicas'] == 6"])
def test_removed_limit_and_pin(replacement):
    configs = [('values', 'autoscaling: {maxReplicas: 12}', 'autoscaling: {}')]
    witnesses = [('test_chart.py', "assert cfg['maxReplicas'] == 12", replacement)]
    assert 'from 12 to inherited default' in next(errors(configs, witnesses))


def test_historical_cloud_run_deletion():
    rev = '64a64ed95522a47d21dfb941711df874c0a70d9c'
    result = subprocess.run(
        [sys.executable, 'scripts/check_prod_activation_pin.py', '--base', rev + '^', '--head', rev],
        capture_output=True,
        text=True,
    )
    assert (
        result.returncode == 1
        and 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED removed from backend-integration.' in result.stdout
    ), (result.stdout + result.stderr)


def test_deletion_allowed_when_listed_in_forbidden_env():
    base_before = """environment_shared:
  cloud_run:
    services:
      backend:
        env:
          POLLING_CACHE_ENABLED: {value: 'true', category: rollout}
"""
    base_after = """environment_shared:
  cloud_run:
    services:
      backend:
        env: {}
"""
    overlay_before = """overlay:
  cloud_run:
    services:
      backend:
        forbidden_env: []
"""
    overlay_after = """overlay:
  cloud_run:
    services:
      backend:
        forbidden_env:
          - POLLING_CACHE_ENABLED
"""
    assert not list(
        errors(
            [
                ('backend/deploy/runtime_env/_base.yaml', base_before, base_after),
                ('backend/deploy/runtime_env/prod.overlay.yaml', overlay_before, overlay_after),
            ],
            [],
        )
    )
    # Without forbidden_env on that service, deleting from _base.yaml still fails.
    failures = list(
        errors(
            [
                ('backend/deploy/runtime_env/_base.yaml', base_before, base_after),
                ('backend/deploy/runtime_env/prod.overlay.yaml', overlay_before, overlay_before),
            ],
            [],
        )
    )
    assert len(failures) == 1 and 'POLLING_CACHE_ENABLED removed from backend.' in failures[0]


def test_base_forbidden_env_inherited_and_overlay_override_respected():
    base_before = """environment_shared:
  cloud_run:
    services:
      backend:
        env:
          POLLING_CACHE_ENABLED: {value: 'true', category: rollout}
      backend-sync:
        derive_from: backend
        env:
          POLLING_CACHE_ENABLED: {value: 'true', category: rollout}
    jobs:
      base-only-job:
        env:
          JOB_FLAG_ENABLED: {value: 'true', category: rollout}
"""
    base_after = """environment_shared:
  cloud_run:
    services:
      backend:
        env: {}
        forbidden_env:
          - POLLING_CACHE_ENABLED
      backend-sync:
        derive_from: backend
        env: {}
    jobs:
      base-only-job:
        env: {}
        forbidden_env:
          - JOB_FLAG_ENABLED
"""
    overlay_without_forbidden = """overlay:
  cloud_run:
    services:
      backend:
        env: {}
"""
    # Base-only job and derived service inherit effective prod forbidden_env when prod overlay does not override it.
    assert not list(
        errors(
            [('backend/deploy/runtime_env/_base.yaml', base_before, base_after)],
            [],
            overlay_after=overlay_without_forbidden,
        )
    )
    # Explicit empty forbidden_env in prod overlay replaces the base list for that service.
    overlay_clears_forbidden = """overlay:
  cloud_run:
    services:
      backend:
        forbidden_env: []
"""
    failures = list(
        errors(
            [('backend/deploy/runtime_env/_base.yaml', base_before, base_after)],
            [],
            overlay_after=overlay_clears_forbidden,
        )
    )
    assert len(failures) == 2
    assert any('POLLING_CACHE_ENABLED removed from backend.' in f for f in failures)
    assert any('POLLING_CACHE_ENABLED removed from backend-sync.' in f for f in failures)
