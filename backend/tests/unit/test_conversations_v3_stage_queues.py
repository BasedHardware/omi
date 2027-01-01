"""Builder stages on their own queues (utils/conversations/v3/handoff.py, rollout switch ``stage_queues``).

Contract: the switch only chooses where the next stage runs. Off, nothing new is read, written or
enqueued. On, the grouping task enqueues summaries, a summary leaves memory extraction owed and a
memory task does it, and a user's End travels on its own queue. A refused enqueue runs the stage in
the task that tried. Handlers never read the switch, so work in flight survives a flip either way.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import asyncio  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import AsyncMock, MagicMock  # noqa: E402

import httpx  # noqa: E402
import openai  # noqa: E402
import pytest  # noqa: E402
import yaml  # noqa: E402
from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from google.api_core.exceptions import NotFound, ServiceUnavailable  # noqa: E402
from google.protobuf.timestamp_pb2 import Timestamp  # noqa: E402

from config import reliability_experiments, sync_reprocess  # noqa: E402
from database import conversations_v3 as store, conversations_v3_leases as leases  # noqa: E402
from database import conversations_v3_processing as writers  # noqa: E402
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION  # noqa: E402
from database.conversation_markers import ConversationMarkersUnavailable  # noqa: E402
from database.conversation_tombstones import COLLECTION as TOMBSTONES  # noqa: E402
from models.memory_contracts import MemoryExtractionError  # noqa: E402
from utils.conversations import media_disclosure, processing_retry  # noqa: E402
from routers import conversations_v3_tasks as route  # noqa: E402
from utils.conversations import finalizer, lifecycle, process_conversation as processor  # noqa: E402
from utils.conversations.processing_metrics import RETRYABLE_PROCESSING_RESPONSES_TOTAL  # noqa: E402
from utils.conversations.v3 import (
    created,
    handoff,
    live_tail,
    memory,
    pass_budget,
    policy,
    recovery_sweep,
    service,
    summary_wake,
    triggers,
)  # noqa: E402
from utils.llm import working_observations  # noqa: E402
from utils.llm.gateway_error_contract import RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE  # noqa: E402
from utils.observability.reasons import RetryReason  # noqa: E402
from utils.metrics import OMI_FALLBACK_TOTAL  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from tests.unit.test_duplicate_capture_policy import (
    UID as SYNC_UID,
    harness,
    path,
    row as legacy_row,
)  # noqa: E402,F401

AT = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
BACKEND = Path(__file__).resolve().parents[2]
UID = 'synthetic'
C = ('users', UID, 'conversations', 'c')
DELETION_MARKERS = [
    ((ACCOUNT_DELETION_COLLECTION, UID), {'wipe_status': 'pending_deletion'}),
    (('users', UID, TOMBSTONES, 'c'), {}),
]


def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, handoff.FLAG)


def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


def fallbacks():
    return OMI_FALLBACK_TOTAL.labels(
        component='conversations_v3',
        from_mode='stage_queue',
        to_mode='inline',
        reason='enqueue_failed',
        outcome='recovered',
    )._value.get()


def derived(**updates):
    return {
        'id': 'c',
        'v3_derived': True,
        'status': 'completed',
        'home_hidden': False,
        'sync_content_revision': 1,
        'finished_at': AT,
        'transcript_segments': [{'text': 'a real conversation about the plan'}],
        'structured': {'title': 'Plan'},
        **updates,
    }


@pytest.fixture
def strict(monkeypatch):
    client = StrictFirestore()
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)

    def transactional(body):
        def run(tx, *args, **kwargs):
            with client.lock:
                return body(tx, *args, **kwargs)

        return run

    monkeypatch.setattr(store.firestore, 'transactional', transactional)
    monkeypatch.setattr(store, 'decode_row', lambda uid, snapshot, data=None: dict(snapshot.to_dict() or {}))
    return client


@pytest.fixture
def tasks(monkeypatch):
    """Every named task the trigger module creates: (queue, path, name, payload, schedule_at)."""
    seen = []
    missing = set()
    unavailable = set()
    attempted = []
    attempted_ids = []

    def enqueue_named_task(queue, url, task_id, payload, *, schedule_at=None, **_):
        attempted.append((queue, task_id))
        attempted_ids.append(task_id)
        if queue in unavailable:
            raise ServiceUnavailable('Queue temporarily unavailable')
        if queue in missing:
            raise NotFound(f'Queue does not exist: {queue}')
        duplicate = any(row[0] == queue and row[2] == task_id for row in seen)
        seen.append((queue, url.removeprefix('https://builder.invalid'), task_id, dict(payload), schedule_at))
        return not duplicate

    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://builder.invalid')
    monkeypatch.delenv('CONVERSATIONS_V3_TASKS_QUEUE', raising=False)
    monkeypatch.setattr(triggers, 'enqueue_named_task', enqueue_named_task)
    return SimpleNamespace(
        seen=seen,
        missing=missing,
        unavailable=unavailable,
        attempted=attempted,
        attempted_ids=attempted_ids,
    )


@pytest.fixture
def inline(monkeypatch):
    """Blocking helpers run on the test's own thread, so fakes need no locks."""

    async def run(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    for module in (service, memory, handoff, created, recovery_sweep):
        monkeypatch.setattr(module, 'run_blocking', run)


# ---- the table and the switch ---------------------------------------------------------------------


def test_registered_as_a_rollout_switch():
    assert handoff.FLAG == 'stage_queues' and handoff.FLAG in reliability_experiments.EXPERIMENTS


@pytest.mark.parametrize('lane', [handoff.BACKGROUND, handoff.USER])
@pytest.mark.parametrize('stage', [handoff.SUMMARY, handoff.MEMORY])
def test_off_every_stage_runs_in_the_task(monkeypatch, lane, stage):
    off(monkeypatch)
    assert handoff.step(UID, lane, stage) == handoff.RUN
    assert handoff.wake_lane(UID, user_end=True) == handoff.USER
    assert handoff.wake_lane(UID, user_end=False) == handoff.BACKGROUND


def test_on_only_the_user_lane_summary_runs_in_the_task(monkeypatch):
    on(monkeypatch)
    assert {cell: handoff.step(UID, *cell) for cell in handoff.STAGED} == {
        (handoff.BACKGROUND, handoff.SUMMARY): handoff.ENQUEUE,
        (handoff.BACKGROUND, handoff.MEMORY): handoff.ENQUEUE,
        (handoff.USER, handoff.SUMMARY): handoff.RUN,
        (handoff.USER, handoff.MEMORY): handoff.ENQUEUE,
    }
    assert handoff.wake_lane(UID, user_end=True) == handoff.USER
    assert handoff.wake_lane(UID, user_end=False) == handoff.BACKGROUND


def test_the_switch_is_per_account(monkeypatch):
    off(monkeypatch)
    reliability_experiments.configure_resolver(lambda key, uid: (key, uid) == (handoff.FLAG, 'admitted'))
    try:
        assert handoff.staged('admitted') is True and handoff.staged('other') is False
    finally:
        reliability_experiments.configure_resolver(None)


def test_queue_names_follow_the_builder_queue(monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_TASKS_QUEUE', raising=False)
    assert [triggers.queue(kind) for kind in (None, handoff.SUMMARY, handoff.MEMORY, handoff.USER)] == [
        'conversations-v3',
        'conversations-v3-summary',
        'conversations-v3-memory',
        'conversations-v3-user',
    ]
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_QUEUE', 'staging-conversations-v3')
    assert triggers.queue(handoff.USER) == 'staging-conversations-v3-user'


@pytest.mark.asyncio
async def test_hand_off_enqueues_or_runs_by_the_table(monkeypatch):
    enqueue, run = MagicMock(), AsyncMock(return_value='done')
    off(monkeypatch)
    assert await handoff.hand_off(UID, handoff.BACKGROUND, handoff.SUMMARY, enqueue=enqueue, run=run) == 'done'
    enqueue.assert_not_called()
    on(monkeypatch)
    assert await handoff.hand_off(UID, handoff.BACKGROUND, handoff.SUMMARY, enqueue=enqueue, run=run) == 'enqueue'
    enqueue.assert_called_once_with()
    run.assert_awaited_once_with()
    assert await handoff.hand_off(UID, handoff.USER, handoff.SUMMARY, enqueue=enqueue, run=run) == 'done'
    enqueue.assert_called_once_with()


@pytest.mark.asyncio
async def test_a_refused_enqueue_runs_the_stage_now_and_is_counted(monkeypatch):
    on(monkeypatch)
    before = fallbacks()
    run = AsyncMock(return_value='done')
    refused = MagicMock(side_effect=NotFound('Queue does not exist'))
    assert await handoff.hand_off(UID, handoff.BACKGROUND, handoff.MEMORY, enqueue=refused, run=run) == 'done'
    run.assert_awaited_once_with()
    assert fallbacks() == before + 1


# ---- builder wakes --------------------------------------------------------------------------------


def test_off_user_end_wakes_still_use_the_user_queue_while_background_wakes_stay_on_builder(monkeypatch, tasks):
    off(monkeypatch)
    triggers.enqueue(UID, source='manual_end', manual_end_id='end-1')
    triggers.enqueue(UID, source='native_ready', native_manual_ready=('c', 3))
    triggers.enqueue(UID, source='finish_landed', finish_wake=('cut-1', AT))
    triggers.enqueue(UID, source='speech_write')
    assert [(queue, url, payload) for queue, url, _, payload, _ in tasks.seen] == [
        ('conversations-v3-user', triggers.RECONCILE_PATH, {'uid': UID, 'lane': 'user'}),
        (
            'conversations-v3-user',
            triggers.RECONCILE_PATH,
            {'uid': UID, 'trigger': 'native_manual_ready', 'lane': 'user'},
        ),
        (
            'conversations-v3-user',
            triggers.RECONCILE_PATH,
            {'uid': UID, 'finish_landed_at': AT.isoformat(), 'lane': 'user'},
        ),
        ('conversations-v3', triggers.RECONCILE_PATH, {'uid': UID}),
    ]


def test_on_a_user_end_wake_travels_on_the_user_queue(monkeypatch, tasks):
    on(monkeypatch)
    triggers.enqueue(UID, source='manual_end', manual_end_id='end-1')
    triggers.enqueue(UID, source='native_ready', native_manual_ready=('c', 3))
    triggers.enqueue(UID, source='speech_write')
    assert [(queue, url, payload) for queue, url, _, payload, _ in tasks.seen] == [
        ('conversations-v3-user', triggers.RECONCILE_PATH, {'uid': UID, 'lane': 'user'}),
        (
            'conversations-v3-user',
            triggers.RECONCILE_PATH,
            {'uid': UID, 'trigger': 'native_manual_ready', 'lane': 'user'},
        ),
        ('conversations-v3', triggers.RECONCILE_PATH, {'uid': UID}),
    ]


@pytest.mark.parametrize('stage_queues', [False, True])
def test_on_a_missing_user_queue_sends_the_wake_as_before(monkeypatch, tasks, stage_queues):
    on(monkeypatch) if stage_queues else off(monkeypatch)
    tasks.missing.add('conversations-v3-user')
    before = fallbacks()
    triggers.enqueue(UID, source='manual_end', manual_end_id='end-1')
    tasks.missing.clear()
    # Compare payload/name with an ordinary non-End wake on the builder queue.
    triggers.enqueue(UID, source='speech_write')
    fallback_row, ordinary_row = tasks.seen
    assert fallback_row[0] == ordinary_row[0] == 'conversations-v3'
    assert fallback_row[3] == {'uid': UID}
    assert fallbacks() == before + 1


def test_stage_task_names_change_only_with_the_work(monkeypatch, tasks):
    monkeypatch.setattr(triggers, '_stage_task_id', lambda stage, uid, cid, stamp: f'{stage}-{cid}-{stamp}')
    owed = derived(v3_process_pending=True)
    assert triggers.enqueue_summary(UID, owed, source='summary_handoff') is True
    assert (
        triggers.enqueue_summary(UID, owed, source='summary_handoff') is False
    )  # the same hand-off made twice is one task
    assert triggers.enqueue_summary(UID, {**owed, 'sync_content_revision': 2}, source='summary_handoff') is True
    assert triggers.enqueue_summary(UID, {**owed, 'v3_process_attempts': 1}, source='summary_handoff') is True
    assert triggers.enqueue_summary(UID, {**owed, 'v3_process_retry_after': AT}, source='summary_handoff') is True
    assert {(queue, url) for queue, url, _, _, _ in tasks.seen} == {
        ('conversations-v3-summary', triggers.RECONCILE_PATH),
    }
    assert tasks.seen[0][3] == {'uid': UID, 'stage': 'summary', 'cid': 'c'}


def test_memory_task_names_coalesce_by_owner_until_dispatch(monkeypatch, tasks):
    clock = MagicMock()
    monkeypatch.setattr(triggers, 'datetime', clock)
    clock.now.return_value = AT
    assert triggers.enqueue_memory(UID) is True
    assert triggers.enqueue_memory(UID) is False
    assert triggers.enqueue_memory('other') is True
    first, duplicate, other = tasks.seen
    assert first == duplicate
    assert first[2] != other[2]
    assert first[:2] == ('conversations-v3-memory', triggers.MEMORY_PATH)
    assert first[3] == {'uid': UID}
    assert AT.timestamp() < first[4] <= AT.timestamp() + 15

    clock.now.return_value = datetime.fromtimestamp(first[4], timezone.utc)
    assert triggers.enqueue_memory(UID) is True
    assert tasks.seen[-1][4] == first[4] + 15


def test_a_summary_takes_the_queue_of_who_is_waiting_for_it(tasks):
    """User-ended: the user queue, rewrite or not. Automatic: first summaries before rewrites."""
    assert handoff.summary_queue(user_ended=False, rewrite=False) == handoff.SUMMARY
    assert handoff.summary_queue(user_ended=False, rewrite=True) == handoff.MEMORY
    assert handoff.summary_queue(user_ended=True, rewrite=False) == handoff.USER
    assert handoff.summary_queue(user_ended=True, rewrite=True) == handoff.USER
    first = derived(id='first', v3_process_pending=True)
    rewrite = derived(id='rewrite', v3_process_pending=True, v3_rewrites=1)
    triggers.enqueue_summary(UID, first, source='summary_handoff')
    triggers.enqueue_summary(UID, {**first, 'v3_rewrites': 0}, source='summary_handoff')
    triggers.enqueue_summary(UID, rewrite, source='summary_handoff')
    triggers.enqueue_summary(
        UID, {**rewrite, 'id': 'ended', 'manual_end': True}, source='summary_handoff', user_ended=True
    )
    assert [(queue, url, payload) for queue, url, _, payload, _ in tasks.seen] == [
        ('conversations-v3-summary', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'first'}),
        ('conversations-v3-summary', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'first'}),
        # The lowest-priority queue, and still a summary task on the reconcile route.
        ('conversations-v3-memory', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'rewrite'}),
        ('conversations-v3-user', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'ended'}),
    ]


