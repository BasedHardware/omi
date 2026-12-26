"""A to-do app connection belongs to one sign-in: work started before it was replaced must not write to it."""

import asyncio
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'testing' / 'e2e'))
pytest.importorskip('fake_firestore')

import database.users as users_db  # noqa: E402
from fakes.firestore import setup_fake_firestore, teardown_fake_firestore  # noqa: E402
from routers import task_integrations as routes  # noqa: E402
from utils import task_integrations_ops as ops  # noqa: E402
from utils.other import endpoints as auth  # noqa: E402

UID = 'person'
SIGN_IN = {'connected': True, 'access_token': 'old-access', 'refresh_token': 'old-refresh', 'expires_at': '2020-01-01'}


@pytest.fixture(autouse=True)
def store(monkeypatch):
    fake = setup_fake_firestore()
    monkeypatch.setattr(users_db, 'db', fake)
    for name in ('GOOGLE_TASKS_CLIENT_ID', 'GOOGLE_TASKS_CLIENT_SECRET', 'ASANA_CLIENT_ID', 'ASANA_CLIENT_SECRET'):
        monkeypatch.setenv(name, 'client')
    yield fake
    teardown_fake_firestore()


def _disconnect(app):
    users_db.delete_task_integration(UID, app)


def _sign_in_again(app):
    users_db.set_task_integration(UID, app, {'connected': True, 'access_token': 'new-access'})


def _disconnect_and_sign_in(app):
    _disconnect(app)
    _sign_in_again(app)


def _refresh(app, answer, meanwhile):
    """Refresh the stored connection while the person does ``meanwhile`` before the answer arrives."""

    def server(request):
        meanwhile(app)
        return answer

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:
            return await ops.ensure_valid_oauth_token(UID, app, users_db.get_task_integration(UID, app), client=client)

    return asyncio.run(run())


REFRESHED = httpx.Response(200, json={'access_token': 'refreshed', 'refresh_token': 'rotated', 'expires_in': 3600})
REVOKED = httpx.Response(400, json={'error': 'invalid_grant'})


@pytest.mark.parametrize('app', ['google_tasks', 'asana'])
@pytest.mark.parametrize('answer', [REFRESHED, REVOKED], ids=['refreshed', 'revoked'])
@pytest.mark.parametrize('meanwhile', [_disconnect, _sign_in_again, _disconnect_and_sign_in])
def test_a_late_refresh_does_not_touch_the_next_sign_in(app, answer, meanwhile):
    users_db.set_task_integration(UID, app, dict(SIGN_IN))
    with pytest.raises(HTTPException) as stopped:
        _refresh(app, answer, meanwhile)
    assert stopped.value.status_code == 401
    stored = users_db.get_task_integration(UID, app)
    if meanwhile is _disconnect:
        assert stored is None
    else:
        assert (stored['connected'], stored['access_token']) == (True, 'new-access')
        # The refresh token and expiry of the replaced sign-in are gone too.
        assert not {'refresh_token', 'expires_at'} & set(stored)


def test_a_connection_stored_before_sign_ins_had_an_id_is_protected_too(store):
    store.collection('users').document(UID).collection('task_integrations').document('asana').set(dict(SIGN_IN))
    with pytest.raises(HTTPException):
        _refresh('asana', REFRESHED, _disconnect_and_sign_in)
    assert users_db.get_task_integration(UID, 'asana')['access_token'] == 'new-access'


def test_a_refresh_is_saved_while_the_person_stays_signed_in():
    users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
    sign_in = users_db.get_task_integration(UID, 'asana')['connection_id']

    def pick_a_project(app):
        users_db.set_task_integration(UID, app, {'project_gid': 'p-1'})

    assert _refresh('asana', REFRESHED, pick_a_project)['access_token'] == 'refreshed'
    stored = users_db.get_task_integration(UID, 'asana')
    assert (stored['access_token'], stored['refresh_token'], stored['project_gid']) == ('refreshed', 'rotated', 'p-1')
    assert stored['connection_id'] == sign_in


APPS = ['todoist', 'clickup', 'asana', 'google_tasks']
PICKED = {'workspace_gid': 'w-1', 'list_id': 'l-1', 'default_list_id': 'd-1'}
CURRENT = {'connected': True, 'access_token': 'old-access', 'expires_at': '2999-01-01T00:00:00+00:00', **PICKED}


def _create(app, server):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:
            integration = users_db.get_task_integration(UID, app)
            return await ops.create_task_internal(UID, app, integration, 'Buy milk', client=client)

    return asyncio.run(run())


