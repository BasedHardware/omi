"""Tests for utils.other.endpoints.verify_token's two opt-in/opt-out gates
added in the post-disclosure hardening pass:

- ADMIN_KEY_AUTH_ENABLED=false disables the ADMIN_KEY impersonation path
  entirely, even when ADMIN_KEY is set and the token matches it. Defaults to
  "true" so this repo's own integration tests, test stacks, and the
  production memory-continuity gauntlet (all of which rely on the
  `Bearer <ADMIN_KEY><uid>` format) keep working unchanged.
- LOCAL_DEVELOPMENT=true only falls back to uid '123' on an invalid Firebase
  token when no real Firebase credential (SERVICE_ACCOUNT_JSON /
  GOOGLE_APPLICATION_CREDENTIALS / FIREBASE_AUTH_CREDENTIALS_PATH) is configured -- so a misconfigured prod
  deployment that accidentally sets LOCAL_DEVELOPMENT=true can't silently
  grant unauthenticated access.

Isolation: utils.other.endpoints transitively imports firebase_admin.auth and
several database.* modules that construct clients / require a Firebase app at
import time. Follows the same stub_modules pattern as
test_ws_auth_handshake.py (see backend/docs/test_isolation.md, DECISIONS D2).
"""

import importlib
import sys

import pytest

from testing.import_isolation import stub_modules
from tests.support.auth_endpoint_fakes import InvalidIdTokenError, build_auth_endpoint_fakes

# Populated by the module-scoped autouse fixture below.
verify_token = None


@pytest.fixture(scope="module", autouse=True)
def _endpoints_isolation():
    with stub_modules(build_auth_endpoint_fakes()):
        endpoints = importlib.import_module("utils.other.endpoints")
        mod = sys.modules[__name__]
        mod.verify_token = endpoints.verify_token
        yield


ADMIN_KEY = 'a-sufficiently-long-admin-key-value'


def _clear_admin_env(monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    monkeypatch.delenv('ADMIN_KEY_AUTH_ENABLED', raising=False)


def _clear_local_dev_env(monkeypatch):
    monkeypatch.delenv('LOCAL_DEVELOPMENT', raising=False)
    monkeypatch.delenv('SERVICE_ACCOUNT_JSON', raising=False)
    monkeypatch.delenv('GOOGLE_APPLICATION_CREDENTIALS', raising=False)
    monkeypatch.delenv('FIREBASE_AUTH_CREDENTIALS_PATH', raising=False)


# ---------------------------------------------------------------------------
# ADMIN_KEY_AUTH_ENABLED gating
# ---------------------------------------------------------------------------


def test_admin_key_path_disabled_when_flag_is_false(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)
    monkeypatch.setenv('ADMIN_KEY_AUTH_ENABLED', 'false')

    token = ADMIN_KEY + 'target-uid'  # would impersonate 'target-uid' if the gate were open
    with pytest.raises(InvalidIdTokenError):
        verify_token(token)


def test_admin_key_path_enabled_when_flag_is_true(monkeypatch):
    _clear_admin_env(monkeypatch)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)
    monkeypatch.setenv('ADMIN_KEY_AUTH_ENABLED', 'true')

    assert verify_token(ADMIN_KEY + 'target-uid') == 'target-uid'


def test_admin_key_path_defaults_to_enabled_when_flag_is_unset(monkeypatch):
    """Backward compatibility: existing deployments/CI that set ADMIN_KEY but
    have never heard of ADMIN_KEY_AUTH_ENABLED must keep working."""
    _clear_admin_env(monkeypatch)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)

    assert verify_token(ADMIN_KEY + 'another-uid') == 'another-uid'


def test_non_matching_token_falls_through_to_firebase_even_when_enabled(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)
    monkeypatch.setenv('ADMIN_KEY_AUTH_ENABLED', 'true')

    with pytest.raises(InvalidIdTokenError):
        verify_token('a-token-that-does-not-start-with-the-admin-key')


# ---------------------------------------------------------------------------
# LOCAL_DEVELOPMENT gating
# ---------------------------------------------------------------------------


def test_local_development_returns_uid_123_without_real_credentials(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)
    monkeypatch.setenv('LOCAL_DEVELOPMENT', 'true')

    assert verify_token('any-invalid-token') == '123'


def test_local_development_inert_when_service_account_json_is_set(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)
    monkeypatch.setenv('LOCAL_DEVELOPMENT', 'true')
    monkeypatch.setenv('SERVICE_ACCOUNT_JSON', '{"type": "service_account"}')

    with pytest.raises(InvalidIdTokenError):
        verify_token('any-invalid-token')


def test_local_development_inert_when_google_application_credentials_is_set(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)
    monkeypatch.setenv('LOCAL_DEVELOPMENT', 'true')
    monkeypatch.setenv('GOOGLE_APPLICATION_CREDENTIALS', '/tmp/fake-service-account.json')

    with pytest.raises(InvalidIdTokenError):
        verify_token('any-invalid-token')


def test_local_development_inert_when_firebase_auth_credentials_path_is_set(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)
    monkeypatch.setenv('LOCAL_DEVELOPMENT', 'true')
    monkeypatch.setenv('FIREBASE_AUTH_CREDENTIALS_PATH', '/tmp/firebase-auth.json')

    with pytest.raises(InvalidIdTokenError):
        verify_token('any-invalid-token')


def test_local_development_flag_off_raises_regardless_of_credentials(monkeypatch):
    _clear_admin_env(monkeypatch)
    _clear_local_dev_env(monkeypatch)

    with pytest.raises(InvalidIdTokenError):
        verify_token('any-invalid-token')
