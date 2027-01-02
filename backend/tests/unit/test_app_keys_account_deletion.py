"""An app's own key stops working for an account in deletion and works again after a cancel."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import redis_db
from routers import integration, notifications
from tests.support.deletion_markers import BLOCKED_STATUSES, markers  # noqa: F401
from utils import apps as apps_utils

APP = 'app-1'
OWNER, OTHER = 'owner', 'other-owner'
HEADERS = {'Authorization': 'Bearer sk_test'}
NOTIFICATION = f'/v2/integrations/{APP}/notification'
CALLS = {
    ('POST', f'/v2/integrations/{APP}/user/conversations'): {'json': {'text': 'hello'}},
    ('POST', f'/v2/integrations/{APP}/user/memories'): {'json': {'text': 'hello'}},
    ('GET', f'/v2/integrations/{APP}/memories'): {},
    ('GET', f'/v2/integrations/{APP}/conversations'): {},
    ('POST', f'/v2/integrations/{APP}/search/conversations'): {'json': {'query': 'hello'}},
    ('POST', NOTIFICATION): {'params': {'message': 'hello'}},
    ('GET', f'/v2/integrations/{APP}/tasks'): {},
    ('POST', '/v1/integrations/notification'): {'json': {'aid': APP, 'message': 'hello'}},
}
NOT_ENABLED = 'App is not enabled for this user'
NOT_INSTALLED = 'User does not have this app installed'


@pytest.fixture
def dispatched(monkeypatch):
    """The app exists, its key is valid and both owners enabled it. It has no capability.

    Every data route asks for its capability right after the account, so an open account ends at that refusal
    and nothing behind it needs a stand-in.
    """
    app = {
        'id': APP,
        'uid': 'creator',
        'name': 'App',
        'category': 'other',
        'author': 'Author',
        'description': 'Synthetic',
        'image': '',
        'capabilities': [],
    }
    members = {f'users:{uid}:enabled_plugins': {APP.encode()} for uid in (OWNER, OTHER)}
    monkeypatch.setattr(redis_db, 'r', SimpleNamespace(smembers=lambda key: members.get(key, set())))
    monkeypatch.setattr(redis_db, 'get_app_grants', lambda uid, ids: {})
    monkeypatch.setattr(apps_utils, 'get_api_key_by_hash_db', lambda *_args: {'id': 'key'})
    monkeypatch.setattr(apps_utils, 'get_app_cache_by_id', lambda _app: app)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_args, **_kwargs: None)
    sent = MagicMock()
    sent.return_value = SimpleNamespace(rate_limit=SimpleNamespace(headers=dict), status='sent')
    for module, lookup in ((integration, apps_utils), (notifications, notifications)):
        monkeypatch.setattr(lookup, 'get_available_app_by_id', lambda *_args, **_kw: app)
        monkeypatch.setattr(module, 'dispatch_notification', sent)
    return sent


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(integration.router)
    app.include_router(notifications.router)
    return TestClient(app)


def _call(client, call, uid):
    method, path = call
    options = {key: dict(value) for key, value in CALLS[call].items()}
    if path.startswith('/v1/'):
        options['json']['uid'] = uid
    else:
        options.setdefault('params', {})['uid'] = uid
    return client.request(method, path, headers=HEADERS, **options)


def test_every_app_key_route_is_covered():
    routes = {
        (method, route.path.replace('{app_id}', APP)) for route in integration.router.routes for method in route.methods
    }
    assert routes | {('POST', '/v1/integrations/notification')} == set(CALLS)


def _passed(call, response):
    """The call got past the account check."""
    if call[1].endswith('/notification'):
        return response.status_code == 200
    return response.status_code == 403 and response.json()['detail'].startswith('App does not have the capability')


@pytest.mark.parametrize('call', CALLS, ids=lambda call: ' '.join(call))
def test_app_key_is_refused_during_deletion_and_works_after_cancel(client, markers, dispatched, call):
    refusal = NOT_INSTALLED if call[1].endswith('/notification') else NOT_ENABLED
    for status in BLOCKED_STATUSES:
        markers[OWNER] = status
        response = _call(client, call, OWNER)
        assert (response.status_code, response.json()) == (403, {'detail': refusal}), status
    dispatched.assert_not_called()

    assert _passed(call, _call(client, call, OTHER))
    markers[OWNER] = 'cancelled'
    assert _passed(call, _call(client, call, OWNER))


@pytest.mark.parametrize('call', CALLS, ids=lambda call: ' '.join(call))
def test_app_key_gets_a_retryable_refusal_when_the_state_is_unreadable(client, markers, dispatched, call):
    markers[OWNER] = RuntimeError('private outage detail')

    response = _call(client, call, OWNER)

    assert response.status_code == 503
    assert response.json() == {'detail': 'Temporarily unavailable. Try again shortly.'}
    assert response.headers['retry-after'] == '1'
    dispatched.assert_not_called()


def test_refusal_matches_an_app_the_person_never_enabled(client, markers, dispatched):
    call = ('GET', f'/v2/integrations/{APP}/memories')
    markers[OWNER] = 'pending_deletion'
    in_deletion = _call(client, call, OWNER)
    never_enabled = _call(client, call, 'no-app-owner')

    assert (in_deletion.status_code, in_deletion.content) == (never_enabled.status_code, never_enabled.content)
