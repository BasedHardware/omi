"""Regression tests for app-scoped tester access and fail-closed private/approved guards."""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from copy import deepcopy  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from database import apps as apps_db  # noqa: E402
from routers import apps as apps_router  # noqa: E402
from routers import oauth as oauth_router  # noqa: E402
from utils import apps as apps_utils  # noqa: E402


def _base_app(app_id: str = 'private-app', **overrides) -> dict:
    doc = {
        'id': app_id,
        'uid': 'owner-uid',
        'name': 'Scoped App',
        'category': 'productivity-and-organization',
        'author': 'Owner',
        'description': 'Test app description',
        'image': 'https://example.com/app.png',
        'capabilities': ['external_integration'],
        'external_integration': {'app_home_url': 'https://app.example.test/home'},
        'private': True,
        'approved': False,
    }
    doc.update(overrides)
    return doc


def _patch_tester_and_lookup(monkeypatch, apps_by_id: dict[str, dict], tester_allowlists: dict[str, list[str] | None]):
    class _Doc:
        def __init__(self, data):
            self._data = data
            self.exists = data is not None

        def to_dict(self):
            return deepcopy(self._data)

    class _Collection:
        def __init__(self, name: str):
            self.name = name

        def document(self, doc_id: str):
            if self.name == apps_db.testers_collection:
                data = {'uid': doc_id, 'apps': tester_allowlists[doc_id]} if doc_id in tester_allowlists else None
                return SimpleNamespace(get=lambda: _Doc(data))
            return SimpleNamespace(get=lambda: _Doc(apps_by_id.get(doc_id)))

    fake_db = SimpleNamespace(collection=lambda name: _Collection(name))
    monkeypatch.setattr(apps_db, 'db', fake_db)
    monkeypatch.setattr(apps_utils, 'get_app_by_id_db', lambda app_id: deepcopy(apps_by_id.get(app_id)))
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda _uid, *, fresh=False: False)
    monkeypatch.setattr(apps_utils, 'get_app_reviews', lambda _app_id: {})
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda _uid: set())
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda _ids: {})


def test_tester_without_app_in_allowlist_cannot_access_private_app(monkeypatch):
    apps_by_id = {'private-app': _base_app('private-app', private=True, approved=False)}
    allowlists = {'tester-other': ['other-app']}
    _patch_tester_and_lookup(monkeypatch, apps_by_id, allowlists)

    assert apps_utils.is_tester('tester-other') is True
    assert apps_utils.can_tester_access_app('tester-other', 'private-app') is False
    assert apps_utils.get_available_app_by_id('private-app', 'tester-other') is None
    assert apps_utils.get_available_app_by_id_with_reviews('private-app', 'tester-other') is None


def test_tester_with_app_in_allowlist_can_access_private_app(monkeypatch):
    apps_by_id = {'private-app': _base_app('private-app', private=True, approved=False)}
    allowlists = {'tester-allowed': ['private-app']}
    _patch_tester_and_lookup(monkeypatch, apps_by_id, allowlists)

    assert apps_utils.can_tester_access_app('tester-allowed', 'private-app') is True
    found = apps_utils.get_available_app_by_id('private-app', 'tester-allowed')
    assert found is not None and found['id'] == 'private-app'
    with_reviews = apps_utils.get_available_app_by_id_with_reviews('private-app', 'tester-allowed')
    assert with_reviews is not None and with_reviews['id'] == 'private-app'


def test_owner_retains_access_to_private_and_incomplete_apps(monkeypatch):
    missing_private = _base_app('missing-private', approved=True)
    missing_private.pop('private')
    missing_approved = _base_app('missing-approved', private=False)
    missing_approved.pop('approved')
    apps_by_id = {
        'private-app': _base_app('private-app', private=True, approved=False),
        'missing-private': missing_private,
        'missing-approved': missing_approved,
    }
    _patch_tester_and_lookup(monkeypatch, apps_by_id, {})

    for app_id in ('private-app', 'missing-private', 'missing-approved'):
        assert apps_utils.get_available_app_by_id(app_id, 'owner-uid')['id'] == app_id
        assert apps_utils.get_available_app_by_id_with_reviews(app_id, 'owner-uid')['id'] == app_id


