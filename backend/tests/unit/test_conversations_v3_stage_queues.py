"""Builder stages on their own queues (utils/conversations/v3/handoff.py, rollout switch ``stage_queues``).

Contract: the switch only chooses where the next stage runs. Off, nothing new is read, written or
enqueued. On, the grouping task enqueues summaries, a summary leaves memory extraction owed and a
memory task does it, and a user's End travels on its own queue. A refused enqueue runs the stage in
the task that tried. Handlers never read the switch, so work in flight survives a flip either way.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import re  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from functools import partial  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import AsyncMock, MagicMock  # noqa: E402

import httpx  # noqa: E402
import openai  # noqa: E402
import pytest  # noqa: E402
import yaml  # noqa: E402
from fastapi import HTTPException, Request  # noqa: E402
from google.api_core.exceptions import NotFound  # noqa: E402

from config import reliability_experiments  # noqa: E402
from database import conversations_v3 as store, conversations_v3_leases as leases  # noqa: E402
from database import conversations_v3_processing as writers  # noqa: E402
from routers import conversations_v3_tasks as route  # noqa: E402
from utils.conversations import finalizer, lifecycle, process_conversation as processor  # noqa: E402
from utils.conversations.processing_metrics import RETRYABLE_PROCESSING_RESPONSES_TOTAL  # noqa: E402
from utils.conversations.v3 import created, handoff, memory, policy, service, summary_wake, triggers  # noqa: E402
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

    def enqueue_named_task(queue, url, task_id, payload, *, schedule_at=None, **_):
        if queue in missing:
            raise NotFound(f'Queue does not exist: {queue}')
        duplicate = any(row[0] == queue and row[2] == task_id for row in seen)
        seen.append((queue, url.removeprefix('https://builder.invalid'), task_id, dict(payload), schedule_at))
        return not duplicate

    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://builder.invalid')
    monkeypatch.delenv('CONVERSATIONS_V3_TASKS_QUEUE', raising=False)
    monkeypatch.setattr(triggers, 'enqueue_named_task', enqueue_named_task)
    return SimpleNamespace(seen=seen, missing=missing)


@pytest.fixture
def inline(monkeypatch):
    """Blocking helpers run on the test's own thread, so fakes need no locks."""

    async def run(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    for module in (service, memory, handoff, created):
        monkeypatch.setattr(module, 'run_blocking', run)


# ---- the table and the switch ---------------------------------------------------------------------


def test_registered_as_a_rollout_switch():
    assert handoff.FLAG == 'stage_queues' and handoff.FLAG in reliability_experiments.EXPERIMENTS


@pytest.mark.parametrize('lane', [handoff.BACKGROUND, handoff.USER])
@pytest.mark.parametrize('stage', [handoff.SUMMARY, handoff.MEMORY])
def test_off_every_stage_runs_in_the_task(monkeypatch, lane, stage):
    off(monkeypatch)
    assert handoff.step(UID, lane, stage) == handoff.RUN
    assert handoff.wake_lane(UID, user_end=True) == handoff.BACKGROUND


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


def test_off_a_user_end_wake_is_the_task_it_always_was(monkeypatch, tasks):
    off(monkeypatch)
    triggers.enqueue(UID, manual_end_id='end-1')
    triggers.enqueue(UID, native_manual_ready=('c', 3))
    assert [(queue, payload) for queue, _, _, payload, _ in tasks.seen] == [
        ('conversations-v3', {'uid': UID}),
        ('conversations-v3', {'uid': UID, 'trigger': 'native_manual_ready'}),
    ]


def test_on_a_user_end_wake_travels_on_the_user_queue(monkeypatch, tasks):
    on(monkeypatch)
    triggers.enqueue(UID, manual_end_id='end-1')
    triggers.enqueue(UID, native_manual_ready=('c', 3))
    triggers.enqueue(UID)
    assert [(queue, url, payload) for queue, url, _, payload, _ in tasks.seen] == [
        ('conversations-v3-user', triggers.RECONCILE_PATH, {'uid': UID, 'lane': 'user'}),
        (
            'conversations-v3-user',
            triggers.RECONCILE_PATH,
            {'uid': UID, 'trigger': 'native_manual_ready', 'lane': 'user'},
        ),
        ('conversations-v3', triggers.RECONCILE_PATH, {'uid': UID}),
    ]


def test_on_a_missing_user_queue_sends_the_wake_as_before(monkeypatch, tasks):
    on(monkeypatch)
    off_names = []
    tasks.missing.add('conversations-v3-user')
    before = fallbacks()
    triggers.enqueue(UID, manual_end_id='end-1')
    off(monkeypatch)
    triggers.enqueue(UID, manual_end_id='end-1')
    off_names = [(queue, name, payload) for queue, _, name, payload, _ in tasks.seen]
    assert off_names[0] == off_names[1] == ('conversations-v3', off_names[0][1], {'uid': UID})
    assert fallbacks() == before + 1


def test_stage_task_names_change_only_with_the_work(monkeypatch, tasks):
    monkeypatch.setattr(triggers, '_stage_task_id', lambda stage, uid, cid, stamp: f'{stage}-{cid}-{stamp}')
    owed = derived(v3_process_pending=True)
    assert triggers.enqueue_summary(UID, owed) is True
    assert triggers.enqueue_summary(UID, owed) is False  # the same hand-off made twice is one task
    assert triggers.enqueue_summary(UID, {**owed, 'sync_content_revision': 2}) is True
    assert triggers.enqueue_summary(UID, {**owed, 'v3_process_attempts': 1}) is True
    assert triggers.enqueue_summary(UID, {**owed, 'v3_process_retry_after': AT}) is True
    assert triggers.enqueue_memory(UID, 'c', 'a' * 64, 0) is True
    assert triggers.enqueue_memory(UID, 'c', 'a' * 64, 0) is False
    assert triggers.enqueue_memory(UID, 'c', 'b' * 64, 0) is True
    assert triggers.enqueue_memory(UID, 'c', 'a' * 64, 1) is True
    assert {(queue, url) for queue, url, _, _, _ in tasks.seen} == {
        ('conversations-v3-summary', triggers.RECONCILE_PATH),
        ('conversations-v3-memory', triggers.MEMORY_PATH),
    }
    assert tasks.seen[0][3] == {'uid': UID, 'stage': 'summary', 'cid': 'c'}
    assert tasks.seen[-1][3] == {'uid': UID, 'cid': 'c'}


def test_a_summary_takes_the_queue_of_who_is_waiting_for_it(tasks):
    """User-ended: the user queue, rewrite or not. Automatic: first summaries before rewrites."""
    assert handoff.summary_queue(user_ended=False, rewrite=False) == handoff.SUMMARY
    assert handoff.summary_queue(user_ended=False, rewrite=True) == handoff.MEMORY
    assert handoff.summary_queue(user_ended=True, rewrite=False) == handoff.USER
    assert handoff.summary_queue(user_ended=True, rewrite=True) == handoff.USER
    first = derived(id='first', v3_process_pending=True)
    rewrite = derived(id='rewrite', v3_process_pending=True, v3_rewrites=1)
    triggers.enqueue_summary(UID, first)
    triggers.enqueue_summary(UID, {**first, 'v3_rewrites': 0})
    triggers.enqueue_summary(UID, rewrite)
    triggers.enqueue_summary(UID, {**rewrite, 'id': 'ended', 'manual_end': True}, user_ended=True)
    assert [(queue, url, payload) for queue, url, _, payload, _ in tasks.seen] == [
        ('conversations-v3-summary', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'first'}),
        ('conversations-v3-summary', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'first'}),
        # The lowest-priority queue, and still a summary task on the reconcile route.
        ('conversations-v3-memory', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'rewrite'}),
        ('conversations-v3-user', triggers.RECONCILE_PATH, {'uid': UID, 'stage': 'summary', 'cid': 'ended'}),
    ]


