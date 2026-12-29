"""A reconcile delivery that settled a summary and then spent its pass budget re-creates its task at once.

Before, the route answered 409 and the queue retried after its backoff (30 s or more on conversations-v3), so an
owner with a backlog waited that long between summaries. Now the same body is created again, due now, on the queue
that delivered it, under a name derived from the delivery's task name and retry count, and the delivery answers 200.
A refused name, a failed create or a yield with no settled summary keeps the 409 retry.
"""

import hashlib
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Request
from google.api_core.exceptions import ServiceUnavailable
from prometheus_client import REGISTRY

from database import conversations_v3_leases as leases
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import Conflict, pass_budget, service, triggers, wake_attribution
from utils.metrics import OMI_FALLBACK_TOTAL

UID = 'synthetic'
OWNER = hashlib.sha256(UID.encode()).hexdigest()[:32]
TASK = f'conversations-v3-{OWNER}-29953339'
BUILDER = 'conversations-v3'
_REAL_RECONCILE = service.reconcile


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


def deliveries(outcome, name_class='minute', cohort='unknown'):
    """Deliveries counted with this outcome, whatever the write probe measured."""
    return sum(
        wake_attribution.DELIVERIES.labels(name_class, outcome, writes, cohort)._value.get()
        for writes in wake_attribution.DELIVERY_WRITES
    )


def continuations(tasks):
    return [task for task in tasks.created if wake_attribution.name_class(task.name) == 'continue']


@pytest.mark.asyncio
async def test_a_settled_summary_then_a_spent_budget_recreates_the_task_with_short_delay(monkeypatch, tasks):
    settles_then_yields(monkeypatch)
    monkeypatch.setattr(triggers.time, 'time', lambda: 1700000000.2)
    before, continued, yielded = wakes('created'), deliveries('continued'), deliveries('budget_yield')
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert response == {'outcome': 'continued'}
    (task,) = tasks.created
    assert task.queue == BUILDER and task.url == 'https://tasks.test' + triggers.RECONCILE_PATH
    assert triggers.CONTINUATION_DELAY_SECONDS == 3
    assert task.payload == {'uid': UID}
    assert task.at == math.ceil(1700000000.2) + triggers.CONTINUATION_DELAY_SECONDS
    assert wake_attribution.name_class(task.name) == 'continue'
    assert wakes('created') == before + 1
    # The rollout's done check reads the delivery counter: a continued yield is not counted as a 409 yield.
    assert deliveries('continued') == continued + 1
    assert deliveries('budget_yield') == yielded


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
@pytest.mark.parametrize('cohort', ['on', 'passes'])
async def test_a_continuation_counts_in_the_same_cohort_without_another_write_wake(monkeypatch, tasks, cohort):
    settles_then_yields(monkeypatch)
    request = route.ReconcileRequest(uid=UID, c1_cohort=cohort, c1_wake_ms=123)
    wake_count = 'omi_conversations_v3_c1_wake_seconds_count'
    labels = {'c1_cohort': cohort}
    before = REGISTRY.get_sample_value(wake_count, labels) or 0
    assert await route.reconcile(request, delivery(), _retry=0) == {'outcome': 'continued'}
    (task,) = tasks.created
    assert task.payload == {'uid': UID, 'c1_cohort': cohort}

    monkeypatch.setattr(service, 'reconcile', AsyncMock(return_value='committed'))
    count = deliveries('committed', 'continue', cohort)
    response = await route.reconcile(route.ReconcileRequest(**task.payload), delivery(task.name), _retry=0)
    assert response == {'outcome': 'committed'}
    assert deliveries('committed', 'continue', cohort) == count + 1
    assert REGISTRY.get_sample_value(wake_count, labels) == before + 1


@pytest.mark.asyncio
async def test_a_second_delivery_of_the_same_attempt_is_refused_and_keeps_the_queue_retry(monkeypatch, tasks):
    settles_then_yields(monkeypatch)
    before, yielded = wakes('deduped'), deliveries('budget_yield')
    first = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=2)
    again = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=2)
    assert first == {'outcome': 'continued'}
    assert is_retry(again)  # one continuation exists; the duplicate does not start a second pass now
    assert len(tasks.created) == 1
    assert wakes('deduped') == before + 1
    assert deliveries('budget_yield') == yielded + 1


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


def owed(cid, **fields):
    return {'id': cid, 'v3_process_pending': True, **fields}


