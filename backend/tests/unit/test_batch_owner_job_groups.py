"""Whole-account queue erasure preserves surviving FIFO links and the privacy fence."""

from datetime import datetime, timezone

from google.api_core.exceptions import Aborted, InvalidArgument
import pytest

from config.batch_pipeline import scheduler_control_key
from database import _client, batch_pipeline_purge as purge
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

NS = purge.NAMESPACES[0]
UID = 'synthetic-owner'
KEY = purge.privacy_owner_key(UID)
CONTROL = (NS + '_control', scheduler_control_key(KEY))
QUEUE = (NS + '_queues', '0_' + KEY)
FENCE = (purge.PRIVACY_COLLECTION, KEY)
JOBS = NS + '_jobs'
RESULTS = NS + '_results'


def store(size):
    rows = {
        CONTROL: {'rings': {'0': ['unrelated', QUEUE[1]]}},
        QUEUE: {'head': '0', 'tail': str(size - 1), 'deficit': 4},
        FENCE: {'generation': 1, 'purging': True, 'blocked': True},
        ('account_deletions', UID): {'wipe_status': 'running', 'wipe_job_id': 'job'},
        ('legal_hold_deletion_gates', UID): {
            'schema_version': 'legal_hold_deletion_gate.v1',
            'kind': 'account_deletion',
            'uid': UID,
            'token': 'account-deletion:' + UID,
            'state': 'running',
            'started_at': datetime(2026, 1, 1, tzinfo=timezone.utc),
        },
    }
    for i in range(size):
        rows[JOBS, str(i)] = {
            'segment_id': str(i),
            'owner_key': KEY,
            'owner_id': UID,
            'priority': 0,
            'state': 'ready',
            'next': str(i + 1) if i + 1 < size else '',
        }
        rows[RESULTS, str(i)] = {'owner_key': KEY, 'segment_id': str(i)}
    return StrictFirestore(rows, require_begun=True)


def snapshots(db, ids):
    return [db.collection(JOBS).document(str(i)).get() for i in ids]


@pytest.fixture(autouse=True)
def local(monkeypatch):
    def predecessors(db, namespace, targets, transaction):
        transaction._assert_read_allowed()
        targets = {targets} if isinstance(targets, str) else set(targets)
        return snapshots(
            db,
            [
                s
                for (table, s), row in db.rows.items()
                if table == JOBS and row['state'] == 'ready' and row['next'] in targets
            ],
        )

    monkeypatch.setattr(purge.queries, 'predecessor_documents', predecessors)
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *args: None)
    monkeypatch.setattr(_client, 'equal_jitter_delay', lambda *a: 0)


def remove(db, ids, delete_uri=None):
    purge._erase_owner_jobs(db, NS, UID, 1, snapshots(db, ids), delete_uri, None)


def test_unknown_namespace_fails_before_opening_the_purge():
    db = store(1)
    with pytest.raises(ValueError, match='unknown account wipe namespace'):
        purge.purge_batch_owner(UID, namespaces=(NS, 'unknown'), firestore_client=db, check_budget=lambda: None)
    assert not db.transactions and (JOBS, '0') in db.rows


@pytest.mark.parametrize('stop', ['cancel', 'hold', 'replacement'])
def test_every_group_requires_a_live_wipe_and_no_hold(stop):
    from database import account_wipe_budget
    from database.legal_holds import LegalHoldActive

    db = store(2)
    remove(db, [0])
    if stop == 'cancel':
        db.rows['account_deletions', UID]['wipe_status'] = 'cancelled'
    elif stop == 'replacement':
        db.rows['account_deletions', UID]['wipe_job_id'] = 'new-delivery'
    else:
        db.rows['legal_holds', UID] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
    with account_wipe_budget.file_walks(lambda: None, job_id='job'):
        with pytest.raises(LegalHoldActive if stop == 'hold' else account_wipe_budget.WipeRevoked):
            remove(db, [1])
    assert db.rows[QUEUE]['head'] == '1' and (JOBS, '1') in db.rows and (RESULTS, '1') in db.rows


