"""Default subscription provisioning respects account deletion on loopback Firestore."""

import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import users as users_db

pytestmark = pytest.mark.integration


@pytest.fixture
def emulator_client():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    return firestore.Client(project='demo-user-doc-deletion-fence', credentials=AnonymousCredentials())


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
