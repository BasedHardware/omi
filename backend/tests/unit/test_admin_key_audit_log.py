"""ADMIN_KEY impersonation in verify_token writes one attributed audit record.

The record carries the impersonated uid, the caller's method, path (never the
query string), client IP, user agent and a sha256 fingerprint of the key, both
as structured ``extra`` fields and as ``key=value`` text in the message. It
never carries the key or the token. Isolation follows
test_verify_token_admin_and_local_dev_gating.py.
"""

import hashlib
import importlib
import logging
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request
from starlette.websockets import WebSocket

from testing.import_isolation import stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]


class InvalidIdTokenError(Exception):
    pass


# Populated by the module-scoped autouse fixture below.
endpoints = None


def _build_fakes():
    database_pkg = types.ModuleType("database")
    database_pkg.__path__ = [str(BACKEND_DIR / "database")]
    utils_pkg = types.ModuleType("utils")
    utils_pkg.__path__ = [str(BACKEND_DIR / "utils")]
    utils_other_pkg = types.ModuleType("utils.other")
    utils_other_pkg.__path__ = [str(BACKEND_DIR / "utils" / "other")]

    firebase_admin_stub = types.ModuleType("firebase_admin")
    firebase_auth_stub = types.ModuleType("firebase_admin.auth")
    firebase_admin_stub.auth = firebase_auth_stub
    for name in ("CertificateFetchError", "ExpiredIdTokenError", "RevokedIdTokenError"):
        setattr(firebase_auth_stub, name, type(name, (Exception,), {}))
    firebase_auth_stub.InvalidIdTokenError = InvalidIdTokenError
    # Every test here exercises the invalid-token fallback paths (ADMIN_KEY or
    # LOCAL_DEVELOPMENT), so an always-invalid token is the right default.
    firebase_auth_stub.verify_id_token = MagicMock(side_effect=InvalidIdTokenError("Invalid token"))
    firebase_auth_stub.get_user = MagicMock()

    database_client_stub = types.ModuleType("database._client")
    database_client_stub.db = MagicMock()
    database_client_stub.document_id_from_seed = MagicMock(return_value="doc-id")

    database_redis_stub = types.ModuleType("database.redis_db")
    database_redis_stub.check_rate_limit = MagicMock(return_value=True)
    database_redis_stub.try_acquire_listen_lock = MagicMock(return_value=True)
    database_redis_stub.try_acquire_user_platform_write_lock = MagicMock(return_value=True)

    directory_pkg = types.ModuleType("database.directory")
    directory_pkg.__path__ = []
    directory_router_stub = types.ModuleType("database.directory.router")
    directory_router_stub.routing_active = lambda: False
    directory_router_stub.cached_plane = lambda _uid: 'firestore'
    directory_router_stub.DirectoryRoutingUnavailable = RuntimeError

    users_stub = types.ModuleType("database.users")
    users_stub.record_user_platform = MagicMock()
    users_stub.record_client_device = MagicMock()

    fakes = {
        "database": database_pkg,
        "database.directory": directory_pkg,
        "database.directory.router": directory_router_stub,
        "utils": utils_pkg,
        "utils.other": utils_other_pkg,
        "firebase_admin": firebase_admin_stub,
        "firebase_admin.auth": firebase_auth_stub,
        "database._client": database_client_stub,
        "database.redis_db": database_redis_stub,
        "database.users": users_stub,
        "utils.executors": None,
        "utils.other.endpoints": None,
    }
    return fakes


@pytest.fixture(scope="module", autouse=True)
def _endpoints_isolation():
    with stub_modules(_build_fakes()):
        module = importlib.import_module("utils.other.endpoints")
        sys.modules[__name__].endpoints = module
        yield


ADMIN_KEY = 'a-sufficiently-long-admin-key-value'
FINGERPRINT = hashlib.sha256(ADMIN_KEY.encode('utf-8')).hexdigest()[:8]
LOGGER = 'utils.other.endpoints'


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in (
        'ADMIN_KEY_AUTH_ENABLED',
        'LOCAL_DEVELOPMENT',
        'SERVICE_ACCOUNT_JSON',
        'GOOGLE_APPLICATION_CREDENTIALS',
        'FIREBASE_AUTH_CREDENTIALS_PATH',
        'OMI_CUSTOMER_DATA_PROJECT',
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)


