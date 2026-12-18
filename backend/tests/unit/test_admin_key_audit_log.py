"""Every accepted ADMIN_KEY use writes one attributed audit record.

verify_token impersonation and the header-key check (utils.admin_key) share one
writer. The record carries the caller's method, path (never the query string),
socket peer, X-Forwarded-For as sent, user agent and a sha256 fingerprint of the
key, both as structured ``extra`` fields and as one JSON object in the message.
It never carries the key or the token, and it can never fail the auth. Isolation
follows test_verify_token_admin_and_local_dev_gating.py.
"""

import hashlib
import importlib
import json
import logging
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request
from starlette.websockets import WebSocket

from testing.import_isolation import stub_modules
from utils import admin_key as admin_key_module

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


IMPERSONATE_PREFIX = 'ADMIN_KEY auth used to impersonate uid='
HEADER_PREFIX = 'ADMIN_KEY header auth used'


def _parse_message(message):
    """Split a record into (uid or None, payload), honouring JSON string boundaries.

    Every value is JSON-encoded, so the uid ends where its JSON string ends and the
    payload must be exactly one JSON object running to the end of the message.
    """
    uid = None
    if message.startswith(IMPERSONATE_PREFIX):
        uid, end = json.JSONDecoder().raw_decode(message, len(IMPERSONATE_PREFIX))
        rest = message[end:]
    else:
        assert message.startswith(HEADER_PREFIX), message
        rest = message[len(HEADER_PREFIX) :]
    assert rest.startswith(' audit='), message
    payload, end = json.JSONDecoder().raw_decode(rest, len(' audit='))
    assert end == len(rest), message
    return uid, payload


def _audit_payload(record):
    message = record.getMessage()
    uid, payload = _parse_message(message)
    prefix = HEADER_PREFIX if uid is None else IMPERSONATE_PREFIX + json.dumps(uid)
    return prefix, payload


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
    assert record.auth_surface == 'bearer_token'
    assert record.impersonated_uid == 'target-uid'
    assert record.method == 'GET'
    assert record.path == '/v1/conversations'
    assert record.remote_addr == '10.1.2.3'
    assert record.forwarded_for == '203.0.113.9 , 10.0.0.1'
    assert not hasattr(record, 'client_ip')
    assert record.user_agent.startswith('omi-tool/1.0injected=1') and len(record.user_agent) == 128
    assert record.key_fingerprint == FINGERPRINT
    assert record.x_admin_user == 'ops@example.com'
    prefix, payload = _audit_payload(record)
    assert prefix == 'ADMIN_KEY auth used to impersonate uid="target-uid"'
    assert payload['event'] == 'admin_key_impersonation'
    assert payload['path'] == '/v1/conversations'
    assert payload['key_fingerprint'] == FINGERPRINT
    assert 'page=2' not in record.getMessage() and '\n' not in record.getMessage()
    _assert_no_secret(record, token)


def test_impersonation_with_non_utf8_query_still_authenticates(caplog):
    token = ADMIN_KEY + 'target-uid'
    request = _request(query=b'q=%ff%fe&raw=\xff\xfe\x80')
    with pytest.raises(UnicodeDecodeError):
        _ = request.url  # the attribute the audit record must never build
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token(token, request=request) == 'target-uid'

    [record] = _impersonation_records(caplog)
    assert (record.method, record.path, record.remote_addr) == ('GET', '/v1/conversations', '10.1.2.3')
    _, payload = _audit_payload(record)
    assert payload['path'] == '/v1/conversations'


def test_audit_failure_never_fails_the_auth(caplog):
    class Exploding:
        @property
        def scope(self):
            raise RuntimeError('broken request')

    token = ADMIN_KEY + 'target-uid'
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token(token, request=Exploding()) == 'target-uid'

    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == ['ADMIN_KEY auth audit attribution failed']