def test_stage_task_names_are_valid_cloud_tasks_ids_and_carry_no_raw_ids(tasks):
    triggers.enqueue_summary(
        'owner/with:odd chars', derived(id='conversation id', v3_process_pending=True), source='summary_handoff'
    )
    triggers.enqueue_memory('owner/with:odd chars')
    for _, _, name, _, _ in tasks.seen:
        assert set(name) <= set('abcdefghijklmnopqrstuvwxyz0123456789-') and len(name) < 200
        assert 'owner' not in name and 'conversation id' not in name


def test_a_memory_retry_goes_to_the_builder_queue_later(tasks):
    retry_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    triggers.enqueue_memory(UID)
    triggers.enqueue_memory(UID, retry_at=retry_at)
    first, retry = tasks.seen
    assert first[0] == 'conversations-v3-memory'
    assert retry[:2] == ('conversations-v3', triggers.MEMORY_PATH)
    assert retry_at.timestamp() < retry[4] <= retry_at.timestamp() + 15
    assert retry[2] != first[2]


# ---- the grouping task hands summaries off --------------------------------------------------------


@pytest.fixture
def drain(monkeypatch, inline, tasks):
    """service.drain_processing over two owed rows: one a user ended, one that closed by itself."""
    rows = [
        derived(id='auto', v3_process_pending=True),
        derived(id='ended', v3_process_pending=True, manual_end=True),
    ]
    monkeypatch.setattr(service, 'pending_processing', lambda uid: [dict(row) for row in rows])
    monkeypatch.setattr(service, '_load_processing_row', lambda uid, cid: next(r for r in rows if r['id'] == cid))
    monkeypatch.setattr(leases, 'acquire', lambda uid, key: 'token')
    monkeypatch.setattr(leases, 'release', lambda uid, key, token: None)
    processed, lanes = [], []
    state = SimpleNamespace(arms_memory=None)

    async def process(uid, row, token, lane=handoff.BACKGROUND):
        processed.append(row['id'])
        lanes.append(lane)
        # What service._process returns: True when the pass left memory extraction owed on the row.
        staged = handoff.staged(uid) if state.arms_memory is None else state.arms_memory
        return True if staged else None

    monkeypatch.setattr(service, '_process_leased', process)
    monkeypatch.setattr(created, 'deliver', AsyncMock())
    deliver = AsyncMock()
    monkeypatch.setattr(memory, 'deliver', deliver)
    return SimpleNamespace(processed=processed, lanes=lanes, memory=deliver, tasks=tasks, state=state)


@pytest.mark.asyncio
async def test_off_the_grouping_task_writes_every_summary_and_reads_no_memory_marker(monkeypatch, drain):
    off(monkeypatch)
    await service.drain_processing(UID)
    assert drain.processed == ['ended', 'auto'] and drain.tasks.seen == []  # the conversation the user ended first
    drain.memory.assert_not_awaited()
    created.deliver.assert_awaited_once_with(UID)


@pytest.mark.asyncio
async def test_on_the_grouping_task_enqueues_one_summary_task_per_conversation(monkeypatch, drain):
    on(monkeypatch)
    await service.drain_processing(UID)
    await service.drain_processing(UID)  # the next minute's pass finds the same rows still owed
    assert drain.processed == []
    created_tasks = [(queue, payload['cid']) for queue, _, name, payload, _ in drain.tasks.seen]
    # The user-ended conversation's summary does not wait behind automatic ones: it takes the user queue.
    assert created_tasks[:2] == [('conversations-v3-user', 'ended'), ('conversations-v3-summary', 'auto')]
    assert drain.tasks.seen[0][3] == {'uid': UID, 'stage': 'summary', 'cid': 'ended'}
    assert len({name for _, _, name, _, _ in drain.tasks.seen}) == 2  # the second pass repeated both names
    drain.memory.assert_not_awaited()  # no summary was written here, so no marker query is paid here


@pytest.mark.asyncio
async def test_on_an_automatic_rewrite_is_handed_to_the_lowest_priority_queue(monkeypatch, drain):
    on(monkeypatch)
    rows = [
        derived(id='auto', v3_process_pending=True, v3_rewrites=1),
        derived(id='ended', v3_process_pending=True, v3_rewrites=1, manual_end=True),
    ]
    monkeypatch.setattr(service, 'pending_processing', lambda uid: [dict(row) for row in rows])
    await service.drain_processing(UID)
    assert drain.processed == []
    assert [(queue, payload) for queue, _, _, payload, _ in drain.tasks.seen] == [
        ('conversations-v3-user', {'uid': UID, 'stage': 'summary', 'cid': 'ended'}),
        ('conversations-v3-memory', {'uid': UID, 'stage': 'summary', 'cid': 'auto'}),
    ]


@pytest.mark.asyncio
async def test_off_a_rewrite_is_written_in_the_grouping_task_like_any_summary(monkeypatch, drain):
    off(monkeypatch)
    monkeypatch.setattr(
        service, 'pending_processing', lambda uid: [derived(id='auto', v3_process_pending=True, v3_rewrites=1)]
    )
    await service.drain_processing(UID)
    assert drain.processed == ['auto'] and drain.tasks.seen == []


@pytest.mark.asyncio
async def test_on_the_user_lane_writes_only_the_user_ended_summary_here_and_first(monkeypatch, drain):
    on(monkeypatch)
    await service.drain_processing(UID, lane=handoff.USER)
    assert (drain.processed, drain.lanes) == (['ended'], [handoff.USER])
    assert [(queue, payload['cid']) for queue, _, _, payload, _ in drain.tasks.seen] == [
        ('conversations-v3-summary', 'auto')
    ]
    drain.memory.assert_awaited_once_with(UID, lane=handoff.USER)


