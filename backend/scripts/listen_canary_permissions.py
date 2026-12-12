"""Check the protected Listen deploy identity against the two production slots.

Requests are limited to resource existence reads and testIamPermissions on
the pinned production map, backends and NEGs. The receipt contains no tokens,
IAM policies or resource bodies.
"""

from __future__ import annotations

import json
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import Request

from scripts.finops.auth_http import RedirectRefused, open_authenticated
from scripts.listen_canary_routes import INCUMBENT, PROJECT, SECOND_SLOT, URL_MAP

ROOT = f'https://www.googleapis.com/compute/v1/projects/{PROJECT}'
PROJECT_IAM = f'https://cloudresourcemanager.googleapis.com/v1/projects/{PROJECT}'
PROJECT_PERMISSIONS = ('compute.backendServices.create', 'compute.globalOperations.get')
BACKEND_PERMISSIONS = ('compute.backendServices.get', 'compute.backendServices.update', 'compute.backendServices.use')
ZONES = ('us-central1-a', 'us-central1-b', 'us-central1-c', 'us-central1-f')
NEG_NAMES = ('prod-backend-listen-neg', 'prod-backend-listen-slot-b-neg')
CHECKS = {
    f'global/urlMaps/{URL_MAP}': ('compute.urlMaps.get', 'compute.urlMaps.update'),
    INCUMBENT.removeprefix(ROOT + '/'): BACKEND_PERMISSIONS,
    SECOND_SLOT.removeprefix(ROOT + '/'): (*BACKEND_PERMISSIONS, 'compute.backendServices.setSecurityPolicy'),
    **{
        f'zones/{zone}/networkEndpointGroups/{neg}': (
            'compute.networkEndpointGroups.get',
            'compute.networkEndpointGroups.use',
        )
        for zone in ZONES
        for neg in NEG_NAMES
    },
}


def check_resource(resource: str, permissions: tuple[str, ...], token: str) -> dict:
    """Distinguish a missing grant from a missing resource or inconclusive read."""
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    endpoint = PROJECT_IAM if resource == 'project' else f'{ROOT}/{resource}'
    try:
        if resource != 'project':
            with open_authenticated(Request(endpoint, headers=headers), timeout=20):
                pass
        probe = Request(
            f'{endpoint}:testIamPermissions' if resource == 'project' else f'{endpoint}/testIamPermissions',
            headers=headers,
            data=json.dumps({'permissions': permissions}).encode('utf-8'),
        )
        with open_authenticated(probe, timeout=20) as response:
            payload = json.load(response)
        if not isinstance(payload, dict) or not isinstance(allowed := payload.get('permissions', []), list):
            raise ValueError('unexpected permission response')
        if any(type(permission) is not str or permission not in permissions for permission in allowed):
            raise ValueError('unexpected permission in response')
    except HTTPError as error:
        return {'status': 'NOT_FOUND' if error.code == 404 else 'UNVERIFIED', 'http_status': error.code}
    except (URLError, ValueError, OSError, RedirectRefused):
        return {'status': 'UNVERIFIED'}
    missing = sorted(set(permissions) - set(allowed))
    return {'status': 'DENIED' if missing else 'ALLOWED', 'allowed': sorted(allowed), 'missing': missing}


def readback(*, include_slot_b=False) -> bool:
    try:
        token = subprocess.run(
            ['gcloud', 'auth', 'print-access-token', '--quiet'],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        token = ''
    if not token:
        print(json.dumps({'status': 'UNVERIFIED', 'reason': 'credential unavailable'}))
        return False
    checks = {'project': PROJECT_PERMISSIONS, **CHECKS}
    resources = [
        {'resource': resource, 'requested': permissions, **check_resource(resource, permissions, token)}
        for resource, permissions in checks.items()
        if include_slot_b or 'slot-b' not in resource
    ]
    allowed = all(row['status'] == 'ALLOWED' for row in resources)
    print(json.dumps({'status': 'ALLOWED' if allowed else 'REFUSED', 'resources': resources}, indent=2))
    return allowed


def main() -> int:
    return 0 if readback() else 1


if __name__ == '__main__':
    raise SystemExit(main())