@pytest.mark.parametrize(
    'injection',
    [
        'x\r\nkey_fingerprint=deadbeef',
        'x" key_fingerprint=deadbeef "',
        'x","key_fingerprint":"deadbeef","event":"spoofed',
        '} audit={"key_fingerprint":"deadbeef"}',
    ],
)
def test_hostile_values_cannot_add_or_overwrite_fields(caplog, injection):
    uid = 'uid ' + injection
    token = ADMIN_KEY + uid
    request = _request(
        path='/v1/' + injection,
        headers=(
            ('User-Agent', injection),
            ('X-Admin-User', injection),
            ('X-Forwarded-For', injection),
        ),
    )
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token(token, request=request) == uid

    [record] = _impersonation_records(caplog)
    message = record.getMessage()
    assert '\n' not in message and '\r' not in message
    uid_in_message, payload = _parse_message(message)
    assert uid_in_message == record.impersonated_uid == payload['impersonated_uid']
    assert set(payload) == {
        'auth_surface',
        'event',
        'forwarded_for',
        'impersonated_uid',
        'key_fingerprint',
        'method',
        'path',
        'remote_addr',
        'user_agent',
        'x_admin_user',
    }
    assert payload['key_fingerprint'] == FINGERPRINT and record.key_fingerprint == FINGERPRINT
    assert payload['event'] == 'admin_key_impersonation'
    sanitized = injection.replace('\r', '').replace('\n', '')
    assert payload['user_agent'] == payload['x_admin_user'] == payload['forwarded_for'] == sanitized.strip()
    assert payload['path'] == ('/v1/' + sanitized).split('?', 1)[0]


def test_long_values_are_capped(caplog):
    token = ADMIN_KEY + 'target-uid'
    request = _request(
        path='/v1/' + 'p' * 400,
        headers=(('User-Agent', 'u' * 400), ('X-Admin-User', 'a' * 400), ('X-Forwarded-For', 'f' * 400)),
    )
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        endpoints.verify_token(token, request=request)

    [record] = _impersonation_records(caplog)
    lengths = (len(record.path), len(record.user_agent), len(record.x_admin_user), len(record.forwarded_for))
    assert lengths == (256, 128, 128, 256)


def test_impersonation_without_forwarded_for_uses_peer_only(caplog):
    token = ADMIN_KEY + 'target-uid'
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        endpoints.verify_token(token, request=_request())

    [record] = _impersonation_records(caplog)
    assert record.remote_addr == '10.1.2.3'
    assert record.user_agent == 'unknown'
    assert not hasattr(record, 'x_admin_user') and not hasattr(record, 'forwarded_for')


def test_impersonation_without_request_logs_unknown_attribution(caplog):
    token = ADMIN_KEY + 'target-uid'
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert endpoints.verify_token(token) == 'target-uid'

    [record] = _impersonation_records(caplog)
    assert record.impersonated_uid == 'target-uid'
    assert (record.method, record.path, record.remote_addr, record.user_agent) == ('unknown',) * 4
    assert record.key_fingerprint == FINGERPRINT
    _assert_no_secret(record, token)


