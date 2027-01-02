import asyncio
import importlib.util
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
GOOGLE_UTILS = BACKEND_DIR / 'utils' / 'retrieval' / 'tools' / 'google_utils.py'


class _TokenResponse:
    def __init__(self, status_code: int, text: str = '', payload: dict | None = None):
        self.status_code = status_code
        self.text = text
        self._payload = payload or {}

    def json(self):
        return self._payload


class _AuthClient:
    def __init__(self, response: _TokenResponse):
        self.response = response

    async def post(self, *args, **kwargs):
        return self.response


def _load_google_utils():
    spec = importlib.util.spec_from_file_location('google_utils_under_test', GOOGLE_UTILS)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_refresh_google_token_marks_missing_refresh_token_reauth_required(monkeypatch):
    google_utils = _load_google_utils()
    writes = []

    async def _run_blocking(_executor, fn, *args):
        writes.append((fn, args))

    monkeypatch.setattr(google_utils, 'run_blocking', _run_blocking)

    result = asyncio.run(
        google_utils.refresh_google_token(
            'uid-calendar',
            {'connected': True, 'access_token': 'old-token'},
        )
    )

    assert result is None
    assert writes[0][1][:2] == (
        'uid-calendar',
        'google_calendar',
    )
    assert writes[0][0] is google_utils.users_db.update_integration_tokens
    assert writes[0][1][2] == None
    assert writes[0][1][3] == {
        'connected': False,
        'reauth_required': True,
        'reauth_reason': 'missing_refresh_token',
        'access_token': google_utils.firestore.DELETE_FIELD,
    }


def test_refresh_google_token_marks_invalid_grant_reauth_required(monkeypatch):
    google_utils = _load_google_utils()
    writes = []

    async def _run_blocking(_executor, fn, *args):
        writes.append((fn, args))

    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'client-id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'client-secret')
    monkeypatch.setattr(google_utils, 'run_blocking', _run_blocking)
    monkeypatch.setattr(
        google_utils,
        'get_auth_client',
        lambda: _AuthClient(_TokenResponse(400, '{"error":"invalid_grant"}')),
    )

    result = asyncio.run(
        google_utils.refresh_google_token(
            'uid-calendar',
            {'connected': True, 'access_token': 'old-token', 'refresh_token': 'refresh-token'},
        )
    )

    assert result is None
    assert writes[0][1][:2] == (
        'uid-calendar',
        'google_calendar',
    )
    assert writes[0][0] is google_utils.users_db.update_integration_tokens
    assert writes[0][1][2] == 'refresh-token'
    assert writes[0][1][3] == {
        'connected': False,
        'reauth_required': True,
        'reauth_reason': 'invalid_grant',
        'access_token': google_utils.firestore.DELETE_FIELD,
    }


def test_refresh_google_token_does_not_demote_user_for_missing_runtime_config(monkeypatch):
    google_utils = _load_google_utils()
    writes = []

    async def _run_blocking(_executor, fn, *args):
        writes.append((fn, args))

    monkeypatch.delenv('GOOGLE_CLIENT_ID', raising=False)
    monkeypatch.delenv('GOOGLE_CLIENT_SECRET', raising=False)
    monkeypatch.setattr(google_utils, 'run_blocking', _run_blocking)

    result = asyncio.run(
        google_utils.refresh_google_token(
            'uid-calendar',
            {'connected': True, 'access_token': 'old-token', 'refresh_token': 'refresh-token'},
        )
    )

    assert result is None
    assert writes == []


def test_refresh_updates_only_tokens_and_rejects_a_replaced_grant(monkeypatch):
    google_utils = _load_google_utils()
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'client-id')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'client-secret')
    for accepted in (True, False):
        for rotated in (True, False):
            updates = {'access_token': 'new'}
            if rotated:
                updates['refresh_token'] = 'rotated'
            client = _AuthClient(_TokenResponse(200, payload=updates))
            monkeypatch.setattr(google_utils, 'get_auth_client', lambda: client)
            writes = []

            def update(*args):
                writes.append(args)
                return accepted

            monkeypatch.setattr(google_utils.users_db, 'update_integration_tokens', update)
            integration = {'refresh_token': 'old', 'sync_cursor': 'outdated'}
            result = asyncio.run(google_utils.refresh_google_token('uid', integration, integration_key='gmail'))
            assert writes == [('uid', 'gmail', 'old', updates)]
            assert result == ('new' if accepted else None)
            assert integration.get('access_token') == result
