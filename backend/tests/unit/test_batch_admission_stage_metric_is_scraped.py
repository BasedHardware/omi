"""GPU spend admission's per-stage histogram must survive backend-integration's GMP keep rule.

SCA-5987 moved the GPU worker's authorize-compute to backend-integration. Its keep rule
is an explicit allow-list, so a family missing from it reads as "no series", which is
indistinguishable from no traffic (FC-metric-dropped-by-scrape-allowlist).
"""

import re
from pathlib import Path

from scripts.attach_cloud_run_gmp_sidecar import load_cloud_run_gmp

BACKEND = Path(__file__).resolve().parents[2]
FAMILY = 'omi_batch_compute_admission_stage_seconds'


def _keep_regexes(node):
    if isinstance(node, dict):
        if node.get('action') == 'keep' and isinstance(node.get('regex'), str):
            yield node['regex']
        for value in node.values():
            yield from _keep_regexes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _keep_regexes(value)


def test_histogram_is_registered_with_the_expected_name():
    source = (BACKEND / 'utils/observability/stt_cap_dispatch.py').read_text()
    assert f"'{FAMILY}'" in source


def test_integration_profile_keeps_every_histogram_series():
    doc = load_cloud_run_gmp(BACKEND / 'deploy/cloud_run_gmp_backend_integration.yaml')
    regexes = [regex for regex in _keep_regexes(doc) if 'omi_' in regex]
    for suffix in ('bucket', 'count', 'sum'):
        assert any(re.fullmatch(regex, f'{FAMILY}_{suffix}') for regex in regexes), suffix
    assert not any(re.fullmatch(regex, f'{FAMILY}_created') for regex in regexes)