def test_stage_task_names_are_valid_cloud_tasks_ids_and_carry_no_raw_ids(tasks):
    triggers.enqueue_summary('owner/with:odd chars', derived(id='conversation id', v3_process_pending=True))
    triggers.enqueue_memory('owner/with:odd chars', 'conversation id', None, 0)
    for _, _, name, _, _ in tasks.seen:
        assert set(name) <= set('abcdefghijklmnopqrstuvwxyz0123456789-') and len(name) < 200
        assert 'owner' not in name and 'conversation id' not in name


def test_a_memory_retry_goes_to_the_builder_queue_later(tasks):
    triggers.enqueue_memory(UID, 'c', 'a' * 64, 0)
    triggers.enqueue_memory(UID, 'c', 'a' * 64, 0, retry_at=AT + timedelta(minutes=5))
    first, retry = tasks.seen
    assert (first[0], first[4]) == ('conversations-v3-memory', None)
    assert (retry[0], retry[1], retry[4]) == (
        'conversations-v3',
        triggers.MEMORY_PATH,
        int((AT + timedelta(minutes=5)).timestamp()),
    )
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
    assert drain.processed == ['auto', 'ended'] and drain.tasks.seen == []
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
    assert created_tasks[:2] == [('conversations-v3-summary', 'auto'), ('conversations-v3-user', 'ended')]
    assert drain.tasks.seen[1][3] == {'uid': UID, 'stage': 'summary', 'cid': 'ended'}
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
        ('conversations-v3-memory', {'uid': UID, 'stage': 'summary', 'cid': 'auto'}),
        ('conversations-v3-user', {'uid': UID, 'stage': 'summary', 'cid': 'ended'}),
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
async def test_on_a_missing_summary_queue_writes_the_summary_in_the_grouping_task(monkeypatch, drain):
    on(monkeypatch)
    drain.tasks.missing.update({'conversations-v3-summary', 'conversations-v3-user'})
    before = fallbacks()
    await service.drain_processing(UID)
    assert drain.processed == ['auto', 'ended'] and drain.tasks.seen == []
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
    with pytest.raises(HTTPException) as raised:
        await route.reconcile(route.ReconcileRequest(uid=UID, stage='summary', cid='auto'), request_, _retry=0)
    assert raised.value.status_code == 503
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
        ('conversations-v3-summary', {'uid': UID, 'stage': 'summary', 'cid': 'auto'}),
        ('conversations-v3-summary', {'uid': UID, 'stage': 'summary', 'cid': 'auto'}),
        ('conversations-v3-user', {'uid': UID, 'stage': 'summary', 'cid': 'ended'}),
        # The same queues the grouping task would choose: an automatic rewrite waits behind everything.
        ('conversations-v3-memory', {'uid': UID, 'stage': 'summary', 'cid': 'rewrite'}),
        ('conversations-v3-user', {'uid': UID, 'stage': 'summary', 'cid': 'ended-rewrite'}),
    ]
    assert tasks.seen[0][2] == tasks.seen[1][2]
    # The same name the grouping task gave it: a sweep never adds a second task for work already queued.
    triggers.enqueue_summary(UID, {**raw, 'id': 'auto'})
    assert tasks.seen[-1][2] == tasks.seen[0][2]


