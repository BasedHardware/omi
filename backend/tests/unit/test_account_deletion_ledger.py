"""Synthetic gateway wipe pages, guarded deletes and read bounds."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from database import account_deletion_ledger as ledger
from database import account_deletion_transitions as transitions
from database import go_queue_erase, legal_holds
from services.users import account_deletion as worker
from tests.support.account_deletion_ledger import (
    ATTEMPTS,
    DAYS,
    HASH,
    MARKER,
    NOW,
    STAMP,
    UID,
    LedgerSnapshot,
    LedgerStore,
)


def test_walks_past_retained_and_deleted_page_ends_and_replays(monkeypatch):
    monkeypatch.setattr(ledger, '_PAGE_SIZE', 2)
    db = LedgerStore()
    keep = {
        (ATTEMPTS, '01'): {'user_uid': UID, **STAMP},
        (ATTEMPTS, '02'): {'user_uid': UID, 'keyed_protocol': 1, **STAMP},
        (ATTEMPTS, '05'): {'user_uid': UID, 'ledger_expires_at': NOW - timedelta(days=1)},
        (ATTEMPTS, 'other'): {'user_uid': 'other'},
        (ATTEMPTS, 'anonymous'): {},
        (DAYS, 'anonymous'): {'uid_hash': 'anonymous'},
        (DAYS, 'other'): {'uid_hash': '0123456789abcdef'},
    }
    db.rows.update(keep)
    for i, stamp in enumerate(
        [
            {},
            {'expires_at': NOW},
            {'ledger_expires_at': None},
            {'ledger_expires_at': NOW.isoformat()},
            {'ledger_expires_at': NOW.replace(tzinfo=None)},
            {'ledger_expires_at': 123},
        ],
        start=3,
    ):
        key = i if i < 5 else i + 1
        db.rows[ATTEMPTS, f'{key:02}'] = {'user_uid': UID, 'keyed_protocol': 1, **stamp}
    for i in range(5):
        db.rows[DAYS, f'day-{i}'] = {'uid_hash': HASH}
    assert db.probe() == ([f'/{DAYS}'], False)
    db.wipe()
    assert {k: v for k, v in db.rows.items() if k[0] in (ATTEMPTS, DAYS)} == keep
    assert db.probe() == ([], True)
    db.rows[ATTEMPTS, 'late'] = {'user_uid': UID}
    assert db.probe() == ([f'/{ATTEMPTS}'], False)
    db.wipe()
    db.wipe()
    assert (ATTEMPTS, 'late') not in db.rows
    assert db.probe() == ([], True)
    db.rows[ATTEMPTS, 'notes_v2_claim'] = {'keyed_notes_owner': UID, **STAMP}
    assert db.probe() == ([f'/{ATTEMPTS}'], False)


@pytest.mark.parametrize('probe', [False, True], ids=['wipe', 'recheck'])
@pytest.mark.parametrize('residual', [False, True], ids=['retained', 'last-row-residual'])
def test_100k_retained_read_cost_and_last_row_residual(probe, residual):
    db = LedgerStore()
    stamped = {'user_uid': UID, **STAMP}
    for i in range(100_000):
        db.rows[ATTEMPTS, f'{i:06}'] = stamped
    last = (ATTEMPTS, '099999')
    if residual:
        db.rows[last] = {'user_uid': UID}
    if probe:
        assert db.probe() == (([f'/{ATTEMPTS}'], False) if residual else ([], True))
    else:
        db.wipe()
        assert (last not in db.rows) == residual
    assert bool(db.transactions) == (residual and not probe)
    pages = [count for field, _, count in db.reads if field == 'user_uid']
    assert pages == [450] * 222 + [100]
    # Query reads only. Each empty equality probe has a one-read minimum.
    assert sum(max(1, count) for _, _, count in db.reads) == (100_002 if probe else 100_001)


def test_exact_cap_requires_empty_lookahead_overflow_never_succeeds(monkeypatch, caplog):
    monkeypatch.setattr(ledger, '_PAGE_SIZE', 2)
    monkeypatch.setattr(ledger, '_MAX_PAGES', 2)
    db = LedgerStore()
    for i in range(4):
        db.rows[ATTEMPTS, str(i)] = {'user_uid': UID, **STAMP}
    db.wipe()
    assert db.reads[-1] == ('user_uid', 1, 0)
    assert db.probe() == ([], True)
    db.rows[ATTEMPTS, '4'] = {'user_uid': UID}
    for scan in (db.wipe, db.probe):
        with pytest.raises(ledger.LedgerScanIncomplete):
            scan()
        assert db.reads[-1] == ('user_uid', 1, 1)
    assert 'reason=ledger_page_limit' in caplog.text and UID not in caplog.text
    with pytest.raises(ledger.LedgerScanIncomplete):
        db.probe(remaining=lambda: 0)


def test_pre_policy_wipe_and_rewipe_do_not_query_ledger():
    db = LedgerStore()
    del db.rows[MARKER]['gateway_ledger_wipe_job_id']
    db.wipe()
    db.rows[MARKER]['post_delete_rewiped'] = True
    db.wipe()
    assert not db.reads


@pytest.mark.parametrize('change', ['hold', 'job', 'claim', 'cancelled', 'lost_lease', 'restamped'])
def test_guard_changed_after_read_prevents_delete_and_retry_reclassifies(change):
    db = LedgerStore()
    db.rows[MARKER].update({go_queue_erase.ARMED_AT: NOW, go_queue_erase.CLAIM: 'claim'})
    key = (ATTEMPTS, 'a')
    db.rows[key] = {'user_uid': UID}

    def after_read():
        if change == 'hold':
            db.rows['legal_holds', UID] = {
                'issuer': 'admin',
                'active': True,
                'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            }
        elif change == 'lost_lease':
            raise RuntimeError('lost lease')
        elif change == 'restamped':
            db.rows[key].update(**STAMP, changed=True)
        else:
            field = {'job': 'wipe_job_id', 'claim': go_queue_erase.CLAIM, 'cancelled': 'wipe_status'}[change]
            db.rows[MARKER][field] = 'changed'

    with pytest.raises(legal_holds.LegalHoldActive if change == 'hold' else RuntimeError):
        db.wipe(before_page=after_read, claim='claim')
    assert key in db.rows
    if change == 'restamped':
        db.wipe(claim='claim')
        assert db.rows[key]['ledger_expires_at'] == STAMP['ledger_expires_at']


def test_worker_retries_beyond_115200_retained_attempts_only_after_index_and_keys_are_gone(monkeypatch, caplog):
    db = LedgerStore()
    stamped = {'user_uid': UID, **STAMP}
    for i in range(115_200):
        db.rows[ATTEMPTS, f'{i:06}'] = stamped
    tail = ATTEMPTS, '115200'
    db.rows[tail] = {'user_uid': UID}
    monkeypatch.setattr(ledger, 'account_deletion_firestore_client', lambda **_kw: db)
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')
    monkeypatch.setattr(worker, 'go_queue_erase_required', lambda: False)
    monkeypatch.setattr(worker.directory_routing, 'directory_configured', lambda: False)
    for name in (
        'acquire_destructive_operation',
        'finish_destructive_operation',
        'assert_destructive_gate_still_ours',
        'assert_account_deletion_permitted',
        '_cancel_subscription_for_account_deletion',
        'delete_agent_vm_for_account',
        'MessagingStore',
        'delete_account_credentials',
        'auth',
        'delete_user_caller_ids',
        'purge_owner_lake_content',
        'play_publisher',
        'purge_user_conversation_index',
        '_delete_memory_maintenance_registry',
        'destroy_owner_lake_keys',
        '_emit_deletion_telemetry',
        'account_deletion_recheck',
        'users_db',
    ):
        monkeypatch.setattr(worker, name, MagicMock())
    monkeypatch.setattr(worker, 'resolve_preserved_plugin_app_ids_for_account', lambda *_a, **_kw: frozenset())
    monkeypatch.setattr(worker, 'purge_derived_user_data', lambda *_a, **_kw: {})
    worker.users_db.delete_user_data.return_value = {'status': 'ok'}
    marker = db.rows[MARKER]
    worker.users_db.mark_user_deletion_wipe_running.side_effect = lambda uid: marker.update(wipe_status='running')
    worker.users_db.mark_user_deletion_wipe_failed.side_effect = lambda uid: marker.update(wipe_status='failed')
    worker.users_db.mark_user_deletion_wipe_completed.side_effect = lambda uid, **kw: transitions.mark_wipe_completed(
        db.transaction(), db.document(f'account_deletions/{uid}'), operation_id='completed', **kw
    )
    assert worker.background_wipe_user_data(UID) is False
    for step in (
        worker.purge_user_conversation_index,
        worker._delete_memory_maintenance_registry,
        worker.destroy_owner_lake_keys,
    ):
        step.assert_called_once_with(UID)
    worker.users_db.mark_user_deletion_wipe_completed.assert_not_called()
    assert marker['wipe_status'] == 'failed'
    assert marker['gateway_ledger_wipe_cursor'] == {'job_id': 'job', 'field': 'user_uid', 'after': '115199'}
    assert db.reads[-1] == ('user_uid', 1, 1) and tail in db.rows
    assert UID not in caplog.text and HASH not in caplog.text and '115199' not in caplog.text
    db.reads.clear()
    assert worker.background_wipe_user_data(UID, retry_count=1) is True
    assert db.reads == [('uid_hash', 450, 0), ('user_uid', 450, 1)]
    assert tail not in db.rows and (ATTEMPTS, '115199') in db.rows
    assert db.rows[MARKER]['wipe_status'] == 'completed'
    assert db.rows[MARKER]['post_delete_t7_status'] == 'pending'


def test_old_writer_merging_a_new_job_cannot_inherit_opt_in_or_cursor():
    db = LedgerStore()
    marker = db.rows[MARKER]
    marker.update(wipe_job_id='new', gateway_ledger_wipe_cursor={'job_id': 'job', 'field': 'user_uid', 'after': 'z'})
    db.rows[ATTEMPTS, 'a'] = {'user_uid': UID}
    with pytest.raises(RuntimeError, match='generation changed'):
        db.wipe()
    ledger.purge_gateway_ledger(UID, firestore_client=db, before_page=lambda: None, expected_job_id='new', claim=None)
    assert not db.reads and (ATTEMPTS, 'a') in db.rows
    marker['gateway_ledger_wipe_job_id'] = 'new'
    ledger.purge_gateway_ledger(UID, firestore_client=db, before_page=lambda: None, expected_job_id='new', claim=None)
    assert (ATTEMPTS, 'a') not in db.rows


def test_unarmed_retry_tolerates_an_old_claim_but_stops_on_takeover():
    db = LedgerStore()
    marker = db.rows[MARKER]
    marker[go_queue_erase.CLAIM] = 'previous'
    db.rows[ATTEMPTS, 'a'] = {'user_uid': UID}
    db.wipe()
    assert (ATTEMPTS, 'a') not in db.rows
    db.rows[ATTEMPTS, 'b'] = {'user_uid': UID}
    with pytest.raises(ledger.LedgerAuthorityChanged):
        db.wipe(before_page=lambda: marker.update({go_queue_erase.CLAIM: 'takeover'}))
    assert (ATTEMPTS, 'b') in db.rows


def test_missing_delete_version_fails_before_any_write(monkeypatch):
    db = LedgerStore()
    db.rows[ATTEMPTS, 'a'] = {'user_uid': UID}
    monkeypatch.setattr(LedgerSnapshot, 'update_time', None)
    with pytest.raises(RuntimeError, match='row version'):
        db.wipe()
    assert (ATTEMPTS, 'a') in db.rows and 'gateway_ledger_wipe_cursor' not in db.rows[MARKER]


@pytest.fixture
def claimed_ledger(monkeypatch):
    monkeypatch.setattr(ledger, '_PAGE_SIZE', 1)
    monkeypatch.setattr(ledger, '_MAX_PAGES', 1)
    db = LedgerStore()
    marker = db.rows[MARKER]
    marker.update({go_queue_erase.ARMED_AT: NOW, go_queue_erase.CLAIM: 'old'})
    return db


@pytest.mark.parametrize('change', ['hold', 'gate', 'job', 'opt_in', 'claim', 'epoch', 'cursor'])
def test_retained_only_checkpoint_refuses_takeover(claimed_ledger, change):
    db = claimed_ledger
    marker = db.rows[MARKER]
    for key in ('a', 'b'):
        db.rows[ATTEMPTS, key] = {'user_uid': UID, **STAMP}

    def after_lookahead():
        if db.reads.count(('user_uid', 1, 1)) != 2:
            return
        if change == 'hold':
            db.rows['legal_holds', UID] = {
                'issuer': 'admin',
                'active': True,
                'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            }
        elif change == 'gate':
            db.rows['legal_hold_deletion_gates', UID]['token'] = 'takeover'
        elif change == 'cursor':
            marker['gateway_ledger_wipe_cursor'] = {'job_id': 'job', 'field': 'user_uid', 'after': 'b'}
        elif change == 'epoch':
            marker['wipe_auth_deleted_at'] = NOW + timedelta(seconds=1)
        else:
            field = {'job': 'wipe_job_id', 'opt_in': 'gateway_ledger_wipe_job_id', 'claim': go_queue_erase.CLAIM}[
                change
            ]
            marker[field] = 'new'

    with pytest.raises(
        (legal_holds.LegalHoldActive, legal_holds.LegalHoldAuthorityUnavailable, RuntimeError)
    ) as raised:
        db.wipe(before_page=after_lookahead, claim='old')
    assert not isinstance(raised.value, ledger.LedgerBudgetReached)
    assert not any(txn.updates or txn.deletes for txn in db.transactions)


def test_failed_page_does_not_skip_rows_on_takeover(claimed_ledger):
    db = claimed_ledger
    marker = db.rows[MARKER]
    db.rows[ATTEMPTS, 'a'] = {'user_uid': UID, **STAMP}
    db.rows[ATTEMPTS, 'b'] = {'user_uid': UID, 'changed': True}
    with pytest.raises(ledger.LedgerBudgetReached):
        db.wipe(claim='old')
    marker.update({go_queue_erase.CLAIM: 'new', 'wipe_auth_deleted_at': NOW + timedelta(seconds=1)})
    with pytest.raises(RuntimeError, match='update time changed'):
        db.wipe(claim='new')
    assert marker['gateway_ledger_wipe_cursor']['after'] == 'a'
    del db.rows[ATTEMPTS, 'b']['changed']
    proof = db.wipe(claim='new')
    assert (ATTEMPTS, 'b') not in db.rows
    marker[go_queue_erase.CLAIM] = 'takeover'
    with pytest.raises(RuntimeError, match='authority changed'):
        transitions.mark_wipe_completed(
            db.transaction(), db.document('/'.join(MARKER)), operation_id='old', ledger_wipe=proof
        )
    assert marker['wipe_status'] == 'running'
