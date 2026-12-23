"""Isolated PostgreSQL and strict Firestore double. The ordinary seal is a trap."""

from dataclasses import replace
from datetime import datetime, timezone

from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument

import pytest

from database.batch_pipeline_privacy import privacy_owner_key
from scripts import go_handback_job as job
from scripts import go_handback_job_preflight as controls
from tests.integration.test_go_handback_seal import UID, cluster, pair, unchanged  # noqa: F401
from tests.unit.test_go_handback_continue import PRIVACY, ROW, seed
from tests.unit.test_go_handback_job import task, start, plane, owner_clock, groups  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    'case', ['complete', 'concurrent', 'active', 'wrong_privacy', 'interrupted', 'changed_version', 'new_purge']
)
def test_private_job_over_real_sql(task, pair, cluster, case, monkeypatch):
    db, other = pair
    db.execute('SELECT pg_advisory_unlock_all()')
    key = privacy_owner_key(UID)
    owner = ('batch_pipeline_prod_owners', key)
    read = StrictFirestoreDocument.get

    def read_owner(ref, *args, **kwargs):
        snap = read(ref, *args, **kwargs)
        if ref.path == owner:
            snap.read_time = datetime.now(timezone.utc)
        return snap

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read_owner)
    base = seed(UID)
    base[owner] = {'batch_engine': 'to_go', 'batch_engine_epoch': 7, 'go_batch_external': True}
    base[(PRIVACY[0], key)]['generation'] = 4
    del base[('users', UID, 'sync_content_ledger', ROW[2])]
    task.fire.rows.update(base)
    selected = groups()
    selected['previous'][UID] = selected['previous'].pop(ROW[0])
    approval = replace(
        task.ticket,
        snapshot=controls.fingerprint(selected),
        owner=(UID, 7),
        allowed=((UID, 7), *task.ticket.allowed[1:]),
        count=111,
    )
    counts = (111, *task.evidence.frozen_counts[1:])
    membership = controls.roster(approval.snapshot, approval.allowed)
    approval = replace(
        approval, counts_pin=controls.receipt_pin(membership, approval.screened_at, counts, approval.excluded)
    )
    task.evidence = replace(
        task.evidence,
        frozen_counts=counts,
        approved_roster=membership,
        approved_counts_pin=approval.counts_pin,
    )

    def reader():
        fresh = cluster()
        fresh.read_only = True
        return fresh

    task.fresh_reader = reader
    if case == 'concurrent':
        other.execute('SELECT pg_advisory_lock(29267,92)')
    if case == 'active':
        other.execute("UPDATE session_chunks SET state='pending' WHERE state='complete'")
    if case == 'wrong_privacy':
        task.fire.rows[(PRIVACY[0], key)]['generation'] = 5
    if case == 'interrupted':

        def idle(approval, tx):
            return None if task.fire.rows[owner].get('go_batch_handback_cursor') else 1

        task.idle_generation = idle
    if case == 'changed_version':

        def changed_reader():
            other.execute("UPDATE session_chunks SET state=state")
            return reader()

        task.fresh_reader = changed_reader
    if case == 'new_purge':
        idle_before = task.idle_generation

        def purge(approval, tx):
            if task.fire.rows[owner]['batch_engine'] == 'to_python':
                other.execute("INSERT INTO session_privacy_purges(uid,finished_at) SELECT uid,now() FROM queue_tenants")
            return idle_before(approval, tx)

        task.idle_generation = purge
    before = unchanged(other)

    def apply():
        return job.execute(task.fire.store, db, task, approval, selected)

    if case in ('concurrent', 'wrong_privacy', 'interrupted', 'changed_version', 'new_purge'):
        with pytest.raises(job.ReconciliationRequired):
            apply()
    elif case == 'active':
        assert apply() == 'deferred'
    else:
        assert apply() == 'verified'
    if case == 'new_purge':
        assert other.execute('SELECT count(finished_at) FROM session_privacy_purges').fetchone() == (1,)
        assert unchanged(other)[:-1] == before[:-1]
    else:
        assert unchanged(other) == before
    task.fire.seal.assert_not_called()
    seals = other.execute('SELECT uid,sealed_through FROM session_engine_seals').fetchall()
    if case == 'complete':
        assert seals == [(UID, 7)]
        assert task.fire.rows[owner] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
        assert task.fire.rows[('users', UID, 'sync_content_ledger', '2'.zfill(64))]['status'] == 'owner_cancelled'
        assert len(task.confirmations) == 1
    elif case == 'new_purge':
        assert not seals and task.fire.rows[owner]['batch_engine'] == 'to_python'
        assert not task.confirmations
    elif case == 'changed_version':
        assert seals == [(UID, 7)] and task.fire.rows[owner]['batch_engine'] == 'python'
        assert not task.confirmations
    elif case == 'interrupted':
        assert seals == [(UID, 7)]
        assert task.fire.rows[owner]['batch_engine'] == 'to_python'
        assert task.fire.rows[owner]['go_batch_handback_cursor'] == '100'.zfill(64)
        assert not task.confirmations
    else:
        assert not seals and not task.saved
        assert task.fire.rows[owner]['batch_engine'] == 'to_go'
