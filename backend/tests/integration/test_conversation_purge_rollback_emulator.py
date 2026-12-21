"""Release replay for the fenced rollback source. Requires Git history and loopback Firestore."""

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ResourceExhausted

import database
from database import batch_pipeline_conversation_purge as purge
from database import batch_pipeline_conversation_purge_scans as scans
from database import conversation_batch_purge_jobs as jobs
from tests.integration.test_conversation_batch_purge_emulator import plane as plane
from tests.integration.test_conversation_purge_coalescing_emulator import (
    _assert_erased,  # pyright: ignore[reportPrivateUsage] - shared emulator assertions
    _seed,  # pyright: ignore[reportPrivateUsage] - same fixtures as the mixed-version proofs
    world as world,
)
from tests.integration.test_conversation_purge_mixed_version_emulator import _row  # pyright: ignore[reportPrivateUsage]
from utils import cloud_tasks
from utils.conversations import deletion_batch_purge as dispatch

pytestmark = pytest.mark.integration
ROLLBACK = 'b4881eb826635c634785cc68dd68969be2faacc7'


def _load(path):
    # Fail closed on a shallow checkout. Never substitute the checkout's forward code.
    spec = f'{ROLLBACK}:backend/{path}.py'
    source = subprocess.check_output(['git', 'show', spec], cwd=Path(__file__).resolve().parents[2])
    module = ModuleType('rollback_' + path.split('/')[-1])
    exec(compile(source, spec, 'exec'), module.__dict__)
    return module


