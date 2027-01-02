"""Loopback Firestore emulator tests for the overdue scan and the T+0 / T+7 post-deletion checks."""

from datetime import datetime, timedelta, timezone
import os
import uuid

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import account_deletion_analytics as analytics_db
from database import account_deletion_grace as grace_db
from database import account_deletion_ledger as ledger_db
from database import account_deletion_recheck as recheck_db
from database import account_deletion_transitions as transitions
from database import legal_holds
from database import users as users_db
from database._client import delete_collection_recursive
from database.home_feed_writer import suppress_during_account_erasure
from database.llm_gateway_accounting import user_day_uid_hash
from database.user_data_deletion import purge_keyed_notes_attempts
from services.users import account_analytics_erasure as erasure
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


def test_only_a_deletion_that_first_completes_now_is_due_for_the_analytics_erase(client):
    markers = client.collection('account_deletions')
    accepted = {'wipe_status': 'running', 'wipe_intent_at': NOW}

    def complete(uid):
        transitions.mark_wipe_completed(client.transaction(), markers.document(uid), operation_id=uuid.uuid4().hex)

    # Two deletions that had finished before this shipped and are wiped again, one per way to get there.
    for uid in ('rechecked', 'late-vm'):
        markers.document(uid).set(accepted | {'wipe_status': 'completed', 'wipe_completed_at': NOW})
    assert transitions._reopen_wipe_txn(
        client.transaction(), markers.document('rechecked'), {'clean': False}, operation_id='reopen'
    )
    assert transitions.record_late_agent_vm_cleanup(
        client.transaction(), markers.document('late-vm'), 'vm', 'zone', operation_id='late'
    )
    markers.document('late-vm').update({'late_agent_vm_cleanup': firestore.DELETE_FIELD})
    for uid in ('first', 'second'):
        markers.document(uid).set(accepted)
    for uid in ('rechecked', 'late-vm', 'first', 'second'):
        complete(uid)
        assert markers.document(uid).get().to_dict()['wipe_status'] == 'completed'

    def due(now=None, **kwargs):
        now = now or datetime.now(timezone.utc) + analytics_db.ANALYTICS_ERASE_FIRST_AFTER
        return analytics_db.list_due_analytics_erases(10, firestore_client=client, now=now, **kwargs)

    assert due(now=datetime.now(timezone.utc)) == [], 'a day passes before the first request'
    first, second = due()
    assert (first['uid'], second['uid']) == ('first', 'second')
    assert [row['uid'] for row in due(after=first['analytics_erase_due_at'])] == ['second']

    assert analytics_db.record_analytics_erase(first, 0, firestore_client=client) is False
    analytics_db.stop_analytics_erase(second, firestore_client=client)
    assert due() == []
    assert 'analytics_erase_due_at' not in markers.document('second').get().to_dict()

    a_week_later = datetime.now(timezone.utc) + analytics_db.ANALYTICS_ERASE_REPEAT_AFTER
    [again] = due(now=a_week_later)
    # The first copy of the row is out of date and must not move the schedule.
    analytics_db.stop_analytics_erase(first, firestore_client=client)
    assert due(now=a_week_later) == [again]
    the_end = again['wipe_completed_at'] + analytics_db.ANALYTICS_ERASE_WATCH_PERIOD
    assert analytics_db.record_analytics_erase(again, 0, firestore_client=client, now=the_end) is True
    assert due(now=the_end + timedelta(days=365)) == []


