"""Loopback-only purge redrive, including legacy binary and real HTTP handler boundaries."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ResourceExhausted, TooManyRequests

from database import batch_pipeline_conversation_purge as purge
from database import batch_pipeline_conversation_purge_scans as scans
from database import conversation_batch_purge_jobs as jobs
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401
from tests.integration.test_conversation_purge_coalescing_emulator import (
    _assert_erased,
    _dispatch,
    _run,
    _seed,
    world,  # noqa: F401
)
from tests.integration.test_conversation_purge_mixed_version_emulator import _old_run, _row, old  # noqa: F401
from utils.cloud_tasks import CONVERSATION_BATCH_PURGE_PATH, conversation_batch_purge_task_id
from utils.conversations import deletion_batch_purge as reconcile

pytestmark = pytest.mark.integration


def test_create_failures_redrive_the_same_obligation_to_completion(monkeypatch, world):
    monkeypatch.setenv(scans.SWITCH, 'off')
    job = world.arm('one')
    _seed(world, ['one'])
    monkeypatch.setattr(reconcile, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(reconcile, 'conversation_batch_purge_consumer_ready', lambda: True)
    monkeypatch.setattr(reconcile, 'conversation_batch_purge_task_pending', lambda *a, **kw: False)
    create = Mock(side_effect=[False, ResourceExhausted('queue throttle'), True])
    monkeypatch.setattr(reconcile, 'enqueue_conversation_batch_purge', create)
    now = jobs._now()
    monkeypatch.setattr(jobs, '_now', lambda: now)
    for outcome, delay in [('enqueue_duplicate', 60), ('enqueue_throttled', 120)]:
        counts = reconcile.reconcile_conversation_batch_purges()
        assert counts[outcome] == 1 and counts['dispatched'] == 0
        row = _row(world, job)
        assert row['due_at'] == now + timedelta(seconds=delay)
        assert reconcile.reconcile_conversation_batch_purges() == {}
        now = row['due_at']
    assert reconcile.reconcile_conversation_batch_purges()['dispatched'] == 1
    first, second, final = [call.args[1] for call in create.call_args_list]
    assert first < second < final
    assert _run(world, job, first) == _run(world, job, second) == 'superseded'
    assert _run(world, job, final) == 'purged'
    _assert_erased(world, ['one'])


@pytest.mark.parametrize('old_dispatch', [True, False])
@pytest.mark.parametrize('old_consumer', [True, False])
def test_recreation_fence_and_legacy_g1_limit(monkeypatch, world, old, old_dispatch, old_consumer):
    monkeypatch.setenv(scans.SWITCH, 'off')
    job = world.arm('one')
    dispatcher = old.jobs if old_dispatch else jobs
    run = (lambda gen: _old_run(old, world, job, gen)) if old_consumer else (lambda gen: _run(world, job, gen))

    def send():
        return dispatcher.claim_dispatch(job, firestore_client=world.client)[0]

    first = send()
    assert run(first) == 'purged'
    assert world.arm('one') == job
    _seed(world, ['one'])
    second = send()
    names = {conversation_batch_purge_task_id(job, g) for g in (first, second)}
    if old_dispatch:
        # Rollback limit: even the new consumer cannot distinguish these two old payloads.
        assert first == second == 1 and len(names) == 1
        assert run(first) == 'purged'
    else:
        assert second > first > 1 and len(names) == 2
        before = _row(world, job)
        assert run(1) == run(first) == 'superseded'
        assert _row(world, job) == before
        assert run(second) == 'purged'
    assert run(second) == 'missing'
    _assert_erased(world, ['one'])


@pytest.mark.parametrize('mode', ['legacy', 'group', 'switch_off'])
def test_checkpoint_throttle_keeps_cursor_and_each_journal(monkeypatch, world, old, mode):
    grouped = mode != 'legacy'
    monkeypatch.setenv(scans.SWITCH, 'true' if grouped else 'false')
    cids = ['one', 'two'] if grouped else ['one']
    leader, *others = [world.arm(cid) for cid in cids]
    _seed(world, cids)
    generation = _dispatch(world, leader)
    progress_type = scans.ScanProgress if grouped else jobs.RunProgress
    original = progress_type.checkpoint
    saved = {}
    ns = purge.NAMESPACES[0]

    def interrupt(progress, position, **kwargs):
        if position.get('phase') == 'dependents':
            saved['cursor'] = dict(progress.position)
            for job in [leader, *others]:
                saved[job] = jobs.segment_records(job, ns, firestore_client=world.client)
                assert saved[job]
            raise ResourceExhausted('synthetic checkpoint write throttle')
        return original(progress, position, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(progress_type, 'checkpoint', interrupt)
        assert _run(world, leader, generation) == 'throttled'
    row = _row(world, leader)
    assert row['last_outcome'] == 'throttled' and row['attempts'] == 1
    assert row['lease_generation'] is None and row['lease_until'] == row['due_at']
    assert (row['owner_scan']['position'] if grouped else row['progress']) == saved['cursor']
    assert saved['cursor'] and bool(row['run_token']) == grouped
    for job in [leader, *others]:
        assert jobs.segment_records(job, ns, firestore_client=world.client) == saved[job]
    if grouped:
        follower = others[0]
        assert _row(world, follower)['generation'] > 1
        assert _old_run(old, world, follower, 1) == 'superseded'
    if mode == 'switch_off':
        monkeypatch.setenv(scans.SWITCH, 'false')
    assert _old_run(old, world, leader, generation) == 'in_progress'
    assert _run(world, leader, generation) == 'in_progress'
    assert _row(world, leader)['due_at'] == row['due_at']
    assert (
        jobs.claim_dispatch(leader, now=row['due_at'] - timedelta(microseconds=1), firestore_client=world.client)
        is None
    )
    monkeypatch.setattr(jobs, '_now', lambda: row['due_at'])
    monkeypatch.setattr(scans, '_now', lambda: row['due_at'])
    next_gen = _dispatch(world, leader)
    assert _old_run(old, world, leader, generation) == 'superseded'
    assert _run(world, leader, next_gen) == 'purged'
    if mode == 'switch_off':
        assert jobs.segment_records(follower, ns, firestore_client=world.client) == saved[follower]
        assert _old_run(old, world, follower, _dispatch(world, follower)) == 'purged'
    _assert_erased(world, cids)


@pytest.mark.parametrize('failure', ['admission', '504', 'before_commit', 'lost_ack', 'settled', 'rearm'])
def test_handler_only_acks_durable_handoff_or_supersession(monkeypatch, world, failure):
    from routers import users

    monkeypatch.setenv(scans.SWITCH, 'off')
    job = world.arm('one')
    gen = _dispatch(world, job)
    original = jobs.finish_run
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[users.verify_conversation_batch_purge_cloud_tasks_oidc] = lambda: 0

    def fail_work(*args, **kwargs):
        if failure == '504':
            raise DeadlineExceeded('unrelated')
        if failure == 'rearm':
            world.arm('one')
        raise TooManyRequests('throttle')

    def settle(*args, **kwargs):
        if failure == 'before_commit':
            raise ResourceExhausted('settlement refused')
        result = original(*args, **kwargs)
        if failure == 'lost_ack':
            raise DeadlineExceeded('commit response lost')
        return result

    with monkeypatch.context() as scoped, TestClient(app) as client:
        if failure == 'admission':
            scoped.setattr(jobs, 'begin_run', Mock(side_effect=ResourceExhausted('admission')))
        scoped.setattr(purge, 'purge_conversation', fail_work)
        scoped.setattr(jobs, 'finish_run', settle)
        response = client.post(CONVERSATION_BATCH_PURGE_PATH, json={'job_id': job, 'generation': gen})
    row = _row(world, job)
    assert response.status_code == (200 if failure in ('settled', 'rearm') else 500)
    if failure in ('settled', 'lost_ack'):
        assert row['last_outcome'] == 'throttled'
        assert _run(world, job, gen) == 'in_progress'
    elif failure == '504':
        assert row['last_outcome'] == 'failed'
    elif failure == 'rearm':
        assert response.json()['outcome'] == 'superseded'
        assert row['last_outcome'] == 'rearmed'
    else:
        assert not row.get('last_outcome')
    monkeypatch.setattr(jobs, '_now', lambda: row['due_at'])
    assert _run(world, job, _dispatch(world, job)) == 'purged'


def test_post_window_capped_backoff_and_recovery(monkeypatch, world):
    monkeypatch.setenv(scans.SWITCH, 'off')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_late_erasure_execute":100}')
    ref, fields = jobs.post_window_job(world.client, world.uid, 'late')
    world.client.document(f'users/{world.uid}/deleted_conversations/late').set({'id': 'late'})
    ref.set(fields, merge=True)
    now = ref.get().get('post_window_started_at') + jobs.POST_WINDOW_DELAY + timedelta(seconds=1)
    monkeypatch.setattr(jobs, '_now', lambda: now)
    with monkeypatch.context() as scoped:
        work = Mock(side_effect=ResourceExhausted('rate'))
        scoped.setattr(purge, 'purge_conversation', work)
        for attempt, seconds in enumerate((60, 120, 240, 300, 300), 1):
            gen = _dispatch(world, ref.id)
            assert _run(world, ref.id, gen) == 'throttled'
            row = ref.get().to_dict()
            assert 'due_at' not in row and row['attempts'] == attempt
            assert row['post_window_due_at'] == row['lease_until'] == now + timedelta(seconds=seconds)
            assert _run(world, ref.id, gen) == 'in_progress' and work.call_count == attempt
            now = row['post_window_due_at']
    assert _run(world, ref.id, _dispatch(world, ref.id)) == 'purged'
    assert not ref.get().exists


def test_group_throttle_commit_lost_reply_keeps_cooldown(monkeypatch, world):
    leader = world.arm('one')
    world.arm('two')
    generation = _dispatch(world, leader)
    transactional = scans.run_transactional
    committed = []

    def lose_reply(client, operation, **kwargs):
        def settle(transaction):
            operation(transaction)
            committed.append(True)
            raise DeadlineExceeded('lost reply after committed throttle')

        return transactional(client, settle, **kwargs)

    def interrupt(*args, **kwargs):
        scoped.setattr(scans, 'run_transactional', lose_reply)
        raise ResourceExhausted('rate')

    with monkeypatch.context() as scoped:
        scoped.setattr(scans, 'purge_conversations', interrupt)
        with pytest.raises(jobs.RunSuperseded):
            _run(world, leader, generation)
    row = _row(world, leader)
    assert committed == [True] and row['last_outcome'] == 'throttled'
    assert row['lease_until'] == row['due_at'] and row['owner_scan']
    assert _run(world, leader, generation) == 'in_progress'
    monkeypatch.setattr(jobs, '_now', lambda: row['due_at'])
    monkeypatch.setattr(scans, '_now', lambda: row['due_at'])
    assert _run(world, leader, _dispatch(world, leader)) == 'purged'