def test_on_a_missing_summary_queue_leaves_the_sweep_to_wake_the_builder(monkeypatch, tasks):
    on(monkeypatch)
    tasks.missing.add('conversations-v3-summary')
    before = fallbacks()
    assert service._sweep_summary_task(UID, 'auto', {'v3_process_pending': True}) is False
    assert fallbacks() == before + 1


class SweepQuery:
    """The sweep's three collection-group scans: only the owed-summary scan returns rows."""

    def __init__(self, owed):
        self.owed, self.field = owed, None

    def collection_group(self, name):
        return self

    def where(self, *, filter):
        self.field = filter.field_path
        return self

    def order_by(self, *args):
        return self

    limit = start_after = order_by

    def stream(self):
        return list(self.owed) if self.field == 'v3_process_pending' else []


@pytest.mark.asyncio
async def test_the_sweep_counts_an_owner_whose_summary_it_re_queued(monkeypatch, inline, tasks):
    def doc(uid, cid, **row):
        path = f'users/{uid}/conversations/{cid}'
        return SimpleNamespace(
            reference=SimpleNamespace(path=path), to_dict=lambda: {'v3_process_pending': True, **row}
        )

    owed = [doc('staged', 'a', v3_derived=True), doc('staged', 'b', v3_derived=True), doc('plain', 'c')]
    monkeypatch.setattr(store, 'get_firestore_client', lambda: SweepQuery(owed))
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)
    off(monkeypatch)
    reliability_experiments.configure_resolver(lambda key, uid: (key, uid) == (handoff.FLAG, 'staged'))
    woken = []
    monkeypatch.setattr(service, 'enqueue', woken.append)
    try:
        assert await service.sweep() == 2  # both owners had work started for them
    finally:
        reliability_experiments.configure_resolver(None)
    assert woken == ['plain']  # the builder is woken only for the owner outside the rollout
    assert [(queue, payload['cid']) for queue, _, _, payload, _ in tasks.seen] == [
        ('conversations-v3-summary', 'a'),
        ('conversations-v3-summary', 'b'),
    ]


