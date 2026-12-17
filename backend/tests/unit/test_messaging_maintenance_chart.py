"""The GKE messaging-maintenance CronJob renders only as the sole scheduler owner.

Production runs messaging-maintenance-job from Cloud Scheduler (deploy/scheduler/jobs.yaml);
the Go maintd cutover swaps that Job's container and adds no scheduler. Full cutover checks:
backend-go/deploy/maintd/test_contract.py.
"""

from pathlib import Path
import subprocess

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / 'charts/messaging-maintenance'
REQUIRED = ['--set', 'image=i,serviceAccountName=s,secretName=z']


def helm(*options):
    return subprocess.run(['helm', 'template', 'x', str(CHART), *REQUIRED, *options], capture_output=True, text=True)


def test_default_renders_nothing_and_cloud_scheduler_owns_the_job():
    values = yaml.safe_load((CHART / 'values.yaml').read_text())
    assert values['enabled'] is False and values['schedulerOwner'] == 'cloud-run-scheduler'
    result = helm()
    assert result.returncode == 0 and not [doc for doc in yaml.safe_load_all(result.stdout) if doc]


@pytest.mark.parametrize(
    'options',
    [
        ['--set', 'enabled=true'],
        ['--set', 'schedulerOwner=gke-cronjob'],
        ['--set', 'enabled=true,schedulerOwner=other'],
        ['--set-string', 'enabled=true', '--set', 'schedulerOwner=gke-cronjob'],
    ],
)
def test_refuses_two_owners_or_none(options):
    assert helm(*options).returncode != 0


def test_cronjob_renders_as_sole_owner():
    result = helm('--set', 'enabled=true,schedulerOwner=gke-cronjob')
    (cron,) = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    assert cron['kind'] == 'CronJob' and cron['spec']['concurrencyPolicy'] == 'Forbid'