def test_three_unproductive_frame_inventories_alert_until_confirmed_delete(monkeypatch, caplog):
    from database import account_wipe_budget, users

    db = store(1)
    monkeypatch.setattr(users, 'account_deletion_firestore_client', lambda: db)
    monkeypatch.setattr(users, 'write_account_authority', lambda tx, ref, data, **kw: tx.update(ref, data))
    for attempt in range(1, 5):
        db.rows['account_deletions', UID]['wipe_status'] = 'running'
        with account_wipe_budget.file_walks(lambda: None, job_id='job'):
            account_wipe_budget.before_file('frame_inventory', 100)
            if attempt == 4:
                account_wipe_budget.note_deletion()
            assert users.mark_user_deletion_wipe_continuing(UID)
        marker = db.rows['account_deletions', UID]
        assert marker['wipe_no_progress'] == (attempt if attempt < 4 else 0)
        assert marker['wipe_status'] == 'retrying' and not marker.get('wipe_attempts')
        if attempt < 3:
            assert 'no_confirmed_deletion' not in caplog.text
    assert caplog.text.count('no_confirmed_deletion=3') == 1 and UID not in caplog.text


def test_stale_delivery_cannot_replace_or_continue_new_job(monkeypatch):
    from database import account_wipe_budget, users

    db = store(1)
    marker = ('account_deletions', UID)
    replacement = {'wipe_status': 'retrying', 'wipe_job_id': 'replacement'}
    db.rows[marker] = replacement.copy()
    monkeypatch.setattr(users, 'account_deletion_firestore_client', lambda: db)
    with account_wipe_budget.file_walks(lambda: None, job_id='job'):
        assert users.claim_deletion_wipe_for_task(UID, expected_job_id='job') == 'not_actionable'
        assert users.heartbeat_user_deletion_wipe(UID) is False
        with pytest.raises(account_wipe_budget.WipeRevoked):
            users.mark_user_deletion_wipe_running(UID)
        assert not users.mark_user_deletion_wipe_continuing(UID)
        assert not users.mark_user_deletion_wipe_completed(UID)
        users.mark_user_deletion_wipe_failed(UID)
    assert db.rows[marker] == replacement


def test_group_splices_adjacent_and_disjoint_jobs_in_scan_order():
    db = store(10)
    hold = (NS + '_allowance_holds', KEY)
    db.rows[hold] = {'owner_key': KEY, 'held_count': 2, 'active': True}
    db.rows[JOBS, 'held'] = {'owner_key': KEY, 'state': 'allowance_held', 'priority': 0, 'next': '3'}
    remove(db, [9, 1, 3, 8, 'held', 0, 4, 6])
    assert db.rows[QUEUE] == {'head': '2', 'tail': '7', 'deficit': 4}
    assert [(i, db.rows[JOBS, i]['next']) for i in ('2', '5', '7')] == [('2', '5'), ('5', '7'), ('7', '')]
    assert db.rows[hold]['held_count'] == 1 and db.rows[hold]['active']
    remove(db, [5, 7, 2])
    assert QUEUE not in db.rows and db.rows[CONTROL]['rings']['0'] == ['unrelated']


@pytest.mark.parametrize(
    'change', ['job', 'result', 'predecessor', 'successor', 'priority', 'generation', 'uri', 'fork']
)
def test_group_refuses_moved_or_foreign_rows_before_metadata_changes(change):
    db = store(4)
    db.rows[JOBS, '1']['uri'] = 'synthetic'

    def race(uid, uri):
        assert (uid, uri) == (UID, 'synthetic')
        if change == 'generation':
            db.rows[FENCE]['generation'] += 1
        elif change == 'priority':
            db.rows[JOBS, '0']['priority'] = 2
        elif change == 'uri':
            db.rows[JOBS, '1']['uri'] = 'replacement'
        elif change == 'fork':
            db.rows[JOBS, 'fork'] = dict(db.rows[JOBS, '0'])
        else:
            index = {'predecessor': '0', 'successor': '3'}.get(change, '1')
            db.rows[RESULTS if change == 'result' else JOBS, index]['owner_key'] = 'other'

    with pytest.raises(RuntimeError):
        remove(db, [1, 2], race)
    assert not any(tx.has_written for tx in db.transactions)
    assert db.rows[QUEUE]['head'] == '0' and db.rows[QUEUE]['tail'] == '3'