@pytest.mark.parametrize(
    'metric',
    [
        'omi_conversations_v3_stage_handoffs_total',
        'omi_conversations_v3_memory_extractions_total',
        'omi_conversations_v3_memory_sweeps_total',
    ],
)
@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_sidecar.yaml'])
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


@pytest.fixture
def stage(strict, monkeypatch, inline, tasks):
    extracted, failures, locks = [], [], {}

    def extract(uid, row):
        if failures:
            raise failures.pop(0)
        extracted.append((row['id'], row['sync_content_revision']))

    monkeypatch.setattr(memory, '_extract', extract)
    monkeypatch.setattr(writers, 'acquire_memory_lock', lambda uid, token: locks.setdefault(uid, token) == token)
    monkeypatch.setattr(
        writers, 'release_memory_lock', lambda uid, token: locks.pop(uid, None) if locks.get(uid) == token else None
    )
    monkeypatch.setattr(
        writers,
        'pending_memory',
        lambda uid: [
            (key[-1], row.get('v3_memory_hash'), int(row.get('v3_memory_attempts') or 0))
            for key, row in strict.rows.items()
            if key[2] == 'conversations' and row.get('v3_memory_pending') and not row.get('v3_process_pending')
        ],
    )
    return SimpleNamespace(extracted=extracted, failures=failures, tasks=tasks, rows=strict.rows, locks=locks)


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
    assert await memory.run_task(UID, 'c') == 'busy'
    assert stage.rows[C]['v3_memory_attempts'] == 0  # nothing was claimed
    del stage.locks[UID]
    assert claim(strict) == (1, 'h1')  # another worker has this conversation
    assert await memory.run_task(UID, 'c') == 'busy'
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

    def rewrite_lands_meanwhile(uid, row):
        real(uid, row)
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
async def test_on_deliver_enqueues_one_memory_task_per_owed_conversation(monkeypatch, stage):
    on(monkeypatch)
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    assert await memory.deliver(UID) == 1
    assert await memory.deliver(UID) == 1  # a refused duplicate name is the same task
    assert stage.extracted == []
    assert [(queue, url, payload) for queue, url, _, payload, _ in stage.tasks.seen] == [
        ('conversations-v3-memory', triggers.MEMORY_PATH, {'uid': UID, 'cid': 'c'})
    ] * 2
    assert stage.tasks.seen[0][2] == stage.tasks.seen[1][2]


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
    assert (queue, url, payload) == ('conversations-v3', triggers.MEMORY_PATH, {'uid': UID, 'cid': 'c'})
    assert schedule_at is not None
    assert await memory.run_task(UID, 'c') == 'done'  # that task, served whatever the switch says by then
    assert stage.extracted == [('c', 1)]


# ---- the sweep offers a task to an extraction nobody finished --------------------------------------


def memory_sweeps(outcome):
    return memory.metrics.MEMORY_SWEEPS.labels(outcome)._value.get()


def test_a_settle_and_every_claim_move_the_sweep_time_on_and_a_clear_removes_it(strict, monkeypatch):
    strict.rows[C] = derived(v3_process_pending=True)
    before = datetime.now(timezone.utc)
    settle(strict, memory_hash='h1')
    armed = strict.rows[C]['v3_memory_due_at']
    assert before + writers.MEMORY_SWEEP_GRACE <= armed and strict.rows[C]['v3_memory_sweeps'] == 0
    # Longer than a claim: a row a worker is extracting is never in the sweep's range.
    assert writers.MEMORY_SWEEP_GRACE > writers.MEMORY_CLAIM
    strict.rows[C]['v3_memory_due_at'] = AT  # long overdue
    attempt, content_hash = claim(strict)
    claimed = strict.rows[C]['v3_memory_due_at']
    assert claimed >= before + writers.MEMORY_SWEEP_GRACE and claimed > strict.rows[C]['v3_memory_claim_until']
    writers.finish_memory(UID, 'c', attempt, content_hash, extracted=False, firestore_client=strict)
    assert strict.rows[C]['v3_memory_due_at'] == claimed  # a failed extraction stays due after the grace
    attempt, content_hash = claim(strict)
    writers.finish_memory(UID, 'c', attempt, content_hash, extracted=True, firestore_client=strict)
    assert strict.rows[C]['v3_memory_due_at'] is None


