"""POST /v1/integrations/notification must return 400 (not 500) when message is missing.

It read data['message'] via direct subscript, so a body without message raised KeyError -> 500.
routers/notifications.py has a heavy import graph, so we import it under a stub finder.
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


def _snapshot():
    return {name: module for name, module in sys.modules.items() if _is_stubbed_name(name)}


def _clear():
    for name in list(sys.modules):
        if _is_stubbed_name(name):
            sys.modules.pop(name, None)


def _restore(snapshot):
    for name in list(sys.modules):
        if _is_stubbed_name(name) and name not in snapshot:
            sys.modules.pop(name, None)
    sys.modules.update(snapshot)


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
_snap = _snapshot()
_clear()
sys.meta_path.insert(0, _finder)
try:
    from routers import notifications as notif_mod
finally:
    sys.meta_path.remove(_finder)
    _restore(_snap)

from fastapi import HTTPException  # noqa: E402


def test_missing_message_returns_400():
    with pytest.raises(HTTPException) as e:
        notif_mod.send_app_notification_to_user(
            request=MagicMock(),
            data={'aid': 'app1', 'message': '', 'uid': 'uid1'},
            authorization=None,
        )
    assert e.value.status_code == 400


def test_app_notification_requires_current_app(monkeypatch):
    monkeypatch.setattr(notif_mod, 'verify_api_key', MagicMock(return_value=True))
    app_lookup = MagicMock(return_value=None)
    monkeypatch.setattr(notif_mod, 'get_available_app_by_id', app_lookup)
    get_enabled_apps = MagicMock()
    monkeypatch.setattr(notif_mod, 'get_enabled_apps', get_enabled_apps)

    with pytest.raises(HTTPException) as exc:
        notif_mod.send_app_notification_to_user(
            request=MagicMock(),
            data={'aid': 'app1', 'message': 'Hello', 'uid': 'uid1'},
            authorization='Bearer synthetic-key',
        )

    assert exc.value.status_code == 404
    app_lookup.assert_called_once_with('app1', 'uid1', fresh=True)
    get_enabled_apps.assert_not_called()


@pytest.mark.parametrize('reason,code', [('account_pending_deletion', 403), ('deletion_authority_unavailable', 503)])
def test_suppression_before_rate_limit_is_an_http_response(monkeypatch, reason, code):
    monkeypatch.setattr(notif_mod, 'verify_api_key', lambda *_: True)
    monkeypatch.setattr(notif_mod, 'get_available_app_by_id', lambda *a, **kw: {'id': 'app1'})
    monkeypatch.setattr(notif_mod, 'App', lambda **kw: MagicMock(id='app1', external_integration=None))
    monkeypatch.setattr(notif_mod, 'get_enabled_apps', lambda *_: ['app1'])
    monkeypatch.setattr(notif_mod, 'require_account_open_to_apps', lambda *_: None)
    outcome = MagicMock(rate_limit=None, status=notif_mod.NotificationDispatchStatus.SUPPRESSED, reason=reason)
    monkeypatch.setattr(notif_mod, 'dispatch_notification', lambda *_: outcome)
    with pytest.raises(HTTPException) as error:
        notif_mod.send_app_notification_to_user(
            request=MagicMock(),
            data={'aid': 'app1', 'message': 'Hello', 'uid': 'uid1'},
            authorization='Bearer synthetic-key',
        )
    assert error.value.status_code == code