@pytest.fixture
def backlog(monkeypatch):
    clock = {'now': 0.0}
    written = []
    rows = [owed('a'), owed('b')]
    # Per summary, in order: (seconds it takes, what the pass returns or raises). Past the list: (40, None), one
    # summary that leaves 80 s of the 120 s pass, below the 90 s the next summary's admission needs.
    steps = []
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: clock['now'])
    monkeypatch.setattr(service, 'pending_processing', lambda uid: list(rows))
    monkeypatch.setattr(service, 'python_owns_finalization', lambda row: True)
    monkeypatch.setattr(service, '_load_processing_row', lambda uid, cid: next(r for r in rows if r['id'] == cid))
    monkeypatch.setattr(leases, 'acquire', lambda uid, key, **_: 'token')
    monkeypatch.setattr(service, '_release_reconcile_lease', AsyncMock())
    monkeypatch.setattr(service, '_after_summaries', AsyncMock())

    async def process(uid, row, token, **_):
        seconds, result = steps.pop(0) if steps else (40, None)
        clock['now'] += seconds
        written.append(row['id'])
        if isinstance(result, BaseException):
            raise result
        if result is None or result is True:
            rows.remove(row)  # settled: no longer owed
        return result

    monkeypatch.setattr(service, '_process_leased', process)

    async def reconcile(uid, *, background):
        await service.drain_processing(uid)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    return SimpleNamespace(written=written, steps=steps, rows=rows)


@pytest.mark.asyncio
async def test_a_backlog_owner_gets_the_next_pass_after_unwind_delay(monkeypatch, tasks, backlog):
    monkeypatch.setattr(triggers.time, 'time', lambda: 1700000000.0)
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a']
    assert response == {'outcome': 'continued'}
    (task,) = tasks.created
    assert task.payload == {'uid': UID} and task.at == 1700000000 + triggers.CONTINUATION_DELAY_SECONDS
    # The continuation is the next pass: it writes the next summary.
    response = await route.reconcile(route.ReconcileRequest(**task.payload), delivery(name=task.name), _retry=0)
    assert backlog.written == ['a', 'b']
    assert response == {'outcome': 'committed'}
    assert len(tasks.created) == 1


@pytest.mark.asyncio
async def test_an_end_that_lands_during_a_chain_is_written_by_the_next_pass(tasks, backlog):
    backlog.rows.append(owed('c'))
    assert await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0) == {'outcome': 'continued'}
    # The user ends a conversation while the continuation waits; by document order it is owed last.
    backlog.rows.append(owed('z', v3_derived=True, manual_end=True))
    (task,) = continuations(tasks)
    response = await route.reconcile(route.ReconcileRequest(**task.payload), delivery(name=task.name), _retry=0)
    assert response == {'outcome': 'continued'}
    assert backlog.written == ['a', 'z']  # the End first, not behind the automatic backlog


@pytest.mark.asyncio
async def test_a_backlog_on_the_user_lane_writes_the_end_first_and_hands_background_to_builder(
    monkeypatch, tasks, backlog
):
    backlog.rows.append(owed('z', v3_derived=True, manual_end=True))

    async def reconcile(uid, *, background=False, lane='background'):
        await service.drain_processing(uid, lane=lane)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    request = route.ReconcileRequest(uid=UID, lane='user')
    assert await route.reconcile(request, delivery(queue=BUILDER + '-user'), _retry=0) == {'outcome': 'continued'}
    assert backlog.written == ['z']
    (task,) = continuations(tasks)
    # Manual End settled; the yield happened on a background row, so continuation moves to conversations-v3.
    assert task.queue == BUILDER and task.payload == {'uid': UID}
    response = await route.reconcile(route.ReconcileRequest(**task.payload), delivery(name=task.name), _retry=0)
    assert response == {'outcome': 'continued'}
    assert backlog.written == ['z', 'a']


@pytest.mark.asyncio
async def test_a_user_lane_backlog_with_another_manual_end_continues_on_user_queue(monkeypatch, tasks, backlog):
    backlog.rows.extend([owed('z1', v3_derived=True, manual_end=True), owed('z2', v3_derived=True, manual_end=True)])
    # z1 takes 125s so checkpoint() on z2 raises PassBudgetSpent; z2 takes 40s so admit on 'a' raises.
    backlog.steps.extend([(125, None), (40, None)])

    async def reconcile(uid, *, background=False, lane='background'):
        await service.drain_processing(uid, lane=lane)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    request = route.ReconcileRequest(uid=UID, lane='user')
    assert await route.reconcile(request, delivery(queue=BUILDER + '-user'), _retry=0) == {'outcome': 'continued'}
    assert backlog.written == ['z1']
    (first,) = continuations(tasks)
    assert first.queue == BUILDER + '-user' and first.payload == {'uid': UID, 'lane': 'user'}

    # Second pass settles z2, then yields on background row 'a' -> hands back to builder queue without lane.
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: 0.0)
    clock = {'now': 0.0}
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: clock['now'])

    async def process(uid, row, token, **_):
        seconds, result = backlog.steps.pop(0) if backlog.steps else (40, None)
        clock['now'] += seconds
        backlog.written.append(row['id'])
        if result is None or result is True:
            backlog.rows.remove(row)
        return result

    monkeypatch.setattr(service, '_process_leased', process)
    assert await route.reconcile(
        route.ReconcileRequest(**first.payload),
        delivery(name=first.name, queue=BUILDER + '-user'),
        _retry=0,
    ) == {'outcome': 'continued'}
    assert backlog.written == ['z1', 'z2']
    second = continuations(tasks)[-1]
    assert second.queue == BUILDER and second.payload == {'uid': UID}