def test_the_wait_between_sweeps_of_one_marker_doubles_up_to_six_hours():
    waits = [writers.memory_sweep_wait(n) for n in (None, 0, 1, 2, 3, 4, 5, 6, 1000)]
    assert waits[:5] == [timedelta(minutes=m) for m in (15, 15, 30, 60, 120)]
    assert waits[5:] == [timedelta(hours=4)] + [timedelta(hours=6)] * 3


def test_a_swept_marker_is_moved_on_unless_a_summary_armed_it_again(strict):
    strict.rows[C] = derived(**writers.memory_patch('h1'))
    assert writers.defer_memory(UID, 'c', 'h1', 0, AT, firestore_client=strict) == 'moved'
    row = strict.rows[C]
    assert (row['v3_memory_due_at'], row['v3_memory_sweeps']) == (AT + timedelta(minutes=15), 1)
    # The sweep's read is stale: another sweep already moved it, or a summary settled and armed it anew.
    assert writers.defer_memory(UID, 'c', 'h1', 0, AT, firestore_client=strict) == 'stale'
    assert writers.defer_memory(UID, 'c', 'h0', 1, AT, firestore_client=strict) == 'stale'
    assert writers.defer_memory(UID, 'c', 'h1', 1, AT, firestore_client=strict) == 'moved'
    assert strict.rows[C]['v3_memory_due_at'] == AT + timedelta(minutes=30)
    strict.rows[C].update(v3_memory_pending=False)
    assert writers.defer_memory(UID, 'c', 'h1', 2, AT, firestore_client=strict) == 'stale'
    assert writers.defer_memory(UID, 'gone', 'h1', 0, AT, firestore_client=strict) == 'stale'


@pytest.mark.asyncio
async def test_a_marker_nothing_could_serve_leaves_the_sweep_after_its_last_visit(monkeypatch, swept):
    """No due index entry that schedules no-op work forever; the extraction itself stays owed."""
    on(monkeypatch)
    swept.rows[C] = swept.overdue(v3_process_pending=True)  # a summary that never settles
    before = memory_sweeps('retired')
    visits = 0
    while swept.rows[C]['v3_memory_due_at'] is not None:
        swept.rows[C]['v3_memory_due_at'] = AT
        assert await memory.sweep() == set()
        visits += 1
    row = swept.rows[C]
    assert visits == writers.MEMORY_MAX_SWEEPS == 10 and memory_sweeps('retired') == before + 1
    assert row['v3_memory_pending'] is True and swept.tasks.seen == []
    assert await memory.sweep() == set() and row['v3_memory_sweeps'] == 10  # never read again
    # The summary settles after all: its settle arms the marker with a fresh due time and count.
    row.update(writers.memory_patch('h2'))
    assert row['v3_memory_due_at'] is not None and row['v3_memory_sweeps'] == 0


class DueQuery:
    """Records the one query ``due_memory`` builds and answers it with ``docs``."""

    def __init__(self, docs):
        self.docs, self.calls = docs, []

    def collection_group(self, name):
        self.calls.append(('collection_group', name))
        return self

    def where(self, *, filter):
        self.calls.append(('where', filter.field_path, filter.op_string, filter.value))
        return self

    def order_by(self, field):
        self.calls.append(('order_by', field))
        return self

    def limit(self, count):
        self.calls.append(('limit', count))
        return self

    def select(self, fields):
        self.calls.append(('select', tuple(fields)))
        return self

    def stream(self):
        return list(self.docs)


