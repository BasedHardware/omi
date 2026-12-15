"""Missing-target placement's tombstone read on real loopback Firestore: a deletion of unknown time is seen.

The unit fake never matches a null equality, so the empty ``created_at`` case is proven here.
"""

from datetime import datetime, timedelta, timezone
import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import missing_target_placement_reads as reads
from utils.batch_pipeline import missing_target_placement_guard as guard

pytestmark = pytest.mark.integration

CAPTURE = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def owner():
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    client = firestore.Client(project='demo-missing-target-placement', credentials=AnonymousCredentials())
    uid = f'owner-{uuid.uuid4().hex}'
    return client, uid, client.collection('users').document(uid).collection('deleted_conversations')


def _window(client, uid):
    return reads.tombstones_created_between(client, uid, CAPTURE - timedelta(hours=12), CAPTURE + timedelta(hours=12))


def test_a_tombstone_with_an_empty_created_at_is_a_deletion_near_every_piece(owner):
    client, uid, tombstones = owner
    tombstones.document('far').set({'conversation_id': 'far', 'created_at': CAPTURE - timedelta(days=30)})
    assert _window(client, uid) == []
    tombstones.document('unknown').set({'conversation_id': 'unknown', 'created_at': None, 'deleted_at': CAPTURE})
    found = _window(client, uid)
    assert found == [{'created_at': None}]
    assert guard._deletion_near(found[0], CAPTURE, CAPTURE + timedelta(seconds=10))


def test_dated_tombstones_in_the_window_are_read_and_bounded(owner):
    client, uid, tombstones = owner
    tombstones.document('near').set({'conversation_id': 'near', 'created_at': CAPTURE + timedelta(hours=1)})
    assert [row['created_at'] for row in _window(client, uid)] == [CAPTURE + timedelta(hours=1)]
    for n in range(reads.TOMBSTONE_PAGE):
        tombstones.document(f'n{n}').set({'conversation_id': f'n{n}', 'created_at': CAPTURE + timedelta(minutes=n)})
    assert _window(client, uid) is None  # a full page is itself deletions nearby
