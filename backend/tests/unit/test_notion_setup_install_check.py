"""POST /v1/apps/enable against the plugins service's own Notion CRM status route, with fake IO."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import routers.apps as apps
from testing.plugin_transport_test_keys import K1, K2, config_for, keyring

APP = 'notion-crm'
BASE = 'https://plugins.example.invalid'
UID = 'user-a'
PLUGINS = Path(__file__).resolve().parents[3] / 'plugins'


@pytest.fixture
def notion(monkeypatch):
    """The plugins service's router. Its top-level modules share names with the backend's."""
    monkeypatch.syspath_prepend(str(PLUGINS))
    monkeypatch.syspath_prepend(str(PLUGINS / 'omi-plugin-sdk' / 'src'))
    monkeypatch.setenv('OMI_NOTION_CRM_APP_ID', APP)
    with patch.dict(sys.modules):
        for name in [name for name in sys.modules if name.split('.')[0] in ('db', 'models', 'oauth', 'templates')]:
            del sys.modules[name]
        with patch('redis.Redis'):
            from oauth import conversation_created
        yield conversation_created


def enable(monkeypatch, notion, service_keys, connected):
    """Install the app while the service holds ``service_keys``. Returns the status and what was enabled."""
    for name, value in config_for('k2', K2).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv('OMI_PLUGIN_TRANSPORT_JSON', json.dumps({APP: {'base_url': BASE}}))
    monkeypatch.setattr(notion, 'get_notion_crm_api_key', lambda uid: 'key' if connected else None)
    monkeypatch.setattr(notion, 'get_notion_database_id', lambda uid: 'database' if connected else None)
    service = FastAPI()
    service.include_router(notion.router)

    class Service:
        async def get(self, url, **kwargs):
            with patch.dict(os.environ, {'OMI_PLUGIN_VERIFY_KEYS': service_keys}):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(service)) as client:
                    return await client.get(url)

    record = {
        'id': APP,
        'uid': 'author',
        'name': 'Notion',
        'category': 'productivity-and-organization',
        'author': 'Developer',
        'description': 'Conversations in Notion',
        'image': 'https://example.invalid/icon.png',
        'capabilities': ['external_integration'],
        'approved': True,
        'private': False,
        'external_integration': {'setup_completed_url': BASE + '/setup/notion-crm'},
    }
    enabled = []
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda app_id, uid: record)
    monkeypatch.setattr(apps, 'safe_request_targets', lambda url: [(url, {'headers': {}, 'extensions': {}})])
    monkeypatch.setattr(apps, 'get_pinned_delivery_client', lambda: Service())
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps, 'enable_app', lambda uid, app_id: enabled.append(app_id) or True)
    monkeypatch.setattr(apps, 'increase_app_installs_count', lambda app_id: None)
    api = FastAPI()
    api.include_router(apps.router)
    api.dependency_overrides[apps.auth.get_current_user_uid] = lambda: UID
    response = TestClient(api).post('/v1/apps/enable', params={'app_id': APP})
    return response.status_code, enabled


@pytest.mark.parametrize('service_keys', [keyring(k1=K1), keyring(k2=K1)], ids=['new key', 'same name, other key'])
@pytest.mark.parametrize('connected', [False, True])
def test_the_app_is_not_enabled_while_the_keys_are_out_of_step(monkeypatch, notion, service_keys, connected):
    assert enable(monkeypatch, notion, service_keys, connected) == (503, [])


@pytest.mark.parametrize('connected, expected', [(False, (400, [])), (True, (200, [APP]))])
def test_with_matching_keys_the_connection_decides(monkeypatch, notion, connected, expected):
    assert enable(monkeypatch, notion, keyring(k1=K1, k2=K2), connected) == expected