def test_the_sweep_query_is_one_bounded_page_of_overdue_markers_across_owners():
    def doc(path, **row):
        return SimpleNamespace(reference=SimpleNamespace(path=path), to_dict=lambda: row)

    client = DueQuery(
        [
            doc('users/a/conversations/c1', v3_memory_hash='h1'),
            doc('users/b/conversations/c2', v3_memory_hash='h2'),
            doc('archive/x/users/a/conversations/c3'),  # not an owner's conversation: never served
        ]
    )
    assert writers.due_memory(AT, firestore_client=client) == [
        ('a', 'c1', {'v3_memory_hash': 'h1'}),
        ('b', 'c2', {'v3_memory_hash': 'h2'}),
    ]
    assert client.calls == [
        ('collection_group', 'conversations'),
        ('where', 'v3_memory_pending', '==', True),
        ('where', 'v3_memory_due_at', '<=', AT),
        ('order_by', 'v3_memory_due_at'),
        ('order_by', '__name__'),
        ('limit', writers.MEMORY_SWEEP_PAGE),
        ('select', writers.MEMORY_SWEEP_FIELDS),
    ]
    assert writers.MEMORY_SWEEP_PAGE == 500
    # The page carries the marker's own fields and the owner fence, never a conversation's content.
    assert set(writers.MEMORY_SWEEP_FIELDS) == {
        'v3_memory_hash',
        'v3_memory_attempts',
        'v3_memory_claim_until',
        'v3_memory_sweeps',
        'v3_process_pending',
        'finalization_engine',
        'finalization_owner_epoch',
    }


@pytest.fixture
def swept(stage, strict, monkeypatch):
    """The memory stage with the sweep's query answered from the fake rows, as Firestore would."""

    def due_memory(now):
        rows = [
            (key[1], key[3], dict(row))
            for key, row in strict.rows.items()
            if key[2] == 'conversations'
            and row.get('v3_memory_pending') is True
            and isinstance(row.get('v3_memory_due_at'), datetime)
            and row['v3_memory_due_at'] <= now
        ]
        page = sorted(rows, key=lambda item: (item[2]['v3_memory_due_at'], item[0], item[1]))[
            : writers.MEMORY_SWEEP_PAGE
        ]
        # As the projected query answers: only the selected fields, and only those the row has.
        return [
            (uid, cid, {field: row[field] for field in writers.MEMORY_SWEEP_FIELDS if field in row})
            for uid, cid, row in page
        ]

    monkeypatch.setattr(writers, 'due_memory', due_memory)
    monkeypatch.setattr(writers, 'defer_memory', partial(writers.defer_memory, firestore_client=strict))
    stage.overdue = lambda **updates: derived(**{**writers.memory_patch('h1'), 'v3_memory_due_at': AT, **updates})
    return stage


@pytest.mark.asyncio
async def test_the_sweep_leaves_a_marker_inside_its_grace_alone(monkeypatch, swept):
    on(monkeypatch)
    swept.rows[C] = derived(**writers.memory_patch('h1'))  # armed just now: its task is on its way
    assert await memory.sweep() == set()
    assert swept.tasks.seen == [] and swept.rows[C]['v3_memory_sweeps'] == 0


@pytest.mark.asyncio
async def test_the_sweep_gives_a_lost_extraction_its_task_back(monkeypatch, swept):
    """The task used every delivery (or was never created) and the owner records nothing more."""
    on(monkeypatch)
    swept.rows[C] = swept.overdue(v3_memory_attempts=2)
    before = memory_sweeps('enqueued')
    assert await memory.sweep() == {UID}
    [(queue, url, name, payload, schedule_at)] = swept.tasks.seen
    assert (queue, url, payload, schedule_at) == (
        'conversations-v3-memory',
        triggers.MEMORY_PATH,
        {'uid': UID, 'cid': 'c'},
        None,
    )
    assert memory_sweeps('enqueued') == before + 1
    # The name deliver() would give this work, so a sweep never adds a second task to one still queued.
    triggers.enqueue_memory(UID, 'c', 'h1', 2)
    assert swept.tasks.seen[-1][2] == name
    row = swept.rows[C]
    assert row['v3_memory_sweeps'] == 1 and row['v3_memory_due_at'] > datetime.now(timezone.utc)
    assert await memory.sweep() == set() and len(swept.tasks.seen) == 2  # moved on: not offered again
    assert await memory.run_task(UID, 'c') == 'done'
    assert swept.extracted == [('c', 1)] and row['v3_memory_pending'] is False and row['v3_memory_due_at'] is None


@pytest.mark.asyncio
async def test_the_sweep_adds_no_second_task_to_one_still_waiting(monkeypatch, swept):
    on(monkeypatch)
    swept.rows[C] = swept.overdue()
    triggers.enqueue_memory(UID, 'c', 'h1', 0)  # deliver()'s task, waiting in a backlog
    before = memory_sweeps('waiting')
    assert await memory.sweep() == set()
    assert [name for _, _, name, _, _ in swept.tasks.seen] == [swept.tasks.seen[0][2]] * 2
    assert memory_sweeps('waiting') == before + 1 and swept.rows[C]['v3_memory_sweeps'] == 1


