import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException

from utils import webhook_delivery

from tests.unit.test_oauth_token_async_boundaries import _loaded_oauth_router

COMPLETED = b'{"is_setup_completed": true}'


class _RecordingClient:
    def __init__(self):
        self.urls = []

    async def get(self, url, **_kwargs):
        self.urls.append(url)
        return httpx.Response(
            200,
            content=COMPLETED,
            headers={'Content-Type': 'application/json'},
            request=httpx.Request('GET', url),
        )


def _exchange_token(setup_completed_url: str) -> list[str]:
    client = _RecordingClient()
    with _loaded_oauth_router() as (oauth, _firebase_auth, _apps_db):

        class _ExternalApp(oauth.AppModel):
            def __init__(self, **values):
                super().__init__(**values)
                self.external_integration = SimpleNamespace(
                    app_home_url='https://app.test/complete',
                    setup_completed_url=setup_completed_url,
                    actions=[],
                    triggers_on=None,
                )

            def works_externally(self) -> bool:
                return True

        oauth.AppModel = _ExternalApp
        oauth.is_user_app_enabled = lambda _uid, _app_id: False
        oauth.get_auth_client = lambda: client
        oauth.get_pinned_delivery_client = lambda: client
        result = asyncio.run(
            oauth.oauth_token(
                firebase_id_token='token',
                app_id='app-1',
                state='opaque',
                csrf_token='matching-csrf-token',
                oauth_csrf_cookie='matching-csrf-token',
            )
        )
        assert result['uid'] == 'user-1'
    return client.urls


def test_setup_url_with_a_query_gets_uid_as_its_own_param():
    (url,) = _exchange_token('https://provider.test/status?app=omi')

    assert url == 'https://provider.test/status?app=omi&uid=user-1'
    assert dict(httpx.URL(url).params) == {'app': 'omi', 'uid': 'user-1'}


def test_setup_url_without_a_query_is_unchanged():
    assert _exchange_token('https://provider.test/status') == ['https://provider.test/status?uid=user-1']


@pytest.mark.parametrize('registered', [False, True], ids=['legacy', 'signed'])
def test_setup_url_replaces_every_stale_uid_before_dispatch(registered, monkeypatch):
    import json

    from testing.plugin_transport_test_keys import config_for
    from utils.plugin_transport import PluginTransport
    from utils.plugin_transport_wire import launch_digest

    if registered:
        for name, value in config_for().items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv('OMI_PLUGIN_TRANSPORT_JSON', json.dumps({'app-1': {'base_url': 'https://app.test'}}))
    (url,) = _exchange_token('https://app.test/status?uid=stale&theme=light&%75id=duplicate&theme=')
    params = httpx.URL(url).params
    assert params.get_list('uid') == ['user-1']
    assert params.get_list('theme') == ['light', '']
    if registered:
        claims = PluginTransport('app-1', 'https://app.test').decode(params['omi_token'], 'status')
        assert claims['query_sha256'] == launch_digest(params.multi_items())


@pytest.mark.parametrize('decision', [True, TimeoutError()])
def test_setup_delivery_decision(decision):
    with (
        patch.object(webhook_delivery, 'account_deletion_blocks_user_work', side_effect=[decision]) as read,
        patch.object(_RecordingClient, 'get') as send,
        pytest.raises(HTTPException) as error,
    ):
        _exchange_token('https://provider.test/status')
    assert error.value.status_code == 503
    read.assert_called_once_with('user-1', fresh=True)
    send.assert_not_awaited()
