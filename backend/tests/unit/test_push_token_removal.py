"""An account can take back the push token of one of its devices."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.notifications as notification_db
from routers import notifications as notification_routes
from testing.e2e.fakes.firestore import setup_fake_firestore, teardown_fake_firestore


@pytest.fixture
def store(monkeypatch):
    client = setup_fake_firestore()
    monkeypatch.setattr(notification_db, 'get_firestore_client', lambda: client)
    # The schedule write is a separate transaction with its own tests.
    monkeypatch.setattr(notification_db, '_update_summary_schedule', lambda *args, **kwargs: True)
    yield client
    teardown_fake_firestore()


def _save(uid, token, device='ios_one'):
    assert notification_db.save_token(uid, {'device_key': device, 'fcm_token': token, 'time_zone': 'Asia/Kolkata'})


def _tokens(store, uid):
    return sorted(
        doc.to_dict()['token'] for doc in store.collection('users').document(uid).collection('fcm_tokens').stream()
    )


def test_a_token_taken_over_by_another_account_leaves_the_earlier_one(store, monkeypatch):
    monkeypatch.setattr(notification_db, 'db', store)
    _save('uid-a', 'one-phone')
    _save('uid-a', 'tablet', device='ios_two')
    store.collection('users').document('uid-c').set({'fcm_token': 'one-phone'})

    _save('uid-b', 'one-phone')

    assert notification_db.get_all_tokens('uid-a') == ['tablet']
    assert notification_db.get_all_tokens('uid-b') == ['one-phone']
    assert notification_db.get_all_tokens('uid-c') == []


def test_one_token_under_two_device_keys_is_sent_once_and_saving_new_key_replaces_old(store, monkeypatch):
    monkeypatch.setattr(notification_db, 'db', store)
    tokens = store.collection('users').document('uid-a').collection('fcm_tokens')
    for device in ('ios_default', 'ios_dup'):
        tokens.document(device).set({'token': 'T'})

    assert notification_db.get_all_tokens('uid-a') == ['T']

    _save('uid-a', 'T', device='ios_abc')

    assert [doc.id for doc in tokens.stream()] == ['ios_abc']


def test_repeat_save_with_unchanged_token_skips_global_scans(store, monkeypatch):
    _save('uid-a', 'same-token', device='ios_one')

    def _fail_global_scan(*args, **kwargs):
        pytest.fail('global scan should not run when token is unchanged')

    monkeypatch.setattr(store, 'collection_group', _fail_global_scan)
    real_collection = store.collection

    def _guarded_collection(name):
        col = real_collection(name)
        if name == 'users':
            monkeypatch.setattr(col, 'where', _fail_global_scan)
        return col

    monkeypatch.setattr(store, 'collection', _guarded_collection)

    _save('uid-a', 'same-token', device='ios_one')
    assert _tokens(store, 'uid-a') == ['same-token']


def test_cross_account_cleanup_error_is_fail_soft_and_retries_on_next_save(store, monkeypatch):
    monkeypatch.setattr(notification_db, 'db', store)
    _save('uid-old', 'shared-token', device='ios_one')

    real_collection_group = store.collection_group
    monkeypatch.setattr(store, 'collection_group', lambda _name: (_ for _ in ()).throw(RuntimeError('transient')))

    # First save fails cleanup transiently -> fail-soft (succeeds), keeps token on uid-new.
    _save('uid-new', 'shared-token', device='ios_one')
    assert _tokens(store, 'uid-new') == ['shared-token']
    assert _tokens(store, 'uid-old') == ['shared-token']

    # Once Firestore recovers, a repeat save with the SAME token retries cleanup and removes uid-old.
    monkeypatch.setattr(store, 'collection_group', real_collection_group)
    _save('uid-new', 'shared-token', device='ios_one')
    assert _tokens(store, 'uid-new') == ['shared-token']
    assert _tokens(store, 'uid-old') == []


def test_cross_account_takeover_respects_account_deletion_write_fence(store, monkeypatch):
    monkeypatch.setattr(notification_db, 'db', store)
    _save('uid-deleting', 'shared-token', device='ios_old')
    store.collection('account_deletions').document('uid-deleting').set({'wipe_status': 'queued'})

    _save('uid-active', 'shared-token', device='ios_new')

    # Active account saves its token; deleting account's doc is protected by the write fence.
    assert _tokens(store, 'uid-active') == ['shared-token']
    assert _tokens(store, 'uid-deleting') == ['shared-token']


def test_delete_route_forgets_only_the_named_token_of_the_caller(store):
    app = FastAPI()
    app.include_router(notification_routes.router)
    app.dependency_overrides[notification_routes.auth.get_current_user_uid] = lambda: 'uid-a'
    _save('uid-a', 'this-browser')
    _save('uid-a', 'phone', device='ios_two')
    _save('uid-b', 'theirs')
    store.collection('users').document('uid-a').set({'fcm_token': 'this-browser', 'language': 'en'}, merge=True)

    with TestClient(app) as client:
        for _ in range(2):
            response = client.request('DELETE', '/v1/users/fcm-token', json={'fcm_token': 'this-browser'})
            assert response.status_code == 200, response.text
        client.request('DELETE', '/v1/users/fcm-token', json={'fcm_token': 'theirs'})

    assert _tokens(store, 'uid-a') == ['phone']
    assert _tokens(store, 'uid-b') == ['theirs']
    account = store.collection('users').document('uid-a').get().to_dict()
    assert 'fcm_token' not in account and account['language'] == 'en'