@pytest.mark.asyncio
async def test_off_the_user_lane_still_runs_background_summaries_and_memories_inline(monkeypatch, drain):
    off(monkeypatch)
    await service.drain_processing(UID, lane=handoff.USER)
    assert (drain.processed, drain.lanes) == (['ended', 'auto'], [handoff.USER, handoff.BACKGROUND])
    assert drain.tasks.seen == []
    drain.memory.assert_not_awaited()


@pytest.mark.asyncio
async def test_on_a_missing_summary_queue_writes_the_summary_in_the_grouping_task(monkeypatch, drain):
    on(monkeypatch)
    drain.tasks.missing.update({'conversations-v3-summary', 'conversations-v3-user'})
    before = fallbacks()
    await service.drain_processing(UID)
    assert drain.processed == ['ended', 'auto'] and drain.tasks.seen == []
    assert fallbacks() == before + 2
    drain.memory.assert_awaited_once_with(UID)  # those passes armed the marker: it is served from here


@pytest.mark.asyncio
async def test_a_conversation_held_by_another_worker_is_left_and_the_owner_woken(monkeypatch, drain):
    off(monkeypatch)
    monkeypatch.setattr(leases, 'acquire', lambda uid, key: None if key == 'summary-auto' else 'token')
    await service.drain_processing(UID)
    assert drain.processed == ['ended']
    assert [(queue, payload) for queue, _, _, payload, _ in drain.tasks.seen] == [('conversations-v3', {'uid': UID})]
    assert await service.summarise(UID, 'auto') == 'busy'


@pytest.mark.asyncio
async def test_a_summary_task_serves_the_conversation_whatever_the_switch_says(monkeypatch, drain):
    """Flipped off with the task in flight: the handler still writes the summary, memories included."""
    off(monkeypatch)
    assert await service.run_summary_task(UID, 'auto') == 'done'
    assert drain.processed == ['auto']
    drain.memory.assert_not_awaited()  # the pass extracted its memories itself: nothing is owed
    monkeypatch.setattr(service, '_load_processing_row', lambda uid, cid: derived(id=cid))
    assert await service.run_summary_task(UID, 'auto') == 'done'  # already settled: nothing to write
    assert drain.processed == ['auto']
    created.deliver.assert_awaited_with(UID)


@pytest.mark.asyncio
async def test_a_summary_task_that_left_memory_owed_starts_it(monkeypatch, drain):
    on(monkeypatch)
    assert await service.run_summary_task(UID, 'auto') == 'done'
    drain.memory.assert_awaited_once_with(UID)


@pytest.mark.asyncio
async def test_switched_off_mid_pass_the_armed_marker_is_still_served(monkeypatch, drain):
    """The pass read the switch on and armed the marker; by the hand-off it reads off: extract here."""
    off(monkeypatch)
    drain.state.arms_memory = True
    await service.drain_processing(UID)
    drain.memory.assert_awaited_once_with(UID)


@pytest.mark.asyncio
async def test_a_summary_task_that_could_not_begin_asks_for_a_retry(monkeypatch, drain, request_):
    """Not due yet, or its source is being repaired: a 200 would let the finished task name hold the work back."""

    async def not_now(uid, row, token, lane=handoff.BACKGROUND):
        return service.NOT_BEGUN

    monkeypatch.setattr(service, '_process_leased', not_now)
    assert await service.run_summary_task(UID, 'auto') == 'deferred'
    drain.memory.assert_not_awaited()
    response = await route.reconcile(route.ReconcileRequest(uid=UID, stage='summary', cid='auto'), request_, _retry=0)
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'locked'}
    await service.drain_processing(UID)  # in the grouping task it is left for the owner's next pass, as before
    assert drain.tasks.seen == []


def test_a_pass_that_cannot_begin_says_so_and_a_terminal_row_is_settled(monkeypatch, summary_pass):
    off(monkeypatch)
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: False)
    assert service._process('u', owed_row(), 'token') == service.NOT_BEGUN
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: writers.TERMINAL)
    assert service._process('u', owed_row(), 'token') is None
    assert summary_pass.settled is None


@pytest.mark.asyncio
async def test_a_busy_summary_task_does_nothing_and_says_so(monkeypatch, drain):
    monkeypatch.setattr(leases, 'acquire', lambda uid, key: None)
    assert await service.run_summary_task(UID, 'auto') == 'busy'
    assert drain.processed == []
    drain.memory.assert_not_awaited()


# ---- the sweep ------------------------------------------------------------------------------------


def test_off_the_sweep_wakes_the_builder_for_an_owed_summary(monkeypatch, tasks):
    off(monkeypatch)
    assert service._sweep_summary_task(UID, 'auto', {'v3_process_pending': True, 'sync_content_revision': 3}) is False
    assert tasks.seen == []


def test_on_the_sweep_re_creates_the_summary_task_instead_of_waking_the_builder(monkeypatch, tasks):
    on(monkeypatch)
    raw = {'v3_process_pending': True, 'sync_content_revision': 3, 'v3_derived': True}
    assert service._sweep_summary_task(UID, 'auto', raw) is True
    assert service._sweep_summary_task(UID, 'auto', raw) is True  # still waiting: the duplicate is refused
    assert service._sweep_summary_task(UID, 'ended', {**raw, 'manual_end': True}) is True
    assert service._sweep_summary_task(UID, 'rewrite', {**raw, 'v3_rewrites': 1}) is True
    assert service._sweep_summary_task(UID, 'ended-rewrite', {**raw, 'v3_rewrites': 1, 'manual_end': True}) is True
    assert [(queue, payload) for queue, _, _, payload, _ in tasks.seen] == [
        ('conversations-v3-summary', {'uid': UID, 'origin': 'sweep', 'stage': 'summary', 'cid': 'auto'}),
        ('conversations-v3-summary', {'uid': UID, 'origin': 'sweep', 'stage': 'summary', 'cid': 'auto'}),
        ('conversations-v3-user', {'uid': UID, 'origin': 'sweep', 'stage': 'summary', 'cid': 'ended'}),
        # The same queues the grouping task would choose: an automatic rewrite waits behind everything.
        ('conversations-v3-memory', {'uid': UID, 'origin': 'sweep', 'stage': 'summary', 'cid': 'rewrite'}),
        ('conversations-v3-user', {'uid': UID, 'origin': 'sweep', 'stage': 'summary', 'cid': 'ended-rewrite'}),
    ]
    assert tasks.seen[0][2] == tasks.seen[1][2]
    # The same name the grouping task gave it: a sweep never adds a second task for work already queued.
    triggers.enqueue_summary(UID, {**raw, 'id': 'auto'}, source='summary_handoff')
    assert tasks.seen[-1][2] == tasks.seen[0][2]


@pytest.mark.asyncio
async def test_sweep_origin_follows_the_builder_and_summary_but_never_the_next_request(monkeypatch, drain, request_):
    on(monkeypatch)
    triggers.enqueue(UID, source='sweep')
    payload = drain.tasks.seen[-1][3]
    assert payload['origin'] == 'sweep'

    async def reconcile(uid, **kwargs):
        await service.drain_processing(uid)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    prepare = MagicMock(return_value=True)
    monkeypatch.setattr(writers, 'prepare_sweep_summary', prepare)
    await route.reconcile(route.ReconcileRequest(**payload), request_, _retry=0)
    assert prepare.call_count == 2
    summary = drain.tasks.seen[-1][3]
    assert summary['origin'] == 'sweep' and summary['stage'] == 'summary'
    prepare.return_value = False
    await route.reconcile(route.ReconcileRequest(**summary), request_, _retry=0)
    assert not drain.processed and prepare.call_count == 3
    await route.reconcile(route.ReconcileRequest(uid=UID, stage='summary', cid='auto'), request_, _retry=0)
    assert drain.processed == ['auto'] and prepare.call_count == 3


def test_on_a_missing_summary_queue_leaves_the_sweep_to_wake_the_builder(monkeypatch, tasks):
    on(monkeypatch)
    tasks.missing.add('conversations-v3-summary')
    before = fallbacks()
    assert service._sweep_summary_task(UID, 'auto', {'v3_process_pending': True}) is False
    assert fallbacks() == before + 1


