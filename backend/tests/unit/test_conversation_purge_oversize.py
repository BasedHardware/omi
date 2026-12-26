"""Rejected batch purge commits never advance past work or consume the same task forever."""

from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import InvalidArgument

from database import batch_go_privacy, batch_pipeline_conversation_purge as purge
from database import batch_pipeline_conversation_purge_scans as scans
from database import conversation_batch_purge_jobs as jobs
from routers import users
from tests.support.delayed_purge_world import delayed_world  # noqa: F401
from tests.unit.test_conversation_batch_purge_resumable import NS, owner  # noqa: F401
from tests.unit.test_conversation_delete_gate_wait import (  # noqa: F401
    UID,
    _obligation,
    _plane,
    _segments,
    _tombstone,
    armed,
    dispatch,
    gate_client,
    tombstone_db,
)
from tests.unit.test_conversation_purge_mixed_version import versions  # noqa: F401
from utils.conversations import deletion_batch_purge

SIZE = 'Transaction too big. Decrease transaction size.'


@pytest.fixture
def deliver(monkeypatch, tombstone_db, armed, dispatch):
    monkeypatch.setattr(scans, 'get_firestore_client', lambda: tombstone_db)
    monkeypatch.setattr(scans, 'enabled', lambda: False)
    monkeypatch.setattr(batch_go_privacy, 'push_conversation_deletion', lambda *args: True)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert dispatch == [(armed, 1)]
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[users.verify_conversation_batch_purge_cloud_tasks_oidc] = lambda: 0
    with TestClient(app) as client:

        def send(generation=1):
            return client.post(
                '/v1/conversations/deletion-batch-purges/run',
                json={'kind': 'batch_purge', 'job_id': armed, 'generation': generation},
            )

        yield send


def test_single_binding_is_retained_without_redrive_and_rearm_resumes(
    monkeypatch, owner, deliver, tombstone_db, armed, dispatch
):
    plane = owner.plane()
    plane.add('jobs', 'a', conversation_id='c1')
    plane.add('artifacts', 'linked', segment_id='a')
    plane.add('jobs', 'other', conversation_id='c2')
    rejected = Mock(side_effect=InvalidArgument(SIZE))
    monkeypatch.setattr(purge, '_delete_job', rejected)
    response = deliver()
    assert response.status_code == 200 and response.json()['outcome'] == 'transaction_too_big'
    row = _obligation(tombstone_db, 'c1')
    assert row['last_outcome'] == jobs.TRANSACTION_TOO_BIG and row['lease_until'] is None
    assert 'due_at' not in row and 'post_window_due_at' not in row
    assert row['progress']['phase'] == 'segments'
    assert _tombstone(tombstone_db, 'c1') and _segments(tombstone_db, armed, NS)
    assert plane.doc('artifacts', 'linked') is None and plane.doc('jobs', 'a')
    assert deliver().json()['outcome'] == 'superseded'
    assert jobs.claim_dispatch(armed, now=jobs._now() + timedelta(days=10)) is None
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert dispatch == [(armed, 1)]
    rejected.assert_called_once()

    row.update(jobs.arm_fields(UID, 'c1'))
    monkeypatch.setattr(purge, '_delete_job', plane.delete_job)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    response = deliver(dispatch[-1][1])
    assert response.status_code == 200 and response.json()['outcome'] == 'purged'
    assert _obligation(tombstone_db, 'c1') is None and not _segments(tombstone_db, armed, NS)
    assert plane.doc('jobs', 'a') is None and plane.doc('jobs', 'other')


@pytest.mark.parametrize('error', [InvalidArgument('invalid field path'), RuntimeError(SIZE)])
def test_other_failures_still_retry(monkeypatch, owner, deliver, tombstone_db, error):
    monkeypatch.setattr(purge, 'purge_conversation', Mock(side_effect=error))
    response = deliver()
    assert response.status_code == 500 and response.json() == {'status': 'retry'}
    row = _obligation(tombstone_db, 'c1')
    assert row['last_outcome'] == 'failed' and row['due_at']


def test_rearm_during_size_failure_wins(monkeypatch, owner, deliver, tombstone_db):
    def rearm(*args, **kwargs):
        _obligation(tombstone_db, 'c1').update(jobs.arm_fields(UID, 'c1'))
        raise InvalidArgument(SIZE)

    monkeypatch.setattr(purge, 'purge_conversation', rearm)
    assert deliver().json()['outcome'] == 'superseded'
    row = _obligation(tombstone_db, 'c1')
    assert row['last_outcome'] == 'rearmed' and row['due_at']


