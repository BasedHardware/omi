"""Check the protected Listen deploy identity against the two production slots.

Requests are limited to Compute resource existence reads and permission tests.
The standalone probe also tests IAM on the decision bucket and two fixture
names. The receipt contains no tokens, IAM policies or resource bodies.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request

from scripts.finops.auth_http import RedirectRefused, open_authenticated
from scripts.listen_canary_routes import INCUMBENT, PROJECT, SECOND_SLOT, URL_MAP

ROOT = f'https://www.googleapis.com/compute/v1/projects/{PROJECT}'
PROJECT_IAM = f'https://cloudresourcemanager.googleapis.com/v1/projects/{PROJECT}'
STORAGE_ROOT = 'https://storage.googleapis.com/storage/v1/b'
STORAGE_RESPONSE_KIND = 'storage#testIamPermissionsResponse'
BUCKET_ENV = 'LISTEN_CANARY_DECISION_BUCKET'
IN_PREFIX_FIXTURE = 'listen-canary/admission/v1/permission-probe.json'
OUTSIDE_PREFIX_FIXTURE = 'listen-canary/permission-probe.json'
OBJECT_GET = 'storage.objects.get'
OBJECT_PERMISSIONS = (OBJECT_GET, 'storage.objects.update', 'storage.objects.delete')
BUCKET_PERMISSIONS = ('storage.objects.list', 'storage.objects.create')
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


def valid_bucket_name(bucket: str) -> bool:
    return (
        3 <= len(bucket) <= 222
        and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?', part) for part in bucket.split('.'))
        and not re.fullmatch(r'(?:[0-9]{1,3}\.){3}[0-9]{1,3}', bucket)
        and not bucket.startswith('goog')
        and not re.search(r'g[o0][o0]gle', bucket)
    )


def check_storage_permissions(
    endpoint: str, permissions: tuple[str, ...], expected: tuple[str, ...], token: str
) -> dict:
    query = urlencode({'permissions': permissions}, doseq=True)
    probe = Request(f'{endpoint}/iam/testPermissions?{query}', headers={'Authorization': f'Bearer {token}'})
    try:
        with open_authenticated(probe, timeout=20) as response:
            if response.status != 200:
                return {'status': 'UNVERIFIED', 'http_status': response.status}
            payload = json.load(response)
        if (
            not isinstance(payload, dict)
            or payload.keys() - {'kind', 'permissions'}
            or payload.get('kind', STORAGE_RESPONSE_KIND) != STORAGE_RESPONSE_KIND
        ):
            return {'status': 'UNVERIFIED'}
        if payload == {'kind': STORAGE_RESPONSE_KIND}:
            # Storage JSON omits the repeated permissions field when it is empty.
            allowed = []
        else:
            allowed = payload.get('permissions')
        if not isinstance(allowed, list) or any(type(item) is not str or item not in permissions for item in allowed):
            return {'status': 'UNVERIFIED'}
        if len(allowed) != len(set(allowed)):
            return {'status': 'UNVERIFIED'}
    except HTTPError as error:
        return {'status': 'UNVERIFIED', 'http_status': error.code}
    except (URLError, ValueError, OSError, RedirectRefused):
        return {'status': 'UNVERIFIED'}

    return {
        'status': 'MATCH' if sorted(allowed) == sorted(expected) else 'UNEXPECTED',
        'allowed': sorted(allowed),
        'denied': sorted(set(permissions) - set(allowed)),
    }


def storage_readback(bucket: str, token: str) -> list[dict]:
    endpoint = f'{STORAGE_ROOT}/{bucket}'
    checks = (
        ('bucket', None, BUCKET_PERMISSIONS, ()),
        ('object', IN_PREFIX_FIXTURE, OBJECT_PERMISSIONS, (OBJECT_GET,)),
        ('object', OUTSIDE_PREFIX_FIXTURE, OBJECT_PERMISSIONS, ()),
    )
    resources = []
    for scope, fixture, permissions, expected in checks:
        row = {'scope': scope, 'requested': permissions, 'expected_allowed': expected}
        name, target = f'gs://{bucket}', endpoint
        if fixture is not None:
            name += f'/{fixture}'
            row['fixture_existence'] = 'UNVERIFIED_BY_TEST_IAM_PERMISSIONS'
            target += f'/o/{quote(fixture, safe="")}'
        resources.append({'resource': name, **row, **check_storage_permissions(target, permissions, expected, token)})
    return resources


def readback(*, include_slot_b=False, include_storage=False) -> bool:
    bucket = os.getenv(BUCKET_ENV, '') if include_storage else None
    if bucket is not None and not valid_bucket_name(bucket):
        print(json.dumps({'status': 'REFUSED', 'reason': f'{BUCKET_ENV} is unset or malformed'}))
        return False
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
    receipt = {'resources': resources}
    if bucket is not None:
        storage = storage_readback(bucket, token)
        receipt['storage'] = storage
        allowed = allowed and all(row['status'] == 'MATCH' for row in storage)
    print(json.dumps({'status': 'ALLOWED' if allowed else 'REFUSED', **receipt}, indent=2))
    return allowed


def main() -> int:
    return 0 if readback(include_storage=True) else 1


if __name__ == '__main__':
    raise SystemExit(main())