@pytest.mark.asyncio
async def test_a_lost_task_that_never_claimed_is_replaced_once_its_name_slot_ends(monkeypatch, swept):
    """Cloud Tasks keeps a finished or purged task's name taken; the name changes with the clock slot."""
    on(monkeypatch)
    swept.rows[C] = swept.overdue()
    clock = SimpleNamespace(now=AT + timedelta(minutes=20))  # twenty minutes into the name's hour

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now

    monkeypatch.setattr(triggers, 'datetime', Clock)
    triggers.enqueue_memory(UID, 'c', 'h1', 0)  # created, then lost without a claim
    waits = []
    for expected in ('waiting', 'waiting', 'enqueued'):
        swept.rows[C]['v3_memory_due_at'] = AT  # its time has come again
        at = datetime.now(timezone.utc)
        assert await memory.sweep() == ({UID} if expected == 'enqueued' else set())
        waits.append(round((swept.rows[C]['v3_memory_due_at'] - at).total_seconds() / 60))
        clock.now += timedelta(minutes=waits[-1])
    assert waits == [15, 30, 60]  # the third sweep is past the hour the first name was made in
    assert len({name for _, _, name, _, _ in swept.tasks.seen}) == 2


@pytest.mark.asyncio
async def test_the_sweep_serves_an_owner_who_left_the_rollout_on_the_builder_queue(monkeypatch, swept):
    off(monkeypatch)
    swept.rows[C] = swept.overdue()
    assert await memory.sweep() == {UID}
    [(queue, url, _, payload, schedule_at)] = swept.tasks.seen
    assert (queue, url, payload) == ('conversations-v3', triggers.MEMORY_PATH, {'uid': UID, 'cid': 'c'})
    assert schedule_at is not None and swept.extracted == []  # a task, never a model call inside the sweep
    assert await memory.run_task(UID, 'c') == 'done' and swept.extracted == [('c', 1)]


@pytest.mark.asyncio
async def test_the_sweep_falls_back_to_the_builder_queue_when_the_memory_queue_refuses(monkeypatch, swept):
    on(monkeypatch)
    swept.tasks.missing.add('conversations-v3-memory')
    swept.rows[C] = swept.overdue()
    assert await memory.sweep() == {UID}
    assert [queue for queue, *_ in swept.tasks.seen] == ['conversations-v3']
    assert swept.rows[C]['v3_memory_sweeps'] == 1


@pytest.mark.asyncio
async def test_a_marker_no_queue_took_stays_due_for_the_next_sweep(monkeypatch, swept):
    on(monkeypatch)
    swept.tasks.missing.update({'conversations-v3-memory', 'conversations-v3'})
    swept.rows[C] = swept.overdue()
    before = memory_sweeps('failed')
    assert await memory.sweep() == set()
    row = swept.rows[C]
    assert memory_sweeps('failed') == before + 1
    assert (row['v3_memory_due_at'], row['v3_memory_sweeps'], row['v3_memory_pending']) == (AT, 0, True)
    swept.tasks.missing.clear()
    assert await memory.sweep() == {UID}


@pytest.mark.parametrize(
    'state, outcome',
    [
        ({'v3_process_pending': True}, 'summary_owed'),  # the rewrite's settle arms the extraction again
        ({'v3_memory_claim_until': datetime(2999, 1, 1, tzinfo=timezone.utc)}, 'claimed'),
        ({'finalization_owner': 'go'}, 'not_owned'),
    ],
)
@pytest.mark.asyncio
async def test_a_marker_that_cannot_be_served_now_is_only_moved_on(monkeypatch, swept, state, outcome):
    on(monkeypatch)
    swept.rows[C] = swept.overdue(**state)
    if outcome == 'not_owned':
        monkeypatch.setattr(memory, 'python_owns_finalization', lambda row: False)
    before = memory_sweeps(outcome)
    assert await memory.sweep() == set()
    assert swept.tasks.seen == [] and memory_sweeps(outcome) == before + 1
    row = swept.rows[C]
    assert row['v3_memory_pending'] is True and row['v3_memory_sweeps'] == 1 and row['v3_memory_due_at'] > AT