@pytest.mark.asyncio
async def test_a_user_lane_yield_after_all_manual_ends_settled_hands_back_to_builder(monkeypatch, tasks, backlog):
    backlog.rows[:] = [owed('z', v3_derived=True, manual_end=True)]
    monkeypatch.setattr(service, '_after_summaries', AsyncMock(side_effect=pass_budget.PassBudgetSpent))

    async def reconcile(uid, *, lane='background'):
        await service.drain_processing(uid, lane=lane)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    request = route.ReconcileRequest(uid=UID, lane='user')
    assert await route.reconcile(request, delivery(queue=BUILDER + '-user'), _retry=0) == {'outcome': 'continued'}
    assert backlog.written == ['z']
    (task,) = continuations(tasks)
    assert task.queue == BUILDER and task.payload == {'uid': UID}


@pytest.mark.asyncio
async def test_a_user_lane_recursive_pass_yield_stays_on_user_queue(monkeypatch, tasks, backlog):
    # Pass 0 settles a manual End (spending the 120 s budget) and finishes drain_processing (marking
    # background_continuation=True), then recurses into _pass=1 (e.g. a mid-pass manual End arrived).
    # Reconcile entry must reset background_continuation=False before its budget checkpoint so yielding
    # on _pass=1 stays on conversations-v3-user instead of being misrouted to conversations-v3.
    backlog.rows[:] = [owed('z', v3_derived=True, manual_end=True)]
    backlog.steps.append((125, None))
    monkeypatch.setattr(service, '_after_summaries', AsyncMock(return_value=None))

    async def reconcile_with_recursion(uid, *, lane='background', _pass=0):
        await service.drain_processing(uid, lane=lane)
        return await _REAL_RECONCILE(uid, lane=lane, _pass=_pass + 1)

    monkeypatch.setattr(service, 'reconcile', reconcile_with_recursion)
    request = route.ReconcileRequest(uid=UID, lane='user')
    assert await route.reconcile(request, delivery(queue=BUILDER + '-user'), _retry=0) == {'outcome': 'continued'}
    assert backlog.written == ['z']
    (task,) = continuations(tasks)
    assert task.queue == BUILDER + '-user' and task.payload == {'uid': UID, 'lane': 'user'}


@pytest.mark.asyncio
async def test_a_summary_that_could_not_begin_is_not_progress(tasks, backlog):
    backlog.steps.append((40, service.NOT_BEGUN))
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a']
    assert is_retry(response)
    assert tasks.created == []


@pytest.mark.asyncio
async def test_a_summary_that_spent_the_budget_itself_is_not_progress(tasks, backlog):
    # The model wait ran past the pass: the attempt is refunded and the summary is still owed. Re-queueing at once
    # would pay for the same model call again with no backoff.
    backlog.steps.append((130, pass_budget.PassBudgetSpent()))
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a']
    assert is_retry(response)
    assert tasks.created == []


@pytest.mark.asyncio
async def test_a_lost_lease_is_not_progress(tasks, backlog):
    # Another worker took the summary: this pass wakes the owner after the race delay, as on main, and the yield at
    # the next admission keeps the queue's backoff.
    backlog.steps.append((40, Conflict('lease_lost')))
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a']
    assert is_retry(response)
    assert continuations(tasks) == []
    assert [wake_attribution.name_class(task.name) for task in tasks.created] == ['minute']  # the self_race wake


@pytest.mark.asyncio
async def test_progress_before_a_summary_that_spends_the_budget_still_continues(tasks, backlog):
    backlog.steps.extend([(10, None), (130, pass_budget.PassBudgetSpent())])
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert backlog.written == ['a', 'b']
    assert response == {'outcome': 'continued'}


@pytest.mark.asyncio
async def test_a_summary_that_left_memory_owed_is_progress(tasks, backlog):
    backlog.steps.append((40, True))
    response = await route.reconcile(route.ReconcileRequest(uid=UID), delivery(), _retry=0)
    assert response == {'outcome': 'continued'}
