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


@pytest.fixture
def catalog_client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-catalog-key')
    monkeypatch.setenv('ADMIN_KEY_AUTH_ENABLED', 'false')
    app = FastAPI()
    app.include_router(apps.router)
    with TestClient(app) as client:
        yield client


CATALOG_HEADERS = {'secret-key': 'test-catalog-key', 'X-Admin-User': 'operator'}


@pytest.mark.parametrize(
    ('headers', 'status'),
    [
        ({'X-Admin-User': 'operator'}, 422),
        ({'secret-key': 'test-catalog-key'}, 422),
        ({**CATALOG_HEADERS, 'secret-key': 'wrong-key'}, 403),
        ({**CATALOG_HEADERS, 'X-Admin-User': '  '}, 403),
    ],
)
def test_catalog_requires_key_and_operator(catalog_client, headers, status):
    assert catalog_client.get('/v1/admin/apps', headers=headers).status_code == status
    data = {'app_data': '{"name":"Edit"}', 'owner_uid': 'owner'}
    assert catalog_client.patch('/v1/admin/apps/example', headers=headers, data=data).status_code == status


def test_admin_catalog_has_no_user_view(catalog_client, monkeypatch):
    from unittest.mock import Mock

    catalog = Mock(return_value=[object()])
    item = Mock(
        return_value={
            'id': 'example',
            'name': 'Example',
            'category': 'social',
            'author': 'Creator',
            'description': 'Description',
            'capabilities': ['chat'],
            'image': 'image.png',
        }
    )
    monkeypatch.setattr(apps, 'get_approved_available_apps', catalog)
    monkeypatch.setattr(apps, 'app_list_item', item)
    response = catalog_client.get('/v1/admin/apps?uid=other', headers=CATALOG_HEADERS)
    assert response.status_code == 200
    assert response.json()[0]['id'] == 'example'
    catalog.assert_called_once_with(include_reviews=True)
    item.assert_called_once_with(catalog.return_value[0], None)


def test_admin_edit_checks_owner_and_only_changes_catalog_fields(catalog_client, monkeypatch):
    from unittest.mock import Mock

    stored = {'id': 'example', 'uid': 'owner', 'private': False, 'approved': True, 'capabilities': ['chat']}
    gate = Mock()
    write = Mock()
    payment = Mock()
    upload = Mock(return_value='new-image.png')
    monkeypatch.setattr(apps.auth, 'enforce_account_deletion_http_access', gate)
    monkeypatch.setattr(apps.auth, '_enforce_cutover_http_if_request', Mock())
    monkeypatch.setattr(apps.auth, '_resolve_request_plane_or_503', Mock())
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda app_id, uid: stored)
    monkeypatch.setattr(apps, 'update_app_in_db', write)
    monkeypatch.setattr(apps, 'upsert_app_payment_link', payment)
    monkeypatch.setattr(apps, '_invalidate_catalog_update', Mock())
    monkeypatch.setattr(apps, '_upload_logo', upload)

    def edit(payload, owner='owner'):
        return catalog_client.patch(
            '/v1/admin/apps/example',
            headers=CATALOG_HEADERS,
            data={'app_data': payload, 'owner_uid': owner},
            files={'file': ('logo.png', b'image', 'image/png')},
        )

    assert edit('{"id":"another"}').status_code == 422
    assert edit('{"private_sources":"allowed"}').status_code == 422
    assert edit('{"price":1}').status_code == 422
    assert edit('{"name":"Edit"}', 'wrong-owner').status_code == 403
    write.assert_not_called()
    upload.assert_not_called()
    assert edit('{"name":"Edit"}').status_code == 200
    gate.assert_called_with('owner')
    write.assert_called_once()
    patch = write.call_args.args[0]
    assert patch['id'] == 'example' and patch['name'] == 'Edit' and patch['image'] == 'new-image.png'
    assert 'uid' not in patch
    payment.assert_not_called()