class SweepQuery(StrictFirestore):
    """The sweep's collection-group scans."""

    def __init__(self, owed, memory_owed=(), *, documents=None):
        super().__init__(documents)
        self.query_rows = {'v3_process_pending': owed, writers.MEMORY_PENDING_FIELD: memory_owed}
        self.field = None

    def collection_group(self, name):
        return self

    def where(self, *, filter):
        self.field = filter.field_path
        return self

    def order_by(self, *args):
        return self

    limit = select = start_after = order_by

    def count(self):
        return SimpleNamespace(get=lambda **_: [[SimpleNamespace(value=0)]])

    def stream(self):
        return list(self.query_rows.get(self.field, ()))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('reclaim', 'retirement_fails', 'writes'),
    # Reclamation follows its own switch only: parts retired while writes are off still drain.
    [('off', False, 'on'), ('on', False, 'on'), ('on', True, 'on'), ('on', False, 'off')],
)
async def test_the_sweep_counts_an_owner_whose_summary_it_re_queued(
    monkeypatch, inline, tasks, reclaim, retirement_fails, writes
):
    finished = datetime.now(timezone.utc)

    def doc(uid, cid, **row):
        path = f'users/{uid}/conversations/{cid}'
        return SimpleNamespace(
            reference=SimpleNamespace(path=path),
            to_dict=lambda: {'v3_process_pending': True, 'finished_at': finished, **row},
        )

    owed = [doc('staged', 'a', v3_derived=True), doc('staged', 'b', v3_derived=True), doc('plain', 'c')]
    monkeypatch.setattr(store, 'get_firestore_client', lambda: SweepQuery(owed))
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)
    off(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', writes)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all' if writes == 'on' else '')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_RECLAIM', reclaim)
    reliability_experiments.configure_resolver(lambda key, uid: (key, uid) == (handoff.FLAG, 'staged'))
    woken = []
    retirement_calls = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **_: woken.append(uid))

    def retire(now, *, firestore_client, raise_on_error):
        assert firestore_client is None and not raise_on_error
        retirement_calls.append(now)
        if retirement_fails:
            raise ValueError('invalid retirement checkpoint')

    monkeypatch.setattr(recovery_sweep.transcript_part_retirement, 'sweep_due_parts', retire)
    try:
        assert await service.sweep() == 2  # both owners had work started for them
    finally:
        reliability_experiments.configure_resolver(None)
    assert len(retirement_calls) == (1 if reclaim == 'on' else 0)
    assert woken == ['plain']  # the builder is woken only for the owner outside the rollout
    assert [(queue, payload['cid']) for queue, _, _, payload, _ in tasks.seen] == [
        ('conversations-v3-summary', 'a'),
        ('conversations-v3-summary', 'b'),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('as_protobuf', [False, True])
async def test_sweep_redrives_an_old_memory_marker_with_the_flag_off(monkeypatch, inline, tasks, as_protobuf):
    now = datetime.now(timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now

    monkeypatch.setattr(triggers, 'datetime', Clock)

    def doc(cid, age, **updates):
        path = f'users/{UID}/conversations/{cid}'
        row = derived(**writers.memory_patch('h1'))
        updated_at = now - timedelta(minutes=age)
        if as_protobuf:
            stamp = Timestamp()
            stamp.FromDatetime(updated_at)
            updated_at = stamp
        return SimpleNamespace(
            reference=SimpleNamespace(path=path),
            update_time=updated_at,
            to_dict=lambda: {**row, **updates},
        )

    off(monkeypatch)
    before = redrives('redriven')
    triggers.enqueue_memory(UID)
    owed = [
        doc('old', 20),
        doc('fresh', 1),
        doc('rewriting', 20, v3_process_pending=True),
        doc('claimed', 20, v3_memory_claim_until=now + timedelta(minutes=1)),
    ]
    monkeypatch.setattr(store, 'get_firestore_client', lambda: SweepQuery([], owed))
    await service.sweep()
    await service.sweep()
    original, redrive, duplicate = tasks.seen
    assert redrive[0:2] == ('conversations-v3-memory', triggers.MEMORY_PATH)
    assert redrive[3] == original[3] == {'uid': UID}
    assert redrive[2] != original[2] and duplicate[2] == redrive[2]
    assert redrives('redriven') == before + 1


@pytest.mark.asyncio
async def test_missing_memory_revision_does_not_skip_pending_work(inline, tasks):
    now = datetime.now(timezone.utc)
    snapshot = stale_memory_snapshot(now)
    snapshot.update_time = None
    await memory.redrive_pending(SweepQuery([], [snapshot]), now)
    assert tasks.seen[0][3] == {'uid': UID}


@pytest.mark.asyncio
@pytest.mark.parametrize('truncated', [False, True])
async def test_legacy_user_task_reports_bounded_page(monkeypatch, inline, caplog, truncated):
    def doc(uid, *, recording=False, derived=False, hour=0):
        return SimpleNamespace(
            reference=SimpleNamespace(path=f'users/{uid}/conversations/c'),
            to_dict=lambda: {'created_at': AT + timedelta(hours=hour), 'recording': recording, 'v3_derived': derived},
        )

    rows = [doc('legacy'), doc('recording'), doc('recording', recording=True, hour=1), doc('derived', derived=True)]
    if truncated:
        rows += [rows[-1]] * (10000 - len(rows)) + [doc('sentinel')]
    query = MagicMock()
    query.where.return_value = query.select.return_value = query.limit.return_value = query
    query.stream.return_value = iter(rows)
    client = SimpleNamespace(collection_group=lambda _: query)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
    gauge = MagicMock()
    monkeypatch.setattr(service.metrics, 'NON_V3', gauge)

    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.verify_cloud_tasks_oidc] = lambda: 0
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as http:
        response = await http.post('/v1/conversations-v3/legacy-users')
    assert response.status_code == 200
    payload = response.json()
    query.limit.assert_called_once_with(10001)
    gauge.set.assert_called_once_with(1)
    assert payload['active_legacy_users'] == 1
    assert payload.get('truncated', False) is truncated
    assert payload.get('lower_bound', False) is truncated
    assert ('legacy_user_measurement_truncated' in caplog.text) is truncated


def redrives(outcome):
    return memory.metrics.MEMORY_EXTRACTIONS.labels(outcome)._value.get()


def stale_memory_snapshot(now, **updates):
    return SimpleNamespace(
        reference=SimpleNamespace(path='/'.join(C)),
        update_time=now - timedelta(minutes=20),
        to_dict=lambda: derived(**writers.memory_patch('h1'), **updates),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('marker_path, marker', DELETION_MARKERS)
@pytest.mark.parametrize('rewrite_pending', [False, True])
async def test_sweep_and_claim_clear_deleting_memory_sources(
    inline, tasks, strict, marker_path, marker, rewrite_pending
):
    now = datetime.now(timezone.utc)
    strict.rows[C] = derived(**writers.memory_patch('h1'), v3_process_pending=rewrite_pending)
    strict.rows[marker_path] = marker
    client = SweepQuery([], [stale_memory_snapshot(now, v3_process_pending=rewrite_pending)], documents=strict.rows)

    await memory.redrive_pending(client, now)
    assert tasks.attempted == []
    assert client.rows[C]['v3_memory_pending'] is False
    assert writers.claim_memory(UID, 'c', firestore_client=strict) is None
    assert strict.rows[C]['v3_memory_attempts'] == 0
    assert strict.rows[C]['v3_memory_pending'] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'stage_missing, builder_unavailable, expected_outcome, expected_attempts',
    [
        (True, False, 'redrive_fallback', ['conversations-v3-memory', 'conversations-v3']),
        (True, True, 'redrive_failed', ['conversations-v3-memory', 'conversations-v3']),
        (False, False, 'redrive_failed', ['conversations-v3-memory']),
    ],
)
async def test_redrive_enqueue_failures(
    inline, tasks, stage_missing, builder_unavailable, expected_outcome, expected_attempts
):
    now = datetime.now(timezone.utc)
    if stage_missing:
        tasks.missing.add('conversations-v3-memory')
    else:
        tasks.unavailable.add('conversations-v3-memory')
    if builder_unavailable:
        tasks.unavailable.add('conversations-v3')
    before = redrives(expected_outcome)

    await memory.redrive_pending(SweepQuery([], [stale_memory_snapshot(now)]), now)

    assert [queue for queue, _ in tasks.attempted] == expected_attempts
    assert redrives(expected_outcome) == before + 1
    if expected_outcome == 'redrive_fallback':
        [(queue, path, task_id, payload, scheduled)] = tasks.seen
        assert (queue, path, payload) == ('conversations-v3', triggers.MEMORY_PATH, {'uid': UID})
        assert scheduled >= now.timestamp()
        assert '-redrive-' in task_id
        assert tasks.attempted_ids == [task_id, task_id]
    else:
        assert tasks.seen == []


@pytest.mark.parametrize(
    'metric',
    [
        'omi_conversations_v3_stage_handoffs_total',
        'omi_conversations_v3_memory_extractions_total',
        'omi_conversations_v3_memory_busy_total',
    ],
)
@pytest.mark.parametrize(
    'profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_sidecar.yaml', 'cloud_run_gmp_backend_sync.yaml']
)
def test_the_stage_counters_survive_the_scrape_allow_lists(metric, profile):
    """backend-sync runs the stage tasks and its sidecar keeps named metrics only: a counter missing from the
    list reads as "no series", which looks like nothing handed off and nothing dropped."""

    def keep_rules(node):
        if isinstance(node, dict):
            if node.get('action') == 'keep' and isinstance(node.get('regex'), str):
                yield node['regex']
            for value in node.values():
                yield from keep_rules(value)
        elif isinstance(node, list):
            for value in node:
                yield from keep_rules(value)

    assert f"'{metric}'" in (BACKEND / 'utils/conversations/v3/metrics.py').read_text()
    documents = list(yaml.safe_load_all((BACKEND / 'deploy' / profile).read_text()))
    rules = [rule for document in documents for rule in keep_rules(document) if 'omi_' in rule]
    assert any(re.fullmatch(rule, metric) for rule in rules)


# ---- the summary pass leaves memory owed ----------------------------------------------------------


@pytest.fixture
def summary_pass(monkeypatch):
    """service._process with the notes call stubbed; records what it was asked and what it settled."""
    seen = SimpleNamespace(kwargs=None, settled=None, memory_due=True)
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: True)
    monkeypatch.setattr(writers, 'settle_processing', lambda *a, **kw: setattr(seen, 'settled', kw))
    monkeypatch.setattr(lifecycle, 'complete', lambda *a: pytest.fail('skipped notes'))
    monkeypatch.setattr(summary_wake, 'publish', lambda *a: None)

    def notes(uid, language, conversation, **kw):
        seen.kwargs = kw
        kw['persistence_observer'](True)
        if seen.memory_due and kw.get('memory_deferred_observer'):
            kw['memory_deferred_observer']()
        return SimpleNamespace(status='completed')

    monkeypatch.setattr(processor, 'process_conversation', notes)
    return seen


def owed_row(**updates):
    return derived(
        id='w',
        kind='conversation',
        language='en',
        v3_process_pending=True,
        started_at=AT - timedelta(minutes=5),
        created_at=AT - timedelta(minutes=5),
        transcript_segments=[
            {
                'text': ' '.join(['word'] * 60),
                'start': 0.0,
                'end': 50.0,
                'speaker': 'SPEAKER_00',
                'speaker_id': 0,
                'is_user': True,
            }
        ],
        **updates,
    )


def test_off_the_summary_pass_extracts_memory_itself_and_arms_nothing(monkeypatch, summary_pass):
    off(monkeypatch)
    assert service._process('u', owed_row(), 'token') is None
    assert 'defer_memory_extraction' not in summary_pass.kwargs
    assert 'memory_deferred_observer' not in summary_pass.kwargs
    assert 'memory_hash' not in summary_pass.settled


@pytest.mark.parametrize('lane', [handoff.BACKGROUND, handoff.USER])
def test_on_the_summary_pass_defers_memory_and_the_settle_arms_it(monkeypatch, summary_pass, lane):
    on(monkeypatch)
    row = owed_row()
    assert service._process('u', row, 'token', lane) is True
    assert summary_pass.kwargs['defer_memory_extraction'] is True
    assert summary_pass.settled['memory_hash'] == writers.processing_hash(row) == summary_pass.settled['content_hash']


