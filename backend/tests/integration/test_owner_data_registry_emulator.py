"""Account data outside users/{uid}: the declared list drives erase and verify, on the Firestore emulator.

Run: firebase emulators:exec --only firestore --project demo-omi \
  "pytest tests/integration/test_owner_data_registry_emulator.py"
"""

import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import owner_data_registry as registry

pytestmark = pytest.mark.integration


def _delete_collection(collection, client):
    for document in collection.list_documents():
        for child in document.collections():
            _delete_collection(child, client)
        document.delete()


def _seed(client, uid):
    refs = []
    for collection, field in registry.owner_stores():
        if field is None:
            document = client.collection(collection).document(uid)
            document.set({'kept': True})
            nested = document.collection('nested').document('row')
            nested.set({'kept': True})
            refs += [document, nested]
        else:
            document = client.collection(collection).document(f'{uid}-row')
            document.set({field: uid})
            refs.append(document)
    return refs


def test_every_declared_store_is_erased_and_verified_without_touching_another_owner():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    client = firestore.Client(project=f'demo-owner-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    declared = {collection for collection, _ in registry.owner_stores()}
    assert {'testers', 'dream_users', 'analytics', 'import_jobs', 'x_connector_users'} <= declared
    uid, other = f'gone-{uuid4().hex[:8]}', f'stays-{uuid4().hex[:8]}'
    _seed(client, uid)
    kept = _seed(client, other)

    assert set(registry.remaining_owner_records(uid, client)) == declared
    registry.erase_owner_records(uid, client, _delete_collection)
    registry.erase_owner_records(uid, client, _delete_collection)  # idempotent

    assert registry.remaining_owner_records(uid, client) == []
    assert all(reference.get().exists for reference in kept)