def test_missing_private_field_fails_closed_without_keyerror(monkeypatch):
    app_doc = _base_app('missing-private', approved=True)
    app_doc.pop('private')
    _patch_tester_and_lookup(
        monkeypatch,
        {'missing-private': app_doc},
        {'tester-other': ['other-app'], 'tester-allowed': ['missing-private']},
    )

    assert apps_utils.get_available_app_by_id('missing-private', None) is None
    assert apps_utils.get_available_app_by_id('missing-private', 'other-user') is None
    assert apps_utils.get_available_app_by_id('missing-private', 'tester-other') is None
    assert apps_utils.get_available_app_by_id_with_reviews('missing-private', 'tester-other') is None
    assert apps_utils.app_for_viewer(app_doc, 'other-user') is None
    assert apps_db.is_listable_popular_app(app_doc) is False

    allowed = apps_utils.get_available_app_by_id('missing-private', 'tester-allowed')
    assert allowed is not None and allowed['id'] == 'missing-private'


def test_missing_approved_field_fails_closed_without_keyerror(monkeypatch):
    app_doc = _base_app('missing-approved', private=False)
    app_doc.pop('approved')
    _patch_tester_and_lookup(
        monkeypatch,
        {'missing-approved': app_doc},
        {'tester-other': ['other-app'], 'tester-allowed': ['missing-approved']},
    )

    assert apps_utils.get_available_app_by_id('missing-approved', None) is None
    assert apps_utils.get_available_app_by_id('missing-approved', 'other-user') is None
    assert apps_utils.get_available_app_by_id('missing-approved', 'tester-other') is None
    assert apps_utils.get_available_app_by_id_with_reviews('missing-approved', 'tester-other') is None
    assert apps_utils.app_for_viewer(app_doc, 'other-user') is None

    allowed = apps_utils.get_available_app_by_id('missing-approved', 'tester-allowed')
    assert allowed is not None and allowed['id'] == 'missing-approved'


def test_can_tester_access_app_db_handles_none_apps_and_empty_inputs(monkeypatch):
    _patch_tester_and_lookup(monkeypatch, {}, {'tester-null': None})

    assert apps_db.can_tester_access_app_db('app-1', 'tester-null') is False
    assert apps_db.can_tester_access_app_db('', 'tester-null') is False
    assert apps_db.can_tester_access_app_db('app-1', '') is False


def test_viewer_projections_uses_app_scoped_allowlist_and_fail_closed_private(monkeypatch):
    missing_private = _base_app('missing-private', approved=True)
    missing_private.pop('private')
    private_other = _base_app('private-other', private=True, approved=False)
    allowed_private = _base_app('allowed-private', private=True, approved=False)
    _patch_tester_and_lookup(monkeypatch, {}, {'tester-1': ['allowed-private']})

    projected = apps_db.viewer_projections([missing_private, private_other, allowed_private], 'tester-1')
    assert [a['id'] for a in projected] == ['allowed-private']


def _oauth_client() -> TestClient:
    api = FastAPI()
    api.include_router(oauth_router.router)
    return TestClient(api, raise_server_exceptions=False)


@pytest.mark.parametrize(
    'app_override',
    [
        {'private': True, 'approved': True},
        {'private': False, 'approved': False},
        {'private': None, 'approved': True},
        {'approved': True},  # missing 'private'
        {'private': False},  # missing 'approved'
    ],
    ids=['private', 'unapproved', 'private-none', 'missing-private', 'missing-approved'],
)
@pytest.mark.parametrize('direct_return', [False, True], ids=['via-real-lookup', 'via-mocked-lookup'])
def test_oauth_authorize_rejects_private_missing_private_and_unapproved_apps(monkeypatch, app_override, direct_return):
    app_doc = _base_app('app-1')
    app_doc.pop('private', None)
    app_doc.pop('approved', None)
    app_doc.update(app_override)
    _patch_tester_and_lookup(monkeypatch, {'app-1': app_doc}, {})

    client = _oauth_client()
    if direct_return:
        with patch.object(oauth_router, 'get_available_app_by_id', return_value=deepcopy(app_doc)):
            resp = client.get('/v1/oauth/authorize', params={'app_id': 'app-1'})
    else:
        resp = client.get('/v1/oauth/authorize', params={'app_id': 'app-1'})

    assert resp.status_code == 404


