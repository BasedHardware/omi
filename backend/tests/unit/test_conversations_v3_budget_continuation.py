"""A reconcile delivery that settled a summary and then spent its pass budget re-creates its task at once.

Before, the route answered 409 and the queue retried after its backoff (30 s or more on conversations-v3), so an
owner with a backlog waited that long between summaries. Now the same body is created again, due now, on the queue
that delivered it, under a name derived from the delivery's task name and retry count, and the delivery answers 200.
A refused name, a failed create or a yield with no settled summary keeps the 409 retry. Production numbers and
rollout: backend/docs/listen_pusher_pipeline/changes/2026-12-13-budget-yield-continuation.md.
"""

import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Request
from google.api_core.exceptions import ServiceUnavailable

from database import conversations_v3_leases as leases
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import pass_budget, service, triggers, wake_attribution
from utils.metrics import OMI_FALLBACK_TOTAL

UID = 'synthetic'
OWNER = hashlib.sha256(UID.encode()).hexdigest()[:32]
TASK = f'conversations-v3-{OWNER}-29953339'
BUILDER = 'conversations-v3'


class Tasks:
    def __init__(self):
        self.created = []
        self.names = set()
        self.error = None

    def enqueue(self, queue, url, task_id, payload, *, schedule_at=None, **_):
        if self.error is not None:
            raise self.error
        if task_id in self.names:
            return False
        self.names.add(task_id)
        self.created.append(SimpleNamespace(queue=queue, url=url, name=task_id, payload=payload, at=schedule_at))
        return True


@pytest.fixture
def tasks(monkeypatch):
    fake = Tasks()
    monkeypatch.setattr(triggers, 'enqueue_named_task', fake.enqueue)
    monkeypatch.setattr(triggers, 'task_base', lambda: 'https://tasks.test')
    monkeypatch.delenv('CONVERSATIONS_V3_TASKS_QUEUE', raising=False)
    monkeypatch.delenv('CONVERSATIONS_V3_PASS_BUDGET', raising=False)
    return fake


def delivery(name=TASK, queue=BUILDER):
    headers = []
    if name is not None:
        headers.append((b'x-cloudtasks-taskname', name.encode()))
    if queue is not None:
        headers.append((b'x-cloudtasks-queuename', queue.encode()))
    return Request({'type': 'http', 'headers': headers})


def settles_then_yields(monkeypatch, *, settled=True):
    calls = []

    async def reconcile(uid, *args, **kwargs):
        calls.append(kwargs)
        if settled:
            pass_budget.settled()
        raise pass_budget.PassBudgetSpent

    monkeypatch.setattr(service, 'reconcile', reconcile)
    monkeypatch.setattr(service, 'run_summary_task', reconcile)
    return calls


def fallbacks(reason):
    return OMI_FALLBACK_TOTAL.labels(
        component='conversations_v3',
        from_mode='budget_continuation',
        to_mode='queue_retry',
        reason=reason,
        outcome='degraded',
    )._value.get()


def wakes(result):
    return wake_attribution.WAKES.labels('budget_continuation', result)._value.get()


def is_retry(response):
    return getattr(response, 'status_code', None) == 409 and b'policy_defer' in response.body


@pytest.mark.asyncio
async def test_a_settled_summary_then_a_spent_budget_recreates_the_task_now(monkeypatch, tasks):
    settles_then_yields(monkeypatch)
    before = wakes('created')
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert response == {'outcome': 'continued'}
    (task,) = tasks.created
    assert task.queue == BUILDER and task.url == 'https://tasks.test' + triggers.RECONCILE_PATH
    assert task.payload == {'uid': UID} and task.at is None  # due now, not after the queue's backoff
    assert wake_attribution.name_class(task.name) == 'continue'
    assert wakes('created') == before + 1


@pytest.mark.parametrize(
    'body, queue',
    [
        (dict(lane='user'), BUILDER + '-user'),
        (dict(stage='summary', cid='c'), BUILDER + '-summary'),
        (dict(stage='summary', cid='c'), BUILDER + '-memory'),
        (dict(trigger='native_manual_ready'), BUILDER),
        (dict(card_wake_ms=(1, 2)), BUILDER),
    ],
)
@pytest.mark.asyncio
async def test_the_continuation_keeps_the_body_and_the_queue_that_delivered_it(monkeypatch, tasks, body, queue):
    settles_then_yields(monkeypatch)
    request = route.ReconcileRequest(uid=UID, **body)
    assert await route.reconcile(request, delivery(queue=queue), _retry=0) == {'outcome': 'continued'}
    (task,) = tasks.created
    assert task.queue == queue
    assert route.ReconcileRequest(**task.payload) == request


@pytest.mark.asyncio
async def test_a_second_delivery_of_the_same_attempt_is_refused_and_keeps_the_queue_retry(monkeypatch, tasks):
    settles_then_yields(monkeypatch)
    before = wakes('deduped')
    first = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=2)
    again = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=2)
    assert first == {'outcome': 'continued'}
    assert is_retry(again)  # one continuation exists; the duplicate does not start a second pass now
    assert len(tasks.created) == 1
    assert wakes('deduped') == before + 1


