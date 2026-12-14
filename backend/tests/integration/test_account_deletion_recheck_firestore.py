"""Loopback Firestore emulator tests for the overdue scan and the T+0 / T+7 post-deletion checks."""

from datetime import datetime, timedelta, timezone
import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import account_deletion_recheck as recheck_db
from services.users import account_deletion_recheck as recheck

pytestmark = pytest.mark.integration
NOW = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')  # storage and vectors are off; Firestore is real
    return firestore.Client(project=f'demo-deletion-{uuid.uuid4().hex[:12]}', credentials=AnonymousCredentials())


def test_overdue_scan_reads_unfinished_deletions_only(client):
    markers = client.collection('account_deletions')
    markers.document('old').set({'wipe_status': 'failed', 'wipe_intent_at': NOW - timedelta(days=21)})
    markers.document('new').set({'wipe_status': 'pending', 'wipe_intent_at': NOW - timedelta(days=2)})
    markers.document('done').set({'wipe_status': 'completed', 'wipe_intent_at': NOW - timedelta(days=99)})

    found = recheck_db.scan_overdue_deletions(firestore_client=client, now=NOW)
    assert (found.active, found.blocked, found.undated) == (1, 0, 0)


def test_a_week_later_clean_and_leftover_accounts_are_told_apart(client):
    for uid in ('clean', 'leftover', 'later'):
        client.collection('account_deletions').document(uid).set({'wipe_status': 'completed'})
    for uid in ('clean', 'leftover'):
        recheck.run_t0_check(uid, firestore_client=client, now=NOW - timedelta(days=8))
    recheck.run_t0_check('later', firestore_client=client, now=NOW)
    # The parent row is gone; only a nested row is left.
    client.document('users/leftover/conversations/c1/photos/p1').set({'x': 1})

    assert recheck.run_due_t7_checks(firestore_client=client, now=NOW) == {
        'clean': 1,
        'residual_found': 1,
        'probe_error': 0,
        'pending': 0,
        'skipped': 0,
        'missing': 0,
    }
    rows = {doc.id: doc.to_dict() for doc in client.collection('account_deletions').stream()}
    assert rows['clean']['post_delete_t7_status'] == 'clean'
    assert rows['leftover']['post_delete_t7_status'] == 'residual_found'
    assert rows['leftover']['post_delete_t7_check']['firestore_subcollections'] == ['conversations']
    assert rows['later']['post_delete_t7_status'] == 'pending'
    assert recheck.run_due_t7_checks(firestore_client=client, now=NOW)['clean'] == 0