@pytest.mark.asyncio
async def test_one_bad_marker_does_not_stop_the_sweep_of_the_rest(monkeypatch, swept, strict):
    on(monkeypatch)
    other = ('users', 'other', 'conversations', 'd')
    swept.rows[C] = swept.overdue()
    swept.rows[other] = swept.overdue(id='d', v3_memory_due_at=AT + timedelta(seconds=1))
    real = triggers.enqueue_memory

    def enqueue(uid, *args, **kwargs):
        if uid == UID:
            raise RuntimeError('tasks api')
        return real(uid, *args, **kwargs)

    monkeypatch.setattr(triggers, 'enqueue_memory', enqueue)
    assert await memory.sweep() == {'other'}


@pytest.mark.asyncio
async def test_an_unreadable_index_is_counted_and_never_fails_the_builder_sweep(monkeypatch, inline):
    def unavailable(now):
        raise RuntimeError('FAILED_PRECONDITION: The query requires an index')

    monkeypatch.setattr(writers, 'due_memory', unavailable)
    counter = OMI_FALLBACK_TOTAL.labels(
        component='conversations_v3',
        from_mode='memory_sweep',
        to_mode='next_summary',
        reason='unavailable',
        outcome='degraded',
    )
    before = counter._value.get()
    assert await memory.sweep() == set()
    assert counter._value.get() == before + 1


@pytest.mark.asyncio
async def test_the_builder_sweep_runs_the_memory_sweep_and_counts_its_owners(monkeypatch, inline, tasks):
    monkeypatch.setattr(store, 'get_firestore_client', lambda: SweepQuery([]))
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)

    async def memory_sweep():
        return {'a', 'b'}

    monkeypatch.setattr(memory, 'sweep', memory_sweep)
    assert await service.sweep() == 2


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
    with pytest.raises(HTTPException) as raised:
        await route.reconcile(route.ReconcileRequest(uid='u', trigger='native_manual_ready'), request_, _retry=0)
    assert raised.value.status_code == 503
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
    with pytest.raises(HTTPException) as raised:
        await route.reconcile(body, request_, _retry=1)
    assert raised.value.status_code == 503


@pytest.mark.asyncio
async def test_the_route_runs_a_user_lane_wake_in_the_foreground_and_retries_a_busy_owner(monkeypatch, request_):
    reconcile = AsyncMock(return_value='committed')
    monkeypatch.setattr(service, 'reconcile', reconcile)
    body = route.ReconcileRequest(uid='u', lane='user')
    assert await route.reconcile(body, request_, _retry=0) == {'outcome': 'committed'}
    reconcile.assert_awaited_once_with('u', lane='user')
    reconcile.return_value = 'busy'
    with pytest.raises(HTTPException) as raised:
        await route.reconcile(body, request_, _retry=1)
    assert raised.value.status_code == 503


def test_the_route_refuses_a_payload_it_does_not_know():
    with pytest.raises(ValueError):
        route.ReconcileRequest(uid='u', stage='folders', cid='c')
    with pytest.raises(ValueError):
        route.ReconcileRequest(uid='u', stage='summary', cid='a/b')


@pytest.mark.asyncio
async def test_the_memory_route_answers_busy_and_provider_faults_as_retryable(monkeypatch, request_):
    run = AsyncMock(return_value='done')
    monkeypatch.setattr(memory, 'run_task', run)
    body = route.MemoryRequest(uid='u', cid='c')
    assert await route.extract_memory(body, request_, _retry=0) == {'outcome': 'done'}
    run.assert_awaited_once_with('u', 'c')
    run.return_value = 'busy'
    with pytest.raises(HTTPException) as raised:
        await route.extract_memory(body, request_, _retry=0)
    assert raised.value.status_code == 503
    response = httpx.Response(502, request=httpx.Request('POST', 'https://provider.invalid/v1/chat/completions'))
    run.side_effect = openai.InternalServerError('provider request failed', response=response, body=None)
    counted = RETRYABLE_PROCESSING_RESPONSES_TOTAL.labels(
        failure_class='provider_status', route='conversations_v3_memory'
    )
    before = counted._value.get()
    with pytest.raises(HTTPException) as raised:
        await route.extract_memory(body, request_, _retry=0)
    assert raised.value.status_code == 503
    assert counted._value.get() == before + 1  # under its own registered route label, not "other"
    run.side_effect = ValueError('bug')
    with pytest.raises(ValueError):
        await route.extract_memory(body, request_, _retry=0)
