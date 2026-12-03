"""The /token exchange must consume an auth code atomically (single-use).

An authorization code is redeemable exactly once. The exchange previously did
GET then DELETE via two awaited Redis calls: two concurrent exchanges of the
same code could each read the value before either delete landed, so both
walked away with credentials. `database.redis_db.consume_auth_code` now uses
an atomic Redis GETDEL — only the first exchange receives the code data, and
every later exchange sees None and is rejected before any credential or
custom-token issuance. (Same single-use consume as the integrations OAuth
state code.)

Tests here cover both layers: the real store helper (getdel semantics,
single-use) and the router wiring (the exchange rejects an already-consumed
code, and no non-atomic get/delete of the code remains in the handler).
"""

import ast
import importlib.abc
import importlib.machinery
import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Store helper: database.redis_db.consume_auth_code
# ---------------------------------------------------------------------------


def _real_redis_db():
    """Import the real database.redis_db, dropping any stub another file left in this session."""
    import database.redis_db as redis_db

    if not hasattr(redis_db, 'r'):
        import importlib

        sys.modules.pop('database.redis_db', None)
        redis_db = importlib.import_module('database.redis_db')
    return redis_db


def _patched_redis_client(getdel):
    fake_r = MagicMock()
    fake_r.getdel.side_effect = getdel
    return fake_r


def test_consume_auth_code_uses_atomic_getdel_not_get_then_delete():
    redis_db = _real_redis_db()

    fake_r = MagicMock()
    fake_r.getdel.return_value = json.dumps({'provider': 'google'}).encode()
    with patch.object(redis_db, 'r', fake_r):
        result = redis_db.consume_auth_code('the-code')

    assert result == json.dumps({'provider': 'google'})
    # One atomic operation -- not a separate GET then DELETE that two concurrent
    # exchanges of the same code could interleave.
    fake_r.getdel.assert_called_once_with('auth_code:the-code')
    fake_r.get.assert_not_called()
    fake_r.delete.assert_not_called()


def test_consume_auth_code_is_single_use():
    redis_db = _real_redis_db()

    store = {'auth_code:the-code': b'code-data'}
    with patch.object(redis_db, 'r', _patched_redis_client(lambda key: store.pop(key, None))):
        first = redis_db.consume_auth_code('the-code')
        second = redis_db.consume_auth_code('the-code')

    assert first == 'code-data'
    assert second is None


# ---------------------------------------------------------------------------
# Router wiring: backend/routers/auth.py auth_token
# ---------------------------------------------------------------------------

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
    from routers import auth as auth_router
finally:
    sys.meta_path.remove(_finder)
    _restore(_snap)


@pytest.mark.asyncio
async def test_token_exchange_rejects_already_consumed_code_before_issuance():
    """A code consumed by a racing exchange is invalid: 400, nothing issued."""
    from fastapi import HTTPException

    async def fake_run_blocking(_executor, fn, *args):
        return fn(*args)

    consumed = MagicMock(return_value=None)
    with patch.object(auth_router, 'run_blocking', fake_run_blocking), patch.object(
        auth_router, 'consume_auth_code', consumed
    ):
        with pytest.raises(HTTPException) as exc_info:
            await auth_router.auth_token(
                request=MagicMock(),
                grant_type='authorization_code',
                code='spent-code',
                redirect_uri='omi://auth/callback',
                use_custom_token=False,
            )

    assert exc_info.value.status_code == 400
    assert 'expired' in exc_info.value.detail.lower()
    # The consume is the exchange's only Redis touch on the code: one atomic read.
    consumed.assert_called_once_with('spent-code')


def test_token_exchange_wiring_has_no_non_atomic_code_read():
    """auth_token must consume the code once; no get/delete pair may remain."""
    source = (BACKEND_DIR / 'routers' / 'auth.py').read_text(encoding='utf-8')
    tree = ast.parse(source)

    referenced = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            referenced[node.id] = referenced.get(node.id, 0) + 1

    assert 'get_auth_code' not in referenced
    assert 'delete_auth_code' not in referenced
    # Passed once to run_blocking as the atomic consume.
    assert referenced.get('consume_auth_code') == 1
