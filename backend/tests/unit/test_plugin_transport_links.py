"""User-facing links of a registered app: signed on its own host, untouched on any other."""

import copy
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import routers.apps as apps
from testing.plugin_transport_test_keys import config_for
from utils.plugin_transport import ZAPIER_CONNECTION, authorize_app_setup, plugin_transport

BASE = 'https://plugins.example.invalid'
INVITE = 'https://zapier.example.invalid/developer/public-invite/1/abc/?a=1#top'


@pytest.fixture(autouse=True)
def zapier_registered(monkeypatch):
    for name, value in config_for().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(
        'OMI_PLUGIN_TRANSPORT_JSON',
        json.dumps(
            {'zapier': {'base_url': BASE, 'health_path': '/zapier/health', 'capabilities': [ZAPIER_CONNECTION]}}
        ),
    )


class App(SimpleNamespace):
    def model_copy(self, deep):
        return copy.deepcopy(self)


def zapier_app(link, completed=BASE + '/setup/zapier'):
    return App(
        id='zapier',
        external_integration=SimpleNamespace(
            auth_steps=[SimpleNamespace(url=link)], app_home_url=link, setup_completed_url=completed
        ),
    )


def test_links_to_another_host_are_shown_without_a_grant():
    integration = authorize_app_setup(zapier_app(INVITE), 'user').external_integration
    assert integration.auth_steps[0].url == INVITE
    assert integration.app_home_url == INVITE
    assert 'omi_token=' in integration.setup_completed_url


def test_links_on_the_registered_host_are_still_signed():
    integration = authorize_app_setup(zapier_app(BASE + '/setup-zapier'), 'user').external_integration
    assert 'omi_token=' in integration.auth_steps[0].url
    assert 'omi_token=' in integration.app_home_url


@pytest.mark.parametrize(
    'link',
    [
        'http://plugins.example.invalid/setup',
        'http://zapier.example.invalid/setup',
        'https://plugins.example.invalid:8443/setup',
        'https://PLUGINS.example.invalid/setup',
        'https://user:secret@plugins.example.invalid/setup',
        'https://plugins.example.invalid/setup#fragment',
        'javascript:alert(1)',
    ],
)
def test_malformed_or_insecure_links_still_fail_closed(link):
    with pytest.raises(ValueError):
        authorize_app_setup(zapier_app(link), 'user')


def test_status_and_delivery_never_leave_the_registered_host():
    with pytest.raises(ValueError):
        authorize_app_setup(zapier_app(INVITE, completed='https://zapier.example.invalid/done'), 'user')
    with pytest.raises(ValueError):
        plugin_transport('zapier').delivery_headers('user', INVITE, {})


@pytest.mark.parametrize(
    ('home', 'steps', 'granted_for', 'status'),
    [
        (INVITE, [INVITE, BASE + '/setup-zapier'], '/setup-zapier', 200),
        (INVITE, [INVITE, BASE + '/setup-zapier'], '/elsewhere', 401),
        (INVITE, [INVITE], '/setup-zapier', 401),
        (INVITE, [INVITE], '/developer/public-invite/1/abc/?a=1', 401),
    ],
)
def test_connect_accepts_only_a_grant_for_a_stored_link_on_the_registered_host(
    monkeypatch, home, steps, granted_for, status
):
    integration = {'app_home_url': home, 'auth_steps': [{'url': url} for url in steps]}
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda app_id, uid: {'external_integration': integration})
    monkeypatch.setattr(apps.auth, 'enforce_account_deletion_http_access', lambda uid: None)
    redis = SimpleNamespace(set=lambda *args, **kwargs: True)
    monkeypatch.setattr(apps, 'request_deadline_redis_client', lambda: redis)
    transport = plugin_transport('zapier')
    token = transport.token('user', 'setup', **transport.launch_binding(BASE + granted_for))
    api = FastAPI()
    api.include_router(apps.router)
    with TestClient(api) as client:
        response = client.post('/v1/apps/zapier/zapier-connection', headers={'Authorization': f'Bearer {token}'})
    assert response.status_code == status
