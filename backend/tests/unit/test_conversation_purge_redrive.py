"""Synthetic Cloud Tasks responses and races with the durable purge reconciler."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import AlreadyExists, DeadlineExceeded, NotFound, ResourceExhausted, TooManyRequests

from database import conversation_batch_purge_jobs as jobs
from tests.unit.test_conversation_delete_gate_wait import (  # noqa: F401 - shared fixtures
    UID,
    _obligation,
    _plane,
    armed,
    dispatch,
    purge_env,
    tombstone_db,
)
from utils import cloud_tasks
from utils.conversations import deletion_batch_purge as reconcile


def test_generation_uses_exact_server_microseconds_even_when_float_would_round():
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    version = 9_007_199_254_740_993
    snapshot = SimpleNamespace(update_time=epoch + timedelta(microseconds=version))
    assert jobs.next_purge_generation(snapshot, {}) == version
    assert jobs.next_purge_generation(snapshot, {'generation': version + 9}) == version + 10


@pytest.fixture
def queue(monkeypatch, purge_env, dispatch, armed, tombstone_db):
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'demo-purge')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'test')
    tasks = Mock()
    tasks.task_path.side_effect = lambda *args: '/'.join(args)
    tasks.get_task.side_effect = NotFound('spent')
    monkeypatch.setattr(cloud_tasks, '_get_tasks_client', lambda: tasks)
    monkeypatch.setattr(reconcile, 'enqueue_conversation_batch_purge', cloud_tasks.enqueue_conversation_batch_purge)
    monkeypatch.setattr(
        reconcile, 'conversation_batch_purge_task_pending', cloud_tasks.conversation_batch_purge_task_pending
    )

    class State(SimpleNamespace):
        @property
        def row(self):
            return _obligation(tombstone_db, 'c1')

    state = State(tasks=tasks, now=jobs._now(), job=armed)
    monkeypatch.setattr(jobs, '_now', lambda: state.now)
    return state


def test_create_throttle_is_bounded_and_unknowns_remain_separate(queue):
    queue.tasks.create_task.side_effect = [
        TooManyRequests('rate'),
        *[ResourceExhausted('quota') for _ in range(4)],
        TimeoutError('429 in text'),
        DeadlineExceeded('timeout'),
        None,
    ]
    for attempt, delay in enumerate((60, 120, 240, 300, 300, 60, 60), 1):
        counts = reconcile.reconcile_conversation_batch_purges()
        assert counts['enqueue_failed'] == 1 and counts['dispatched'] == 0
        assert counts.get('enqueue_throttled', 0) == int(attempt <= 5)
        assert not counts.get('enqueue_duplicate')
        assert queue.row['attempts'] == attempt
        assert queue.row['due_at'] == queue.now + timedelta(seconds=delay)
        assert reconcile.reconcile_conversation_batch_purges() == {}
        assert queue.tasks.create_task.call_count == attempt
        queue.now = queue.row['due_at']
    assert reconcile.reconcile_conversation_batch_purges()['dispatched'] == 1
    assert queue.row['due_at'] == queue.now + timedelta(seconds=jobs.MAX_REDRIVE_SECONDS)


@pytest.mark.parametrize('fallback', [False, True])
@pytest.mark.parametrize('live', [False, True])
def test_duplicate_is_probed_on_next_pass_and_only_spent_names_replaced(monkeypatch, queue, fallback, live):
    if fallback:
        monkeypatch.setenv('CONVERSATION_ERASURE_TASKS_QUEUE', 'dedicated')
    effects = [NotFound('queue')] if fallback else []
    queue.tasks.create_task.side_effect = [*effects, AlreadyExists('reserved'), None]
    counts = reconcile.reconcile_conversation_batch_purges()
    assert counts['enqueue_duplicate'] == 1 and counts['dispatched'] == counts['enqueue_failed'] == 0
    assert not counts.get('enqueue_throttled')
    original = queue.tasks.create_task.call_args.kwargs['task'].name
    assert '/account-deletion/' in original
    assert queue.row['due_at'] == queue.now + timedelta(seconds=60)
    assert reconcile.reconcile_conversation_batch_purges() == {}
    queue.tasks.get_task.assert_not_called()
    queue.now = queue.row['due_at']
    if live:
        queue.tasks.get_task.side_effect = [*effects, object()]
    counts = reconcile.reconcile_conversation_batch_purges()
    assert counts['queued'] == int(live) and counts['dispatched'] == int(not live)
    assert queue.tasks.get_task.call_args.kwargs['request'].name == original
    assert queue.tasks.create_task.call_count == len(effects) + 1 + int(not live)
    if not live:
        assert queue.tasks.create_task.call_args.kwargs['task'].name.split('/')[-1] != original.split('/')[-1]


@pytest.mark.parametrize('race', ['generation', 'arm', 'lease', 'checkpoint'])
@pytest.mark.parametrize('pending', [False, True])
def test_late_queue_response_cannot_replace_another_schedule(queue, race, pending):
    if pending:
        reconcile.reconcile_conversation_batch_purges()
        queue.now = queue.row['due_at']
    winner = {}

    def concurrent_write(**kwargs):
        generation = queue.row['generation']
        if race == 'generation':
            queue.row['generation'] += 1
        elif race == 'arm':
            queue.row.update(jobs.arm_fields(UID, 'c1'))
        else:
            status, _, token = jobs.begin_run(queue.job, generation)
            assert status == 'run'
            if race == 'checkpoint':
                jobs.finish_run(queue.job, generation, token, 'checkpointed')
        winner.update(queue.row)
        if pending:
            return object()
        raise ResourceExhausted('late throttle')

    (queue.tasks.get_task if pending else queue.tasks.create_task).side_effect = concurrent_write
    reconcile.reconcile_conversation_batch_purges()
    assert queue.row == winner


def test_failed_deferral_leaves_claim_redrive_intact(monkeypatch, queue):
    queue.tasks.create_task.side_effect = [AlreadyExists('reserved'), None]
    with monkeypatch.context() as scoped:
        scoped.setattr(jobs, 'defer', Mock(side_effect=DeadlineExceeded('could not shorten schedule')))
        with pytest.raises(DeadlineExceeded):
            reconcile.reconcile_conversation_batch_purges()
    assert queue.row['due_at'] == queue.now + timedelta(seconds=jobs.REDRIVE_SECONDS)
    queue.now = queue.row['due_at']
    assert reconcile.reconcile_conversation_batch_purges()['dispatched'] == 1
    assert queue.row['attempts'] == 2
