"""Transactional account-deletion fences for user-doc writes on loopback Firestore.

Verifies against the real Firestore emulator that neither the release-channel route
nor default-subscription provisioning recreates users/{uid} once a blocking
account_deletions/{uid} marker exists, while active and restored accounts continue
to merge their fields cleanly without clobbering sibling fields.
"""

import os
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import users as users_db
from routers import dream_cohort

pytestmark = pytest.mark.integration


@pytest.fixture
def emulator_client():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    return firestore.Client(project='demo-user-doc-deletion-fence', credentials=AnonymousCredentials())


def _dream_client(monkeypatch, db, uid: str) -> TestClient:
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'true')
    monkeypatch.setattr(dream_cohort, 'get_firestore_client', lambda: db)
    app = FastAPI()
    app.include_router(dream_cohort.router)
    app.dependency_overrides[dream_cohort.auth.get_current_user_uid] = lambda: uid
    return TestClient(app)


@pytest.mark.parametrize('marker', [{'wipe_status': 'running'}, {'wipe_status': 'completed'}, {}])
def test_release_channel_fenced_against_account_deletion_on_emulator(emulator_client, monkeypatch, marker):
    uid = f'dream-del-{uuid.uuid4().hex}'
    emulator_client.collection('account_deletions').document(uid).set(marker)
    client = _dream_client(monkeypatch, emulator_client, uid)

    response = client.put('/v1/users/release-channel', json={'release_channel': 'app_store', 'app_build': 1700})

    assert response.status_code == 403
    assert not emulator_client.collection('users').document(uid).get().exists


def test_release_channel_merges_without_clobbering_on_emulator(emulator_client, monkeypatch):
    uid = f'dream-ok-{uuid.uuid4().hex}'
    emulator_client.collection('account_deletions').document(uid).set({'wipe_status': 'cancelled'})
    emulator_client.collection('users').document(uid).set({'language': 'en'})
    client = _dream_client(monkeypatch, emulator_client, uid)

    response = client.put('/v1/users/release-channel', json={'release_channel': 'testflight', 'app_build': 1701})

    assert response.status_code == 204
    assert emulator_client.collection('users').document(uid).get().to_dict() == {
        'language': 'en',
        'dream_release_channel': 'testflight',
        'dream_app_build': 1701,
    }


@pytest.mark.parametrize('marker', [{'wipe_status': 'running'}, {'wipe_status': 'completed'}, {}])
def test_default_subscription_read_fenced_against_account_deletion_on_emulator(emulator_client, marker):
    uid = f'sub-del-{uuid.uuid4().hex}'
    emulator_client.collection('account_deletions').document(uid).set(marker)

    sub = users_db._s4_get_user_subscription_uncached(uid, firestore_client=emulator_client)

    assert sub.plan.value == 'basic'
    assert not emulator_client.collection('users').document(uid).get().exists


def test_default_subscription_read_provisions_and_preserves_fields_on_emulator(emulator_client):
    uid = f'sub-ok-{uuid.uuid4().hex}'
    emulator_client.collection('account_deletions').document(uid).set({'wipe_status': 'cancelled'})
    emulator_client.collection('users').document(uid).set({'language': 'fr'})

    sub = users_db._s4_get_user_subscription_uncached(uid, firestore_client=emulator_client)

    assert sub.plan.value == 'basic'
    stored = emulator_client.collection('users').document(uid).get().to_dict()
    assert stored is not None
    assert stored['language'] == 'fr'
    assert stored['subscription']['plan'] == 'basic'
