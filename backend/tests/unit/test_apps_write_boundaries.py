from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import apps


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(apps.router)
    app.dependency_overrides[apps.auth.get_current_user_uid] = lambda: 'synthetic-owner'
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize('operation', ['approve', 'reject'])
def test_moderation_notifies_the_owner_from_the_write_and_handles_missing_rows(client, monkeypatch, operation):
    monkeypatch.setattr(apps, 'has_valid_admin_key', lambda key: True)
    monkeypatch.setattr(apps, 'invalidate_approved_apps_cache', Mock())
    monkeypatch.setattr(apps, 'delete_app_cache_by_id', Mock())
    monkeypatch.setattr(apps, 'invalidate_popular_apps_cache', Mock())
    notices = Mock()
    monkeypatch.setattr(apps, 'send_notification', notices)
    change = Mock(side_effect=[{'uid': 'app-owner', 'name': 'Synthetic app'}, None])
    monkeypatch.setattr(apps, 'change_app_approval_status', change)
    url = f'/v1/apps/synthetic-app/{operation}'
    params = {'uid': 'unrelated-account'}
    headers = {'secret-key': 'synthetic'}

    assert client.post(url, params=params, headers=headers).status_code == 200
    assert client.post(url, params=params, headers=headers).status_code == 404
    assert change.call_count == 2
    notices.assert_called_once()
    assert notices.call_args.args[0] == 'app-owner'


def test_disable_does_not_recheck_admission(client, monkeypatch):
    monkeypatch.setattr(apps, 'disable_app', Mock(side_effect=[True, False]))
    lookup = Mock(side_effect=AssertionError('membership removal needs no lookup'))
    monkeypatch.setattr(apps, 'get_available_app_by_id', lookup)
    monkeypatch.setattr(apps, 'record_product_event', Mock())
    for status in (200, 404):
        assert client.post('/v1/apps/disable', params={'app_id': 'synthetic-app'}).status_code == status
    lookup.assert_not_called()
