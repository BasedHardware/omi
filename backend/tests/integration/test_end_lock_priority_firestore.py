"""A user's End that arrives while a background builder pass holds the account's lock, on a real database.

Two synthetic accounts in one database. Each has an open conversation from a running capture, and four older
recordings land late. In account ``on`` the background task that follows starts a row of outline model calls
under the account's builder lock. While its second call is in flight the user presses End (a stored
owner-level cut), and the End's task is delivered on the user lane, with the test playing the queue. The End's
task waits, the background pass stops before its next model call, commits nothing and frees the lock (the way
out of a pass that lost a race), and the End's own pass commits the ended conversation. That pass makes the
outline calls the background pass had not made yet (one pass plans the whole account), which the test measures.
In account ``first`` the End is pressed just before the background task runs, so it meets a free lock.

In both accounts every stretch is put to the model exactly once, and after the account's next wake the
two accounts hold the same documents.

Real: every Firestore read, transaction and write (the lock is a Firestore lease taken in a transaction),
the route handler, the builder pass, the stored End, the Redis commands (one in-process fake server).
Stubbed: the outline model (a stand-in that takes ``MODEL_SECONDS`` per call and titles a stretch by a
digest of its prompt), Cloud Tasks (wakes are recorded; the test delivers them), the summary stage, and
the two membership reads that admit an account to v3.

Set END_LOCK_PRIORITY_REPORT to a file path to save each account's timeline as JSON lines.

Run: firebase emulators:exec --only firestore --project demo-end-lock-priority \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-end-lock-priority ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest -s tests/integration/test_end_lock_priority_firestore.py"
"""

import asyncio
import json
import os
import threading
import time
from contextlib import ExitStack
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import fakeredis
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from config import reliability_experiments
from database import _client, redis_db
from database import conversations_v3_leases as leases
from routers import conversations_v3_tasks as route
from testing.pipeline_lab.scenario import budget
from tests.integration.test_conversations_v3_fewer_requests_firestore import (
    DAY,
    Arm,
    answer,
    differences,
    live_start,
    more_speech,
    recording,
    whole_prompt,
)
from utils.conversations.v3 import end_priority, handoff, manual_cuts, metrics, service

pytestmark = pytest.mark.integration

# Both accounts: the stored End (an owner-level cut) the builder applies.
BASE = 'end_open_conversation'
MODEL_SECONDS = 1.0
BACKLOG = 4
# conversations-v3-user in backend/deploy/ops/prod.yaml: min_backoff 2 s, doubling.
QUEUE_BACKOFF = (2, 4, 8, 16)
REQUEST = Request({'type': 'http', 'headers': []})
# The lane of the pass a model call belongs to (run_blocking carries context variables to the model's thread).
PASS_LANE: ContextVar = ContextVar('test_pass_lane', default=None)


class World:
    """One process serving both accounts: the model, the recorded wakes, the commits and the summary hand-offs."""

    def __init__(self):
        self.calls = []  # (uid, lane of the pass that asked, prompt)
        self.wakes = []  # (uid, kwargs) of every wake a pass asked the queue for
        self.commits = []  # (uid, seconds, ids of the rows committed as ended by their user)
        self.summaries = []  # (uid, lane) of every summary stage start
        self.second_call = {}  # uid -> set once the background pass began its second model call
        self.awaiting_marker = {}
        self.lock = threading.Lock()

    def model(self, uid, messages):
        prompt = json.loads(json.dumps(messages, default=str))
        with self.lock:
            self.calls.append((uid, PASS_LANE.get(), prompt))
            mine = sum(1 for seen, _, _ in self.calls if seen == uid)
        if mine == 2:
            self.second_call[uid].set()
            if uid in self.awaiting_marker:
                assert self.awaiting_marker[uid].wait(30), 'End did not install its waiting marker'
        time.sleep(MODEL_SECONDS)
        return answer(messages, by=whole_prompt)

    def prompts(self, uid):
        return [json.dumps(prompt, sort_keys=True) for seen, _, prompt in self.calls if seen == uid]

    def asked_by(self, uid, lane):
        return sum(1 for seen, asked, _ in self.calls if seen == uid and asked == lane)


