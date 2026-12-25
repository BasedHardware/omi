"""Day summaries after an owner's delete: who owes a rebuild, how it is dispatched and what a rebuild may store.

The flow itself runs against a real Firestore in tests/integration/test_daily_summary_after_deletion_emulator.py.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import conversation_batch_purge_jobs as purge_jobs
from database import daily_summary_rebuild_jobs as jobs
from routers import users as users_router
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from utils import cloud_tasks
from utils.conversations import deletion_batch_purge
from utils.executors import erasure_executor, llm_executor
from utils.llm.external_integrations import _basic_daily_summary
from utils.other import daily_summary_rebuild as rebuild
from models.daily_summary_payload import DailySummaryDayStatsPayload

SWITCH = 'DAILY_SUMMARY_REBUILD_AFTER_DELETION_ENABLED'
OWNERS = {'deleted_by_owner': True}


def _armed(tombstone, row=None):
    writer, client = MagicMock(), MagicMock()
    jobs.arm(writer, client, 'uid', 'cid', row or {}, tombstone)
    return [call.args[1] for call in writer.set.call_args_list]


def test_only_a_delete_the_owner_made_owes_a_rebuild(monkeypatch):
    (row,) = _armed(OWNERS, {'sync_merged_from': ['cid', 'source', 'source', None, 'a/b']})
    assert row['conversation_id'] == 'cid' and row['source_ids'] == ['source']
    assert row['due_at'] - row['armed_at'] == jobs.DEBOUNCE
    assert _armed({}) == _armed({'deleted_by_owner': 'yes'}) == []
    monkeypatch.setenv(SWITCH, 'off')
    assert _armed(OWNERS) == []


def _due(monkeypatch, *owners):
    rows = [SimpleNamespace(id=f'job-{n}', to_dict=lambda uid=uid: {'uid': uid}) for n, uid in enumerate(owners)]
    asked, claimed, deferred = [], [], []

    def due_jobs(*, collection=purge_jobs.COLLECTION, **_kwargs):
        asked.append(collection)
        return rows if collection == jobs.COLLECTION else []

    monkeypatch.setattr(purge_jobs, 'due_jobs', due_jobs)
    monkeypatch.setattr(purge_jobs, 'claim_dispatch', lambda job, collection: claimed.append(job) or (1, 1))
    monkeypatch.setattr(purge_jobs, 'defer', lambda job, seconds, collection: deferred.append(job))
    return asked, claimed, deferred


def test_one_row_per_owner_is_dispatched_and_the_rest_wait(monkeypatch, purge_tasks):  # noqa: F811
    _asked, _claimed, deferred = _due(monkeypatch, 'a', 'a', 'b', 'a')
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert [(task['job_id'], task['daily_summary']) for task in purge_tasks] == [('job-0', True), ('job-2', True)]
    assert deferred == ['job-1', 'job-3']


def test_a_pass_starts_only_so_many_owners(monkeypatch, purge_tasks):  # noqa: F811
    _due(monkeypatch, *(f'owner-{n}' for n in range(deletion_batch_purge.MAX_SUMMARY_OWNERS_PER_PASS + 5)))
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert len(purge_tasks) == deletion_batch_purge.MAX_SUMMARY_OWNERS_PER_PASS


def test_switched_off_nothing_is_read_or_dispatched(monkeypatch, purge_tasks):  # noqa: F811
    asked, claimed, _deferred = _due(monkeypatch, 'a')
    monkeypatch.setenv(SWITCH, 'false')
    assert deletion_batch_purge.reconcile_conversation_batch_purges() == {}
    assert jobs.COLLECTION not in asked and claimed == [] and purge_tasks == []
    monkeypatch.setattr(jobs, 'claim', MagicMock(side_effect=AssertionError('must not start')))
    assert rebuild.run('job', 1) == 'switched_off'


def test_the_task_carries_only_the_row_id(monkeypatch):
    sent = []
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', lambda *args, **kwargs: sent.append(args))
    cloud_tasks.enqueue_conversation_batch_purge('job', 3, daily_summary=True)
    ((_queue, _url, name, payload),) = sent
    assert name == 'daily-summary-rebuild-job-g3'
    assert payload == {'job_id': 'job', 'generation': 3, 'kind': 'daily_summary'}
    asked = []
    monkeypatch.setattr(cloud_tasks, 'conversation_erasure_queues', lambda: ('queue',))
    monkeypatch.setattr(cloud_tasks, 'named_task_exists', lambda queue, name: asked.append(name) or True)
    assert cloud_tasks.conversation_batch_purge_task_pending('job', 3, daily_summary=True) and asked == [name]


@pytest.mark.parametrize('kind, expected', [('daily_summary', llm_executor), ('session_audio', erasure_executor)])
def test_model_calls_do_not_take_the_workers_of_deletes(monkeypatch, kind, expected):
    used = []

    async def run_blocking(executor, run, *args):
        used.append(executor)
        return 'done'

    async def body():
        return {'job_id': 'job', 'generation': 1, 'kind': kind}

    monkeypatch.setattr(users_router, 'run_blocking', run_blocking)
    response = asyncio.run(users_router.run_conversation_batch_purge(SimpleNamespace(json=body), 0))
    assert response.status_code == 200 and used == [expected]


def test_an_error_leaves_a_run_without_its_message(monkeypatch):
    monkeypatch.setattr(jobs, 'claim', MagicMock(side_effect=RuntimeError('users/uid-1/daily_summaries/s1 secret')))
    with pytest.raises(rebuild.RebuildFailed) as caught:
        rebuild.run('job', 1)
    assert str(caught.value) == 'RuntimeError' and caught.value.__suppress_context__


def _summary(**fields):
    refs = [{'id': 'garden', 'title': 'Garden'}]
    return {'headline': 'A day', 'overview': 'You gardened.', 'conversation_refs': refs, 'highlights': [], **fields}


def test_a_stand_in_for_an_unreadable_reply_is_a_failed_try():
    rebuild._require_usable(_summary())
    stand_in = _basic_daily_summary('2026-12-20', 1, 5, [], [], DailySummaryDayStatsPayload())
    unusable = [
        {},
        {**stand_in, 'conversation_refs': _summary()['conversation_refs']},
        _summary(overview=''),
        _summary(conversation_refs=[]),
    ]
    for fresh in unusable:
        with pytest.raises(rebuild.RebuildFailed):
            rebuild._require_usable(fresh)
    with pytest.raises(ValueError):
        rebuild._require_usable(_summary(highlights='not a list'))


def test_a_task_of_a_deleted_conversation_is_left_out(monkeypatch):
    monkeypatch.setattr(rebuild, 'deleted_ids', lambda uid, ids, client: {'secret'} & set(ids))
    owner = SimpleNamespace(uid='uid', client=None)
    tasks = [{'description': cid, 'source_conversation_id': cid} for cid in ('secret', 'garden', None)]
    fresh = rebuild._without_deleted_tasks(owner, _summary(action_items=tasks, stats={'action_items_count': 3, 'x': 1}))
    assert [task['source_conversation_id'] for task in fresh['action_items']] == ['garden', None]
    assert fresh['stats'] == {'action_items_count': 2, 'action_items_created': 2, 'x': 1}


def test_the_retries_end_within_a_working_day():
    assert sum(rebuild.RETRY_AFTER, timedelta(0)) == timedelta(hours=7, minutes=10) and rebuild.MAX_TRIES == 4


def test_a_try_is_given_back_only_once():
    after = datetime(2026, 12, 25, tzinfo=timezone.utc)
    tries = {'day': {'count': 2, 'after': after}}
    run = jobs.OwnerRun(MagicMock(), 'uid', MagicMock(), 1, 'token', {'job': {}}, tries)
    run.give_back_try('day')
    assert run.tries['day']['count'] == 1
    run.give_back_try('day')
    run.give_back_try('day')
    assert run.tries == {} and json.dumps(run.tries) == '{}'