@pytest.mark.parametrize('app', APPS)
@pytest.mark.parametrize('meanwhile', [_disconnect, _sign_in_again])
def test_a_refused_call_does_not_sign_out_the_next_sign_in(app, meanwhile):
    users_db.set_task_integration(UID, app, dict(CURRENT))

    def server(request):
        meanwhile(app)
        return httpx.Response(401, json={})

    assert _create(app, server)['success'] is False
    stored = users_db.get_task_integration(UID, app)
    assert stored is None if meanwhile is _disconnect else stored['connected'] is True


@pytest.mark.parametrize('app', APPS)
def test_a_refused_call_signs_out_and_keeps_what_the_person_picked(app):
    users_db.set_task_integration(UID, app, dict(CURRENT))
    assert _create(app, lambda request: httpx.Response(401))['success'] is False
    stored = users_db.get_task_integration(UID, app)
    assert stored['connected'] is False and PICKED.items() <= stored.items()


@pytest.mark.parametrize('app', ['google_tasks', 'asana'])
@pytest.mark.parametrize('answer', [REFRESHED, REVOKED], ids=['refreshed', 'revoked'])
@pytest.mark.parametrize('meanwhile', [_disconnect, _sign_in_again])
def test_a_task_is_not_sent_as_the_next_account(app, answer, meanwhile):
    """The create gets a 401, and while its refresh runs somebody else signs in."""
    users_db.set_task_integration(UID, app, {**CURRENT, 'refresh_token': 'old-refresh'})
    sent_as = []

    def server(request):
        if b'grant_type=refresh_token' in request.content:
            meanwhile(app)
            return answer
        sent_as.append(request.headers['Authorization'])
        return httpx.Response(401)

    assert _create(app, server)['error_code'] == 'token_refresh_failed'
    assert sent_as == ['Bearer old-access']
    stored = users_db.get_task_integration(UID, app)
    assert stored is None if meanwhile is _disconnect else stored['access_token'] == 'new-access'


@pytest.mark.parametrize('meanwhile', [lambda app: None, _disconnect, _sign_in_again])
def test_a_refreshed_token_that_is_refused_signs_out_only_its_own_sign_in(meanwhile):
    users_db.set_task_integration(UID, 'asana', {**CURRENT, 'refresh_token': 'old-refresh'})

    def server(request):
        if b'grant_type=refresh_token' in request.content:
            return REFRESHED
        if request.headers['Authorization'] == 'Bearer refreshed':
            meanwhile('asana')
        return httpx.Response(401)

    assert _create('asana', server)['status_code'] == 401
    stored = users_db.get_task_integration(UID, 'asana')
    if meanwhile is _disconnect:
        assert stored is None
    else:
        assert stored['connected'] is (meanwhile is _sign_in_again)


def test_an_expired_sign_in_without_a_refresh_token_leaves_the_next_one_alone():
    users_db.set_task_integration(UID, 'asana', {**CURRENT, 'expires_at': '2020-01-01'})
    expired = users_db.get_task_integration(UID, 'asana')
    _sign_in_again('asana')
    with pytest.raises(HTTPException):
        asyncio.run(ops.ensure_valid_oauth_token(UID, 'asana', expired))
    assert users_db.get_task_integration(UID, 'asana')['connected'] is True


def _put(app_key, body):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    return TestClient(app).put(f'/v1/task-integrations/{app_key}', json=body).status_code


# What every released phone sends for a list choice: what it last heard from the server, always connected.
LIST_CHOICE = {'app_key': 'clickup', 'connected': True, 'space_id': 's-2', 'list_id': 'l-2', 'list_name': None}


def test_a_list_choice_is_saved_on_the_connection():
    users_db.set_task_integration(UID, 'clickup', dict(CURRENT))
    assert _put('clickup', LIST_CHOICE) == 200
    stored = users_db.get_task_integration(UID, 'clickup')
    assert (stored['connected'], stored['access_token'], stored['list_id']) == (True, 'old-access', 'l-2')


def test_a_late_list_choice_does_not_bring_a_removed_app_back():
    users_db.set_task_integration(UID, 'clickup', dict(CURRENT))
    _disconnect('clickup')
    assert _put('clickup', LIST_CHOICE) == 404
    assert users_db.get_task_integrations(UID) == {}


def test_a_late_list_choice_does_not_connect_a_refused_app():
    users_db.set_task_integration(UID, 'clickup', dict(CURRENT))
    _create('clickup', lambda request: httpx.Response(401))
    assert _put('clickup', LIST_CHOICE) == 200
    assert users_db.get_task_integration(UID, 'clickup')['connected'] is False