def test_oauth_authorize_allows_public_approved_app(monkeypatch):
    app_doc = _base_app('app-1', private=False, approved=True)
    _patch_tester_and_lookup(monkeypatch, {'app-1': app_doc}, {})

    resp = _oauth_client().get('/v1/oauth/authorize', params={'app_id': 'app-1'})
    assert resp.status_code == 200


@pytest.mark.parametrize(
    'app_override',
    [
        {'private': True, 'approved': False},
        {'private': True, 'approved': True},
        {'private': False, 'approved': False},
        {'approved': True},  # missing 'private'
        {'private': False},  # missing 'approved'
    ],
    ids=['private-unapproved', 'private-approved', 'public-unapproved', 'missing-private', 'missing-approved'],
)
@pytest.mark.parametrize('already_enabled', [False, True], ids=['not-enabled', 'already-enabled'])
def test_oauth_token_rejects_non_owner_tester_without_app_scope(monkeypatch, app_override, already_enabled):
    app_doc = _base_app('private-app')
    app_doc.pop('private', None)
    app_doc.pop('approved', None)
    app_doc.update(app_override)
    _patch_tester_and_lookup(monkeypatch, {'private-app': app_doc}, {'tester-other': ['other-app']})

    client = _oauth_client()
    csrf = 'csrf-token'
    client.cookies.set(oauth_router.OAUTH_CSRF_COOKIE_NAME, csrf)

    with (
        patch.object(oauth_router.firebase_admin.auth, 'verify_id_token', return_value={'uid': 'tester-other'}),
        patch.object(oauth_router, 'enforce_account_deletion_http_access'),
        patch.object(oauth_router, 'is_user_app_enabled', return_value=already_enabled),
        patch.object(oauth_router, 'enable_app') as enable_mock,
    ):
        # 1. Through real get_available_app_by_id -> 404
        resp_real = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'tok', 'app_id': 'private-app', 'csrf_token': csrf},
        )
        assert resp_real.status_code == 404

        # 2. Even if get_available_app_by_id returns the raw dict, oauth_token itself rejects -> 403
        with patch.object(oauth_router, 'get_available_app_by_id', return_value=deepcopy(app_doc)):
            resp_direct = client.post(
                '/v1/oauth/token',
                data={'firebase_id_token': 'tok', 'app_id': 'private-app', 'csrf_token': csrf},
            )
        assert resp_direct.status_code == 403
        enable_mock.assert_not_called()


@pytest.mark.parametrize('uid', ['owner-uid', 'tester-allowed'])
def test_oauth_token_allows_owner_and_app_scoped_tester_for_private_app(monkeypatch, uid):
    app_doc = _base_app('private-app', private=True, approved=False)
    _patch_tester_and_lookup(monkeypatch, {'private-app': app_doc}, {'tester-allowed': ['private-app']})

    client = _oauth_client()
    csrf = 'csrf-token'
    client.cookies.set(oauth_router.OAUTH_CSRF_COOKIE_NAME, csrf)

    with (
        patch.object(oauth_router.firebase_admin.auth, 'verify_id_token', return_value={'uid': uid}),
        patch.object(oauth_router, 'enforce_account_deletion_http_access'),
        patch.object(oauth_router, 'is_user_app_enabled', return_value=False),
        patch.object(oauth_router, 'enable_app') as enable_mock,
    ):
        resp = client.post(
            '/v1/oauth/token',
            data={'firebase_id_token': 'tok', 'app_id': 'private-app', 'state': 's1', 'csrf_token': csrf},
        )

    assert resp.status_code == 200
    assert resp.json() == {'uid': uid, 'redirect_url': 'https://app.example.test/home', 'state': 's1'}
    enable_mock.assert_called_once_with(uid, 'private-app', False)


