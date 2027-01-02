"""A tester's preview and install rights are per app (`testers/{uid}.apps`), and disabled apps cannot be installed."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import fakeredis
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from database import _client, apps, redis_db
from routers import apps as routes
from routers import oauth
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import apps as service

PARENT = ('plugins_data', 'one')
APP = dict(
    id='one',
    uid='owner',
    private=False,
    approved=True,
    status='approved',
    name='Live',
    description='Notes',
    author='Owner',
    image='old',
    category='work',
    capabilities=['chat', 'external_integration'],
    external_integration={'app_home_url': 'https://app.test/home'},
)


@pytest.fixture
def db(monkeypatch):
    db = StrictFirestore(
        {
            PARENT: deepcopy(APP),
            ('testers', 'listed'): {'apps': ['one']},
            ('testers', 'unlisted'): {'apps': ['another']},
        }
    )

    def parent(app_id):
        return deepcopy(db.rows.get(('plugins_data', app_id)))

    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setattr(service, 'get_app_by_id_db', parent)
    monkeypatch.setattr(service, 'account_deletion_blocks_user_work', lambda uid, *, fresh=False: False)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.setattr(routes, 'record_product_event', Mock())
    return db


def _enable(uid):
    asyncio.run(routes.enable_app_endpoint('one', Request({'type': 'http', 'headers': []}), uid=uid))


def _token(monkeypatch, uid):
    monkeypatch.setattr(oauth.firebase_admin.auth, 'verify_id_token', lambda _token: {'uid': uid})
    monkeypatch.setattr(oauth, 'enforce_account_deletion_http_access', lambda _uid: None)
    return asyncio.run(
        oauth.oauth_token(
            firebase_id_token='token',
            app_id='one',
            state=None,
            csrf_token=f"csrf.{oauth._oauth_access_digest('one', oauth.requested_access(APP))}",
            oauth_csrf_cookie=f"csrf.{oauth._oauth_access_digest('one', oauth.requested_access(APP))}",
        )
    )


def _installs():
    return int(redis_db.r.get('plugins:one:installs') or 0)


def _listed_apps(monkeypatch, db, uid):
    uncached = SimpleNamespace(get_or_fetch=lambda _key, fetch, ttl: fetch())
    monkeypatch.setattr(service, 'get_memory_cache', lambda: uncached)
    monkeypatch.setattr(service, 'get_public_approved_apps_cached_db', lambda: [deepcopy(db.rows[PARENT])])
    for name in ('get_private_apps', 'get_public_unapproved_apps', 'get_apps_for_tester_db'):
        monkeypatch.setattr(service, name, lambda _uid: [])
    monkeypatch.setattr(service, 'current_app_records', lambda ids: [deepcopy(db.rows[PARENT])])
    return [app.name for app in service.get_available_apps(uid)]


@pytest.mark.parametrize(
    'stored,expected',
    [({'apps': ['one', '', 7]}, {'one'}), ({'apps': 'one'}, set()), ({}, set()), (None, set())],
)
def test_allowlist_reads_only_string_ids_from_a_collection(db, stored, expected):
    if stored is not None:
        db.rows[('testers', 'someone')] = stored
    assert apps.get_tester_allowed_app_ids_db('someone') == expected
    assert apps.can_tester_access_app_db('one', 'someone') is ('one' in expected)
    assert not apps.can_tester_access_app_db('', 'someone')


def test_empty_uid_is_never_a_tester(db):
    assert apps.get_tester_allowed_app_ids_db('') == set()
    assert not apps.can_tester_access_app_db('one', '')


@pytest.mark.parametrize('uid,visible', [('listed', True), ('owner', True), ('unlisted', False), ('other', False)])
def test_private_app_is_previewable_only_by_owner_and_allowlisted_tester(db, monkeypatch, uid, visible):
    db.rows[PARENT].update(private=True, approved=False)
    assert (service.get_available_app_by_id('one', uid) is not None) is visible
    assert bool(apps.viewer_projections([deepcopy(db.rows[PARENT])], uid)) is visible
    assert bool(_listed_apps(monkeypatch, db, uid)) is visible


@pytest.mark.parametrize('uid,name', [('listed', 'Candidate'), ('owner', 'Candidate'), ('unlisted', 'Live')])
def test_public_draft_is_previewed_only_by_owner_and_allowlisted_tester(db, monkeypatch, uid, name):
    apps.update_app_in_db({'id': 'one', 'name': 'Candidate'})
    assert service.get_available_app_by_id('one', uid)['name'] == name
    assert [a['name'] for a in apps.viewer_projections([deepcopy(db.rows[PARENT])], uid)] == [name]
    assert _listed_apps(monkeypatch, db, uid) == [name]


@pytest.mark.parametrize('uid', ['owner', 'listed'])
def test_oauth_token_uses_published_consent_access_when_owner_or_tester_has_draft(db, monkeypatch, uid):
    apps.update_app_in_db({'id': 'one', 'capabilities': ['chat', 'memories', 'external_integration']})
    _token(monkeypatch, uid)
    assert redis_db.is_app_enabled(uid, 'one')
    assert redis_db.get_app_grants(uid, ['one']) == {'one': {'capability:chat', 'capability:external_integration'}}


@pytest.mark.parametrize('install', ['enable', 'token'])
@pytest.mark.parametrize('uid,counted', [('listed', 0), ('unlisted', 1)])
def test_only_an_allowlisted_tester_skips_the_install_count(db, monkeypatch, install, uid, counted):
    _enable(uid) if install == 'enable' else _token(monkeypatch, uid)
    assert redis_db.is_app_enabled(uid, 'one')
    assert _installs() == counted


@pytest.mark.parametrize('install', ['enable', 'token'])
def test_unlisted_tester_cannot_install_a_private_app(db, monkeypatch, install):
    db.rows[PARENT].update(private=True, approved=False)
    with pytest.raises(HTTPException) as error:
        _enable('unlisted') if install == 'enable' else _token(monkeypatch, 'unlisted')
    assert error.value.status_code == 404
    assert not redis_db.is_app_enabled('unlisted', 'one')
    _enable('listed') if install == 'enable' else _token(monkeypatch, 'listed')
    assert redis_db.is_app_enabled('listed', 'one')


@pytest.mark.parametrize('already_enabled', [False, True])
def test_oauth_token_refuses_a_disabled_app(db, monkeypatch, already_enabled):
    db.rows[PARENT].update(disabled=True, disabled_at='2026-01-02T00:00:00Z')
    if already_enabled:
        redis_db.enable_app('other', 'one')
    enable = Mock()
    monkeypatch.setattr(oauth, 'enable_app', enable)
    with pytest.raises(HTTPException) as error:
        _token(monkeypatch, 'other')
    assert error.value.status_code == 400
    assert 'disabled on 2026-01-02' in error.value.detail
    enable.assert_not_called()


def test_mcp_callback_does_not_enable_a_disabled_app(monkeypatch):
    app = {
        **APP,
        'disabled': True,
        'disabled_error': '<b>HTTP 500</b>',
        'external_integration': {
            'mcp_server_url': 'https://mcp.test',
            'mcp_oauth_tokens': {'token_endpoint': 'https://mcp.test/token', 'client_id': 'client'},
        },
    }
    enable = Mock()
    commit = Mock(return_value=True)
    tools = [SimpleNamespace(endpoint='https://mcp.test', name='t')]
    for name, stub in {
        'consume_mcp_oauth_state': lambda _state: ('one', 'owner'),
        'get_app_by_id_db': lambda _id: deepcopy(app),
        'is_app_creator_deletion_blocked': lambda _app: False,
        'exchange_oauth_code': AsyncMock(return_value={'access_token': 'access'}),
        'discover_mcp_tools': AsyncMock(return_value=tools),
        '_serialize_chat_tools_for_firestore': lambda _tools: [],
        'complete_mcp_oauth_authorization': commit,
        'delete_app_cache_by_id': Mock(),
        'invalidate_approved_apps_cache': Mock(),
        'invalidate_popular_apps_cache': Mock(),
        'enable_app': enable,
    }.items():
        monkeypatch.setattr(routes, name, stub)

    response = asyncio.run(routes.mcp_oauth_callback(code='code', state='state'))

    assert response.status_code == 400
    assert b'disabled' in response.body and b'&lt;b&gt;HTTP 500' in response.body
    commit.assert_called_once()
    enable.assert_not_called()
