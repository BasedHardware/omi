import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import device_diagnostics as route
from utils.other import device_diagnostics_storage


def _client():
    app = FastAPI()
    app.include_router(route.router)
    return TestClient(app)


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
    ticket = 'ABCDEF123456'
    bundles[ticket] = bundle
    monkeypatch.setattr(route.device_diagnostics_storage, 'read_bundle', bundles.get)
    monkeypatch.setenv('ADMIN_KEY', 'private-key')
    client = _client()
    response = client.get(f'/v1/admin/device-diagnostics/{ticket}', headers={'X-Admin-Key': 'private-key'})
    assert response.status_code == 200
    assert response.json() == {'bundle': bundle}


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
    objects = {}

    class Blob:
        def __init__(self, name):
            self.name = name

        def upload_from_string(self, data, content_type=None):
            objects[self.name] = data.encode() if isinstance(data, str) else data

        def exists(self):
            return self.name in objects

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
    ticket = device_diagnostics_storage.save_bundle('owner', b'{"schema_version":2}')
    assert ticket == 'ABCDEF123456'
    assert 'diagnostics/owner/ABCDEF123456.json' in objects
    assert device_diagnostics_storage.read_bundle(ticket) == {'schema_version': 2}
    assert device_diagnostics_storage.read_bundle('FFFFFFFFFFFF') is None
