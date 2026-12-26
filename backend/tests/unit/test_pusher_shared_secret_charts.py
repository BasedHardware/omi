"""Both ends of the trigger stream mount the same optional shared secret (SCA-8182).

backend-listen sends ``X-Pusher-Secret`` and pusher verifies it, so both charts
must read one Kubernetes Secret key. The reference stays ``optional: true`` until
the Secret Manager key exists: a required reference to an absent key would stop
every new pod with CreateContainerConfigError. Only production pusher enables
enforcement.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CHARTS = {
    'backend-listen': ROOT / 'backend/charts/backend-listen',
    'pusher': ROOT / 'backend/charts/pusher',
}
VALUES = {
    'backend-listen': '{env}_omi_backend_listen_values.yaml',
    'pusher': '{env}_omi_pusher_values.yaml',
}
CASES = [(chart, env) for chart in CHARTS for env in ('dev', 'prod')]


def _values(chart: str, env: str) -> dict:
    return yaml.safe_load((CHARTS[chart] / VALUES[chart].format(env=env)).read_text(encoding='utf-8'))


def _entries(values: dict, name: str) -> list[dict]:
    return [entry for entry in values.get('env') or [] if isinstance(entry, dict) and entry.get('name') == name]


@pytest.mark.parametrize(('chart', 'env'), CASES)
def test_values_mount_the_shared_secret_as_optional(chart, env):
    values = _values(chart, env)
    [entry] = _entries(values, 'PUSHER_SHARED_SECRET')
    assert entry == {
        'name': 'PUSHER_SHARED_SECRET',
        'valueFrom': {
            'secretKeyRef': {'name': f'{env}-omi-backend-secrets', 'key': 'PUSHER_SHARED_SECRET', 'optional': True}
        },
    }
    flag = 'PUSHER_SHARED_SECRET_REQUIRED'
    expected = [{'name': flag, 'value': 'true'}] if (chart, env) == ('pusher', 'prod') else []
    assert _entries(values, flag) == expected


@pytest.mark.parametrize(('chart', 'env'), CASES)
def test_helm_render_carries_the_optional_reference(chart, env):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    rendered = subprocess.run(
        [
            helm,
            'template',
            chart,
            str(CHARTS[chart]),
            '-f',
            str(CHARTS[chart] / VALUES[chart].format(env=env)),
            '--set-string',
            'image.tag=abc1234',
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    deployments = [
        doc for doc in yaml.safe_load_all(rendered) if isinstance(doc, dict) and doc.get('kind') == 'Deployment'
    ]
    assert deployments
    for deployment in deployments:
        for container in deployment['spec']['template']['spec']['containers']:
            refs = [e for e in container.get('env') or [] if e.get('name') == 'PUSHER_SHARED_SECRET']
            if not refs:
                continue
            assert refs == [
                {
                    'name': 'PUSHER_SHARED_SECRET',
                    'valueFrom': {
                        'secretKeyRef': {
                            'name': f'{env}-omi-backend-secrets',
                            'key': 'PUSHER_SHARED_SECRET',
                            'optional': True,
                        }
                    },
                }
            ]
            break
        else:
            pytest.fail(f'{chart} {env}: no container mounts PUSHER_SHARED_SECRET')
