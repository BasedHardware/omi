"""Synthetic Cloud Tasks responses and races with the durable purge reconciler."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import NotFound, ResourceExhausted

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


def test_a_partial_erasure_has_its_own_task_name_and_kind(monkeypatch):
    sent = []
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', lambda *args, **kwargs: sent.append(args))
    monkeypatch.setattr(cloud_tasks, 'conversation_erasure_queues', lambda: ('queue',))
    monkeypatch.setattr(cloud_tasks, '_conversation_batch_purge_handler_url', lambda: 'https://handler')
    monkeypatch.setattr(cloud_tasks, '_invoker_sa', lambda: 'sa')
    cloud_tasks.enqueue_conversation_batch_purge('job', 3, partial_erasure=True)
    cloud_tasks.enqueue_conversation_batch_purge('job', 3, erasure=True)
    assert sent[0][2] != sent[1][2]
    assert sent[0][3] == {'job_id': 'job', 'generation': 3, 'kind': 'partial_erasure'}
