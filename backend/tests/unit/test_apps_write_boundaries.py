from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import apps as apps_db
from routers import apps
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import social


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(apps.router)
    app.dependency_overrides[apps.auth.get_current_user_uid] = lambda: 'synthetic-owner'
    with TestClient(app) as test_client:
        yield test_client


def test_persona_verification_refuses_an_unavailable_target_before_social_calls(client, monkeypatch):
    monkeypatch.setattr(apps, 'get_user_from_uid', lambda uid: {'uid': uid})
    monkeypatch.setattr(
        apps.auth, 'get_user', lambda uid: SimpleNamespace(provider_data=[SimpleNamespace(provider_id='google.com')])
    )
    monkeypatch.setattr(
        apps, 'get_persona_by_id_db', lambda app_id: {'uid': 'different-owner', 'capabilities': ['persona']}
    )
    verify = AsyncMock()
    link = AsyncMock()
    monkeypatch.setattr(apps, 'verify_latest_tweet', verify)
    monkeypatch.setattr(apps, 'add_twitter_to_persona', link)

    response = client.get(
        '/v1/personas/twitter/verify-ownership',
        params={'username': 'synthetic', 'handle': 'synthetic', 'persona_id': 'synthetic-persona'},
    )
    assert response.status_code == 403
    verify.assert_not_awaited()
    link.assert_not_awaited()


def test_twitter_persona_link_checks_owner_inside_the_write_transaction(monkeypatch):
    path = ('plugins_data', 'synthetic-persona')
    persona = {'uid': 'new-owner', 'capabilities': ['persona']}
    store = StrictFirestore({path: persona})
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(apps_db, 'transactional', lambda fn: fn)

    assert not apps_db.save_verified_twitter_persona(
        'previous-owner', 'synthetic-persona', {'twitter': {'username': 'synthetic'}}
    )
    assert store.rows[path] == persona


@pytest.mark.asyncio
async def test_twitter_link_imports_memories_for_the_authenticated_owner(monkeypatch):
    profile = AsyncMock(return_value=SimpleNamespace(profile='verified-handle', avatar=''))
    timeline = AsyncMock(return_value=SimpleNamespace(timeline=['synthetic-tweet']))
    link = Mock(return_value=True)
    invalidate_catalog = Mock()
    memory_import = Mock()
    monkeypatch.setattr(social, 'get_twitter_profile', profile)
    monkeypatch.setattr(social, 'get_twitter_timeline', timeline)
    monkeypatch.setattr(social, 'save_verified_twitter_persona', link)
    monkeypatch.setattr(social, 'invalidate_public_approved_apps_cache', invalidate_catalog)
    monkeypatch.setattr(social, 'create_memories_from_twitter_tweets', memory_import)

    assert await social.add_twitter_to_persona('verified-handle', 'synthetic-persona', 'authenticated-owner')

    assert link.call_args.args[:2] == ('authenticated-owner', 'synthetic-persona')
    invalidate_catalog.assert_called_once_with()
    memory_import.assert_called_once_with('authenticated-owner', 'synthetic-persona', ['synthetic-tweet'])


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


def test_disable_decrements_only_for_a_removed_install(client, monkeypatch):
    monkeypatch.setattr(apps, 'disable_app', Mock(side_effect=[True, False]))
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda *a: {'id': 'synthetic-app'})
    monkeypatch.setattr(apps, '_safe_app_from_dict', lambda raw: SimpleNamespace(uid='app-owner', private=False))
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps, 'record_product_event', Mock())
    decrease = Mock()
    monkeypatch.setattr(apps, 'decrease_app_installs_count', decrease)

    for status in (200, 404):
        assert client.post('/v1/apps/disable', params={'app_id': 'synthetic-app'}).status_code == status
    decrease.assert_called_once_with('synthetic-app')