def test_on_a_pass_that_owed_no_memory_arms_nothing(monkeypatch, summary_pass):
    """Discarded, lazily enriched or historical: the pass never reaches its memory step."""
    on(monkeypatch)
    summary_pass.memory_due = False
    assert service._process('u', owed_row(), 'token') is None
    assert summary_pass.kwargs['defer_memory_extraction'] is True
    assert 'memory_hash' not in summary_pass.settled


@pytest.mark.parametrize('deferred', [False, True])
def test_processing_reports_a_deferred_memory_step_at_the_point_it_would_run(harness, monkeypatch, deferred):
    harness.rows[path('pendant')] = legacy_row('pendant', 'omi', status='processing')
    conversation = finalizer.deserialize_conversation(harness.rows[path('pendant')])
    monkeypatch.setattr(processor, '_enrich_meeting_context', MagicMock())
    monkeypatch.setattr(processor, '_get_structured', lambda *a, **kw: (conversation.structured, False))
    monkeypatch.setattr(processor, '_get_conversation_obj', lambda *a, **kw: conversation)
    monkeypatch.setattr(processor, 'trigger_conversation_apps', MagicMock())
    monkeypatch.setattr(processor, 'submit_with_context', MagicMock())
    monkeypatch.setattr(processor, '_save_action_items', MagicMock())
    monkeypatch.setattr(
        processor.conversations_db,
        'update_conversation',
        lambda uid, cid, updates: harness.rows[path(cid, uid)].update(updates),
    )
    monkeypatch.setattr(
        processor.lifecycle_service,
        'persist_processed_conversation',
        lambda uid, payload: harness.rows[path(payload['id'], uid)].update(payload) or True,
    )
    extracted, owed = MagicMock(), MagicMock()
    monkeypatch.setattr(processor, '_extract_memories', extracted)
    processor.process_conversation(
        SYNC_UID,
        'en',
        conversation,
        trigger=processor.ProcessingTrigger.USER_REPROCESS,
        memory_deferred_observer=owed,
        **({'defer_memory_extraction': True} if deferred else {}),
    )
    assert (extracted.call_count, owed.call_count) == ((0, 1) if deferred else (1, 0))


def test_off_a_background_pass_scopes_inline_memory_flex_but_not_a_manual_or_backfilled_one(monkeypatch, summary_pass):
    off(monkeypatch)
    service._process('u', owed_row(), 'token')
    scope = summary_pass.kwargs['memory_flex']
    assert scope.func is memory.flex_scope and scope.args == (owed_row()['finished_at'],)
    service._process('u', owed_row(backfilled=True), 'token')
    assert 'memory_flex' not in summary_pass.kwargs
    on(monkeypatch)
    service._process('u', owed_row(), 'token')
    assert 'memory_flex' not in summary_pass.kwargs


def test_processing_runs_inline_memory_extraction_inside_the_callers_flex_scope(harness, monkeypatch):
    harness.rows[path('pendant')] = legacy_row('pendant', 'omi', status='processing')
    conversation = finalizer.deserialize_conversation(harness.rows[path('pendant')])
    monkeypatch.setattr(processor, '_enrich_meeting_context', MagicMock())
    monkeypatch.setattr(processor, '_get_structured', lambda *a, **kw: (conversation.structured, False))
    monkeypatch.setattr(processor, '_get_conversation_obj', lambda *a, **kw: conversation)
    monkeypatch.setattr(processor, 'trigger_conversation_apps', MagicMock())
    monkeypatch.setattr(processor, 'submit_with_context', MagicMock())
    monkeypatch.setattr(processor, '_save_action_items', MagicMock())
    monkeypatch.setattr(
        processor.conversations_db,
        'update_conversation',
        lambda uid, cid, updates: harness.rows[path(cid, uid)].update(updates),
    )
    monkeypatch.setattr(
        processor.lifecycle_service,
        'persist_processed_conversation',
        lambda uid, payload: harness.rows[path(payload['id'], uid)].update(payload) or True,
    )
    events = []

    @contextmanager
    def scope():
        events.append('enter')
        yield
        events.append('exit')

    monkeypatch.setattr(processor, '_extract_memories', lambda *a, **kw: events.append('extract'))
    processor.process_conversation(
        SYNC_UID, 'en', conversation, trigger=processor.ProcessingTrigger.USER_REPROCESS, memory_flex=scope
    )
    assert events == ['enter', 'extract', 'exit']


# ---- the memory marker ----------------------------------------------------------------------------


def settle(strict, *, memory_hash=None, revision=1):
    token = leases.acquire(UID, 'summary-c', firestore_client=strict)
    try:
        return writers.settle_processing(
            UID,
            'c',
            token,
            revision,
            AT,
            notes=True,
            **({'memory_hash': memory_hash} if memory_hash else {}),
            firestore_client=strict,
        )
    finally:
        leases.release(UID, 'summary-c', token, firestore_client=strict)


def test_a_settle_without_a_deferred_memory_step_writes_no_marker(strict):
    strict.rows[C] = derived(v3_process_pending=True)
    settle(strict)
    assert not [key for key in strict.rows[C] if key.startswith('v3_memory')]


def test_a_settle_arms_the_marker_with_the_content_it_read(strict):
    strict.rows[C] = derived(v3_process_pending=True)
    settle(strict, memory_hash='h1')
    row = strict.rows[C]
    assert (row['v3_memory_pending'], row['v3_memory_hash'], row['v3_memory_attempts']) == (True, 'h1', 0)
    assert row['v3_process_pending'] is False


def test_a_claim_waits_while_a_summary_rewrite_is_owed(strict):
    strict.rows[C] = derived(**writers.memory_patch('h1'), v3_process_pending=True)
    assert writers.claim_memory(UID, 'c', firestore_client=strict) is None
    assert strict.rows[C]['v3_memory_pending'] is True and strict.rows[C]['v3_memory_attempts'] == 0


def claim(strict):
    result = writers.claim_memory(UID, 'c', firestore_client=strict)
    return result[:2] if result else result


def test_a_claim_is_exclusive_until_released_and_hands_over_the_row_it_read(strict):
    strict.rows[C] = derived(**writers.memory_patch('h1'))
    attempt, content_hash, row = writers.claim_memory(UID, 'c', firestore_client=strict)
    assert (attempt, content_hash, row['id'], row['sync_content_revision']) == (1, 'h1', 'c', 1)
    assert claim(strict) is writers.CLAIMED and not writers.CLAIMED
    assert writers.finish_memory(UID, 'c', 1, 'h1', extracted=False, firestore_client=strict) is False
    assert claim(strict) == (2, 'h1')
    assert writers.finish_memory(UID, 'c', 2, 'h1', extracted=True, firestore_client=strict) is True
    assert strict.rows[C]['v3_memory_pending'] is False
    assert claim(strict) is None


def test_a_finish_leaves_the_marker_a_newer_summary_armed(strict):
    """Late text: the summary was rewritten while the extraction ran; the final text is still owed."""
    strict.rows[C] = derived(**writers.memory_patch('h1'))
    attempt, content_hash = claim(strict)
    strict.rows[C].update(v3_process_pending=True, sync_content_revision=2)
    settle(strict, memory_hash='h2', revision=2)
    assert writers.finish_memory(UID, 'c', attempt, content_hash, extracted=True, firestore_client=strict) is False
    row = strict.rows[C]
    assert (row['v3_memory_pending'], row['v3_memory_hash'], row['v3_memory_attempts']) == (True, 'h2', 0)
    assert claim(strict) == (1, 'h2')


@pytest.mark.parametrize('change', [{'deleted': True}, {'is_locked': True}, {'discarded': True}])
def test_a_claim_drops_the_marker_of_a_row_that_stopped_qualifying(strict, change):
    strict.rows[C] = derived(**writers.memory_patch('h1'), **change)
    assert not policy.memory_eligible(strict.rows[C])
    assert writers.claim_memory(UID, 'c', firestore_client=strict) is None
    assert strict.rows[C]['v3_memory_pending'] is False


def test_a_marker_that_keeps_failing_is_dropped_after_its_attempts(strict):
    strict.rows[C] = derived(**writers.memory_patch('h1'))
    for attempt in range(1, writers.MEMORY_MAX_ATTEMPTS + 1):
        assert claim(strict) == (attempt, 'h1')
        writers.finish_memory(UID, 'c', attempt, 'h1', extracted=False, firestore_client=strict)
    assert claim(strict) is None
    assert strict.rows[C]['v3_memory_pending'] is False


class FakeRedis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, *, ex, nx):
        assert ex == writers.MEMORY_LOCK_SECONDS and nx is True
        if key in self.values:
            return None
        self.values[key] = value
        return True

    def eval(self, script, keys, key, token):
        assert keys == 1 and "redis.call('del'" in script
        if self.values.get(key) != token:
            return 0
        del self.values[key]
        return 1


