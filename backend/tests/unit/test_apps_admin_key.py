import ast
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import apps
from utils.admin_key import has_valid_admin_key


@pytest.mark.parametrize(
    ('admin_key', 'secret_key', 'expected'),
    [
        ('test-key', 'test-key', True),
        ('test-key', 'wrong-key', False),
        ('test-key', None, False),
        ('test-key', '', False),
        ('test-key', 'tést-key', False),
        ('tést-key', 'tést-key', True),
        ('tést-key', 'tést-kez', False),
        ('test-key', '\udcff', False),
    ],
)
def test_admin_key_comparison(monkeypatch, admin_key, secret_key, expected):
    monkeypatch.setenv('ADMIN_KEY', admin_key)
    assert has_valid_admin_key(secret_key) is expected


@pytest.mark.parametrize('admin_key', [None, ''])
def test_missing_or_empty_admin_key_rejects_all_headers(monkeypatch, admin_key):
    if admin_key is None:
        monkeypatch.delenv('ADMIN_KEY', raising=False)
    else:
        monkeypatch.setenv('ADMIN_KEY', admin_key)

    for secret_key in (None, '', 'test-key'):
        assert has_valid_admin_key(secret_key) is False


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


def test_router_admin_key_checks_use_shared_helper():
    router_dir = Path(__file__).resolve().parents[2] / 'routers'
    direct_accesses = []
    for path in sorted(router_dir.rglob('*.py')):
        source = path.read_text(encoding='utf-8')
        if 'ADMIN_KEY' not in source:
            continue
        for node in ast.walk(ast.parse(source, filename=str(path))):
            if (
                isinstance(node, ast.Constant)
                and node.value == 'ADMIN_KEY'
                or isinstance(node, ast.Name)
                and node.id == 'ADMIN_KEY'
                or isinstance(node, ast.Attribute)
                and node.attr == 'ADMIN_KEY'
            ):
                direct_accesses.append(f'{path.relative_to(router_dir)}:{node.lineno}')

    assert not direct_accesses, f'Use has_valid_admin_key in these routers: {direct_accesses}'
