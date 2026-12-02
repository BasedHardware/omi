"""Experiment ``busy_task_retry_answer``: a builder task that finds its owner or conversation busy.

Off (the default) the delivery is answered 503 ``Owner busy; retry``. Cloud Tasks reads a fast 503 as an
overloaded target and slows the whole queue, so tasks of every other account on that queue wait too. On,
per account, the delivery is answered with the expected-retry contract (utils/workers/retry.py): 409
``{"status": "retry", "reason": "locked"}``, which the queue retries with the task's own backoff.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from config import reliability_experiments
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import memory, metrics, service

EXPERIMENT = 'busy_task_retry_answer'
REQUEST = SimpleNamespace(headers=SimpleNamespace(raw=[]))


def busy(task, answer):
    return metrics.TASK_BUSY.labels(task, answer)._value.get()


def test_registered():
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert reliability_experiments.BUSY_TASK_RETRY_ANSWER_FLAG_KEY == EXPERIMENT


CASES = [
    ('summary', dict(uid='u', stage='summary', cid='c'), 'run_summary_task', 'busy'),
    ('summary', dict(uid='u', stage='summary', cid='c'), 'run_summary_task', 'deferred'),
    ('user', dict(uid='u', lane='user'), 'reconcile', 'busy'),
    ('builder', dict(uid='u', trigger='native_manual_ready'), 'reconcile', 'busy'),
]


@pytest.mark.asyncio
@pytest.mark.parametrize('task, body, entry, outcome', CASES)
async def test_off_a_busy_delivery_is_answered_503(monkeypatch, task, body, entry, outcome):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(service, entry, AsyncMock(return_value=outcome))
    before = busy(task, 'busy_503')
    with pytest.raises(HTTPException) as raised:
        await route.reconcile(route.ReconcileRequest(**body), REQUEST, _retry=0)
    assert raised.value.status_code == 503 and raised.value.detail == 'Owner busy; retry'
    assert busy(task, 'busy_503') == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('task, body, entry, outcome', CASES)
async def test_on_a_busy_delivery_is_answered_with_the_retry_contract(monkeypatch, task, body, entry, outcome):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    monkeypatch.setattr(service, entry, AsyncMock(return_value=outcome))
    before = busy(task, 'retry_409')
    answer = await route.reconcile(route.ReconcileRequest(**body), REQUEST, _retry=0)
    assert answer.status_code == 409
    assert json.loads(answer.body) == {'status': 'retry', 'reason': 'locked'}
    assert busy(task, 'retry_409') == before + 1


@pytest.mark.asyncio
async def test_the_switch_is_per_account(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == EXPERIMENT and uid == 'in')
    monkeypatch.setattr(service, 'run_summary_task', AsyncMock(return_value='busy'))
    answer = await route.reconcile(route.ReconcileRequest(uid='in', stage='summary', cid='c'), REQUEST, _retry=0)
    assert answer.status_code == 409
    with pytest.raises(HTTPException) as raised:
        await route.reconcile(route.ReconcileRequest(uid='out', stage='summary', cid='c'), REQUEST, _retry=0)
    assert raised.value.status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
async def test_a_delivery_that_was_not_busy_answers_as_before(monkeypatch, on):
    if on:
        monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    else:
        monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(service, 'run_summary_task', AsyncMock(return_value='done'))
    answer = await route.reconcile(route.ReconcileRequest(uid='u', stage='summary', cid='c'), REQUEST, _retry=0)
    assert answer == {'outcome': 'done'}
    # A background builder wake that meets a busy owner is acknowledged in both arms: another wake follows.
    monkeypatch.setattr(service, 'reconcile', AsyncMock(return_value='busy'))
    assert await route.reconcile(route.ReconcileRequest(uid='u'), REQUEST, _retry=0) == {'outcome': 'busy'}


@pytest.mark.asyncio
async def test_the_memory_task_follows_the_same_rule(monkeypatch):
    monkeypatch.setattr(memory, 'run_task', AsyncMock(return_value='busy'))
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    with pytest.raises(HTTPException) as raised:
        await route.extract_memory(route.MemoryRequest(uid='u', cid='c'), REQUEST, _retry=0)
    assert raised.value.status_code == 503
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    before = busy('memory', 'retry_409')
    answer = await route.extract_memory(route.MemoryRequest(uid='u', cid='c'), REQUEST, _retry=0)
    assert answer.status_code == 409 and json.loads(answer.body) == {'status': 'retry', 'reason': 'locked'}
    assert busy('memory', 'retry_409') == before + 1
