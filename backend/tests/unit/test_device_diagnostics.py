import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import device_diagnostics as route
from utils.other import device_diagnostics_storage


def _client(uid=None):
    app = FastAPI()
    app.include_router(route.router)
    if uid is not None:
        app.dependency_overrides[route.upload_uid] = lambda: uid
    return TestClient(app)


def _payload(size=0):
    body = {'schema_version': 2, 'padding': 'x' * size}
    return {'bundle_base64': base64.b64encode(json.dumps(body).encode()).decode()}


def test_upload_requires_auth():
    response = _client().post('/v1/mobile/device-diagnostics', json=_payload())
    assert response.status_code in {401, 403}


def test_upload_size_and_schema(monkeypatch):
    monkeypatch.setattr(route.device_diagnostics_storage, 'save_bundle', lambda uid, body: 'ABCDEF123456')
    client = _client('test-user')
    assert client.post('/v1/mobile/device-diagnostics', json=_payload()).json() == {'ticket': 'ABCDEF123456'}
    assert client.post('/v1/mobile/device-diagnostics', json=_payload(4 * 1024 * 1024)).status_code == 413
    assert client.post('/v1/mobile/device-diagnostics', json={'bundle_base64': '%%%'}).status_code == 400
    old = base64.b64encode(b'{"schema_version":1}').decode()
    assert client.post('/v1/mobile/device-diagnostics', json={'bundle_base64': old}).status_code == 400


@pytest.mark.parametrize('schema_version', [2, 3])
def test_supported_bundle_versions_round_trip_without_projecting_optional_fields(monkeypatch, schema_version):
    bundles = {}
    bundle = {
        'schema_version': schema_version,
        'battery_history': [{'ts': 1, 'level': 42, 'charging': None}],
        'capture_health': {} if schema_version == 2 else None,
        'capture_health_history': [] if schema_version == 2 else None,
    }
    if schema_version == 3:
        bundle.update(
            process_exit_collection={'outcome': 'empty', 'records': []},
            firmware_diagnostics_read={'outcome': 'skipped', 'skip_reason': 'no_link'},
            future_optional_field={'value': 'synthetic'},
        )
    wire = json.dumps(bundle).encode()

    def save_bundle(uid, body):
        assert uid == 'test-user'
        assert body == wire
        bundles['ABCDEF123456'] = json.loads(body)
        return 'ABCDEF123456'

    monkeypatch.setattr(route.device_diagnostics_storage, 'save_bundle', save_bundle)
    monkeypatch.setattr(route.device_diagnostics_storage, 'read_bundle', bundles.get)
    monkeypatch.setenv('ADMIN_KEY', 'private-key')
    client = _client('test-user')
    response = client.post('/v1/mobile/device-diagnostics', json={'bundle_base64': base64.b64encode(wire).decode()})
    assert response.status_code == 201
    ticket = response.json()['ticket']
    response = client.get(f'/v1/admin/device-diagnostics/{ticket}', headers={'X-Admin-Key': 'private-key'})
    assert response.status_code == 200
    assert response.json() == {'bundle': bundle}


def test_upload_rejects_oversized_stream_before_json_validation():
    response = _client('test-user').post(
        '/v1/mobile/device-diagnostics',
        content=b' ' * (route.MAX_REQUEST_BYTES + 1),
        headers={'Content-Type': 'application/json'},
    )
    assert response.status_code == 413


def test_admin_read_requires_key(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'private-key')
    monkeypatch.setattr(route.device_diagnostics_storage, 'read_bundle', lambda ticket: {'schema_version': 2})
    client = _client()
    path = '/v1/admin/device-diagnostics/ABCDEF123456'
    assert client.get(path).status_code in {401, 403, 422}
    assert client.get(path, headers={'X-Admin-Key': 'wrong'}).status_code == 403
    assert client.get(path, headers={'X-Admin-Key': 'private-key'}).json() == {'bundle': {'schema_version': 2}}
    assert client.get('/v1/admin/device-diagnostics/invalid', headers={'X-Admin-Key': 'private-key'}).status_code == 404


def test_private_storage_round_trip_and_owner_path(monkeypatch):
    from google.api_core.exceptions import NotFound

    objects = {}
    custom_times = {}

    class Blob:
        def __init__(self, name):
            self.name = name
            self.custom_time = None

        def upload_from_string(self, data, content_type=None):
            custom_times[self.name] = self.custom_time
            objects[self.name] = data.encode() if isinstance(data, str) else data

        def reload(self):
            if self.name not in objects:
                raise NotFound(self.name)
            self.custom_time = custom_times.get(self.name)

        def download_as_bytes(self):
            return objects[self.name]

    class Bucket:
        def blob(self, name):
            return Blob(name)

    class Client:
        def bucket(self, name):
            assert name == device_diagnostics_storage.storage.private_cloud_sync_bucket
            return Bucket()

    monkeypatch.setattr(device_diagnostics_storage.storage, '_get_storage_client', lambda: Client())
    monkeypatch.setattr(device_diagnostics_storage.secrets, 'token_hex', lambda n: 'abcdef123456')
    before = datetime.now(timezone.utc) + timedelta(days=30)
    ticket = device_diagnostics_storage.save_bundle('owner', b'{"schema_version":2}')
    assert ticket == 'ABCDEF123456'
    after = datetime.now(timezone.utc) + timedelta(days=30)
    assert set(custom_times) == {'diagnostics/owner/ABCDEF123456.json', 'diagnostics/tickets/ABCDEF123456.json'}
    assert all(before <= value <= after for value in custom_times.values())
    assert device_diagnostics_storage.read_bundle(ticket) == {'schema_version': 2}
    assert device_diagnostics_storage.read_bundle('FFFFFFFFFFFF') is None
    # Expired bundles are unreadable immediately, even before GCS lifecycle sweeps them.
    custom_times['diagnostics/owner/ABCDEF123456.json'] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert device_diagnostics_storage.read_bundle(ticket) is None
