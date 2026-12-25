"""POST /v1/users/support-chat-token: the signed login the app hands to the support-chat messenger."""

import base64
import hashlib
import hmac
import json
import logging
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.auth as auth_db
from routers import support_chat
from utils.other import endpoints as auth

SECRET = 'test-messenger-secret-0123456789abcdef'
EMAIL = 'ada@example.com'
PATH = '/v1/users/support-chat-token'


def firebase_user(uid, email=EMAIL, email_verified=True):
    return SimpleNamespace(
        uid=uid,
        email=email,
        email_verified=email_verified,
        phone_number=None,
        display_name=None,
        photo_url=None,
        disabled=False,
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('INTERCOM_MESSENGER_SECRET_KEY', SECRET)
    app = FastAPI()
    app.include_router(support_chat.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    with patch.object(auth_db, '_firebase_get_user', side_effect=firebase_user):
        yield TestClient(app)


def decode(token, secret=SECRET):
    """Check the signature by hand, so the test does not trust the library that signed it."""
    head, body, signature = token.split('.')
    expected = hmac.new(secret.encode(), f'{head}.{body}'.encode(), hashlib.sha256).digest()
    assert signature == base64.urlsafe_b64encode(expected).rstrip(b'=').decode()

    def part(value):
        return json.loads(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4)))

    return part(head), part(body)


def test_signs_the_caller_with_a_short_expiry(client):
    before = int(time.time())
    response = client.post(PATH)
    assert response.status_code == 200
    body = response.json()
    assert (body['user_id'], body['expires_in']) == ('uid-1', 3600)
    header, claims = decode(body['token'])
    assert header['alg'] == 'HS256'
    assert set(claims) == {'user_id', 'email', 'exp'}
    assert (claims['user_id'], claims['email']) == ('uid-1', EMAIL)
    assert before + 3600 <= claims['exp'] <= int(time.time()) + 3600
    assert response.headers['cache-control'] == 'no-store'


def test_the_request_cannot_choose_the_account(client):
    response = client.post(
        f'{PATH}?user_id=uid-2&uid=uid-2&email=eve@example.com', json={'user_id': 'uid-2', 'email': 'eve@example.com'}
    )
    _, claims = decode(response.json()['token'])
    assert (claims['user_id'], claims['email']) == ('uid-1', EMAIL)


@pytest.mark.parametrize(
    'user', [firebase_user('uid-1', email_verified=False), firebase_user('uid-1', email=None), None]
)
def test_an_unproven_email_is_left_out(client, user):
    with patch.object(auth_db, '_firebase_get_user', return_value=user):
        _, claims = decode(client.post(PATH).json()['token'])
    assert set(claims) == {'user_id', 'exp'}


def test_a_failed_account_lookup_still_signs_the_uid(client):
    with patch.object(auth_db, '_firebase_get_user', side_effect=RuntimeError('identity service down')):
        _, claims = decode(client.post(PATH).json()['token'])
    assert set(claims) == {'user_id', 'exp'}


@pytest.mark.parametrize('value', [None, '', '  \n'])
def test_without_the_secret_the_route_answers_not_available(client, monkeypatch, value):
    if value is None:
        monkeypatch.delenv('INTERCOM_MESSENGER_SECRET_KEY')
    else:
        monkeypatch.setenv('INTERCOM_MESSENGER_SECRET_KEY', value)
    response = client.post(PATH)
    assert response.status_code == 404
    assert response.json() == {'detail': 'support_chat_token_unavailable'}


def test_a_trailing_newline_in_the_stored_secret_does_not_change_the_signature(client, monkeypatch):
    monkeypatch.setenv('INTERCOM_MESSENGER_SECRET_KEY', f'{SECRET}\n')
    decode(client.post(PATH).json()['token'])


def test_signed_out_callers_are_refused(client):
    client.app.dependency_overrides.clear()
    assert client.post(PATH).status_code == 401


def test_nothing_sensitive_is_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    token = client.post(PATH).json()['token']
    with patch.object(auth_db, '_firebase_get_user', side_effect=RuntimeError('identity service down')):
        client.post(PATH)
    assert 'identity service down' in caplog.text, 'the capture sees this route log'
    for sensitive in (SECRET, token, EMAIL):
        assert sensitive not in caplog.text