@pytest.mark.parametrize('error', [InvalidArgument('The referenced transaction has expired.'), Aborted('contention')])
def test_new_transaction_rereads_queue_without_repeating_object_delete(monkeypatch, error):
    db = store(3)
    db.rows[JOBS, '1']['uri'] = 'synthetic'
    deletes = []
    original = purge.queries.predecessor_documents

    def once(*args):
        if len(db.transactions) == 1:
            db.rows[CONTROL]['rings']['0'].append('new-upload')
            raise error
        return original(*args)

    monkeypatch.setattr(purge.queries, 'predecessor_documents', once)
    remove(db, [1], lambda uid, uri: deletes.append(uri))
    assert deletes == ['synthetic'] and len(db.transactions) == 2
    assert not db.transactions[0].has_written
    assert db.rows[JOBS, '0']['next'] == '2' and 'new-upload' in db.rows[CONTROL]['rings']['0']


def test_unfinished_group_is_rediscovered_before_later_rows(monkeypatch):
    db = store(45)
    db.rows[JOBS, '22']['uri'] = 'unfinished'
    db.rows[JOBS, 'foreign'] = {'owner_key': 'other', 'state': 'ready', 'next': ''}
    done = []

    def page(client, namespace, table, key, *, after=None, existence_only=False, transaction=None):
        if table != 'jobs' or after is not None:
            return []
        return snapshots(db, [s for (t, s), row in db.rows.items() if t == JOBS and row['owner_key'] == key])

    monkeypatch.setattr(purge.queries, 'owner_documents', page)
    monkeypatch.setattr(purge.queries, 'artifacts_by_owner_id', lambda *a, **kw: [])
    monkeypatch.setattr(purge, 'begin_privacy_purge', lambda *a, **kw: (1, None))
    monkeypatch.setattr(purge, 'finish_privacy_purge', lambda *a, **kw: done.append(True))
    monkeypatch.setattr(purge, 'purge_jobstore_owner', lambda *a: None)
    attempts = []

    def delete_uri(uid, uri):
        attempts.append(uri)
        if len(attempts) == 1:
            raise TimeoutError('interrupted')

    def run():
        return purge.purge_batch_owner(
            UID, firestore_client=db, namespaces=(NS,), delete_uri=delete_uri, check_budget=lambda: None
        )

    with pytest.raises(TimeoutError, match='interrupted'):
        run()
    assert db.rows[QUEUE]['head'] == '20' and not done
    assert all((JOBS, str(i)) in db.rows for i in range(20, 45))
    assert run() == 25 and done == [True] and attempts == ['unfinished', 'unfinished']
    assert [i for t, i in db.rows if t == JOBS] == ['foreign']


def test_thousands_of_jobs_reduce_transactions_and_control_writes(monkeypatch):
    size = 3000

    # Ascending removal always removes a prefix, so no surviving predecessor.
    # Internal links still come from the transactional query.
    def prefix(db, ns, targets, tx):
        return [] if isinstance(targets, str) else snapshots(db, targets[:-1])

    monkeypatch.setattr(purge.queries, 'predecessor_documents', prefix)
    old, new = store(size), store(size)
    for snapshot in snapshots(old, range(size)):
        purge._delete_job(old, NS, snapshot, retain_ordering=False)
    for index in range(0, size, purge.OWNER_JOB_GROUP):
        remove(new, range(index, index + purge.OWNER_JOB_GROUP))
    assert old.rows == new.rows
    assert new.rows[CONTROL] == {'rings': {'0': ['unrelated']}}
    assert all(table not in (JOBS, RESULTS) for table, _ in new.rows)
    assert (len(old.transactions), len(new.transactions)) == (3000, 150)
    for client in (old, new):
        assert all(sum(key == CONTROL for key, _ in tx.sets) == 1 for tx in client.transactions)
