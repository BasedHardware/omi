"""POST /v1/users/developer/webhook/{wtype} must return 400 (not 500) when 'url' is missing.

set_user_webhook_endpoint read data['url'] via direct subscript, so a body without url raised KeyError ->
500. routers/users.py has a heavy import graph, so we import it under a stub finder and call the handler.
"""

import importlib.abc
import importlib.machinery
import importlib.util
import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

_STUB = (
    'database',
    'utils',
    'firebase_admin',
    'google',
    'pinecone',
    'typesense',
    'opuslib',
    'pydub',
    'pusher',
    'modal',
    'ulid',
    'langchain',
    'langchain_core',
    'stripe',
    'openai',
    'anthropic',
    'redis',
    'sentry_sdk',
    'requests',
)


def _is_stubbed_name(name):
    return any(name == p or name.startswith(p + '.') for p in _STUB)


def _snapshot_stubbed_modules():
    return {name: module for name, module in sys.modules.items() if _is_stubbed_name(name)}


def _clear_stubbed_modules():
    for name in list(sys.modules):
        if _is_stubbed_name(name):
            sys.modules.pop(name, None)


def _restore_stubbed_modules(snapshot):
    for name in list(sys.modules):
        if _is_stubbed_name(name) and name not in snapshot:
            sys.modules.pop(name, None)
    sys.modules.update(snapshot)


def _install_python_multipart_stub():
    if 'python_multipart' in sys.modules:
        return False
    if importlib.util.find_spec('python_multipart') is not None:
        return False
    mod = types.ModuleType('python_multipart')
    mod.__version__ = '0.0.20'
    sys.modules['python_multipart'] = mod
    return True


class _AutoMock(types.ModuleType):
    __path__ = []

    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        m = MagicMock()
        setattr(self, name, m)
        return m


class _Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        if _is_stubbed_name(name):
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        return _AutoMock(spec.name)

    def exec_module(self, module):
        pass


_finder = _Finder()
_snap = _snapshot_stubbed_modules()
_clear_stubbed_modules()
_rm_mp = _install_python_multipart_stub()
sys.meta_path.insert(0, _finder)
try:
    from routers import users as users_mod
finally:
    sys.meta_path.remove(_finder)
    _restore_stubbed_modules(_snap)
    if _rm_mp:
        sys.modules.pop('python_multipart', None)

from fastapi import APIRouter, FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import fakeredis  # noqa: E402
import pydantic  # noqa: E402

from database import redis_db  # noqa: E402
from routers.users import SetUserWebhookUrlRequest  # noqa: E402
from utils import webhooks  # noqa: E402


def test_missing_url_returns_422():
    # Pydantic rejects missing required field; FastAPI surfaces as 422 at API layer.
    with pytest.raises(pydantic.ValidationError):
        SetUserWebhookUrlRequest()


def test_valid_url_sets():
    with (
        patch.object(users_mod, 'set_user_webhook_db') as setdb,
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success') as reset_health,
    ):
        result = users_mod.set_user_webhook_endpoint(
            wtype='audio_bytes', data=SetUserWebhookUrlRequest(url='http://x'), uid='u1'
        )
    assert result['status'] == 'ok'
    setdb.assert_called_once()
    enable.assert_called_once_with('u1', 'audio_bytes')
    reset_health.assert_called_once_with('u1', 'audio_bytes')
    disable.assert_not_called()


def test_empty_url_disables_without_resetting_health():
    with (
        patch.object(users_mod, 'set_user_webhook_db') as setdb,
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success') as reset_health,
    ):
        result = users_mod.set_user_webhook_endpoint(
            wtype='audio_bytes', data=SetUserWebhookUrlRequest(url=''), uid='u1'
        )
    assert result['status'] == 'ok'
    disable.assert_called_once_with('u1', 'audio_bytes')
    setdb.assert_called_once_with('u1', 'audio_bytes', '')
    enable.assert_not_called()
    reset_health.assert_not_called()


def test_cleared_audio_bytes_url_keeping_delay_disables():
    """#11365: the app posts '<url>,<seconds>', so clearing the URL sends ',5' — not ''.

    That is neither '' nor ',', so the endpoint used to re-enable the webhook the user had
    just switched off, and the toggle came back on after every save.
    """
    with (
        patch.object(users_mod, 'set_user_webhook_db') as setdb,
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success') as reset_health,
    ):
        result = users_mod.set_user_webhook_endpoint(
            wtype='audio_bytes', data=SetUserWebhookUrlRequest(url=',5'), uid='u1'
        )
    assert result['status'] == 'ok'
    disable.assert_called_once_with('u1', 'audio_bytes')
    setdb.assert_called_once_with('u1', 'audio_bytes', ',5')
    enable.assert_not_called()
    reset_health.assert_not_called()


def test_audio_bytes_url_with_delay_still_enables():
    with (
        patch.object(users_mod, 'set_user_webhook_db'),
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success'),
    ):
        users_mod.set_user_webhook_endpoint(
            wtype='audio_bytes', data=SetUserWebhookUrlRequest(url='http://x,5'), uid='u1'
        )
    enable.assert_called_once_with('u1', 'audio_bytes')
    disable.assert_not_called()


