"""The builder's lanes and stage tasks (utils/conversations/v3/handoff.py).

Contract: the grouping task writes every summary it owes, memory extraction included; a user's End travels
on its own queue and falls back to the builder queue; a summary task and a memory task each do what the
conversation owes, whichever queue delivered them.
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

from config import sync_reprocess  # noqa: E402
from database import conversations_v3 as store, conversations_v3_leases as leases  # noqa: E402
from database import conversations_v3_processing as writers  # noqa: E402
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION  # noqa: E402
from database.conversation_tombstones import COLLECTION as TOMBSTONES  # noqa: E402
from models.memory_contracts import MemoryExtractionError  # noqa: E402
from utils.conversations import processing_retry  # noqa: E402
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

    for module in (service, memory, created):
        monkeypatch.setattr(module, 'run_blocking', run)


# ---- the queues ---------------------------------------------------------------------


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


# ---- builder wakes --------------------------------------------------------------------------------


def test_user_end_wakes_use_the_user_queue_while_background_wakes_stay_on_builder(tasks):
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


def test_a_missing_user_queue_sends_the_wake_on_the_builder_queue(tasks):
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
    assert triggers.enqueue_summary(UID, owed, source='summary_open') is True
    assert (
        triggers.enqueue_summary(UID, owed, source='summary_open') is False
    )  # the same request made twice is one task
    assert triggers.enqueue_summary(UID, {**owed, 'sync_content_revision': 2}, source='summary_open') is True
    assert triggers.enqueue_summary(UID, {**owed, 'v3_process_attempts': 1}, source='summary_open') is True
    assert triggers.enqueue_summary(UID, {**owed, 'v3_process_retry_after': AT}, source='summary_open') is True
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
    triggers.enqueue_summary(UID, first, source='summary_open')
    triggers.enqueue_summary(UID, {**first, 'v3_rewrites': 0}, source='summary_open')
    triggers.enqueue_summary(UID, rewrite, source='summary_open')
    triggers.enqueue_summary(
        UID, {**rewrite, 'id': 'ended', 'manual_end': True}, source='summary_open', user_ended=True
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
        'owner/with:odd chars', derived(id='conversation id', v3_process_pending=True), source='summary_open'
    )
    triggers.enqueue_memory('owner/with:odd chars')
    for _, _, name, _, _ in tasks.seen:
        assert set(name) <= set('abcdefghijklmnopqrstuvwxyz0123456789-') and len(name) < 200
        assert 'owner' not in name and 'conversation id' not in name


# ---- the grouping task writes its summaries --------------------------------------------------------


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
    processed = []

    async def process(uid, row, token):
        processed.append(row['id'])

    monkeypatch.setattr(service, '_process_leased', process)
    monkeypatch.setattr(created, 'deliver', AsyncMock())
    return SimpleNamespace(processed=processed, tasks=tasks)


@pytest.mark.asyncio
async def test_the_grouping_task_writes_every_summary(drain):
    await service.drain_processing(UID)
    assert drain.processed == ['ended', 'auto'] and drain.tasks.seen == []  # the conversation the user ended first
    created.deliver.assert_awaited_once_with(UID)


@pytest.mark.asyncio
async def test_a_rewrite_is_written_in_the_grouping_task_like_any_summary(monkeypatch, drain):
    monkeypatch.setattr(
        service, 'pending_processing', lambda uid: [derived(id='auto', v3_process_pending=True, v3_rewrites=1)]
    )
    await service.drain_processing(UID)
    assert drain.processed == ['auto'] and drain.tasks.seen == []


@pytest.mark.asyncio
async def test_a_conversation_held_by_another_worker_is_left_and_the_owner_woken(monkeypatch, drain):
    monkeypatch.setattr(leases, 'acquire', lambda uid, key: None if key == 'summary-auto' else 'token')
    await service.drain_processing(UID)
    assert drain.processed == ['ended']
    assert [(queue, payload) for queue, _, _, payload, _ in drain.tasks.seen] == [('conversations-v3', {'uid': UID})]
    assert await service.summarise(UID, 'auto') == 'busy'


@pytest.mark.asyncio
async def test_a_summary_task_writes_an_owed_summary_once(monkeypatch, drain):
    assert await service.run_summary_task(UID, 'auto') == 'done'
    assert drain.processed == ['auto']
    monkeypatch.setattr(service, '_load_processing_row', lambda uid, cid: derived(id=cid))
    assert await service.run_summary_task(UID, 'auto') == 'done'  # already settled: nothing to write
    assert drain.processed == ['auto']
    created.deliver.assert_awaited_with(UID)


@pytest.mark.asyncio
async def test_a_summary_task_that_could_not_begin_asks_for_a_retry(monkeypatch, drain, request_):
    """Not due yet, or its source is being repaired: a 200 would let the finished task name hold the work back."""

    async def not_now(uid, row, token):
        return service.NOT_BEGUN

    monkeypatch.setattr(service, '_process_leased', not_now)
    assert await service.run_summary_task(UID, 'auto') == 'deferred'
    response = await route.reconcile(route.ReconcileRequest(uid=UID, stage='summary', cid='auto'), request_, _retry=0)
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'locked'}
    await service.drain_processing(UID)  # in the grouping task it is left for the owner's next pass, as before
    assert drain.tasks.seen == []


def test_a_pass_that_cannot_begin_says_so_and_a_terminal_row_is_settled(monkeypatch, summary_pass):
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


# ---- the sweep ------------------------------------------------------------------------------------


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

    def stream(self):
        return list(self.query_rows.get(self.field, ()))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('reclaim', 'retirement_fails', 'writes'),
    # Reclamation follows its own switch only: parts retired while writes are off still drain.
    [('off', False, 'on'), ('on', False, 'on'), ('on', True, 'on'), ('on', False, 'off')],
)
async def test_the_sweep_wakes_each_owner_of_an_owed_summary_once(
    monkeypatch, inline, tasks, reclaim, retirement_fails, writes
):
    def doc(uid, cid, **row):
        path = f'users/{uid}/conversations/{cid}'
        return SimpleNamespace(
            reference=SimpleNamespace(path=path), to_dict=lambda: {'v3_process_pending': True, **row}
        )

    owed = [doc('first', 'a', v3_derived=True), doc('first', 'b', v3_derived=True), doc('second', 'c')]
    monkeypatch.setattr(store, 'get_firestore_client', lambda: SweepQuery(owed))
    monkeypatch.setattr(service, 'size_quarantine_filters', lambda: False)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', writes)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all' if writes == 'on' else '')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_RECLAIM', reclaim)
    woken = []
    retirement_calls = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **_: woken.append(uid))

    def retire(now):
        retirement_calls.append(now)
        if retirement_fails:
            raise ValueError('invalid retirement checkpoint')

    monkeypatch.setattr(service.transcript_part_retirement, 'sweep_due_parts', retire)
    assert await service.sweep() == 2
    assert len(retirement_calls) == (1 if reclaim == 'on' else 0)
    assert woken == ['first', 'second']
    assert tasks.seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize('as_protobuf', [False, True])
async def test_sweep_redrives_an_old_memory_marker(monkeypatch, inline, tasks, as_protobuf):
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
        'omi_conversations_v3_memory_extractions_total',
        'omi_conversations_v3_memory_busy_total',
    ],
)
@pytest.mark.parametrize(
    'profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_sidecar.yaml', 'cloud_run_gmp_backend_sync.yaml']
)
def test_the_stage_counters_survive_the_scrape_allow_lists(metric, profile):
    """backend-sync runs the stage tasks and its sidecar keeps named metrics only: a counter missing from the
    list reads as "no series", which looks like nothing extracted and nothing dropped."""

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


# ---- the summary pass extracts its memories ----------------------------------------------------------


@pytest.fixture
def summary_pass(monkeypatch):
    """service._process with the notes call stubbed; records what it was asked and what it settled."""
    seen = SimpleNamespace(kwargs=None, settled=None)
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: True)
    monkeypatch.setattr(writers, 'settle_processing', lambda *a, **kw: setattr(seen, 'settled', kw))
    monkeypatch.setattr(lifecycle, 'complete', lambda *a: pytest.fail('skipped notes'))
    monkeypatch.setattr(summary_wake, 'publish', lambda *a: None)

    def notes(uid, language, conversation, **kw):
        seen.kwargs = kw
        kw['persistence_observer'](True)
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


def test_the_summary_pass_extracts_memory_itself(summary_pass):
    assert service._process('u', owed_row(), 'token') is None
    assert 'defer_memory_extraction' not in summary_pass.kwargs


@pytest.mark.parametrize('deferred', [False, True])
def test_processing_leaves_out_a_deferred_memory_step(harness, monkeypatch, deferred):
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
    extracted = MagicMock()
    monkeypatch.setattr(processor, '_extract_memories', extracted)
    processor.process_conversation(
        SYNC_UID,
        'en',
        conversation,
        trigger=processor.ProcessingTrigger.USER_REPROCESS,
        **({'defer_memory_extraction': True} if deferred else {}),
    )
    assert extracted.call_count == (0 if deferred else 1)


def test_a_background_pass_scopes_inline_memory_flex_but_not_a_backfilled_one(summary_pass):
    service._process('u', owed_row(), 'token')
    scope = summary_pass.kwargs['memory_flex']
    assert scope.func is memory.flex_scope and scope.args == (owed_row()['finished_at'],)
    service._process('u', owed_row(backfilled=True), 'token')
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


def settle(strict, *, revision=1):
    token = leases.acquire(UID, 'summary-c', firestore_client=strict)
    try:
        return writers.settle_processing(
            UID,
            'c',
            token,
            revision,
            AT,
            notes=True,
            firestore_client=strict,
        )
    finally:
        leases.release(UID, 'summary-c', token, firestore_client=strict)


def test_a_settle_writes_no_memory_marker(strict):
    strict.rows[C] = derived(v3_process_pending=True)
    settle(strict)
    assert not [key for key in strict.rows[C] if key.startswith('v3_memory')]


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


def test_a_finish_leaves_the_marker_a_newer_change_armed(strict):
    """The words changed while the extraction ran; the final text is still owed."""
    strict.rows[C] = derived(**writers.memory_patch('h1'))
    attempt, content_hash = claim(strict)
    strict.rows[C].update(**writers.memory_patch('h2'), sync_content_revision=2)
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
async def test_a_change_that_lands_during_an_extraction_gets_its_own(stage, strict):
    """The extraction that read the old text finishes after a newer change armed the marker again."""
    stage.rows[C] = derived(**writers.memory_patch('h1'))
    real = memory._extract

    def change_lands_meanwhile(uid, cid, row):
        real(uid, cid, row)
        strict.rows[C].update(**writers.memory_patch('h2'), sync_content_revision=2)

    memory._extract = change_lands_meanwhile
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
