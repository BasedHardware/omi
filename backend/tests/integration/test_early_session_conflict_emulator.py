"""The early session-mismatch snapshot against a real Firestore emulator.

The unit matrix proves the answers over a fake. This proves what the fake cannot: that the point reads and the
receipt disjunction run inside one budgeted read-only transaction, and that it finds exactly the deciding rows.
Run with a loopback emulator: ``FIRESTORE_EMULATOR_HOST=127.0.0.1:<port> pytest <this file>``.
"""

# pyright: reportPrivateUsage=false

import os
from urllib.parse import urlsplit
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from config.go_routing import Decision
from config.record_audio import record_identity
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import early_session_conflict as early
from utils.sync.stage import collection_name

pytestmark = pytest.mark.integration

UID, CID, SESSION, DEVICE = 'synthetic-owner', 'later', 'session', 'device'
RECORD, _ = record_identity(UID, CID)


@pytest.fixture
def world(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a dedicated loopback Firestore emulator')
    assert urlsplit(f'http://{host}').hostname in {'127.0.0.1', 'localhost', '::1'}
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(
        early, 'go_decision', lambda uid, engine: Decision.CONTINUE_IN_GO if engine == 'go' else Decision.PYTHON
    )
    db = firestore.Client(project=f'demo-early-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    store = FirestoreStore('batch_pipeline_dev', firestore_client=db)
    user = db.collection('users').document(UID)
    user.set({'private_cloud_sync_enabled': True, 'data_protection_level': 'standard'})
    user.collection('conversations').document(CID).set(
        {
            'record_lane_owner': 'batch_live_v1',
            'client_device_id': DEVICE,
            'private_cloud_sync_enabled': True,
            'source': 'omi',
        }
    )
    user.collection('recording_sessions').document(SESSION).set(
        {'uid': UID, 'recording_session_id': SESSION, 'conversation_id': 'first'}
    )
    db.collection('batch_pipeline_dev_owners').document(privacy_owner_key(UID)).set(
        {'batch_engine': 'go', 'batch_engine_epoch': 3, 'go_batch_external': True}
    )
    yield user, lambda: store.run_read_only(
        lambda view: early._snapshot_verdict(view, UID, CID, SESSION, 'omi', DEVICE)
    )
    db.close()


@pytest.mark.parametrize(
    'row,reason',
    [
        (None, None),
        ({'engine': 'go', 'status': 'go_session_receipt'}, None),
        ({'engine': 'go', 'record_content_id': 'another-recording'}, None),
        ({'dispatch_protocol': 'batch_v1', 'record_content_id': RECORD}, None),
        ({'engine': 'go', 'record_content_id': RECORD}, 'receipt'),
        ({'status': 'owner_cancelled'}, 'receipt'),
        ({'status': 'committed', 'owner_cancel_requested_at': 1.0, 'record_content_id': RECORD}, 'receipt'),
    ],
    ids=[
        'no_rows',
        'ordinary_file',
        'another_recording',
        'python_alias',
        'go_receipt',
        'owner_cancelled',
        'owner_cancel_requested',
    ],
)
def test_the_snapshot_finds_only_receipts_that_change_the_answer(world, row, reason):
    user, verdict = world
    if row is not None:
        user.collection(collection_name('sync_content_ledger')).document('bytes').set(row)
    assert verdict() == (reason, True)


@pytest.mark.parametrize(
    'row,reason', [({'dispatch_protocol': 'batch_v1'}, None), ({'engine': 'go'}, 'receipt')], ids=['python', 'go']
)
def test_only_a_go_fence_on_this_recording_counts(world, row, reason):
    user, verdict = world
    user.collection(collection_name('sync_content_ledger')).document(RECORD).set(row)
    assert verdict() == (reason, True)


def test_a_matching_or_missing_binding(world):
    user, verdict = world
    binding = user.collection('recording_sessions').document(SESSION)
    binding.update({'conversation_id': CID})
    assert verdict() == ('binding', True)
    binding.delete()
    assert verdict() == (None, False)