def test_get_available_apps_and_v1_apps_hide_non_allowlisted_enabled_apps_from_tester(monkeypatch):
    private_app = _base_app('private-app', private=True, approved=False, name='Secret Private')
    unapproved_app = _base_app('unapproved-app', private=False, approved=False, name='Unapproved App')
    draft_app = _base_app(
        'draft-app',
        private=False,
        approved=True,
        has_draft=True,
        draft_revision=1,
        name='Live Draft App',
    )
    apps_by_id = {
        'private-app': private_app,
        'unapproved-app': unapproved_app,
        'draft-app': draft_app,
    }
    drafts_by_id = {
        'draft-app': {
            'app_id': 'draft-app',
            'uid': 'owner-uid',
            'revision': 1,
            'status': 'under-review',
            'fields': {'name': 'Secret Draft Name'},
        }
    }
    allowlists = {
        'tester-other': ['other-app'],
        'tester-allowed': ['private-app', 'draft-app'],
    }
    _patch_tester_and_lookup(monkeypatch, apps_by_id, allowlists)

    class _DraftDoc:
        def __init__(self, data):
            self._data = data

        def to_dict(self):
            return deepcopy(self._data)

    class _DraftCollection:
        def __init__(self, name: str):
            self.name = name

        def document(self, doc_id: str):
            data = drafts_by_id.get(doc_id) if self.name == 'marketplace_drafts' else apps_by_id.get(doc_id)
            return SimpleNamespace(get=lambda: _DraftDoc(data))

    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: SimpleNamespace(collection=_DraftCollection))
    monkeypatch.setattr(
        apps_utils, 'get_memory_cache', lambda: SimpleNamespace(get_or_fetch=lambda _k, fn, ttl=30: fn())
    )
    monkeypatch.setattr(apps_utils, 'get_public_approved_apps_cached_db', lambda: [deepcopy(draft_app)])
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda _uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda _uid: [])
    monkeypatch.setattr(
        apps_utils,
        'get_apps_for_tester_db',
        lambda uid: [deepcopy(apps_by_id[aid]) for aid in allowlists.get(uid, []) if aid in apps_by_id],
    )
    monkeypatch.setattr(
        apps_utils,
        'current_app_records',
        lambda ids: [deepcopy(apps_by_id[aid]) for aid in ids if aid in apps_by_id],
    )
    monkeypatch.setattr(apps_utils, 'active_creator_ids', lambda owners: set(owners))
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda _uid: ['private-app', 'unapproved-app', 'draft-app'])
    monkeypatch.setattr(apps_utils, 'get_apps_reviews', lambda _ids: {})
    monkeypatch.setattr(apps_router, 'get_is_user_paid_app', lambda _app_id, _uid: False)

    # Non-allowlisted tester gets NO projection of private/unapproved apps even when enabled,
    # and sees only the live public version (not the draft preview) of a has_draft public app.
    other_apps = apps_utils.get_available_apps('tester-other')
    assert [(a.id, a.name) for a in other_apps] == [('draft-app', 'Live Draft App')]
    assert apps_utils.get_available_apps('tester-other', enabled_only=True) == other_apps

    # Allowlisted tester still gets their allowlisted private app and draft preview.
    allowed_apps = apps_utils.get_available_apps('tester-allowed')
    assert {(a.id, a.name) for a in allowed_apps} == {
        ('private-app', 'Secret Private'),
        ('draft-app', 'Secret Draft Name'),
    }

    # Verify GET /v1/apps enforces the same scoping.
    api = FastAPI()
    api.include_router(apps_router.router)
    current_uid = {'uid': 'tester-other'}
    api.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: current_uid['uid']
    client = TestClient(api, raise_server_exceptions=False)

    resp_other = client.get('/v1/apps', params={'include_reviews': False})
    assert resp_other.status_code == 200
    assert [(item['id'], item['name']) for item in resp_other.json()] == [('draft-app', 'Live Draft App')]

    current_uid['uid'] = 'tester-allowed'
    resp_allowed = client.get('/v1/apps', params={'include_reviews': False})
    assert resp_allowed.status_code == 200
    assert {(item['id'], item['name']) for item in resp_allowed.json()} == {
        ('private-app', 'Secret Private'),
        ('draft-app', 'Secret Draft Name'),
    }
