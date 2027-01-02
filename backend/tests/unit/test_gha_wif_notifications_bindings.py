import re
from pathlib import Path

from scripts.runtime_env_validation.common import _load_yaml

ROOT = Path(__file__).resolve().parents[3]
SLICE = ROOT / 'infrastructure/opentofu/slices/gha-wif-notifications'


def test_notifications_developer_is_job_scoped():
    main = (SLICE / 'main.tf').read_text()
    assert 'resource "google_project_iam_member" "run_developer"' not in main
    assert 'resource "google_cloud_run_v2_job_iam_member" "notifications_job_developer"' in main


def test_notifications_runtime_account_matches_dev_job():
    variables = (SLICE / 'variables.tf').read_text()
    block = variables.split('variable "runtime_service_account_email" {', 1)[1].split('\n}', 1)[0]
    default = re.search(r'^\s*default\s*=\s*"([^"]+)"', block, re.MULTILINE)
    runtime = _load_yaml(ROOT / 'backend/deploy/runtime_env.yaml')
    job = runtime['environments']['dev']['cloud_run']['jobs']['notifications-job']
    assert default and default.group(1) == job['flags']['--service-account']
