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