@pytest.fixture
def versions(monkeypatch, world):
    # Pin the four purge modules together. Other dependencies come from the forward checkout.
    rollback_jobs = _load('database/conversation_batch_purge_jobs')
    rollback_tasks = _load('utils/cloud_tasks')
    with monkeypatch.context() as bind:
        bind.setattr(database, 'conversation_batch_purge_jobs', rollback_jobs)
        bind.setitem(sys.modules, 'utils.cloud_tasks', rollback_tasks)
        rollback_scans = _load('database/batch_pipeline_conversation_purge_scans')
        rollback_dispatch = _load('utils/conversations/deletion_batch_purge')
    assert rollback_scans.jobs is rollback_dispatch.purge_jobs is rollback_jobs
    assert rollback_dispatch.enqueue_conversation_batch_purge is rollback_tasks.enqueue_conversation_batch_purge
    monkeypatch.setenv(scans.SWITCH, 'false')
    monkeypatch.setenv('CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED', 'true')
    monkeypatch.setenv('ACCOUNT_DELETION_HANDLER_URL', 'https://synthetic.invalid/wipe')
    monkeypatch.setenv('ACCOUNT_DELETION_TASKS_QUEUE', 'synthetic')
    monkeypatch.setenv('CONVERSATION_ERASURE_TASKS_QUEUE', '')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'test@example.invalid')

    def version(worker, reconciler, tasks):
        create = Mock(return_value=True)
        monkeypatch.setattr(tasks, 'enqueue_named_task', create)
        monkeypatch.setattr(reconciler, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
        monkeypatch.setattr(reconciler, 'conversation_batch_purge_consumer_ready', lambda: True)
        monkeypatch.setattr(reconciler, 'conversation_batch_purge_task_pending', lambda *a, **kw: False)

        def send():
            create.reset_mock()
            assert reconciler.reconcile_conversation_batch_purges()['dispatched'] == 1
            assert create.call_count == 1
            _, _, name, payload = create.call_args.args
            assert name == cloud_tasks.conversation_batch_purge_task_id(payload['job_id'], payload['generation'])
            return payload['job_id'], payload['generation']

        def run(job, generation):
            return worker.run_job(job, generation, firestore_client=world.client, sleep=lambda _: None)

        return SimpleNamespace(
            send=send, run=run, worker=worker, reconcile=reconciler.reconcile_conversation_batch_purges, create=create
        )

    return {
        'forward': version(scans, dispatch, cloud_tasks),
        'rollback': version(rollback_scans, rollback_dispatch, rollback_tasks),
    }


def _advance(monkeypatch, versions, now):
    for v in versions.values():
        monkeypatch.setattr(v.worker, '_now', lambda: now)
        monkeypatch.setattr(v.worker.jobs, '_now', lambda: now)


def _arm_again(world, cid, job):
    assert _row(world, job) is None
    assert world.arm(cid) == job
    snapshot = jobs.job_ref(world.client, world.uid, cid).get()
    assert 'generation' not in snapshot.to_dict()
    return (snapshot.update_time - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1)


def _reject_stale(versions, world, job, previous):
    before = _row(world, job)
    for v in versions.values():
        assert v.run(job, 1) == 'superseded'
        assert v.run(job, previous) == 'superseded'
    assert _row(world, job) == before


@pytest.mark.parametrize('dispatcher', ['forward', 'rollback'])
@pytest.mark.parametrize('consumer', ['forward', 'rollback'])
def test_recreate_across_releases(world, versions, dispatcher, consumer):
    job = world.arm('one')
    # Mint real high generations. In particular, delete and recreate entirely under rollback.
    previous = None
    other = 'rollback' if dispatcher == 'forward' else 'forward'
    for release in (other, dispatcher, dispatcher):
        floor = _arm_again(world, 'one', job) if previous is not None else None
        _seed(world, ['one'], others=1)
        key, generation = versions[release].send()
        assert key == job and generation > 1
        if previous is not None:
            assert generation == floor and generation > previous
            _reject_stale(versions, world, job, previous)
        assert versions[consumer].run(job, generation) == 'purged'
        _assert_erased(world, ['one'])
        for namespace in purge.NAMESPACES:
            retained = world.client.collection(f'{namespace}_results').document('other-0000').get()
            assert retained.get('conversation_id') == 'retained'
        previous = generation


@pytest.mark.parametrize('sealer', ['forward', 'rollback'])
def test_recreated_follower_and_shared_checkpoint(monkeypatch, world, versions, sealer):
    writer = versions[sealer]
    reader = versions['forward' if sealer == 'rollback' else 'rollback']
    follower = world.arm('two')
    key, previous = reader.send()
    assert key == follower and previous > 1
    assert reader.run(key, previous) == 'purged'
    leader = world.arm('one')
    key, generation = writer.send()
    assert key == leader
    floor = _arm_again(world, 'two', follower)
    _seed(world, ['one', 'two'])
    monkeypatch.setenv(scans.SWITCH, 'true')
    with monkeypatch.context() as m:
        m.setattr(purge.queries, 'owner_artifacts', Mock(side_effect=purge.PurgeCheckpointed()))
        assert writer.run(leader, generation) == 'checkpointed'
    scan = _row(world, leader)['owner_scan']
    assert scan['position']['phase'] == 'dependents'
    assert scan['members'][follower]['generation'] == _row(world, follower)['generation'] == floor > previous
    _reject_stale(versions, world, follower, previous)
    for job in (leader, follower):
        assert jobs.segment_records(job, purge.NAMESPACES[0], firestore_client=world.client)
    key, redrive = reader.send()
    assert key == leader and redrive > generation
    _reject_stale(versions, world, leader, generation)
    assert reader.run(leader, redrive) == 'purged'
    _assert_erased(world, ['one', 'two'])


@pytest.mark.parametrize('start', ['forward', 'rollback'])
@pytest.mark.parametrize('finish', ['forward', 'rollback'])
def test_throttle_policy_and_durable_recovery(monkeypatch, world, versions, start, finish):
    writer, reader = versions[start], versions[finish]
    job = world.arm('one')
    _seed(world, ['one'])
    key, generation = writer.send()
    assert key == job
    with monkeypatch.context() as m:
        m.setattr(purge.queries, 'owner_artifacts', Mock(side_effect=ResourceExhausted('synthetic throttle')))
        if start == 'rollback':
            # Verify the actual rollback consumer propagates a retryable failure.
            with pytest.raises(ResourceExhausted):
                writer.run(job, generation)
        else:
            assert writer.run(job, generation) == 'throttled'

    saved = _row(world, job)
    assert saved['last_outcome'] == ('failed' if start == 'rollback' else 'throttled')
    assert saved['progress']['phase'] == 'dependents'
    namespace = purge.NAMESPACES[0]
    journal = jobs.segment_records(job, namespace, firestore_client=world.client)
    assert journal
    if start == 'forward':
        assert saved['lease_until'] == saved['due_at']
        for v in versions.values():
            assert v.run(job, generation) == 'in_progress'
        assert _row(world, job) == saved
    assert reader.reconcile() == {}
    _advance(monkeypatch, versions, saved['due_at'])
    key, next_generation = reader.send()
    assert key == job and next_generation > generation
    _reject_stale(versions, world, job, generation)
    assert _row(world, job)['progress'] == saved['progress']
    assert jobs.segment_records(job, namespace, firestore_client=world.client) == journal
    assert reader.run(job, next_generation) == 'purged'
    assert writer.run(job, next_generation) == 'missing'
    _assert_erased(world, ['one'])


def test_rollback_handback_honors_existing_group_cooldown(monkeypatch, world, versions):
    monkeypatch.setenv(scans.SWITCH, 'true')
    leader = world.arm('one')
    forward, rollback = versions['forward'], versions['rollback']
    key, generation = forward.send()
    assert key == leader
    follower = world.arm('two')
    _seed(world, ['one', 'two'])
    with monkeypatch.context() as m:
        m.setattr(purge.queries, 'owner_artifacts', Mock(side_effect=ResourceExhausted('synthetic throttle')))
        assert forward.run(leader, generation) == 'throttled'
    due = _row(world, leader)['due_at']
    monkeypatch.setenv(scans.SWITCH, 'false')
    assert rollback.run(leader, generation) == 'in_progress'
    row = _row(world, leader)
    assert not row['owner_scan'] and row['lease_until'] == row['due_at'] == due
    for job in (leader, follower):
        assert jobs.segment_records(job, purge.NAMESPACES[0], firestore_client=world.client)
    key, follower_gen = rollback.send()
    assert key == follower and rollback.run(key, follower_gen) == 'purged'
    _advance(monkeypatch, versions, due)
    key, next_generation = rollback.send()
    assert key == leader and next_generation > generation
    assert rollback.run(key, next_generation) == 'purged'
    _assert_erased(world, ['one', 'two'])


@pytest.mark.parametrize('start,finish,delay', [('forward', 'rollback', 60), ('rollback', 'forward', 600)])
def test_spent_name_redrives_across_releases(monkeypatch, world, versions, start, finish, delay):
    writer, reader = versions[start], versions[finish]
    job = world.arm('one')
    _seed(world, ['one'])
    now = datetime.now(timezone.utc)
    _advance(monkeypatch, versions, now)
    writer.create.return_value = False  # AlreadyExists, with no live task for the next probe.
    counts = writer.reconcile()
    assert counts['enqueue_failed'] == 0
    assert counts['dispatched'] == int(start == 'rollback')
    assert counts.get('enqueue_duplicate', 0) == int(start == 'forward')
    saved = _row(world, job)
    assert saved['due_at'] == now + timedelta(seconds=delay)
    assert reader.reconcile() == {}
    _advance(monkeypatch, versions, saved['due_at'])
    key, generation = reader.send()
    assert key == job and generation > saved['generation']
    _reject_stale(versions, world, job, saved['generation'])
    assert reader.run(job, generation) == 'purged'
    _assert_erased(world, ['one'])


@pytest.mark.parametrize('release,delay', [('forward', 120), ('rollback', 60)])
def test_enqueue_retry_policy_is_reversible(monkeypatch, world, versions, release, delay):
    v = versions[release]
    job = world.arm('one')
    now = datetime.now(timezone.utc)
    v.create.side_effect = [ResourceExhausted('first'), ResourceExhausted('second'), True]
    for seconds in (60, delay):
        _advance(monkeypatch, versions, now)
        counts = v.reconcile()
        assert counts['enqueue_failed'] == 1 and counts['dispatched'] == 0
        assert bool(counts.get('enqueue_throttled')) == (release == 'forward')
        now += timedelta(seconds=seconds)
        assert _row(world, job)['due_at'] == now
    _advance(monkeypatch, versions, now)
    key, generation = v.send()
    assert key == job and v.run(job, generation) == 'purged'
    assert _row(world, job) is None
