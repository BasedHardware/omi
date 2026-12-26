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
