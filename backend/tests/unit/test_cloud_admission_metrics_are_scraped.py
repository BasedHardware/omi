"""Cloud admission counters must survive every Cloud Run GMP keep rule on the upload path.

backend-sync answers the phone-first uploads that the ``cloud_admission_gate`` rollout refuses. Its sidecar
keeps an explicit allow-list, so a dropped refusal counter read as zero refusals and left the rollback guard
blind (FC-metric-dropped-by-scrape-allowlist).
"""

import re
from pathlib import Path

import pytest
import yaml

from utils.observability.stt_cap_dispatch import CLOUD_ADMISSION_REFUSALS, CLOUD_ADMISSION_SHADOW

BACKEND = Path(__file__).resolve().parents[2]
PROFILES = (
    'cloud_run_gmp_sidecar.yaml',
    'cloud_run_gmp_sync.yaml',
    'cloud_run_gmp_backend_sync.yaml',
    'cloud_run_gmp_backend_integration.yaml',
)
COUNTERS = tuple(
    f'{metric.name}_total'
    for counter in (CLOUD_ADMISSION_REFUSALS, CLOUD_ADMISSION_SHADOW)
    for metric in counter.collect()
)


@pytest.mark.parametrize('profile', PROFILES)
@pytest.mark.parametrize('counter', COUNTERS)
def test_profile_keeps_the_counter(profile, counter):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text(encoding='utf-8'))
    rules = [
        rule
        for endpoint in config['spec']['endpoints']
        for rule in endpoint['metricRelabeling']
        if rule.get('sourceLabels') == ['__name__']
    ]
    keeps = [rule['regex'] for rule in rules if rule['action'] == 'keep']
    drops = [rule['regex'] for rule in rules if rule['action'] == 'drop']
    assert keeps
    assert all(re.fullmatch(regex, counter) for regex in keeps), profile
    assert not any(re.fullmatch(regex, counter) for regex in drops), profile
