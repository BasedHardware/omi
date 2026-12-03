from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import apps


@pytest.mark.parametrize(
    ('secret_key', 'expected'),
    [('tést-key', True), ('tést-kez', False), (None, False), ('', False)],
)
def test_admin_key_comparison(monkeypatch, secret_key, expected):
    monkeypatch.setenv('ADMIN_KEY', 'tést-key')
    assert apps._has_admin_key(secret_key) is expected


@pytest.mark.parametrize('admin_key', [None, ''])
def test_missing_or_empty_admin_key_rejects_all_headers(monkeypatch, admin_key):
    if admin_key is None:
        monkeypatch.delenv('ADMIN_KEY', raising=False)
    else:
        monkeypatch.setenv('ADMIN_KEY', admin_key)

    for secret_key in (None, '', 'test-key'):
        assert apps._has_admin_key(secret_key) is False


def test_admin_route_preserves_header_responses(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    monkeypatch.setattr(apps, 'get_conversation_summary_app_ids', lambda: ['test-app'])
    app = FastAPI()
    app.include_router(apps.router)

    with TestClient(app) as client:
        assert client.get('/v1/summary-app-ids').status_code == 422
        rejected = client.get('/v1/summary-app-ids', headers={'secret-key': 'wrong-key'})
        accepted = client.get('/v1/summary-app-ids', headers={'secret-key': 'test-key'})

    assert rejected.status_code == 403
    assert rejected.json() == {'detail': 'Forbidden'}
    assert accepted.status_code == 200
    assert accepted.json() == {'app_ids': ['test-app']}


def test_apps_routes_use_no_direct_admin_key_inequality():
    assert "!= os.getenv('ADMIN_KEY')" not in Path(apps.__file__).read_text(encoding='utf-8')