@pytest.fixture
def world(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a loopback Firestore emulator')
    assert host.startswith(('127.0.0.1:', 'localhost:', '[::1]:')), 'requires a loopback Firestore emulator'
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    # The End lock is proved on the Standard outline path; outline Flex (default on) has its own unit coverage.
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')
    monkeypatch.setenv(reliability_experiments.ENV, BASE)
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True))
    world = World()
    client = _client.get_firestore_client()
    run = uuid4().hex[:12]
    world.client = client
    # One start instant for the running capture of every account: a prompt names each line's clock minute.
    world.live_at = live_start()
    world.users = {arm: client.collection('users').document(f'{arm}-{run}') for arm in ('on', 'first')}
    for user in world.users.values():
        user.set({'time_zone': 'UTC', 'ai_user_profile': {'profile_text': 'Synthetic owner who plans trips.'}})

    real_announce = end_priority.announce

    def announce(uid, waiter):
        installed = real_announce(uid, waiter)
        if installed and uid in world.awaiting_marker:
            world.awaiting_marker[uid].set()
        return installed

    monkeypatch.setattr(end_priority, 'announce', announce)
    real_reconcile, real_commit = service.reconcile, service._commit  # pyright: ignore[reportPrivateUsage]

    async def reconcile(uid, **kwargs):
        PASS_LANE.set(kwargs.get('lane', handoff.BACKGROUND))
        return await real_reconcile(uid, **kwargs)

    def commit(uid, token, recordings, existing, rows, *args, **kwargs):
        result = real_commit(uid, token, recordings, existing, rows, *args, **kwargs)
        world.commits.append((uid, time.monotonic(), [row['id'] for row in rows if row.get('manual_end')]))
        return result

    async def summaries(uid, **kwargs):
        world.summaries.append((uid, kwargs.get('lane', handoff.BACKGROUND)))

    # Both accounts are v3 accounts whose new captures are not held out (two membership reads, not under test).
    monkeypatch.setattr(manual_cuts, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(manual_cuts, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(service, 'reconcile', reconcile)
    monkeypatch.setattr(service, '_commit', commit)
    monkeypatch.setattr(service.models, 'outline', world.model)
    monkeypatch.setattr(service.models, 'live_title', lambda uid, segments: 'Live synthetic talk')
    monkeypatch.setattr(service, 'enqueue', lambda uid, **kwargs: world.wakes.append((uid, kwargs)))
    monkeypatch.setattr(service, 'drain_processing', summaries)
    try:
        yield world
    finally:
        for user in world.users.values():
            client.recursive_delete(user)


async def deliver(body):
    """One delivery of a builder task as the route answers the queue: the outcome, or the retry status."""
    try:
        with budget.scope('pipeline'):
            answered = await route.reconcile(body, REQUEST, _retry=0)
    except HTTPException as refused:
        return refused.status_code
    return answered['outcome'] if isinstance(answered, dict) else answered.status_code


def waited(outcome):
    for metric in metrics.END_LOCK_WAIT_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_sum') and sample.labels == {'outcome': outcome}:
                return sample.value
    return 0.0


def wait_count(outcome):
    for metric in metrics.END_LOCK_WAIT_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count') and sample.labels == {'outcome': outcome}:
                return sample.value
    return 0


async def story(world, arm, *, end_first=False):
    # Exclude fixture setup and readback; count the task deliveries through the next background wake.
    with ExitStack() as stack, budget.lab_io():
        operations = budget.install(stack, world.client, budget.OpCounter())
        operations.start()
        seen = await _story(world, arm, end_first=end_first)
        seen['firestore'] = {kind: operations.total(kind) for kind in ('reads', 'writes', 'deletes')}
    _report(seen)
    return seen


async def _story(world, arm, *, end_first=False):
    """The same story for one account; returns its timeline (seconds are since the user's End).

    ``end_first``: the End is pressed before the background task of the late recordings is delivered, so the
    End's pass meets a free lock and plans the whole account itself."""
    user = world.users[arm]
    uid, coll = user.id, user.collection('conversations')
    world.second_call[uid] = threading.Event()
    seen = {'arm': arm}

    # A running capture: its conversation is open.
    coll.document('live').set(recording('live', world.live_at, 6))
    assert await deliver(route.ReconcileRequest(uid=uid)) == 'committed'
    assert world.asked_by(uid, handoff.BACKGROUND) == 0

    # Four older recordings land late, and the capture goes on: one background task, four model calls owed.
    for index in range(BACKLOG):
        coll.document(f'older-{index}').set(recording(f'older-{index}', DAY + timedelta(hours=2 * index), 20))
    ref = coll.document('live')
    ref.update(more_speech(ref.get().to_dict(), 2))
    waits = {outcome: (wait_count(outcome), waited(outcome)) for outcome in ('free', 'got', 'gave_up')}
    background = None
    if not end_first:
        world.awaiting_marker[uid] = threading.Event()
        background = asyncio.create_task(deliver(route.ReconcileRequest(uid=uid)))
        assert await asyncio.to_thread(world.second_call[uid].wait, 30)

    # The user presses End (while the second call is in flight): the cut is stored, the End's task delivered.
    pressed_at = datetime.now(timezone.utc)
    assert manual_cuts.record_end(uid, ended_at=pressed_at, now=pressed_at)
    pressed = time.monotonic()
    seen['lock_held_at_end'] = leases.held(uid, 'builder', firestore_client=world.client)
    deliveries = []
    for backoff in (0, *QUEUE_BACKOFF):
        await asyncio.sleep(backoff)
        began = time.monotonic() - pressed
        answered = await deliver(route.ReconcileRequest(uid=uid, lane='user'))
        deliveries.append((round(began, 2), answered, round(time.monotonic() - pressed, 2)))
        if answered == 'committed':
            break
    seen['end_deliveries'] = deliveries
    if background is None:
        # The background task of the late recordings is delivered after the End's pass, which left it nothing.
        seen['background'] = await deliver(route.ReconcileRequest(uid=uid))
    else:
        seen['background'] = await asyncio.wait_for(background, 30)
    ended = [(at, ids) for seen_uid, at, ids in world.commits if seen_uid == uid and at > pressed and ids]
    seen['end_to_commit'] = round(ended[0][0] - pressed, 2) if ended else None
    seen['ended_rows'] = len(ended[0][1]) if ended else 0
    # The delivery that took the lock: how long after the End it had it.
    lock_waits = {
        outcome: (wait_count(outcome) - waits[outcome][0], round(waited(outcome) - waits[outcome][1], 2))
        for outcome in waits
    }
    seen['lock_waits'] = lock_waits
    seen['end_to_lock'] = round(deliveries[-1][0] + lock_waits['got'][1], 2)
    seen['calls_by_background'] = world.asked_by(uid, handoff.BACKGROUND)
    seen['calls_by_end'] = world.asked_by(uid, handoff.USER)
    seen['summary_lanes'] = [lane for seen_uid, lane in world.summaries if seen_uid == uid]
    seen['wakes_at'] = [
        round((kwargs['at'] - pressed_at).total_seconds())
        for seen_uid, kwargs in world.wakes
        if seen_uid == uid and set(kwargs) - {'source'} == {'at'} and kwargs['at'] > pressed_at
    ]
    seen['mark_left'] = redis_db.r.exists(end_priority.mark_key(uid))
    seen['yields_counted'] = int(redis_db.r.get(end_priority.yields_key(uid)) or 0)

    # The account's next wake (after a pass that stepped aside, the one it asked for).
    calls = len(world.prompts(uid))
    seen['next_wake'] = await deliver(route.ReconcileRequest(uid=uid))
    seen['calls_in_next_wake'] = len(world.prompts(uid)) - calls
    seen['prompts'] = world.prompts(uid)
    seen['state'] = Arm(world.client, user, '').state()
    return seen


def _report(seen):
    keys = (
        'arm',
        'lock_held_at_end',
        'end_deliveries',
        'background',
        'end_to_lock',
        'firestore',
        'end_to_commit',
        'lock_waits',
        'calls_by_background',
        'calls_by_end',
        'wakes_at',
        'yields_counted',
        'next_wake',
        'calls_in_next_wake',
    )
    line = json.dumps({key: seen[key] for key in keys})
    print(line)
    path = os.getenv('END_LOCK_PRIORITY_REPORT')
    if path:
        with open(path, 'a') as handle:
            handle.write(line + '\n')


def next_minute(wakes):
    """The wakes asked for about a minute after the End: what a pass that stepped aside (or lost a race) asks for."""
    return [seconds for seconds in wakes if 58 <= seconds <= 63]


@pytest.mark.asyncio
async def test_an_end_gets_the_lock_from_a_background_pass_and_both_accounts_end_with_the_same_documents(world):
    yielded = metrics.END_LOCK_YIELDS.labels('yielded')._value.get()
    first = await story(world, 'first', end_first=True)
    assert metrics.END_LOCK_YIELDS.labels('yielded')._value.get() == yielded
    on = await story(world, 'on')
    strip = lambda seen: [prompt.replace(world.users[seen['arm']].id, 'UID') for prompt in seen['prompts']]

    for seen in (first, on):
        assert seen['firestore']['reads'] > 0 and seen['firestore']['writes'] > 0
        assert seen['end_deliveries'][-1][1] == 'committed' and seen['ended_rows'] == 1
        # The End's pass went on to the summary stage on the user lane.
        assert handoff.USER in seen['summary_lanes']
        assert seen['mark_left'] == 0
        # No stretch was put to the model twice, by any pass, and the next wake asked for nothing.
        assert len(set(seen['prompts'])) == len(seen['prompts']) == BACKLOG + 1
        assert seen['next_wake'] == 'committed' and seen['calls_in_next_wake'] == 0

    # The first delivery waits and is not answered busy. The background pass stops before its
    # next model call (the call in flight is the last it makes), commits nothing and asks for the
    # next-minute wake. The End's pass has the lock within one model call and a claim step.
    assert on['lock_held_at_end'] is True
    assert [answered for _, answered, _ in on['end_deliveries']] == ['committed']
    assert on['background'] == 'raced' and on['calls_by_background'] == 2
    assert on['lock_waits']['got'][0] == 1
    assert on['end_to_lock'] <= MODEL_SECONDS + 2 * end_priority.STEP_SECONDS + 1.0
    assert on['yields_counted'] == 1 and len(next_minute(on['wakes_at'])) == 1
    assert metrics.END_LOCK_YIELDS.labels('yielded')._value.get() == yielded + 1
    # The End's own pass inherits the calls the background pass had not made: the two stretches left of the
    # backlog, then its own conversation.
    assert on['calls_by_end'] == BACKLOG - 2 + 1

    # What the account ends with is what is written when the End's pass is the one that plans the
    # late recordings (the End pressed just before their background task ran): the same questions to the
    # model in the same order, and the same documents, lock document and stored outlines included.
    assert first['lock_held_at_end'] is False and first['calls_by_end'] == BACKLOG + 1
    assert strip(on) == strip(first)
    found = differences(first['state'], on['state'])
    # Each paid key includes the owner and source update times. Only those keys may differ.
    for seen in (first, on):
        assert len(seen['state']['outline_cache']) == BACKLOG + 1
    first_keys = {row['paid_digest'] for row in first['state']['outline_cache']}
    on_keys = {row['paid_digest'] for row in on['state']['outline_cache']}
    assert len(first_keys) == len(on_keys) == BACKLOG + 1
    assert first_keys.isdisjoint(on_keys)
    expected = [f'/outline_cache[{i}]/paid_digest' for i in range(BACKLOG + 1)]
    assert [path for path, _, _ in found] == expected, found[:12]