@pytest.mark.asyncio
async def test_each_retry_and_each_task_gets_its_own_continuation(monkeypatch, tasks):
    settles_then_yields(monkeypatch)
    await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=1)
    continuation = tasks.created[0].name
    # A continuation that settles another summary and yields again chains to a fresh name of the same length.
    await route.reconcile(route.ReconcileRequest(uid=UID), delivery(name=continuation), _retry=0)
    names = [task.name for task in tasks.created]
    assert len(set(names)) == 3
    assert {len(name) for name in names} == {len(continuation)}


@pytest.mark.parametrize(
    'error, reason',
    [(ServiceUnavailable('queue down'), 'enqueue_failed'), (RuntimeError('task env incomplete'), 'enqueue_failed')],
)
@pytest.mark.asyncio
async def test_a_failed_create_falls_back_to_the_queue_retry(monkeypatch, tasks, error, reason):
    settles_then_yields(monkeypatch)
    tasks.error = error
    before, errors = fallbacks(reason), wakes('error')
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert is_retry(response)
    assert fallbacks(reason) == before + 1
    assert wakes('error') == errors + 1


@pytest.mark.parametrize('name, queue', [(None, BUILDER), (TASK, None), (TASK, 'sync-jobs')])
@pytest.mark.asyncio
async def test_an_unnamed_or_foreign_delivery_keeps_the_queue_retry(monkeypatch, tasks, name, queue):
    settles_then_yields(monkeypatch)
    before = fallbacks('input_missing')
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(name=name, queue=queue), _retry=0)
    assert is_retry(response)
    assert tasks.created == []
    assert fallbacks('input_missing') == before + 1


@pytest.mark.asyncio
async def test_a_yield_before_any_settled_summary_keeps_the_queue_retry(monkeypatch, tasks):
    settles_then_yields(monkeypatch, settled=False)
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert is_retry(response)  # no progress: the backoff still paces a pass that cannot finish anything
    assert tasks.created == []


@pytest.mark.asyncio
async def test_progress_does_not_leak_into_the_next_delivery(monkeypatch, tasks):
    settles_then_yields(monkeypatch)
    assert await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0) == {'outcome': 'continued'}
    settles_then_yields(monkeypatch, settled=False)
    assert is_retry(await route.reconcile(route.ReconcileRequest(uid=UID), delivery(name=TASK + '0'), _retry=0))
    assert len(tasks.created) == 1


@pytest.mark.asyncio
async def test_the_pass_budget_kill_switch_keeps_main(monkeypatch, tasks):
    monkeypatch.setenv('CONVERSATIONS_V3_PASS_BUDGET', 'off')
    calls = settles_then_yields(monkeypatch)
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert calls and is_retry(response)
    assert tasks.created == []


# ---- the real drain: one summary settles, the next one's admission spends the budget ---------------------------


@pytest.fixture
def backlog(monkeypatch):
    clock = {'now': 0.0}
    written = []
    rows = [{'id': 'a', 'v3_process_pending': True}, {'id': 'b', 'v3_process_pending': True}]
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: clock['now'])
    monkeypatch.setattr(service, 'pending_processing', lambda uid: rows)
    monkeypatch.setattr(service, 'python_owns_finalization', lambda row: True)
    monkeypatch.setattr(service, '_load_processing_row', lambda uid, cid: next(r for r in rows if r['id'] == cid))
    monkeypatch.setattr(leases, 'acquire', lambda uid, key, **_: 'token')
    monkeypatch.setattr(service, '_release_reconcile_lease', AsyncMock())
    monkeypatch.setattr(service, '_after_summaries', AsyncMock())
    outcome = {'value': None}

    async def process(uid, row, token, **_):
        clock['now'] += 40  # one summary: 80 s of the 120 s pass left, below the 90 s a next summary needs
        written.append(row['id'])
        return outcome['value']

    monkeypatch.setattr(service, '_process_leased', process)

    async def reconcile(uid, *, background):
        await service.drain_processing(uid)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    return SimpleNamespace(written=written, outcome=outcome)


@pytest.mark.asyncio
async def test_a_backlog_owner_gets_the_next_pass_at_once(tasks, backlog):
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a']
    assert response == {'outcome': 'continued'}
    (task,) = tasks.created
    assert task.payload == {'uid': UID} and task.at is None


@pytest.mark.asyncio
async def test_a_summary_that_could_not_begin_is_not_progress(tasks, backlog):
    backlog.outcome['value'] = service.NOT_BEGUN
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a']
    assert is_retry(response)
    assert tasks.created == []


@pytest.mark.asyncio
async def test_a_summary_that_left_memory_owed_is_progress(tasks, backlog):
    backlog.outcome['value'] = True
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert response == {'outcome': 'continued'}