def test_a_hold_placed_during_the_wait_stops_the_analytics_erase(client, monkeypatch):
    marker = client.collection('account_deletions').document('waiting')
    marker.set({'wipe_status': 'running', 'wipe_intent_at': NOW})
    transitions.mark_wipe_completed(client.transaction(), marker, operation_id=uuid.uuid4().hex)
    sent = []
    monkeypatch.setenv('POSTHOG_PERSON_ERASE_API_KEY', 'test')
    monkeypatch.setattr('database._client.get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(erasure, '_open_for', lambda _uid: True)
    monkeypatch.setattr(erasure, 'sign_in_exists', lambda _uid: False)
    monkeypatch.setattr(erasure, '_other_accounts', lambda _uid: set())
    monkeypatch.setattr(erasure, '_request_erase', lambda uid: sent.append(uid) or 1)

    def a_day_later():
        """What the job finds once the wait is over."""
        due = datetime.now(timezone.utc) - timedelta(seconds=1)
        marker.update({'analytics_erase_due_at': due})
        erasure._SCAN.reset()
        assert erasure.reconcile_account_analytics_erases() == {'handled': 1, 'failed': 0}
        return marker.get().to_dict()

    legal_holds.place_legal_hold('waiting', issuer='admin')
    held = a_day_later()
    assert sent == [] and held['analytics_erase_requests'] == 0
    assert held['analytics_erase_due_at'] > datetime.now(timezone.utc) + timedelta(hours=23)

    legal_holds.place_legal_hold('waiting', issuer='admin', active=False)
    assert a_day_later()['analytics_erase_requests'] == 1 and sent == ['waiting']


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


def test_a_week_later_clean_and_leftover_accounts_are_told_apart(client, monkeypatch):
    # A restored sign-in prevents a second wipe while the leftover is recorded.
    looked_up = []
    monkeypatch.setattr(recheck.firebase_auth, 'get_user', lambda uid: looked_up.append(uid) or object())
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
    assert looked_up == ['leftover']
    assert rows['clean']['post_delete_t7_status'] == 'clean'
    assert rows['leftover']['post_delete_t7_status'] == 'residual_found'
    assert rows['leftover']['post_delete_t7_check']['firestore_subcollections'] == ['conversations']
    assert rows['later']['post_delete_t7_status'] == 'pending'
    assert recheck.run_due_t7_checks(firestore_client=client, now=NOW)['clean'] == 0


def test_auth_outage_leaves_the_detected_residual_pending(client, monkeypatch):
    looked_up = []

    def unavailable(uid):
        looked_up.append(uid)
        raise ConnectionError('synthetic Auth outage')

    monkeypatch.setattr(recheck.firebase_auth, 'get_user', unavailable)
    marker = client.document('account_deletions/pending')
    marker.set({'wipe_status': 'completed'})
    recheck.run_t0_check('pending', firestore_client=client, now=NOW - timedelta(days=8))
    leftover = client.document('users/pending/conversations/c1/photos/p1')
    leftover.set({'x': 1})

    summary = recheck.run_due_t7_checks(firestore_client=client, now=NOW)
    row = marker.get().to_dict()
    assert looked_up == ['pending']
    assert summary['clean'] == 0
    assert row['wipe_status'] == 'completed'
    assert row['post_delete_t7_status'] == 'pending'
    assert row['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_SKIP_DELAY
    assert leftover.get().exists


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


def test_new_wipe_pages_and_t7_rewipe_restart_from_the_head(client, monkeypatch):
    uid = 'synthetic-ledger'
    marker = client.document(f'account_deletions/{uid}')
    users_db._mark_user_deletion_wipe_intent_txn(client.transaction(), marker, 'job')
    assert marker.get().get('gateway_ledger_wipe_job_id') == 'job'
    monkeypatch.setattr(ledger_db, '_PAGE_SIZE', 2)
    monkeypatch.setattr(recheck, 'sign_in_exists', lambda owner: False)
    monkeypatch.setattr(transitions, 'account_deletion_firestore_client', lambda: client)
    monkeypatch.setattr(transitions, 'push_owner_privacy', lambda *_: None)
    monkeypatch.setenv('LLM_GATEWAY_ATTEMPTS_TTL', 'off')
    attempts = client.collection('llm_gateway_attempts')
    stamped = {'user_uid': uid, 'ledger_expires_at': datetime.now(timezone.utc) + timedelta(days=30)}
    attempts.document('notes_v2_claim').set({**stamped, 'keyed_notes_owner': uid})
    attempts.document('b').set({**stamped, 'idempotency_scope': 'keyed-v1'})
    for key in ('a', 'e'):
        attempts.document(key).set(stamped)
    for key in ('c', 'd', 'f'):
        attempts.document(key).set({'user_uid': uid})
    days = client.collection('llm_gateway_user_days')
    owner = user_day_uid_hash(uid)
    for day in ('01', '02', '03'):
        days.document(f'2026-01-{day}_{owner}').set({'uid_hash': owner})
    peer = user_day_uid_hash('synthetic-peer')
    other = days.document(f'2026-01-03_{peer}')
    other.set({'uid_hash': peer, 'attempts': 7})

    def wipe(operation):
        gate = dict(kind='account_deletion', token=f'account-deletion:{uid}', firestore_client=client)
        legal_holds.acquire_destructive_operation(uid, **gate)
        marker.update({'wipe_status': 'running', 'wipe_auth_deleted_at': NOW})
        purge_keyed_notes_attempts(uid, client)
        proof = ledger_db.purge_gateway_ledger(
            uid, before_page=lambda: None, expected_job_id='job', claim=None, firestore_client=client
        )
        assert transitions.mark_wipe_completed(client.transaction(), marker, operation_id=operation, ledger_wipe=proof)
        legal_holds.finish_destructive_operation(uid, outcome='completed', **gate)
        assert {doc.id for doc in attempts.stream()} == {'a', 'b', 'e'}
        assert attempts.document('b').get().get('idempotency_scope') == 'keyed-v1'
        assert {doc.id: doc.to_dict() for doc in days.stream()} == {other.id: {'uid_hash': peer, 'attempts': 7}}
        return marker.get().get('post_delete_t7_due_at')

    due = wipe('first')
    attempts.document('0-late').set({'user_uid': uid})
    assert recheck.run_due_t7_checks(firestore_client=client, now=due)['residual_found'] == 1
    assert marker.get().get('post_delete_rewiped') is True
    assert marker.get().get('wipe_status') == 'failed'
    due = wipe('second')
    assert recheck.run_due_t7_checks(firestore_client=client, now=due)['retained_ttl_off'] == 1
    assert marker.get().get('post_delete_t7_check.clean') is False


def test_ledger_checkpoint_after_deleted_page_end_and_t7_reopen_are_fenced(client, monkeypatch):
    uid = 'resume-owner'
    marker = client.document(f'account_deletions/{uid}')
    users_db._mark_user_deletion_wipe_intent_txn(client.transaction(), marker, 'job')
    monkeypatch.setattr(ledger_db, '_PAGE_SIZE', 2)
    monkeypatch.setattr(ledger_db, '_MAX_PAGES', 1)
    monkeypatch.setattr(recheck, 'sign_in_exists', lambda owner: False)
    monkeypatch.setattr(transitions, 'account_deletion_firestore_client', lambda: client)
    monkeypatch.setattr(transitions, 'push_owner_privacy', lambda *_: None)
    attempts = client.collection('llm_gateway_attempts')
    now = datetime.now(timezone.utc)
    for key in ('a', 'c', 'd'):
        attempts.document(key).set({'user_uid': uid, 'ledger_expires_at': now + timedelta(days=30)})
    attempts.document('b').set({'user_uid': uid})
    gate = dict(kind='account_deletion', token=f'account-deletion:{uid}', firestore_client=client)
    legal_holds.acquire_destructive_operation(uid, **gate)
    marker.update({'wipe_status': 'running', 'wipe_auth_deleted_at': now})

    def scan():
        return ledger_db.purge_gateway_ledger(
            uid, before_page=lambda: None, expected_job_id='job', claim=None, firestore_client=client
        )

    with pytest.raises(ledger_db.LedgerBudgetReached):
        scan()
    assert not attempts.document('b').get().exists
    assert marker.get().get('gateway_ledger_wipe_cursor.after') == 'b'
    assert not transitions.mark_wipe_completed(client.transaction(), marker, operation_id='premature')
    proof = scan()
    assert transitions.mark_wipe_completed(client.transaction(), marker, operation_id='finished', ledger_wipe=proof)
    legal_holds.finish_destructive_operation(uid, outcome='completed', **gate)
    completed = marker.get().to_dict()
    assert 'gateway_ledger_wipe_cursor' not in completed
    attempts.document('z').set({'user_uid': uid})
    assert recheck.run_due_t7_checks(firestore_client=client, now=completed['post_delete_t7_due_at'])['pending'] == 1
    pending = marker.get().to_dict()
    assert pending['post_delete_t7_ledger_cursor']['after'] == 'c'
    assert pending['post_delete_t7_attempts'] == 0 and 'post_delete_t7_check' not in pending
    expected = ('job', completed['wipe_completed_at'])
    for progress in (None, {'after': 'a', 'earliest_expiry': now}):
        assert (
            recheck_db.record_t7_recheck(
                uid, {'clean': True}, firestore_client=client, expected_ledger_wipe=expected, ledger_progress=progress
            )
            == 'skipped'
        )
    assert not transitions._reopen_wipe_txn(
        client.transaction(), marker, {'residual': True}, operation_id='stale', expected_ledger_wipe=expected
    )
    assert marker.get().to_dict() == pending
    assert (
        recheck.run_due_t7_checks(firestore_client=client, now=pending['post_delete_t7_due_at'])['residual_found'] == 1
    )
    reopened = marker.get().to_dict()
    assert reopened['wipe_status'] == 'failed' and reopened['post_delete_rewiped']
    assert 'gateway_ledger_wipe_cursor' not in reopened and 'post_delete_t7_ledger_cursor' not in reopened


@pytest.mark.parametrize('error', ['Stripe timeout', 'resource_missing'])
def test_billing_retry_keeps_the_same_ledger_wipe_and_t7_check(client, monkeypatch, error):
    uid = 'billing-retry'
    marker = client.document(f'account_deletions/{uid}')
    users_db._mark_user_deletion_wipe_intent_txn(client.transaction(), marker, 'job')
    cursor = {'job_id': 'job', 'field': 'user_uid', 'after': 'z'}
    marker.update(
        {'wipe_status': 'running', 'gateway_ledger_wipe_cursor': cursor, 'post_delete_t7_ledger_cursor': cursor}
    )
    day = client.document('llm_gateway_user_days/day')
    day.set({'uid_hash': user_day_uid_hash(uid)})
    unstamped = client.document('llm_gateway_attempts/a')
    unstamped.set({'user_uid': uid})
    stamped = client.document('llm_gateway_attempts/b')
    stamped.set({'user_uid': uid, 'ledger_expires_at': datetime.now(timezone.utc) + timedelta(days=30)})
    monkeypatch.setenv('LLM_GATEWAY_ATTEMPTS_TTL', 'on')

    assert users_db._mark_user_deletion_billing_failed_txn(
        client.transaction(), marker, uid, None, error, operation_id='billing'
    )
    failed = marker.get().to_dict()
    assert failed['wipe_status'] == 'billing_failed'
    assert 'gateway_ledger_wipe_cursor' not in failed and 'post_delete_t7_ledger_cursor' not in failed
    assert day.get().exists and unstamped.get().exists

    # Only an already-gone subscription can be re-enqueued by the reconciler.
    stale = users_db.DELETION_WIPE_RUNNING_STALE_AFTER
    if error == 'resource_missing':
        assert (
            users_db._claim_deletion_wipe_txn(
                client.transaction(), marker, timedelta(minutes=10), stale, operation_id='reconcile'
            )
            == uid
        )
    assert (
        users_db._claim_deletion_wipe_task_txn(
            client.transaction(), marker, stale, operation_id='retry', expected_job_id='job'
        )
        == 'claimed'
    )
    gate = dict(kind='account_deletion', token=f'account-deletion:{uid}', firestore_client=client)
    legal_holds.acquire_destructive_operation(uid, **gate)
    users_db.mark_wipe_running(client.transaction(), marker, 'job', 'retry-claim', 'running')
    marker.update({'wipe_auth_deleted_at': datetime.now(timezone.utc)})
    proof = ledger_db.purge_gateway_ledger(
        uid, before_page=lambda: None, expected_job_id='job', claim='retry-claim', firestore_client=client
    )
    assert transitions.mark_wipe_completed(client.transaction(), marker, operation_id='complete', ledger_wipe=proof)
    legal_holds.finish_destructive_operation(uid, outcome='completed', **gate)
    assert not day.get().exists and not unstamped.get().exists and stamped.get().exists
    completed = marker.get().to_dict()
    assert completed['gateway_ledger_wipe_job_id'] == completed['wipe_job_id'] == 'job'
    result = recheck.run_due_t7_checks(firestore_client=client, now=completed['post_delete_t7_due_at'])
    assert result['retained_expiring'] == 1 and result['clean'] == 0


@pytest.mark.parametrize('operation', ['restore', 'cancel', 'immediate', 'grace'])
def test_ledger_generation_resets_on_exit_and_new_intent(client, monkeypatch, operation):
    uid = 'reset-owner'
    marker = client.document(f'account_deletions/{uid}')
    due = datetime.now(timezone.utc) + timedelta(days=7)
    marker.set(
        {
            'wipe_status': 'cancelled' if operation in ('immediate', 'grace') else 'pending_deletion',
            'wipe_job_id': 'old',
            'gateway_ledger_wipe_job_id': 'old',
            'gateway_ledger_wipe_cursor': {'job_id': 'old'},
            'post_delete_t7_ledger_cursor': {'job_id': 'old'},
            'grace_actions_complete': True,
            'wipe_due_at': due,
        }
    )
    if operation == 'restore':
        assert grace_db._restore_user_deletion_txn(client.transaction(), marker, operation_id='restore') == 'restored'
    elif operation == 'cancel':
        monkeypatch.setattr(users_db, 'account_deletion_firestore_client', lambda: client)
        users_db.cancel_user_deletion_wipe(uid)
    elif operation == 'immediate':
        users_db._mark_user_deletion_wipe_intent_txn(client.transaction(), marker, 'new')
    else:
        grace_db._mark_user_deletion_grace_intent_txn(client.transaction(), marker, 'new', due)
    stored = marker.get().to_dict()
    assert 'gateway_ledger_wipe_cursor' not in stored and 'post_delete_t7_ledger_cursor' not in stored
    if operation in ('immediate', 'grace'):
        assert stored['gateway_ledger_wipe_job_id'] == stored['wipe_job_id'] == 'new'
    else:
        assert 'gateway_ledger_wipe_job_id' not in stored