def test_oversize_group_hands_back_journals_before_ack_and_rollback_can_resume(monkeypatch, versions):
    v = versions
    v.client.rows[(jobs.COLLECTION, v.leader)]['lease_until'] = None
    monkeypatch.setattr(scans.legal_holds, 'assert_account_deletion_permitted', lambda uid: None)
    monkeypatch.setattr(scans, 'purge_conversations', Mock(side_effect=InvalidArgument(SIZE)))
    journal = jobs.segment_ref(v.client, v.follower, NS, 'owed')
    journal.create({'namespace': NS, 'segment_id': 'owed'})
    assert scans.run_job(v.leader, 2, firestore_client=v.client) == 'checkpointed'
    # Lose the response before any next dispatch. Both jobs are due and cannot coalesce again.
    for job in (v.leader, v.follower):
        row = v.client.rows[(jobs.COLLECTION, job)]
        assert row['due_at'] <= jobs._now() and row['progress'] == {'ns': 0}
        assert not row.get('scan_epoch') and not row.get('run_token')
        assert scans._claim(v.client, job, 2) == ('legacy', None)
    for job, worker in ((v.leader, jobs), (v.follower, v.old.jobs)):
        generation, _ = jobs.claim_dispatch(job, firestore_client=v.client)
        claim, row, _ = worker.begin_run(job, generation, firestore_client=v.client)
        assert claim == 'run' and row['progress'] == {'ns': 0}
        assert scans.run_job(job, 2, firestore_client=v.client) == 'superseded'
    assert journal.get().exists


def test_journal_splits_and_crash_replays_from_previous_cursor(monkeypatch, versions):
    v = versions
    job = v.leader
    row = v.client.rows[(jobs.COLLECTION, job)]
    row.update(progress_arm=jobs._arm(row), progress={'ns': 0})
    progress = jobs.RunProgress(v.client, job, 2, 'shared', 'owner', row['progress'])
    target = {'ns': 0, 'phase': 'discover', 'after': 'b'}
    crash = True

    def limited(client, body):
        before = deepcopy(client.rows)
        tx = client.transaction()
        result = body(tx)
        if len(tx.sets) + len(tx.deletes) > 1:
            client.rows = before  # rejected commit
            raise InvalidArgument(SIZE)
        if crash and tx.sets:
            raise RuntimeError('lost response after first subpage committed')
        return result

    monkeypatch.setattr(jobs, '_in_transaction', limited)
    with pytest.raises(RuntimeError, match='lost response'):
        progress.checkpoint(target, add_segments=(NS, ['a', 'b']))
    assert v.client.rows[(jobs.COLLECTION, job)]['progress'] == {'ns': 0}
    assert jobs.segment_ref(v.client, job, NS, 'a').get().exists
    crash = False
    progress.checkpoint(target, add_segments=(NS, ['a', 'b']))
    assert v.client.rows[(jobs.COLLECTION, job)]['progress'] == target
    assert all(jobs.segment_ref(v.client, job, NS, key).get().exists for key in 'ab')
    progress.segments_done(NS, ['a', 'b'])
    assert not any(jobs.segment_ref(v.client, job, NS, key).get().exists for key in 'ab')


def test_delayed_terminal_does_not_block_another_delete(delayed_world):
    world = delayed_world
    job = world.add('owner', 'one', days=5)
    world.pages['owner'] = 2
    assert world.work(1) == ['checkpointed']
    world.on_page = Mock(side_effect=InvalidArgument(SIZE))
    assert world.work(1) == [jobs.TRANSACTION_TOO_BIG]
    assert 'post_window_due_at' not in world.row(job)
    world.on_page = lambda *args: None
    world.add('owner', 'two', days=4)
    assert world.work(2) == ['checkpointed', 'purged']
    assert world.left('owner') == ['one'] and world.erased == [('owner', 'two')]


@pytest.mark.parametrize('boundary', ['admission', 'completion'])
def test_oversized_delayed_batch_shrinks_without_losing_members(monkeypatch, delayed_world, boundary):
    world = delayed_world
    for n in range(5):
        world.add('owner', str(n), days=10 - n)
    run = jobs._in_transaction
    rejected = []

    def limited(client, body):
        before = deepcopy(client.docs)
        result = run(client, body)
        if boundary == 'admission':
            count = len(result) if isinstance(result, dict) else 0
        else:
            count = len(before.keys() - client.docs.keys())
        if count > 2:
            rejected.append(count)
            client.docs = before
            raise InvalidArgument(SIZE)
        return result

    monkeypatch.setattr(jobs, '_in_transaction', limited)
    assert world.work(3) == (['purged', 'purged'] if boundary == 'admission' else ['purged'])
    assert rejected and world.left('owner') == []
    assert sorted(world.erased) == [('owner', str(n)) for n in range(5)]


def test_failed_terminal_write_still_fails_delivery(monkeypatch, owner, deliver, tombstone_db):
    monkeypatch.setattr(purge, 'purge_conversation', Mock(side_effect=InvalidArgument(SIZE)))
    monkeypatch.setattr(jobs, 'finish_run', Mock(side_effect=RuntimeError('checkpoint unavailable')))
    response = deliver()
    assert response.status_code == 500 and response.json() == {'status': 'retry'}
    assert _obligation(tombstone_db, 'c1')['due_at']
