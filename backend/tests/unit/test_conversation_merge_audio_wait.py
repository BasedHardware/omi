"""A merge started by a person waits for reserved live audio by queueing itself again."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import conversation_merge_jobs as store
from database.conversation_merge_policy import UploadPending
from tests.unit.fixtures.listen_merge_drain import DATABASE, drain as drain
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import cloud_tasks
from utils.conversations import merge_conversations, merge_conversations_job as merge_jobs
from utils.other import live_audio_hold

UID, SOURCES = 'owner', ['a', 'b']


@pytest.fixture
def world(monkeypatch, drain):
    state = SimpleNamespace(now=datetime(2026, 12, 23, tzinfo=timezone.utc), pending=False, runs=[], tasks=[])
    state.db = StrictFirestore({('users', UID, 'conversations', cid): {'status': 'completed'} for cid in SOURCES})
    state.db._database_string = DATABASE
    monkeypatch.setattr(store, 'get_firestore_client', lambda: state.db)
    monkeypatch.setattr(store, '_now', lambda: state.now)

    def perform(uid, ids, **kwargs):
        assert kwargs['enforce_audio']
        state.runs.append(state.now)
        if state.pending:
            raise UploadPending('reserved regional audio may still be uploading')
        return True

    def enqueue(job_id, generation, *, schedule_at=None):
        state.tasks.append((job_id, generation, schedule_at))

    monkeypatch.setattr(merge_conversations, 'perform_merge_async', perform)
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', enqueue)
    state.job = store.admit(UID, SOURCES, True)
    state.row = lambda: state.db.rows[(store.COLLECTION, state.job['job_id'])]
    state.sources = lambda: [state.db.rows[('users', UID, 'conversations', cid)]['status'] for cid in SOURCES]
    return state


def run(state, generation=1):
    return asyncio.run(merge_jobs.run(state.job['job_id'], generation))


def wake(state):
    """Deliver the last queued task at its scheduled time."""
    _, generation, at = state.tasks[-1]
    state.now = datetime.fromtimestamp(at, timezone.utc)
    return run(state, generation)


def outcomes(caplog):
    lines = [record.getMessage() for record in caplog.records if 'merge_audio_wait' in record.getMessage()]
    assert not any(value in line for line in lines for value in (UID, 'merge-'))
    return [line.split('outcome=')[1].split()[0] for line in lines]


def test_the_wait_follows_the_live_audio_hold():
    assert merge_jobs.AUDIO_WAIT.total_seconds() == live_audio_hold.HOLD_SECONDS + merge_jobs.LAST_WRITE_SECONDS


def test_without_a_pending_upload_the_merge_runs_once_and_never_waits(world, caplog):
    assert run(world) == 'completed'
    assert len(world.runs) == 1 and world.tasks == [] and outcomes(caplog) == []
    assert 'audio_wait_started_at' not in world.row()


def test_audio_that_lands_during_the_wait_lets_the_same_merge_finish(world, caplog):
    world.pending = True
    assert run(world) == 'waiting_for_audio'
    assert wake(world) == 'waiting_for_audio'
    world.pending = False
    assert wake(world) == 'completed'
    assert len(world.runs) == 3 and world.row()['status'] == 'completed'
    assert world.row()['attempt_count'] == 1  # Waiting spends none of the cleanup retries.
    assert outcomes(caplog) == ['finished']


def test_audio_that_never_lands_stops_the_merge_and_releases_every_source(world, caplog):
    world.pending = True
    started, status = world.now, run(world)
    while status == 'waiting_for_audio':
        status = wake(world)
    assert status == 'recovery_pending' and outcomes(caplog) == ['stopped']
    assert world.runs[-1] - started == merge_jobs.AUDIO_WAIT
    assert world.row()['phase'] == 'rolled_back'
    assert world.sources() == ['completed', 'completed']


def test_a_wait_that_ends_after_a_delete_under_the_merged_id_keeps_every_source_claimed(world):
    world.pending = True
    status = run(world)
    world.db.rows[('users', UID, 'deleted_conversations', world.job['merge_target_id'])] = {'conversation_id': 'x'}
    while status == 'waiting_for_audio':
        status = wake(world)
    assert status == 'recovery_pending' and world.sources() == ['merging', 'merging']
    assert merge_jobs.reconcile(world.job['job_id']) == 'manual_recovery'
    assert world.sources() == ['merging', 'merging'] and world.row()['phase'] == 'held'


def test_nothing_is_held_during_the_wait_and_only_the_new_delivery_can_run(world):
    world.pending = True
    run(world)
    assert world.row()['status'] == 'queued'
    assert store.begin_recovery(world.job['job_id']) is None  # Recovery cannot take a waiting merge.
    assert run(world, generation=1) == 'fenced'  # A repeated old delivery.
    world.pending = False
    assert wake(world) == 'completed'
    assert run(world, generation=world.tasks[-1][1]) == 'fenced'  # A repeated new delivery.
    assert len(world.runs) == 2


@pytest.mark.parametrize('lost', ['enqueue_refused', 'process_stopped'])
def test_a_restart_that_loses_the_wake_up_rolls_back_like_any_other_merge(world, monkeypatch, caplog, lost):
    world.pending = True

    def refuse(*args, **kwargs):
        if lost == 'process_stopped':
            raise SystemExit
        raise RuntimeError('queue unavailable')

    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', refuse)
    job = store.claim(world.job['job_id'], generation=1) | {'job_id': world.job['job_id']}
    if lost == 'process_stopped':
        with pytest.raises(SystemExit):
            merge_jobs._wait_for_audio(job)
    else:
        assert merge_jobs._wait_for_audio(job) == 'recovery_pending' and outcomes(caplog) == ['not_queued']
    assert world.sources() == ['merging', 'merging']
    world.now += merge_jobs.AUDIO_WAIT_STEP + store.LEASE
    recovery = store.begin_recovery(world.job['job_id'])
    assert store.finish_recovery(world.job['job_id'], recovery['lease_epoch'])
    assert world.sources() == ['completed', 'completed'] and world.runs == []
