"""Desktop reconnect probes use the authenticated owner and never claim audio."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import transcribe


def test_storage_probe_uses_only_authenticated_owner(monkeypatch):
    app = FastAPI()
    app.include_router(transcribe.router)
    probe = TestClient(app)
    path = '/v4/listen/storage-capacity'
    assert probe.get(path).status_code == 401
    app.dependency_overrides[transcribe.auth.get_current_user_uid_no_byok_validation] = lambda: 'synthetic'
    monkeypatch.setattr(transcribe.auth, '_enforce_rate_limit', lambda *args, **kwargs: None)
    owners = []
    for available in (False, True):

        def read(uid):
            owners.append(uid)
            return available

        monkeypatch.setattr(transcribe.live_cap_capacity, 'available', read)
        response = probe.get(path + '?uid=ignored')
        assert response.status_code == 200
        assert response.json() == {'available': available}
        assert 'no-store' in response.headers['cache-control']
    assert owners == ['synthetic', 'synthetic']
