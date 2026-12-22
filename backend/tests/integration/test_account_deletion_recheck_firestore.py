"""Loopback Firestore emulator tests for the overdue scan and the T+0 / T+7 post-deletion checks."""

from datetime import datetime, timedelta, timezone
import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import account_deletion_recheck as recheck_db
from database import account_deletion_transitions as transitions
from database._client import delete_collection_recursive
from database.home_feed_writer import suppress_during_account_erasure
from services.users import account_deletion_recheck as recheck

pytestmark = pytest.mark.integration
NOW = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')  # storage and vectors are off; Firestore is real
    monkeypatch.setattr(recheck, '_sign_in_exists', lambda _uid: False)  # no live Firebase Auth
    return firestore.Client(project=f'demo-deletion-{uuid.uuid4().hex[:12]}', credentials=AnonymousCredentials())


def test_overdue_scan_reads_unfinished_deletions_only(client):
    markers = client.collection('account_deletions')
    markers.document('old').set({'wipe_status': 'failed', 'wipe_intent_at': NOW - timedelta(days=21)})
    markers.document('billing').set({'wipe_status': 'billing_failed', 'wipe_intent_at': NOW - timedelta(days=25)})
    markers.document('new').set({'wipe_status': 'pending', 'wipe_intent_at': NOW - timedelta(days=2)})
    markers.document('done').set({'wipe_status': 'completed', 'wipe_intent_at': NOW - timedelta(days=99)})

    found = recheck_db.scan_overdue_deletions(firestore_client=client, now=NOW)
    assert (found.active, found.blocked, found.billing_failed, found.undated) == (1, 0, 1, 0)


def test_mark_wipe_completed_atomically_arms_t7_and_clears_stale_checks(client):
    ref = client.collection('account_deletions').document('recompleted')
    ref.set(
        {
            'wipe_status': 'running',
            'post_delete_t0_check': {'clean': True},
            'post_delete_t7_check': {'clean': True},
            'post_delete_t7_status': 'clean',
            'post_delete_t7_attempts': 3,
        }
    )

    assert transitions.mark_wipe_completed(client.transaction(), ref, operation_id='complete-recheck-1') is True
    stored = ref.get().to_dict()
    assert stored['wipe_status'] == 'completed'
    assert stored['post_delete_t7_status'] == 'pending'
    assert stored['post_delete_t7_attempts'] == 0
    assert stored['post_delete_t7_due_at'] == stored['wipe_completed_at'] + recheck_db.POST_DELETE_RECHECK_DELAY
    assert 'post_delete_t0_check' not in stored
    assert 'post_delete_t7_check' not in stored


def test_deferred_t7_row_yields_to_newer_due_rows(client):
    markers = client.collection('account_deletions')
    markers.document('first').set(
        {
            'wipe_status': 'completed',
            'post_delete_t7_status': 'pending',
            'post_delete_t7_due_at': NOW - timedelta(minutes=10),
            'post_delete_t7_attempts': 0,
        }
    )
    markers.document('second').set(
        {
            'wipe_status': 'completed',
            'post_delete_t7_status': 'pending',
            'post_delete_t7_due_at': NOW - timedelta(minutes=5),
            'post_delete_t7_attempts': 0,
        }
    )

    assert [row['uid'] for row in recheck_db.list_due_t7_rechecks(limit=1, firestore_client=client, now=NOW)] == [
        'first'
    ]
    assert (
        recheck_db.defer_t7_recheck('first', retry_at=NOW + recheck_db.RECHECK_SKIP_DELAY, firestore_client=client)
        is True
    )
    assert [row['uid'] for row in recheck_db.list_due_t7_rechecks(limit=1, firestore_client=client, now=NOW)] == [
        'second'
    ]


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


def test_delete_collection_recursive_erases_phantom_parents_and_recheck_passes(client):
    uid = 'phantom-owner'
    client.collection('account_deletions').document(uid).set({'wipe_status': 'completed'})
    user_ref = client.collection('users').document(uid)

    # Missing/phantom parent docs: only nested subcollection rows exist, matching a historical
    # un-cascaded delete (e.g. goals/{id}/goal_history, goals/{id}/events, deep chains).
    client.document(f'users/{uid}/goals/deleted-goal/goal_history/2026-01-01').set({'value': 1})
    client.document(f'users/{uid}/goals/deleted-goal/goal_history/2026-01-02').set({'value': 2})
    client.document(f'users/{uid}/goals/deleted-goal/events/evt-1').set({'kind': 'progress'})
    client.document(f'users/{uid}/goals/live-goal').set({'title': 'live'})
    client.document(f'users/{uid}/goals/live-goal/goal_history/2026-01-03').set({'value': 3})
    client.document(f'users/{uid}/conversations/deleted-conv/photos/deleted-photo/thumbs/t1').set({'ok': True})

    # Pre-check sees both subcollections via list_documents even though parent docs are missing.
    before = recheck.verify_account_deletion(uid, firestore_client=client, now=NOW)
    assert before['clean'] is False
    assert before['firestore_subcollections'] == ['conversations', 'goals']

    @suppress_during_account_erasure
    def _erase_subcollections(_uid: str) -> None:
        for sub in user_ref.collections():
            delete_collection_recursive(sub, client=client, batch_size=2)

    _erase_subcollections(uid)

    # Verify zero surviving refs (existing or phantom) and clean T+0 / T+7 rechecks.
    assert list(user_ref.collections()) == []
    assert list(user_ref.collection('goals').list_documents()) == []
    assert list(user_ref.collection('conversations').list_documents()) == []

    recheck.run_t0_check(uid, firestore_client=client, now=NOW - timedelta(days=8))
    t0_row = client.collection('account_deletions').document(uid).get().to_dict()
    assert t0_row['post_delete_t0_check']['clean'] is True
    assert t0_row['post_delete_t0_check']['firestore_subcollections'] == []

    assert recheck.run_due_t7_checks(firestore_client=client, now=NOW) == {
        'clean': 1,
        'residual_found': 0,
        'probe_error': 0,
        'pending': 0,
        'skipped': 0,
        'missing': 0,
    }
    t7_row = client.collection('account_deletions').document(uid).get().to_dict()
    assert t7_row['post_delete_t7_status'] == 'clean'
    assert t7_row['post_delete_t7_check']['clean'] is True
    assert t7_row['post_delete_t7_check']['firestore_subcollections'] == []


def test_delete_collection_recursive_paginates_phantom_and_existing_docs_in_emulator(client):
    uid = 'phantom-pages'
    goals = client.collection('users').document(uid).collection('goals')
    # 7 documents across 4 pages (batch_size=2): mix of existing docs and phantom parents.
    for idx in range(1, 8):
        if idx % 2 == 1:
            goals.document(f'g{idx}').set({'n': idx})
        else:
            goals.document(f'g{idx}').collection('goal_history').document(f'day-{idx}').set({'n': idx})

    assert len(list(goals.list_documents())) == 7
    delete_collection_recursive(goals, client=client, batch_size=2)

    assert list(goals.list_documents()) == []
    for idx in range(1, 8):
        assert list(goals.document(f'g{idx}').collection('goal_history').list_documents()) == []

    # Exact multiple of batch_size (4 docs with batch_size=2) also drains cleanly.
    for idx in range(1, 5):
        goals.document(f'exact-{idx}').collection('goal_history').document(f'day-{idx}').set({'n': idx})
    assert len(list(goals.list_documents())) == 4
    delete_collection_recursive(goals, client=client, batch_size=2)
    assert list(goals.list_documents()) == []
