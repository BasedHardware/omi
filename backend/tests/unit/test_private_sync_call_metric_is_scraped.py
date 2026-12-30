"""The private-sync caller counter must survive every Cloud Run GMP keep rule that keeps its GET sibling.

The sync, backend-sync and Integration sidecars keep an explicit allow-list
instead of ``omi_.*``. A counter missing from it reads as "no series", which is
indistinguishable from no traffic (FC-metric-dropped-by-scrape-allowlist).
"""

import re
from pathlib import Path

import pytest
import yaml

BACKEND = Path(__file__).resolve().parents[2]
PROFILES = (
    'cloud_run_gmp_sync.yaml',
    'cloud_run_gmp_backend_sync.yaml',
    'cloud_run_gmp_backend_integration.yaml',
)


def _keep_regexes(node):
    if isinstance(node, dict):
        if node.get('action') == 'keep' and isinstance(node.get('regex'), str):
            yield node['regex']
        for value in node.values():
            yield from _keep_regexes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _keep_regexes(value)


def test_counter_is_registered_with_the_expected_name():
    source = (BACKEND / 'utils/other/private_sync_get_metrics.py').read_text()
    assert "'omi_private_sync_call_total'" in source


@pytest.mark.parametrize('profile', PROFILES)
def test_profile_keeps_the_caller_counter_wherever_it_keeps_the_get_counter(profile):
    docs = list(yaml.safe_load_all((BACKEND / 'deploy' / profile).read_text()))
    regexes = [regex for doc in docs for regex in _keep_regexes(doc) if 'omi_' in regex]
    keeping_gets = [r for r in regexes if re.fullmatch(r, 'omi_private_sync_object_get_total')]
    assert keeping_gets, f'{profile} no longer keeps the GET counter; update this test'
    for regex in keeping_gets:
        assert re.fullmatch(regex, 'omi_private_sync_call_total'), profile
        assert re.fullmatch(regex, 'omi_regional_audio_metadata_total'), profile