def test_apple_reminders_connects_without_a_token():
    for before in (lambda app: None, _disconnect, lambda app: _put(app, {'connected': False})):
        before('apple_reminders')
        assert _put('apple_reminders', {'connected': True}) == 200
        assert users_db.get_task_integration(UID, 'apple_reminders')['connected'] is True


def test_two_first_sign_ins_at_once_leave_one_complete_set_of_credentials(store, monkeypatch):
    """A and B both see no connection. Whatever order they are saved in, B never keeps A's refresh token."""
    ref = store.collection('users').document(UID).collection('task_integrations').document('asana')
    reference = type(ref)
    get, first = reference.get, {'pending': True}

    def get_while_a_signs_in(self, *args, **kwargs):
        seen = get(self, *args, **kwargs)
        if first.pop('pending', False):
            users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
        return seen

    monkeypatch.setattr(reference, 'get', get_while_a_signs_in)
    _sign_in_again('asana')
    monkeypatch.undo()
    stored = ref.get().to_dict()
    assert stored['access_token'] == 'new-access'
    assert not {'refresh_token', 'expires_at'} & set(stored)


def test_what_the_person_picked_survives_a_new_sign_in():
    users_db.set_task_integration(UID, 'asana', {**SIGN_IN, 'project_gid': 'p-1'})
    created = users_db.get_task_integration(UID, 'asana')['created_at']
    _sign_in_again('asana')
    stored = users_db.get_task_integration(UID, 'asana')
    assert (stored['project_gid'], stored['created_at']) == ('p-1', created)


@pytest.mark.parametrize('part', [{'refresh_token': 'other'}, {'access_token': '', 'refresh_token': 'other'}])
def test_a_part_of_the_credentials_is_refused(part):
    users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
    before = users_db.get_task_integration(UID, 'asana')
    assert _put('asana', part) == 400
    assert users_db.get_task_integration(UID, 'asana') == before


@pytest.mark.parametrize('late', [REFRESHED, REVOKED], ids=['refreshed', 'revoked'])
@pytest.mark.parametrize('app', ['google_tasks', 'asana'])
def test_the_second_of_two_refreshes_keeps_what_the_first_one_saved(app, late):
    users_db.set_task_integration(UID, app, dict(SIGN_IN))

    def the_other_refresh(app):
        started = users_db.get_task_integration(UID, app)
        won = {'access_token': 'winner', 'refresh_token': 'winner-refresh', 'expires_at': '2999-01-01'}
        assert users_db.update_task_integration_sign_in(UID, app, started, won)

    assert _refresh(app, late, the_other_refresh)['access_token'] == 'winner'
    stored = users_db.get_task_integration(UID, app)
    assert (stored['connected'], stored['access_token'], stored['refresh_token']) == (True, 'winner', 'winner-refresh')


def test_a_late_refresh_does_not_connect_a_person_who_was_signed_out():
    users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
    with pytest.raises(HTTPException):
        _refresh('asana', REFRESHED, lambda app: users_db.set_task_integration(UID, app, {'connected': False}))
    stored = users_db.get_task_integration(UID, 'asana')
    assert (stored['connected'], stored['access_token']) == (False, 'old-access')


def test_a_refused_refresh_signs_the_person_out():
    users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
    with pytest.raises(HTTPException):
        _refresh('asana', REVOKED, lambda app: None)
    assert users_db.get_task_integration(UID, 'asana')['connected'] is False


@pytest.mark.parametrize('app', ['google_tasks', 'asana'])
def test_a_refusal_stored_first_does_not_beat_the_refresh_that_worked(app):
    """Both start with the same refresh token. One uses it up; the other is refused and is stored first."""
    users_db.set_task_integration(UID, app, dict(SIGN_IN))

    def the_other_is_refused(app):
        started = users_db.get_task_integration(UID, app)
        assert users_db.update_task_integration_sign_in(UID, app, started, {'connected': False})
        assert users_db.get_task_integration(UID, app)['connected'] is False

    assert _refresh(app, REFRESHED, the_other_is_refused)['connected'] is True
    stored = users_db.get_task_integration(UID, app)
    assert (stored['connected'], stored['access_token'], stored['refresh_token']) == (True, 'refreshed', 'rotated')


