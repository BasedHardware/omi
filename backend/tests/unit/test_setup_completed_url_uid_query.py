from contextlib import asynccontextmanager
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from utils import webhook_delivery

import routers.apps as apps_router
from tests.unit.test_oauth_token_async_boundaries import _loaded_oauth_router

COMPLETED = b'{"is_setup_completed": true}'


class _RecordingClient:
    def __init__(self):
        self.urls = []

    @asynccontextmanager
    async def stream(self, method, url, **_kwargs):
        self.urls.append(url)
        yield httpx.Response(
            200,
            content=COMPLETED,
            headers={'Content-Type': 'application/json'},
            request=httpx.Request('GET', url),
        )


def _external_app(setup_completed_url: str) -> dict:
    return {
        'id': 'app-1',
        'name': 'Test App',
        'image': 'https://example.com/app.png',
        'author': 'Test Author',
        'uid': 'owner-uid',
        'email': 'dev@example.com',
        'category': 'productivity-and-organization',
        'description': 'test app',
        'capabilities': {'external_integration'},
        'deleted': False,
        'private': False,
        'external_integration': {'setup_completed_url': setup_completed_url},
    }


def _enable(setup_completed_url: str) -> list[str]:
    client = _RecordingClient()
    with (
        patch.object(
            apps_router, 'get_available_app_by_id', lambda _app_id, _uid, **kw: _external_app(setup_completed_url)
        ),
        # safe_request_targets does real DNS resolution; hermetic tests must pin without network.
        patch.object(
            apps_router,
            'safe_request_targets',
            lambda url: [(url, {'headers': {}, 'extensions': {}})],
        ),
        patch.object(apps_router, 'get_pinned_delivery_client', lambda: client),
        patch.object(apps_router, 'can_tester_access_app', lambda _uid, _app: False),
        patch.object(apps_router, 'enable_app', lambda _uid, _app_id, counted, access, renew: None),
    ):
        # Minimal ASGI-scope Request double: record_product_event only reads
        # request.headers (fail-open otherwise), matching
        # tests/unit/test_product_metrics.py's construction.
        request = Request({'type': 'http', 'headers': []})
        assert asyncio.run(apps_router.enable_app_endpoint(app_id='app-1', request=request, uid='user-1')) == {
            'status': 'ok'
        }
    return client.urls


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
                csrf_token=f"matching-csrf-token.{oauth._oauth_access_digest('app-1', set())}",
                oauth_csrf_cookie=f"matching-csrf-token.{oauth._oauth_access_digest('app-1', set())}",
            )
        )
        assert result['uid'] == 'user-1'
    return client.urls


@pytest.mark.parametrize('check', [_enable, _exchange_token], ids=['apps-enable', 'oauth-token'])
def test_setup_url_with_a_query_gets_uid_as_its_own_param(check):
    (url,) = check('https://provider.test/status?app=omi')

    assert url == 'https://provider.test/status?app=omi&uid=user-1'
    assert dict(httpx.URL(url).params) == {'app': 'omi', 'uid': 'user-1'}


@pytest.mark.parametrize('check', [_enable, _exchange_token], ids=['apps-enable', 'oauth-token'])
def test_setup_url_without_a_query_is_unchanged(check):
    assert check('https://provider.test/status') == ['https://provider.test/status?uid=user-1']


@pytest.mark.parametrize('check', [_enable, _exchange_token], ids=['apps-enable', 'oauth-token'])
@pytest.mark.parametrize('registered', [False, True], ids=['legacy', 'signed'])
def test_setup_url_replaces_every_stale_uid_before_dispatch(check, registered, monkeypatch):
    import json

    from testing.plugin_transport_test_keys import config_for
    from utils.plugin_transport import PluginTransport
    from utils.plugin_transport_wire import launch_digest

    if registered:
        for name, value in config_for().items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv('OMI_PLUGIN_TRANSPORT_JSON', json.dumps({'app-1': {'base_url': 'https://app.test'}}))
    (url,) = check('https://app.test/status?uid=stale&theme=light&%75id=duplicate&theme=')
    params = httpx.URL(url).params
    assert params.get_list('uid') == ['user-1']
    assert params.get_list('theme') == ['light', '']
    if registered:
        claims = PluginTransport('app-1', 'https://app.test').decode(params['omi_token'], 'status')
        assert claims['query_sha256'] == launch_digest(params.multi_items())


@pytest.mark.parametrize('check', [_enable, _exchange_token])
@pytest.mark.parametrize('decision', [True, TimeoutError()])
def test_setup_delivery_decision(check, decision):
    with (
        patch.object(webhook_delivery, 'account_deletion_blocks_user_work', side_effect=[decision]) as read,
        patch.object(_RecordingClient, 'stream') as send,
        pytest.raises(HTTPException) as error,
    ):
        check('https://provider.test/status')
    assert error.value.status_code == 503
    read.assert_called_once_with('user-1', fresh=True)
    send.assert_not_called()
