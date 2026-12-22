"""User-facing links of a registered app: signed on its own host, untouched on any other."""

import copy
import json
from types import SimpleNamespace

import pytest

from testing.plugin_transport_test_keys import config_for
from utils.plugin_transport import authorize_app_setup, plugin_transport

BASE = 'https://plugins.example.invalid'
INVITE = 'https://zapier.example.invalid/developer/public-invite/1/abc/?a=1#top'


@pytest.fixture(autouse=True)
def zapier_registered(monkeypatch):
    for name, value in config_for().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(
        'OMI_PLUGIN_TRANSPORT_JSON',
        json.dumps({'zapier': {'base_url': BASE, 'health_path': '/zapier/health'}}),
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