def test_impersonation_over_websocket_logs_ws_method(caplog):
    token = ADMIN_KEY + 'target-uid'
    websocket = WebSocket(
        {
            'type': 'websocket',
            'path': '/v4/listen',
            'query_string': f'token={token}'.encode() + b'&bad=\xff',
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
    assert (record.method, record.path, record.remote_addr, record.user_agent) == (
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


HEADER_LOGGER = 'utils.admin_key'


def _header_records(caplog):
    return [r for r in caplog.records if getattr(r, 'event', None) == 'admin_key_header_auth']


def test_header_key_success_logs_attributed_record(caplog):
    request = _request(
        path='/v1/admin/feedback',
        query=b'secret_key=' + ADMIN_KEY.encode() + b'&x=\xff',
        headers=(('X-Admin-User', 'admin-uid'), ('X-Forwarded-For', '198.51.100.1'), ('X-Admin-Key', ADMIN_KEY)),
    )
    with caplog.at_level(logging.WARNING, logger=HEADER_LOGGER):
        assert admin_key_module.has_valid_admin_key(ADMIN_KEY, request) is True

    [record] = _header_records(caplog)
    assert record.auth_surface == 'http_header_key'
    assert (record.method, record.path, record.remote_addr) == ('GET', '/v1/admin/feedback', '10.1.2.3')
    assert (record.forwarded_for, record.x_admin_user) == ('198.51.100.1', 'admin-uid')
    assert record.key_fingerprint == FINGERPRINT
    assert not hasattr(record, 'impersonated_uid')
    prefix, payload = _audit_payload(record)
    assert prefix == 'ADMIN_KEY header auth used'
    assert payload['event'] == 'admin_key_header_auth'
    _assert_no_secret(record, ADMIN_KEY)


def test_header_key_without_request_logs_unknown_attribution(caplog):
    with caplog.at_level(logging.WARNING, logger=HEADER_LOGGER):
        assert admin_key_module.has_valid_admin_key(ADMIN_KEY) is True

    [record] = _header_records(caplog)
    assert (record.method, record.path, record.remote_addr, record.user_agent) == ('unknown',) * 4


@pytest.mark.parametrize('presented', [None, '', 'wrong-key-of-some-length', 'ключ'])
def test_header_key_refusal_logs_nothing(caplog, presented):
    with caplog.at_level(logging.WARNING, logger=HEADER_LOGGER):
        assert admin_key_module.has_valid_admin_key(presented, _request()) is False

    assert _header_records(caplog) == []


def test_header_key_audit_failure_still_accepts(caplog, monkeypatch):
    monkeypatch.setattr(admin_key_module, '_audit_attribution', MagicMock(side_effect=RuntimeError('boom')))
    with caplog.at_level(logging.WARNING, logger=HEADER_LOGGER):
        assert admin_key_module.has_valid_admin_key(ADMIN_KEY, _request()) is True

    assert [r.getMessage() for r in caplog.records] == ['ADMIN_KEY auth audit attribution failed']


@pytest.fixture
def broken_loggers(monkeypatch):
    """Both audit loggers raise on every call, including the failure fallback."""
    warnings = {}
    for name, module_logger in (('endpoints', endpoints.logger), ('admin_key', admin_key_module.logger)):
        warnings[name] = MagicMock(side_effect=RuntimeError('logger down'))
        monkeypatch.setattr(module_logger, 'warning', warnings[name])
    return warnings


def test_persistent_logger_failure_never_fails_impersonation(broken_loggers):
    token = ADMIN_KEY + 'target-uid'
    assert endpoints.verify_token(token, request=_request()) == 'target-uid'
    assert endpoints.verify_token(token) == 'target-uid'
    assert broken_loggers['endpoints'].call_count == 4


def test_persistent_logger_failure_never_fails_header_key(broken_loggers):
    assert admin_key_module.has_valid_admin_key(ADMIN_KEY, _request()) is True
    assert admin_key_module.has_valid_admin_key(ADMIN_KEY) is True
    assert broken_loggers['admin_key'].call_count == 4


def test_persistent_logger_failure_never_fails_fastapi_dependencies(broken_loggers):
    from fastapi import Depends, FastAPI, Header, HTTPException
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get('/impersonated')
    def impersonated(uid: str = Depends(endpoints.get_current_user_uid_for_deletion_status)):
        return {'uid': uid}

    def admin_only(request: Request, x_admin_key: str = Header(None)) -> None:
        if not admin_key_module.has_valid_admin_key(x_admin_key, request):
            raise HTTPException(status_code=403, detail='Invalid admin key')

    @app.get('/admin', dependencies=[Depends(admin_only)])
    def admin():
        return {'ok': True}

    client = TestClient(app, raise_server_exceptions=True)
    response = client.get('/impersonated', headers={'Authorization': 'Bearer ' + ADMIN_KEY + 'target-uid'})
    assert (response.status_code, response.json()) == (200, {'uid': 'target-uid'})
    response = client.get('/admin', headers={'X-Admin-Key': ADMIN_KEY})
    assert (response.status_code, response.json()) == (200, {'ok': True})
    assert client.get('/admin', headers={'X-Admin-Key': 'wrong-key-of-some-length'}).status_code == 403
    assert broken_loggers['endpoints'].call_count == 2
    assert broken_loggers['admin_key'].call_count == 2