def test_the_owner_lock_is_exclusive_released_only_by_its_holder_and_fails_open(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(writers.redis_db, 'r', fake)
    assert writers.acquire_memory_lock(UID, 'a') is True
    assert writers.acquire_memory_lock(UID, 'b') is False
    assert writers.acquire_memory_lock('other owner', 'b') is True
    writers.release_memory_lock(UID, 'b')  # not the holder: nothing happens
    assert writers.acquire_memory_lock(UID, 'b') is False
    writers.release_memory_lock(UID, 'a')
    assert writers.acquire_memory_lock(UID, 'b') is True

    class Down:
        def set(self, *args, **kwargs):
            raise ConnectionError('redis down')

        eval = set

    monkeypatch.setattr(writers.redis_db, 'r', Down())
    assert writers.acquire_memory_lock(UID, 'c') is True  # contention costs retries, never data
    writers.release_memory_lock(UID, 'c')  # and a failed release never raises


# ---- the memory stage -----------------------------------------------------------------------------


def test_pending_memory_reads_only_memory_metadata(monkeypatch):
    selected = []

    class Snapshot:
        id = 'c'

        @staticmethod
        def to_dict():
            return {
                'v3_memory_claim_until': None,
                'v3_process_pending': False,
                'v3_memory_hash': 'h1',
                'v3_memory_attempts': 2,
                'finalization_engine': 'python',
                'finalization_owner_epoch': 1,
            }

    class Query:
        def where(self, **_):
            return self

        def select(self, fields):
            selected.append(tuple(fields))
            return self

        def limit(self, _page_size):
            return self

        def stream(self):
            return [Snapshot()]

    query = Query()
    monkeypatch.setattr(writers.store, 'user_conversations', lambda *_args: query)

    assert writers.pending_memory(UID, firestore_client=object()) == [('c', 'h1', 2)]
    assert selected == [
        (
            'v3_memory_claim_until',
            'v3_process_pending',
            'v3_memory_hash',
            'v3_memory_attempts',
            'finalization_engine',
            'finalization_owner_epoch',
        )
    ]


@pytest.fixture
def stage(strict, monkeypatch, inline, tasks):
    extracted, failures, locks = [], [], {}

    def extract(uid, cid, row):
        if failures:
            raise failures.pop(0)
        extracted.append((row['id'], row['sync_content_revision']))

    real_extract = memory._extract
    monkeypatch.setattr(memory, '_extract', extract)
    monkeypatch.setattr(writers, 'acquire_memory_lock', lambda uid, token: locks.setdefault(uid, token) == token)
    monkeypatch.setattr(
        writers, 'release_memory_lock', lambda uid, token: locks.pop(uid, None) if locks.get(uid) == token else None
    )
    monkeypatch.setattr(
        writers,
        'pending_memory',
        lambda uid, **_: [
            (key[-1], row.get('v3_memory_hash'), int(row.get('v3_memory_attempts') or 0))
            for key, row in strict.rows.items()
            if key[2] == 'conversations' and row.get('v3_memory_pending') and not row.get('v3_process_pending')
        ],
    )
    return SimpleNamespace(
        extracted=extracted, failures=failures, tasks=tasks, rows=strict.rows, locks=locks, real_extract=real_extract
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('marker_path, marker', DELETION_MARKERS)
async def test_memory_route_rechecks_deletion_after_a_claim(monkeypatch, stage, request_, marker_path, marker):
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    claim = writers.claim_memory

    def claim_then_delete(uid, cid):
        result = claim(uid, cid)
        stage.rows[marker_path] = marker
        return result

    extract_memories = MagicMock()
    monkeypatch.setattr(writers, 'claim_memory', claim_then_delete)
    monkeypatch.setattr(memory, '_extract', stage.real_extract)
    monkeypatch.setattr(memory, 'extract_memories', extract_memories)

    assert await route.extract_memory(route.MemoryRequest(uid=UID, cid='c'), request_, _retry=0) == {'outcome': 'done'}
    extract_memories.assert_not_called()
    assert stage.rows[C]['v3_memory_pending'] is False
    assert stage.rows[C]['v3_memory_claim_until'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('missing,reason', [(False, 'persistence_fenced'), (True, 'dependency_warming')])
async def test_memory_route_retries_changed_or_missing_card_after_claim(
    monkeypatch, stage, request_, caplog, missing, reason
):
    stage.rows[C] = derived(
        **writers.memory_patch('h1'),
        created_at=AT,
        started_at=AT,
        v3_recording_ids=['recording'],
        transcript_segments=[dict(text='A conversation about the project plan.', is_user=True, start=0, end=12)],
    )

    def generation_page(uid, cid, evidence, fields, client):
        assert evidence['sync_content_revision'] == 1
        assert stage.rows[C]['v3_memory_claim_until'] is not None
        if missing:
            return None, {}
        stage.rows[C]['sync_content_revision'] = 2
        return stage.rows[C], {}

    monkeypatch.setattr(memory, '_extract', stage.real_extract)
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', store.get_firestore_client)
    monkeypatch.setattr(media_disclosure, 'generation_page', generation_page)
    extract = MagicMock()
    monkeypatch.setattr(processor, '_extract_memories_inner', extract)

    response = await route.extract_memory(route.MemoryRequest(uid=UID), request_, _retry=0)

    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': reason}
    extract.assert_not_called()
    assert stage.rows[C]['v3_memory_attempts'] == 1
    assert stage.rows[C]['v3_memory_pending'] is True
    assert stage.rows[C]['v3_memory_claim_until'] is None
    assert UID not in stage.locks
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.asyncio
@pytest.mark.parametrize('marker_path, marker', DELETION_MARKERS)
async def test_memory_route_rechecks_deletion_at_model_dispatch(monkeypatch, stage, request_, marker_path, marker):
    stage.rows[C] = derived(
        **writers.memory_patch('h1'),
        created_at=AT,
        started_at=AT,
        transcript_segments=[
            {
                'text': 'The project review is on Friday and we need to finish the agenda.',
                'is_user': True,
                'start': 0,
                'end': 12,
            }
        ],
    )
    monkeypatch.setattr(memory, '_extract', stage.real_extract)
    memory_service = MagicMock()
    monkeypatch.setattr(processor, 'MemoryService', lambda **_: memory_service)
    monkeypatch.setattr(processor, '_memory_extraction_client', lambda _: store.get_firestore_client())
    monkeypatch.setattr(processor, 'serving_for', lambda *args: False)
    monkeypatch.setattr(processor.l1_admission, 'skip', lambda *args: False)
    monkeypatch.setattr(processor, '_sweep_owned_writer_mode', lambda uid: None)
    monkeypatch.setattr(sync_reprocess, 'dedupe_enabled', lambda: False)
    monkeypatch.setattr(processor.users_db, 'get_user_language_preference', lambda uid: 'en')
    monkeypatch.setattr(processor.notification_db, 'get_user_time_zone', lambda uid: 'UTC')
    monkeypatch.setattr(processor, 'get_user_name', lambda uid: 'Test User')
    monkeypatch.setattr(processor, 'conversation_transcript_and_speaker_map', lambda *args: ('', {}))
    monkeypatch.setattr(processor, 'rich_roster_inputs', lambda *args: (None, False))
    monkeypatch.setattr(processor, 'conversation_known_spellings', lambda uid: '')
    monkeypatch.setattr(processor, '_rejected_memory_examples_for_l1', lambda *args, **kwargs: [])

    model = MagicMock()

    def prepare_model(*args, **kwargs):
        # The L1 system prompt already exists when the model factory runs.
        stage.rows[marker_path] = marker
        return model

    get_llm = MagicMock(side_effect=prepare_model)
    monkeypatch.setattr(working_observations, 'get_llm', get_llm)
    before = redrives('fenced')
    assert await route.extract_memory(route.MemoryRequest(uid=UID, cid='c'), request_, _retry=0) == {'outcome': 'done'}
    get_llm.assert_called_once()
    model.invoke.assert_not_called()
    memory_service.replace_conversation_memories.assert_not_called()
    assert stage.rows[C]['v3_memory_claim_until'] is None
    assert redrives('fenced') == before + 1


@pytest.mark.asyncio
async def test_the_memory_task_extracts_once_and_clears_the_marker(stage):
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    assert await memory.run_task(UID, 'c') == 'done'
    assert await memory.run_task(UID, 'c') == 'done'  # a duplicate delivery finds nothing owed
    assert stage.extracted == [('c', 1)]
    assert stage.rows[C]['v3_memory_pending'] is False


@pytest.mark.asyncio
async def test_the_memory_task_skips_while_a_rewrite_is_owed(stage):
    stage.rows[C] = derived(**writers.memory_patch('h1'), v3_process_pending=True)
    assert await memory.run_task(UID, 'c') == 'done'
    assert stage.extracted == [] and stage.rows[C]['v3_memory_pending'] is True


@pytest.mark.asyncio
async def test_the_memory_task_is_one_at_a_time_per_owner_and_per_conversation(stage, strict):
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    stage.locks[UID] = 'another task of this owner'
    assert await memory.run_task(UID) == 'lock'
    assert stage.rows[C]['v3_memory_attempts'] == 0  # nothing was claimed
    del stage.locks[UID]
    assert claim(strict) == (1, 'h1')  # another worker has this conversation
    assert await memory.run_task(UID) == 'claim'
    assert stage.extracted == [] and stage.locks == {}
    writers.finish_memory(UID, 'c', 1, 'h1', extracted=False, firestore_client=strict)
    assert await memory.run_task(UID, 'c') == 'done'
    assert stage.extracted == [('c', 1)] and stage.locks == {}


@pytest.mark.asyncio
async def test_an_extraction_never_takes_the_summary_lease(stage, strict):
    """A summary rewrite must not wait for a memory extraction of the same conversation."""
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    summary = leases.acquire(UID, 'summary-c', firestore_client=strict)
    assert await memory.run_task(UID, 'c') == 'done'
    assert stage.extracted == [('c', 1)]
    leases.release(UID, 'summary-c', summary, firestore_client=strict)


@pytest.mark.asyncio
async def test_a_summary_that_settles_during_an_extraction_gets_its_own(stage, strict):
    """Late text: the extraction that read the old text finishes after the rewrite settled."""
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    real = memory._extract

    def rewrite_lands_meanwhile(uid, cid, row):
        real(uid, cid, row)
        strict.rows[C].update(v3_process_pending=True, sync_content_revision=2)
        settle(strict, memory_hash='h2', revision=2)

    memory._extract = rewrite_lands_meanwhile
    assert await memory.run_task(UID, 'c') == 'done'
    memory._extract = real
    assert strict.rows[C]['v3_memory_pending'] is True and strict.rows[C]['v3_memory_hash'] == 'h2'
    assert await memory.run_task(UID, 'c') == 'done'
    assert stage.extracted == [('c', 1), ('c', 2)] and strict.rows[C]['v3_memory_pending'] is False


@pytest.mark.asyncio
async def test_a_failed_extraction_releases_its_claim_and_raises_for_the_queue_to_retry(stage):
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    stage.failures.append(RuntimeError('provider'))
    with pytest.raises(RuntimeError):
        await memory.run_task(UID, 'c')
    row = stage.rows[C]
    assert (row['v3_memory_pending'], row['v3_memory_attempts'], row['v3_memory_claim_until']) == (True, 1, None)
    assert await memory.run_task(UID, 'c') == 'done'
    assert stage.extracted == [('c', 1)]


@pytest.mark.asyncio
async def test_a_provider_failure_inside_extraction_keeps_the_memory_owed(monkeypatch, stage):
    # Inline finalization swallows a strict extractor failure; the stage must not
    # then finish the marker as extracted and lose this conversation's memories.
    stage.rows[C] = derived(
        **writers.memory_patch('h1'),
        created_at=AT,
        started_at=AT,
        transcript_segments=[
            {
                'text': 'The project review is on Friday and we need to finish the agenda.',
                'is_user': True,
                'start': 0,
                'end': 12,
            }
        ],
    )
    monkeypatch.setattr(memory, '_extract', stage.real_extract)
    memory_service = MagicMock()
    monkeypatch.setattr(processor, 'MemoryService', lambda **_: memory_service)
    monkeypatch.setattr(processor, '_memory_extraction_client', lambda _: store.get_firestore_client())
    monkeypatch.setattr(processor, 'serving_for', lambda *args: False)
    monkeypatch.setattr(processor.l1_admission, 'skip', lambda *args: False)
    monkeypatch.setattr(processor, '_sweep_owned_writer_mode', lambda uid: None)
    monkeypatch.setattr(sync_reprocess, 'dedupe_enabled', lambda: False)
    monkeypatch.setattr(processor.users_db, 'get_user_language_preference', lambda uid: 'en')
    monkeypatch.setattr(processor.notification_db, 'get_user_time_zone', lambda uid: 'UTC')
    monkeypatch.setattr(processor, 'get_user_name', lambda uid: 'Test User')
    monkeypatch.setattr(processor, 'conversation_transcript_and_speaker_map', lambda *args: ('', {}))
    monkeypatch.setattr(processor, 'rich_roster_inputs', lambda *args: (None, False))
    monkeypatch.setattr(processor, 'conversation_known_spellings', lambda uid: '')
    monkeypatch.setattr(processor, '_rejected_memory_examples_for_l1', lambda *args, **kwargs: [])
    model = MagicMock()
    model.invoke.side_effect = TimeoutError('provider timeout')
    monkeypatch.setattr(working_observations, 'get_llm', lambda *args, **kwargs: model)

    with pytest.raises(MemoryExtractionError) as raised:
        await memory.run_task(UID, 'c')

    # The provider fault stays on the chain, so the stage route answers its typed retry.
    assert processing_retry.retryable_provider_failure_class(raised.value) == 'timeout'
    model.invoke.assert_called_once()
    memory_service.replace_conversation_memories.assert_not_called()
    row = stage.rows[C]
    assert (row['v3_memory_pending'], row['v3_memory_attempts'], row['v3_memory_claim_until']) == (True, 1, None)


@pytest.mark.asyncio
async def test_staged_delivery_enqueues_one_task_that_drains_the_owner(monkeypatch, stage, request_):
    on(monkeypatch)
    second = (*C[:-1], 'second')
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    stage.rows[second] = derived(id='second', **writers.memory_patch('h2'))
    assert await memory.deliver(UID) == 2
    [(queue, url, _, payload, _)] = stage.tasks.seen
    assert (queue, url, payload) == ('conversations-v3-memory', triggers.MEMORY_PATH, {'uid': UID})
    assert stage.extracted == []

    body = route.MemoryRequest(**payload)
    assert await route.extract_memory(body, request_, _retry=0) == {'outcome': 'done'}
    assert await route.extract_memory(body, request_, _retry=1) == {'outcome': 'done'}
    assert stage.extracted == [('c', 1), ('second', 1)]
    assert all(not stage.rows[key]['v3_memory_pending'] for key in (C, second))


@pytest.mark.asyncio
async def test_memory_drain_budget_yields_with_remaining_work_owed(monkeypatch, stage, request_):
    now = 0
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: now)
    original = memory._extract

    def extract_then_spend_budget(uid, cid, row):
        nonlocal now
        original(uid, cid, row)
        now += pass_budget.PASS_SECONDS

    monkeypatch.setattr(memory, '_extract', extract_then_spend_budget)
    second = (*C[:-1], 'second')
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    stage.rows[second] = derived(id='second', **writers.memory_patch('h2'))
    body = route.MemoryRequest(uid=UID)
    assert (await route.extract_memory(body, request_, _retry=0)).status_code == 409
    assert stage.locks == {} and stage.rows[second]['v3_memory_pending']
    monkeypatch.setattr(memory, '_extract', original)
    assert await route.extract_memory(body, request_, _retry=1) == {'outcome': 'done'}
    assert stage.extracted == [('c', 1), ('second', 1)]


@pytest.mark.asyncio
async def test_switched_off_with_a_marker_owed_deliver_extracts_it_in_the_task(monkeypatch, stage):
    off(monkeypatch)
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    assert await memory.deliver(UID) == 1
    assert stage.extracted == [('c', 1)] and stage.tasks.seen == []
    assert stage.rows[C]['v3_memory_pending'] is False


@pytest.mark.asyncio
async def test_a_missing_memory_queue_extracts_in_the_task_that_tried(monkeypatch, stage):
    on(monkeypatch)
    stage.tasks.missing.add('conversations-v3-memory')
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    assert await memory.deliver(UID) == 1
    assert stage.extracted == [('c', 1)] and stage.rows[C]['v3_memory_pending'] is False


@pytest.mark.asyncio
async def test_an_extraction_that_failed_in_the_task_gets_its_own_retry_task(monkeypatch, stage):
    on(monkeypatch)
    stage.tasks.missing.add('conversations-v3-memory')
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    stage.failures.append(RuntimeError('provider'))
    assert await memory.deliver(UID) == 0
    assert stage.rows[C]['v3_memory_pending'] is True
    [(queue, url, _, payload, schedule_at)] = stage.tasks.seen
    assert (queue, url, payload) == ('conversations-v3', triggers.MEMORY_PATH, {'uid': UID})
    assert schedule_at is not None
    assert await memory.run_task(UID) == 'done'  # that task, served whatever the switch says by then
    assert stage.extracted == [('c', 1)]


# ---- task routes ----------------------------------------------------------------------------------


@pytest.fixture
def request_():
    return Request({'type': 'http', 'headers': []})


@pytest.mark.asyncio
async def test_a_payload_from_before_the_split_runs_the_whole_pass(monkeypatch, request_):
    reconcile = AsyncMock(return_value='busy')
    monkeypatch.setattr(service, 'reconcile', reconcile)
    assert await route.reconcile(route.ReconcileRequest(uid='u'), request_, _retry=0) == {'outcome': 'busy'}
    reconcile.assert_awaited_once_with('u', background=True)
    reconcile.reset_mock()
    response = await route.reconcile(route.ReconcileRequest(uid='u', trigger='native_manual_ready'), request_, _retry=0)
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'locked'}
    reconcile.assert_awaited_once_with('u')


@pytest.mark.asyncio
async def test_the_route_dispatches_a_summary_task_by_stage(monkeypatch, request_):
    monkeypatch.setattr(service, 'reconcile', AsyncMock(side_effect=AssertionError('ran a whole pass')))
    summary = AsyncMock(return_value='done')
    monkeypatch.setattr(service, 'run_summary_task', summary)
    body = route.ReconcileRequest(uid='u', stage='summary', cid='c')
    assert await route.reconcile(body, request_, _retry=0) == {'outcome': 'done'}
    summary.assert_awaited_once_with('u', 'c')
    summary.return_value = 'busy'
    response = await route.reconcile(body, request_, _retry=1)
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'locked'}