def test_blank_url_disables_for_non_audio_webhooks():
    with (
        patch.object(users_mod, 'set_user_webhook_db'),
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success'),
    ):
        users_mod.set_user_webhook_endpoint(wtype='memory_created', data=SetUserWebhookUrlRequest(url='   '), uid='u1')
    disable.assert_called_once_with('u1', 'memory_created')
    enable.assert_not_called()


def test_comma_in_non_audio_url_is_not_a_delay_separator():
    """Only audio_bytes encodes a ',<seconds>' suffix; a query string may contain commas."""
    with (
        patch.object(users_mod, 'set_user_webhook_db'),
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success'),
    ):
        users_mod.set_user_webhook_endpoint(
            wtype='realtime_transcript', data=SetUserWebhookUrlRequest(url='https://h/i?ids=1,2'), uid='u1'
        )
    enable.assert_called_once_with('u1', 'realtime_transcript')
    disable.assert_not_called()


def test_get_missing_webhook_url_validates_as_nullable_response():
    with patch.object(users_mod, 'get_user_webhook_db', return_value=None):
        result = users_mod.get_user_webhook_endpoint(wtype='audio_bytes', uid='u1')

    assert result == {'url': None}
    assert users_mod.UserWebhookUrlResponse.model_validate(result).url is None


@pytest.mark.parametrize(
    'type_name,url', [('memory_created', 'https://example.com/hook'), ('audio_bytes', 'https://example.com/audio,5')]
)
def test_url_only_put_does_not_enable_or_reset_a_disabled_webhook(type_name, url):
    with (
        patch.object(users_mod, 'set_user_webhook_url_only_db') as setdb,
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success') as reset_health,
    ):
        result = users_mod.update_user_webhook_endpoint(type_name, SetUserWebhookUrlRequest(url=url), 'u')
        assert result == {'status': 'ok'}
        setdb.assert_called_once_with('u', type_name, url)
        enable.assert_not_called()
        disable.assert_not_called()
        reset_health.assert_not_called()


def test_url_only_put_clearing_url_disables_delivery():
    with (
        patch.object(users_mod, 'set_user_webhook_url_only_db'),
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
    ):
        users_mod.update_user_webhook_endpoint('memory_created', SetUserWebhookUrlRequest(url=''), 'u')
        disable.assert_called_once_with('u', 'memory_created')
        enable.assert_not_called()


def test_url_only_put_is_registered_and_keeps_legacy_post_behavior():
    app = FastAPI()
    # Reuse the real route objects: path, method, payload validation and dependencies.
    router = APIRouter()
    router.routes.extend(
        route for route in users_mod.router.routes if route.path == '/v1/users/developer/webhook/{wtype}'
    )
    app.include_router(router)
    app.dependency_overrides[users_mod.auth.get_current_user_uid] = lambda: 'u'
    with (
        patch.object(users_mod, 'set_user_webhook_url_only_db') as setdb,
        patch.object(users_mod, 'disable_user_webhook_db') as disable,
        patch.object(users_mod, 'enable_user_webhook_db') as enable,
        patch.object(users_mod, 'record_dev_webhook_success'),
        TestClient(app) as client,
    ):
        saved = client.put('/v1/users/developer/webhook/realtime_transcript', json={'url': 'https://example.com/hook'})
        assert saved.status_code == 200, saved.json()
        assert saved.json()['status'] == 'ok'
        setdb.assert_called_once()
        enable.assert_not_called()
        disable.assert_not_called()
        legacy = client.post(
            '/v1/users/developer/webhook/realtime_transcript', json={'url': 'https://example.com/hook'}
        )
        assert legacy.status_code == 200
        enable.assert_called_once()


@pytest.mark.parametrize('initial', [None, False, True])
def test_http_put_then_status_read_preserves_delivery_state(monkeypatch, initial):
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    kind = users_mod.WebhookType.realtime_transcript
    if initial is not None:
        switch = redis_db.enable_user_webhook_db if initial else redis_db.disable_user_webhook_db
        switch('u', kind)
    monkeypatch.setattr(users_mod, 'set_user_webhook_url_only_db', redis_db.set_user_webhook_url_only_db)
    monkeypatch.setattr(users_mod, 'user_webhook_status_db', redis_db.user_webhook_status_db)
    monkeypatch.setattr(users_mod, 'webhook_first_time_setup', webhooks.webhook_first_time_setup)
    app = FastAPI()
    router = APIRouter()
    router.routes.extend(
        route
        for route in users_mod.router.routes
        if route.path in ('/v1/users/developer/webhook/{wtype}', '/v1/users/developer/webhooks/status')
    )
    app.include_router(router)
    app.dependency_overrides[users_mod.auth.get_current_user_uid] = lambda: 'u'
    with TestClient(app) as client:
        assert (
            client.put(f'/v1/users/developer/webhook/{kind.value}', json={'url': 'https://example.com/new'}).status_code
            == 200
        )
        status = client.get('/v1/users/developer/webhooks/status')
        assert status.status_code == 200, status.text
        assert status.json()[kind.value] is (initial is True)
        assert redis_db.get_user_webhook_db('u', kind) == 'https://example.com/new'