def _request(path='/v1/conversations', query=b'', headers=(), client=('10.1.2.3', 4321)):
    return Request(
        {
            'type': 'http',
            'method': 'GET',
            'path': path,
            'query_string': query,
            'headers': [(k.lower().encode(), v.encode()) for k, v in headers],
            'client': client,
            'server': ('testserver', 80),
            'scheme': 'https',
        }
    )


def _impersonation_records(caplog):
    return [r for r in caplog.records if getattr(r, 'event', None) == 'admin_key_impersonation']


def _assert_no_secret(record, token):
    text = record.getMessage()
    assert ADMIN_KEY not in text and token not in text
    for value in vars(record).values():
        if isinstance(value, str):
            assert ADMIN_KEY not in value and token not in value


def test_impersonation_with_request_logs_attributed_fields(caplog):
    token = ADMIN_KEY + 'target-uid'
    request = _request(
        query=f'token={token}&page=2'.encode(),
        headers=(
            ('X-Forwarded-For', ' 203.0.113.9 , 10.0.0.1'),
            ('User-Agent', 'omi-tool/1.0\r\ninjected=1' + 'x' * 200),
            ('X-Admin-User', 'ops@example.com'),
            ('Authorization', f'Bearer {token}'),
        ),
    )
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token(token, request=request) == 'target-uid'

    [record] = _impersonation_records(caplog)
    assert record.levelno == logging.WARNING
    assert record.auth_surface == 'python'
    assert record.impersonated_uid == 'target-uid'
    assert record.method == 'GET'
    assert record.path == '/v1/conversations'
    assert record.client_ip == '203.0.113.9'
    assert record.user_agent.startswith('omi-tool/1.0injected=1') and len(record.user_agent) == 128
    assert record.key_fingerprint == FINGERPRINT
    assert record.x_admin_user == 'ops@example.com'
    message = record.getMessage()
    assert message.startswith('ADMIN_KEY auth used to impersonate uid=target-uid ')
    assert 'event=admin_key_impersonation' in message
    assert 'path=/v1/conversations ' in message and 'page=2' not in message
    assert f'key_fingerprint={FINGERPRINT}' in message
    assert '\n' not in message
    _assert_no_secret(record, token)


def test_impersonation_without_forwarded_for_uses_client_host(caplog):
    token = ADMIN_KEY + 'target-uid'
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        endpoints.verify_token(token, request=_request())

    [record] = _impersonation_records(caplog)
    assert record.client_ip == '10.1.2.3'
    assert record.user_agent == 'unknown'
    assert not hasattr(record, 'x_admin_user')


def test_impersonation_without_request_logs_unknown_attribution(caplog):
    token = ADMIN_KEY + 'target-uid'
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token(token) == 'target-uid'

    [record] = _impersonation_records(caplog)
    assert record.impersonated_uid == 'target-uid'
    assert (record.method, record.path, record.client_ip, record.user_agent) == ('unknown',) * 4
    assert record.key_fingerprint == FINGERPRINT
    _assert_no_secret(record, token)


def test_impersonation_over_websocket_logs_ws_method(caplog):
    token = ADMIN_KEY + 'target-uid'
    websocket = WebSocket(
        {
            'type': 'websocket',
            'path': '/v4/listen',
            'query_string': f'token={token}'.encode(),
            'headers': [(b'user-agent', b'omi-app')],
            'client': ('10.9.8.7', 1),
            'server': ('testserver', 80),
            'scheme': 'wss',
        },
        receive=MagicMock(),
        send=MagicMock(),
    )
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        endpoints.verify_token(token, request=websocket)

    [record] = _impersonation_records(caplog)
    assert (record.method, record.path, record.client_ip, record.user_agent) == (
        'WS',
        '/v4/listen',
        '10.9.8.7',
        'omi-app',
    )
    _assert_no_secret(record, token)


def test_firebase_token_logs_no_impersonation(caplog, monkeypatch):
    monkeypatch.setattr(endpoints.auth, 'verify_id_token', MagicMock(return_value={'uid': 'firebase-uid'}))
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token('a-firebase-id-token', request=_request()) == 'firebase-uid'

    assert _impersonation_records(caplog) == []


def test_disabled_admin_key_auth_rejects_and_logs_nothing(caplog, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY_AUTH_ENABLED', 'false')
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        with pytest.raises(InvalidIdTokenError):
            endpoints.verify_token(ADMIN_KEY + 'target-uid', request=_request())

    assert _impersonation_records(caplog) == []