@pytest.mark.asyncio
async def test_the_route_runs_a_user_lane_wake_in_the_foreground_and_retries_a_busy_owner(monkeypatch, request_):
    reconcile = AsyncMock(return_value='committed')
    monkeypatch.setattr(service, 'reconcile', reconcile)
    body = route.ReconcileRequest(uid='u', lane='user')
    assert await route.reconcile(body, request_, _retry=0) == {'outcome': 'committed'}
    reconcile.assert_awaited_once_with('u', lane='user')
    reconcile.return_value = 'busy'
    response = await route.reconcile(body, request_, _retry=1)
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'locked'}


@pytest.mark.asyncio
async def test_reconcile_yields_between_summaries_and_retries_only_remaining_work(monkeypatch, request_, drain):
    off(monkeypatch)
    monkeypatch.delenv('CONVERSATIONS_V3_PASS_BUDGET', raising=False)
    now = 0.0
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: now)
    rows = [derived(id=cid, v3_process_pending=True) for cid in ('auto', 'later')]
    monkeypatch.setattr(service, 'pending_processing', lambda uid: rows.copy())
    monkeypatch.setattr(service, '_load_processing_row', lambda uid, cid: next(row for row in rows if row['id'] == cid))
    released = []
    monkeypatch.setattr(leases, 'release', lambda uid, key, token: released.append(key))

    async def process(uid, row, token):
        nonlocal now
        now += 60
        rows.remove(row)

    async def reconcile(uid, *, background):
        await service.drain_processing(uid)
        return 'committed'

    monkeypatch.setattr(service, '_process_leased', process)
    monkeypatch.setattr(service, 'reconcile', reconcile)
    body = route.ReconcileRequest(uid=UID)
    yielded = await route.reconcile(body, request_, _retry=0)
    assert yielded.status_code == 409 and b'policy_defer' in yielded.body
    assert [row['id'] for row in rows] == ['later']
    assert released == ['summary-auto', 'summary-later']

    assert await route.reconcile(body, request_, _retry=1) == {'outcome': 'committed'}
    assert rows == []


@pytest.mark.asyncio
async def test_summary_budget_yield_refunds_the_attempt_and_the_next_delivery_settles(monkeypatch, request_, strict):
    off(monkeypatch)
    monkeypatch.delenv('CONVERSATIONS_V3_PASS_BUDGET', raising=False)
    row = owed_row()
    key = ('users', UID, 'conversations', row['id'])
    strict.rows[key] = {**row, 'v3_process_attempts': 1, 'v3_process_fingerprint': writers.processing_hash(row)}
    monkeypatch.setattr(live_tail, 'for_conversation', lambda *_: ('', None, None))
    monkeypatch.setattr(summary_wake, 'publish', lambda *_: None)
    monkeypatch.setattr(created, 'deliver', AsyncMock())
    now = 0.0
    monkeypatch.setattr(pass_budget, 'monotonic', lambda: now)

    def notes(uid, language, conversation, *, persistence_observer, **kwargs):
        nonlocal now
        assert strict.rows[key]['v3_process_attempts'] == 2
        if now == 0.0:
            now += pass_budget.PASS_SECONDS
            asyncio.run(service.models.within_notes_admission(AsyncMock()))
        strict.rows[key]['status'] = 'completed'
        persistence_observer(True)
        return SimpleNamespace(status='completed')

    monkeypatch.setattr(processor, 'process_conversation', notes)
    body = route.ReconcileRequest(uid=UID, stage='summary', cid=row['id'])
    yielded = await route.reconcile(body, request_, _retry=0)
    assert yielded.status_code == 409 and b'policy_defer' in yielded.body
    assert strict.rows[key]['v3_process_pending']
    assert strict.rows[key]['v3_process_attempts'] == 1

    assert await route.reconcile(body, request_, _retry=1) == {'outcome': 'done'}
    assert not strict.rows[key]['v3_process_pending']
    assert not strict.rows[key]['v3_process_failed']
    assert strict.rows[key]['v3_process_attempts'] == 0


