"""SCA-5987: verify production locality settings and the empty-string rollback."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
DIGEST = 'sha256:' + '1' * 64

# chart, release, namespace, values file, extra --set, value key
CHARTS = [
    (
        'backend/charts/backend-listen',
        'prod-omi-backend-listen',
        'prod-omi-backend',
        'prod_omi_backend_listen_values.yaml',
        'image.tag=t',
        'service.trafficDistribution',
    ),
    (
        'backend/charts/pusher',
        'prod-omi-pusher',
        'prod-omi-backend',
        'prod_omi_pusher_values.yaml',
        'image.tag=t',
        'service.trafficDistribution',
    ),
    (
        'backend-go/deploy/apid',
        'prod-omi-apid',
        'prod-omi-backend',
        'values-prod.yaml',
        f'image.digest={DIGEST}',
        'trafficDistribution',
    ),
    ('backend-go/deploy/listend', 'prod-omi-listend', 'prod-omi-backend', None, None, 'trafficDistribution'),
    (
        'backend-go/deploy/pushd',
        'prod-omi-pushd',
        'prod-omi-backend',
        'values-prod.yaml',
        f'enabled=true,service.enabled=true,image.digest={DIGEST}',
        'service.trafficDistribution',
    ),
]


def _render(chart, release, namespace, values, extra, setting=None):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    cmd = [helm, 'template', release, str(ROOT / chart), '--namespace', namespace]
    if values:
        cmd += ['-f', str(ROOT / chart / values)]
    if extra:
        cmd += ['--set', extra]
    if setting:
        cmd += ['--set-string', setting]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


@pytest.mark.parametrize(('chart', 'release', 'namespace', 'values', 'extra', 'key'), CHARTS)
def test_prefer_close_prod_setting_and_rollback(chart, release, namespace, values, extra, key):
    prod = _render(chart, release, namespace, values, extra)
    off = _render(chart, release, namespace, values, extra, f'{key}=')
    on = _render(chart, release, namespace, values, extra, f'{key}=PreferClose')

    assert prod == (off if chart.endswith(('/pusher', '/listend', '/pushd')) else on)

    services = [doc for doc in off if doc['kind'] == 'Service']
    assert len(services) == 1
    assert all('trafficDistribution' not in doc.get('spec', {}) for doc in off)

    (service,) = [doc for doc in on if doc['kind'] == 'Service']
    assert service['spec'].pop('trafficDistribution') == 'PreferClose'
    assert on == off
