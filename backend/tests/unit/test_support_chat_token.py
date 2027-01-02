"""The support chat token: signed for the caller only, short-lived, and absent without a secret."""

from datetime import datetime, timezone

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import support_chat
from utils import support_chat_token
from utils.other.endpoints import get_current_user_uid_no_byok_validation

SECRET = 'test-messenger-secret-0123456789abcdef'
PATH = '/v1/users/support-chat-token'


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(support_chat.router)
    return app


@pytest.fixture
def client(app):
    app.dependency_overrides[get_current_user_uid_no_byok_validation] = lambda: 'account-1'
    return TestClient(app)


def test_the_token_identifies_the_caller_for_an_hour(client, monkeypatch):
    monkeypatch.setenv(support_chat_token.SECRET_ENV, f' {SECRET}\n')
    before = int(datetime.now(timezone.utc).timestamp())
    # The caller cannot ask for another account.
    response = client.post(f'{PATH}?user_id=account-2', json={'user_id': 'account-2'})
    after = int(datetime.now(timezone.utc).timestamp())

    assert response.status_code == 200
    body = response.json()
    assert (body['user_id'], body['expires_in']) == ('account-1', 3600)
    assert jwt.get_unverified_header(body['token']) == {'alg': 'HS256', 'typ': 'JWT'}
    claims = jwt.decode(body['token'], SECRET, algorithms=['HS256'])
    assert before + 3600 <= claims.pop('exp') <= after + 3600
    assert claims == {'user_id': 'account-1'}


def test_another_secret_does_not_verify(monkeypatch):
    monkeypatch.setenv(support_chat_token.SECRET_ENV, SECRET)
    token = support_chat_token.mint('account-1', datetime.now(timezone.utc))
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, 'x' * 40, algorithms=['HS256'])


@pytest.mark.parametrize('secret', [None, '', ' \n'])
def test_without_a_secret_the_token_is_unavailable(client, monkeypatch, secret):
    if secret is None:
        monkeypatch.delenv(support_chat_token.SECRET_ENV, raising=False)
    else:
        monkeypatch.setenv(support_chat_token.SECRET_ENV, secret)
    response = client.post(PATH)
    assert (response.status_code, response.json()) == (404, {'detail': 'Support chat token unavailable'})


def test_a_caller_who_is_not_signed_in_gets_no_token(app, monkeypatch):
    monkeypatch.setenv(support_chat_token.SECRET_ENV, SECRET)
    assert TestClient(app).post(PATH).status_code == 401
