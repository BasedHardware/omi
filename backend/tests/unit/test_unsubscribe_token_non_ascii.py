"""A non-ASCII unsubscribe token is a bad link, not a server error.

``hmac.compare_digest`` raises ``TypeError`` when handed a ``str`` with non-ASCII
characters, so a token whose uid half decodes but whose signature half carries
any such character escaped ``verify_unsubscribe_token`` and 500'd both
unauthenticated ``/email/unsubscribe`` routes.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import email_preferences as router_module
from utils.email.lifecycle import mint_unsubscribe_token, verify_unsubscribe_token


@pytest.fixture(autouse=True)
def _signing_secret(monkeypatch):
    monkeypatch.setenv('LIFECYCLE_EMAIL_SIGNING_SECRET', 'test-lifecycle-signing-secret-do-not-use-in-prod')


@pytest.fixture
def _opt_outs(monkeypatch):
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        router_module, 'set_lifecycle_opted_out', lambda uid, opted_out, **_: calls.append((uid, opted_out))
    )
    return calls


def _non_ascii_token() -> str:
    encoded_uid, _ = mint_unsubscribe_token('uid-non-ascii').split('.', 1)
    return f'{encoded_uid}.é'


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router_module.router)
    return TestClient(app, raise_server_exceptions=False)


def test_verify_returns_none_for_non_ascii_token():
    assert verify_unsubscribe_token(_non_ascii_token()) is None


def test_valid_token_still_verifies():
    assert verify_unsubscribe_token(mint_unsubscribe_token('uid-ok')) == 'uid-ok'


@pytest.mark.parametrize('method', ['get', 'post'])
def test_unsubscribe_routes_answer_400_for_non_ascii_token(method, _opt_outs):
    response = getattr(_client(), method)('/email/unsubscribe', params={'token': _non_ascii_token()})
    assert response.status_code == 400
    assert _opt_outs == []
