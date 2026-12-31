"""The token exchange requires matching CSRF cookie and form values."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.test_oauth_token_async_boundaries import _loaded_oauth_router


def _client_for(oauth_module) -> TestClient:
    app = FastAPI()
    app.include_router(oauth_module.router)
    return TestClient(app)


def test_token_accepts_valid_matching_pair():
    with _loaded_oauth_router() as (oauth, _firebase_auth, _apps_db):
        client = _client_for(oauth)

        response = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'token', 'app_id': 'app-1', 'csrf_token': 'matching-token'},
            cookies={'omi_oauth_csrf': 'matching-token'},
        )
        assert response.status_code == 200
        assert response.json()['uid'] == 'user-1'


def test_token_rejects_missing_cookie():
    with _loaded_oauth_router() as (oauth, _firebase_auth, _apps_db):
        client = _client_for(oauth)

        # No cookie sent at all -- e.g. a cross-site POST that never had it.
        response = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'token', 'app_id': 'app-1', 'csrf_token': 'matching-token'},
        )
        assert response.status_code == 403


def test_token_rejects_missing_form_token():
    with _loaded_oauth_router() as (oauth, _firebase_auth, _apps_db):
        client = _client_for(oauth)

        response = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'token', 'app_id': 'app-1'},
            cookies={'omi_oauth_csrf': 'matching-token'},
        )
        # csrf_token is a required Form(...) field -> FastAPI itself 422s.
        assert response.status_code == 422


def test_token_rejects_mismatched_pair():
    with _loaded_oauth_router() as (oauth, _firebase_auth, _apps_db):
        client = _client_for(oauth)

        response = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'token', 'app_id': 'app-1', 'csrf_token': 'attacker-supplied-token'},
            cookies={'omi_oauth_csrf': 'matching-token'},
        )
        assert response.status_code == 403


@pytest.mark.parametrize(
    'home, allowed',
    [
        ('https://app.test/complete', True),
        ('http://app.test', True),
        ('HTTPS://app.test', True),
        ('javascript:void(0)//', False),
        (' java\nscript:void(0)', False),
        ('data:text/html,x', False),
        ('app.test/complete', False),
        ('//app.test', False),
        ('https:', False),
        ('https://[', False),
        ('https://app.test:bad/', False),
        ('https://app.test:8443/', True),
        (None, False),
    ],
)
def test_only_an_app_with_a_web_home_address_can_be_allowed(home, allowed):
    with _loaded_oauth_router() as (oauth, _firebase_auth, apps_db):
        enabled = []
        oauth.is_user_app_enabled = lambda _uid, _app_id: False
        oauth.enable_app = lambda *args: enabled.append(args)
        client = _client_for(oauth)
        apps_db.get_app_by_id_db = lambda _app_id: {'id': 'app-1', 'home': home}

        response = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'token', 'app_id': 'app-1', 'csrf_token': 'matching-token'},
            cookies={'omi_oauth_csrf': 'matching-token'},
        )
        assert response.status_code == (200 if allowed else 400)
        assert bool(enabled) == allowed