@pytest.mark.asyncio
async def test_unavailable_markers_exhaust_the_summary_budget_in_the_drain(monkeypatch, request_, strict, caplog):
    off(monkeypatch)
    row = owed_row()
    key = ('users', UID, 'conversations', row['id'])
    strict.rows[key] = row.copy()
    delivered = MagicMock()
    monkeypatch.setattr(route.wake_attribution, 'delivered', delivered)
    monkeypatch.setattr(service, 'pending_processing', lambda uid: [strict.rows[key]])
    monkeypatch.setattr(live_tail, 'for_conversation', lambda *_: ('', None, None))
    monkeypatch.setattr(created, 'deliver', AsyncMock())
    notes = MagicMock(side_effect=ConversationMarkersUnavailable('down'))
    monkeypatch.setattr(processor, 'process_conversation', notes)

    async def reconcile(uid, *, background):
        await service.drain_processing(uid)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    body = route.ReconcileRequest(uid=UID)
    for delivery in range(2):
        response = await route.reconcile(body, request_, _retry=delivery)
        assert response.status_code == 409
        assert json.loads(response.body) == {'status': 'retry', 'reason': 'dependency_warming'}
        assert delivered.call_args.args[1] == 'retry'
        assert strict.rows[key]['v3_process_attempts'] == delivery + 1
        assert strict.rows[key]['v3_process_pending']

    assert await route.reconcile(body, request_, _retry=2) == {'outcome': 'committed'}
    assert notes.call_count == 2
    assert not strict.rows[key]['v3_process_pending']
    assert strict.rows[key]['v3_process_failure_reason'] == 'attempts_exhausted'
    assert strict.rows[key]['summary_retryable']
    assert strict.rows[key]['transcript_segments'] == row['transcript_segments']
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.asyncio
async def test_unavailable_markers_leave_backfill_to_its_own_retry_budget(monkeypatch, request_, strict):
    off(monkeypatch)
    row = owed_row(backfilled=True, v3_backfill_process_pending=True, v3_process_attempts=1)
    key = ('users', UID, 'conversations', row['id'])
    strict.rows[key] = row
    monkeypatch.setattr(live_tail, 'for_conversation', lambda *_: ('', None, None))
    monkeypatch.setattr(processor, 'process_conversation', MagicMock(side_effect=ConversationMarkersUnavailable()))
    body = route.ReconcileRequest(uid=UID, stage='summary', cid=row['id'])
    response = await route.reconcile(body, request_, _retry=0)
    assert response.status_code == 409
    assert not strict.rows[key]['v3_process_pending']
    assert strict.rows[key]['v3_backfill_process_pending']
    assert strict.rows[key]['v3_process_attempts'] == 1


@pytest.mark.asyncio
async def test_retry_response_off_restores_marker_propagation_and_refund(monkeypatch, request_, strict):
    off(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_RECONCILE_RETRY_RESPONSE', 'off')
    row = owed_row()
    key = ('users', UID, 'conversations', row['id'])
    strict.rows[key] = {**row, 'v3_process_attempts': 1, 'v3_process_fingerprint': writers.processing_hash(row)}
    monkeypatch.setattr(live_tail, 'for_conversation', lambda *_: ('', None, None))
    monkeypatch.setattr(summary_wake, 'publish', lambda *_: None)

    def notes(*_args, **_kwargs):
        assert strict.rows[key]['v3_process_attempts'] == 2
        raise ConversationMarkersUnavailable('down')

    monkeypatch.setattr(processor, 'process_conversation', notes)
    for delivery in range(3):  # One more than a conversation may fail.
        with pytest.raises(ConversationMarkersUnavailable):
            await route.reconcile(
                route.ReconcileRequest(uid=UID, stage='summary', cid=row['id']), request_, _retry=delivery
            )
    assert strict.rows[key]['v3_process_pending'] and strict.rows[key]['v3_process_attempts'] == 1
    assert not strict.rows[key].get('v3_process_failed')


@pytest.mark.asyncio
async def test_provider_wait_is_cancelled_at_budget_before_returning_retry(monkeypatch):
    monkeypatch.setattr(pass_budget, 'PASS_SECONDS', 0.01)
    cancelled = asyncio.Event()

    async def stalled():
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with pass_budget.limit(), pytest.raises(pass_budget.PassBudgetSpent):
        await pass_budget.bound_provider(stalled)
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_reconcile_budget_kill_switch_runs_without_a_deadline(monkeypatch, request_):
    monkeypatch.setenv('CONVERSATIONS_V3_PASS_BUDGET', 'off')
    monkeypatch.setattr(pass_budget, 'PASS_SECONDS', 0)

    async def reconcile(uid, *, background):
        pass_budget.checkpoint()
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    assert await route.reconcile(route.ReconcileRequest(uid=UID), request_, _retry=0) == {'outcome': 'committed'}


def test_the_route_refuses_a_payload_it_does_not_know():
    with pytest.raises(ValueError):
        route.ReconcileRequest(uid='u', stage='folders', cid='c')
    with pytest.raises(ValueError):
        route.ReconcileRequest(uid='u', stage='summary', cid='a/b')


@pytest.mark.asyncio
async def test_the_memory_route_answers_busy_and_provider_faults_with_the_409_retry_contract(monkeypatch, request_):
    run = AsyncMock(return_value='done')
    monkeypatch.setattr(memory, 'run_task', run)
    body = route.MemoryRequest(uid='u', cid='c')
    assert await route.extract_memory(body, request_, _retry=0) == {'outcome': 'done'}
    run.assert_awaited_once_with('u', 'c')
    for reason in ('lock', 'claim'):
        run.return_value = reason
        busy = memory.metrics.MEMORY_BUSY.labels(reason)
        before = busy._value.get()
        answered = await route.extract_memory(body, request_, _retry=0)
        assert answered.status_code == 409  # contract (d): never a queue-throttling 503
        assert json.loads(answered.body) == {'status': 'retry', 'reason': RetryReason.LOCKED.value}
        assert busy._value.get() == before + 1
    response = httpx.Response(502, request=httpx.Request('POST', 'https://provider.invalid/v1/chat/completions'))
    run.side_effect = openai.InternalServerError('provider request failed', response=response, body=None)
    counted = RETRYABLE_PROCESSING_RESPONSES_TOTAL.labels(
        failure_class='provider_status', route='conversations_v3_memory'
    )
    before = counted._value.get()
    answered = await route.extract_memory(body, request_, _retry=0)
    assert answered.status_code == 409
    assert json.loads(answered.body) == {'status': 'retry', 'reason': RetryReason.DEPENDENCY_WARMING.value}
    assert counted._value.get() == before + 1  # under its own registered route label, not "other"
    run.side_effect = HTTPException(503, {'code': RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE})
    answered = await route.extract_memory(body, request_, _retry=0)
    assert answered.status_code == 409
    assert json.loads(answered.body)['reason'] == RetryReason.DEPENDENCY_WARMING.value
    run.side_effect = HTTPException(404, 'typed answer')
    with pytest.raises(HTTPException) as raised:
        await route.extract_memory(body, request_, _retry=0)
    assert raised.value.status_code == 404
    run.side_effect = ValueError('bug')
    with pytest.raises(ValueError):
        await route.extract_memory(body, request_, _retry=0)


@pytest.mark.asyncio
async def test_the_memory_stage_takes_a_quiet_repair_once(stage):
    stage.rows[C] = derived(**writers.memory_patch('h1'), v3_quiet_repair=True)
    assert await memory.run_task(UID, 'c') == 'done'
    assert await memory.run_task(UID, 'c') == 'done'
    assert stage.extracted == [('c', 1)] and stage.rows[C]['v3_memory_pending'] is False


@pytest.mark.asyncio
async def test_direct_summary_settles_quiet_repair_past_sweep_limit(monkeypatch, request_, strict):
    from utils.conversations.v3 import quiet_late

    off(monkeypatch)
    now = datetime.now(timezone.utc)
    end = now - quiet_late.SWEEP_MAX_AGE - timedelta(days=1)
    row = owed_row(v3_quiet_repair=True, finished_at=end, v3_speech_landed_at=end)
    row['started_at'] = row['created_at'] = end - timedelta(minutes=5)
    assert quiet_late.sweep_age(row, now) > quiet_late.SWEEP_MAX_AGE
    key = ('users', UID, 'conversations', row['id'])
    strict.rows[key] = row
    monkeypatch.setattr(live_tail, 'for_conversation', lambda *_: ('', None, None))
    monkeypatch.setattr(summary_wake, 'publish', lambda *_: None)
    monkeypatch.setattr(service, 'enqueue_memory', MagicMock())
    monkeypatch.setattr(created, 'deliver', AsyncMock())
    effects = MagicMock()

    def notes(uid, language, conversation, *, persistence_observer, trigger, **kwargs):
        assert trigger is processor.ProcessingTrigger.CAPTURE_END
        assert conversation.v3_quiet_repair is True
        processor.apply_settled_enrichment(uid, conversation, step=effects)
        persistence_observer(True)
        return conversation

    monkeypatch.setattr(processor, 'process_conversation', notes)
    body = route.ReconcileRequest(uid=UID, stage='summary', cid=row['id'])
    assert await route.reconcile(body, request_, _retry=0) == {'outcome': 'done'}
    saved = strict.rows[key]
    assert saved['v3_notes_written'] and not saved['v3_process_pending']
    assert saved['v3_quiet_repair'] and not saved.get('v3_created_pending')
    effects.assert_not_called()