@pytest.mark.parametrize('how', ['deleted', 'marked'])
@pytest.mark.parametrize('refused', ['before', 'after'])
def test_a_disconnect_beats_the_refusal_and_the_refresh(how, refused):
    users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
    started = users_db.get_task_integration(UID, 'asana')

    def refuse():
        users_db.update_task_integration_sign_in(UID, 'asana', started, {'connected': False})

    def disconnect(app):
        if refused == 'before':
            refuse()
        if how == 'deleted':
            _disconnect(app)
        else:
            users_db.set_task_integration(UID, app, {'connected': False})
        if refused == 'after':
            refuse()

    with pytest.raises(HTTPException):
        _refresh('asana', REFRESHED, disconnect)
    stored = users_db.get_task_integration(UID, 'asana')
    assert stored is None if how == 'deleted' else stored['connected'] is False


def _old_server_stores(store, app, **credentials):
    """What a server from before sign-ins had an id does with a late refresh: it looks at nothing."""
    ref = store.collection('users').document(UID).collection('task_integrations').document(app)
    ref.set({'connected': True, **credentials}, merge=True)


@pytest.mark.parametrize('app', ['google_tasks', 'asana'])
@pytest.mark.parametrize('expires_at', ['2020-01-01', '2999-01-01'])
def test_after_a_sign_in_on_an_old_server_omi_acts_as_nobody_until_the_next_one(store, app, expires_at):
    """X signs in on a new server, then Y on an old one, which gets no refresh token and leaves X's there."""
    picked = {'default_list_id': 'list', 'workspace_gid': 'workspace'}
    users_db.set_task_integration(UID, app, {**SIGN_IN, **picked})
    of_x = users_db.get_task_integration(UID, app)
    _old_server_stores(store, app, access_token='token-of-Y', expires_at=expires_at)
    asked = []

    async def create():
        transport = httpx.MockTransport(lambda request: asked.append(request) or REFRESHED)
        async with httpx.AsyncClient(transport=transport) as client:
            stored = users_db.get_task_integration(UID, app)
            return await ops.create_task_internal(UID, app, stored, 'Buy milk', client=client)

    try:
        created = asyncio.run(create())['success']
    except HTTPException:
        created = False
    assert not created and asked == []
    for stored in (users_db.get_task_integration(UID, app), users_db.get_task_integrations(UID)[app]):
        assert stored['connected'] is False and not {'access_token', 'refresh_token'} & set(stored)
    # A refresh that X's sign-in had already started is not saved either, so nothing blesses X again.
    assert users_db.update_task_integration_sign_in(UID, app, of_x, {'access_token': 'x', 'connected': True}) is None
    assert users_db.get_task_integration(UID, app)['connected'] is False
    _sign_in_again(app)
    assert users_db.get_task_integration(UID, app)['access_token'] == 'new-access'


def test_a_read_answers_while_the_account_is_being_deleted(store):
    users_db.set_task_integration(UID, 'asana', dict(SIGN_IN))
    _old_server_stores(store, 'asana', access_token='somebody', refresh_token='else')
    row = store.collection('users').document(UID).collection('task_integrations').document('asana')
    before = row.get().to_dict()
    store.collection('account_deletions').document(UID).set({'wipe_status': 'pending_deletion'})

    for read in (users_db.get_task_integration(UID, 'asana'), users_db.get_task_integrations(UID)['asana']):
        assert read['connected'] is False
        assert not {'access_token', 'refresh_token', 'connection_id'} & set(read)
    assert row.get().to_dict() == before


def test_a_connection_without_marks_works_as_before(store):
    ref = store.collection('users').document(UID).collection('task_integrations').document('asana')
    ref.set(dict(SIGN_IN))
    assert _refresh('asana', REFRESHED, lambda app: None)['access_token'] == 'refreshed'
    assert 'credential_marks' not in ref.get().to_dict()


@pytest.mark.parametrize('app, tokens', [('asana', ['access_token', 'refresh_token']), ('todoist', ['access_token'])])
@pytest.mark.parametrize(
    'read', [lambda app: users_db.get_task_integration(UID, app), lambda app: users_db.get_task_integrations(UID)]
)
def test_credentials_of_another_sign_in_are_refused(store, app, tokens, read):
    users_db.set_task_integration(UID, app, {name: SIGN_IN[name] for name in ('connected', *tokens)})
    _old_server_stores(store, app, **{name: 'of-A' for name in tokens})
    read(app)
    # Go reads the stored field and no token, so what Python withdraws has to be stored as well.
    ref = store.collection('users').document(UID).collection('task_integrations').document(app)
    assert ref.get().to_dict()['connected'] is False
    for stored in (users_db.get_task_integration(UID, app), users_db.get_task_integrations(UID)[app]):
        assert stored['connected'] is False and 'of-A' not in stored.values()
    # The next sign-in works again.
    _sign_in_again(app)
    assert users_db.get_task_integration(UID, app)['access_token'] == 'new-access'
