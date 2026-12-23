"""Experiment ``hidden_silence_planning`` (SCA-10535): a hidden conversation is planned when speech ends.

A virtual clock drives the real writes (``triggers.changed``), the real task route, the real builder pass and the
real Redis record. Only Cloud Tasks, the source loader and the outline model are stand-ins.
"""

import heapq
import itertools
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import fakeredis
import pytest
from starlette.requests import Request

from config import reliability_experiments
from database import conversations_v3 as store
from routers import conversations_v3_tasks as route
from tests.unit.test_conversations_v3_claim_growth import UID, owners_import, path, strict  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import derived
from utils.conversations.v3 import hidden_wait, service, triggers, wake_attribution
from utils.stt import demand_presence

FLAG = reliability_experiments.HIDDEN_SILENCE_PLANNING_FLAG_KEY
# In the past: the builder lease keeps the real clock and must outlive every virtual instant.
T0 = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)
SILENCE = 300


def seconds(value):
    return timedelta(seconds=value)


# The one conversation of an hour of speech: (started_at, finished_at, still open).
HOUR = (T0 - seconds(8), T0 + seconds(3590), False)


class World:
    def __init__(self, strict, monkeypatch):
        self.strict, self.monkeypatch = strict, monkeypatch
        self.now = T0
        self.presence = 'hidden'
        self.queue, self.names, self.order = [], set(), itertools.count()
        self.created, self.plans, self.outcomes = [], [], []
        self.lose = lambda name: False
        self.busy = 0

    # -- stand-ins ---------------------------------------------------------------------------------
    def enqueue(self, queue, url, name, payload, *, schedule_at=None, **_):
        if name in self.names:
            return False
        self.names.add(name)
        due = datetime.fromtimestamp(schedule_at, timezone.utc)
        self.created.append((name, due))
        if not self.lose(name):
            heapq.heappush(self.queue, (max(due, self.now), next(self.order), name, payload, 0))
        return True

    def load(self, uid, **_):
        self.plans.append(self.now)
        rows = {p[3]: deepcopy(r) for p, r in self.strict.rows.items() if len(p) == 4 and p[2] == 'conversations'}
        rows = {cid: {**row, '_v3_revision': 1} for cid, row in rows.items()}
        return (
            {cid: row for cid, row in rows.items() if row.get('recording')},
            {cid: row for cid, row in rows.items() if row.get('v3_derived')},
            [],
        )

    async def blocking(self, pool, fn, *args, **kwargs):
        if fn is store.clear_terminal_pending:
            return None
        if fn is store.load:
            return self.load(*args, **kwargs)
        if fn is store.adoptable:
            return {}
        return fn(*args, **kwargs)

    # -- the capture -------------------------------------------------------------------------------
    def speak(self, cid='r'):
        row = self.strict.rows.get(path(cid)) or {
            'id': cid,
            'recording': True,
            'source': 'omi',
            'status': 'in_progress',
            'started_at': self.now - seconds(8),
            'data_protection_level': 'standard',
            'transcript_segments': [],
            'claims': [],
        }
        # A line lands when it ends.
        start = (self.now - row['started_at']).total_seconds() - 8
        line = {'id': f'{cid}{start}', 'text': 'word ' * 12, 'start': start, 'end': start + 8, 'is_user': True}
        self.strict.rows[path(cid)] = {
            **row,
            'transcript_segments': [*row['transcript_segments'], line],
            'finished_at': self.now,
            'v3_speech_landed_at': self.now,
            'v3_pending': True,
            'v3_pending_since': row.get('v3_pending_since') or self.now,
        }
        for stored in self.strict.rows.values():
            stored['_test_revision'] = 1
        triggers.changed(UID, cid, source='speech_write')

    async def run(self, until):
        while self.queue and self.queue[0][0] <= until:
            due, _, name, payload, retry = heapq.heappop(self.queue)
            self.now = max(self.now, due)
            for stored in self.strict.rows.values():
                stored['_test_revision'] = 1
            request = Request({'type': 'http', 'headers': [(b'x-cloudtasks-taskname', name.encode())]})
            answer = await route.reconcile(route.ReconcileRequest(**payload), request, _retry=retry)
            self.outcomes.append((name, answer['outcome'] if isinstance(answer, dict) else answer.status_code))
            if not isinstance(answer, dict):
                heapq.heappush(self.queue, (self.now + seconds(30), next(self.order), name, payload, retry + 1))
        self.now = max(self.now, until)

    async def talk(self, length, cid='r', step=10):
        end = self.now + seconds(length)
        while self.now < end:
            self.speak(cid)
            await self.run(self.now + seconds(step))

    async def quiet(self, length):
        await self.run(self.now + seconds(length))

    def cards(self):
        return [(r['started_at'], r['finished_at'], r['status'] == 'in_progress') for r in derived(self.strict)]

    def tasks(self, kind):
        return [due for name, due in self.created if wake_attribution.name_class(name) == kind]


@pytest.fixture
def world(strict, monkeypatch):
    world = World(strict, monkeypatch)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return world.now

    async def nothing(*args, **kwargs):
        return None

    server = fakeredis.FakeServer()
    for module in (service, store, triggers):
        monkeypatch.setattr(module, 'datetime', Clock)
    monkeypatch.setattr(hidden_wait, 'time', SimpleNamespace(time=lambda: world.now.timestamp()))
    monkeypatch.setattr(hidden_wait, 'create_bounded_redis_client', lambda _: fakeredis.FakeRedis(server=server))
    monkeypatch.setattr(demand_presence, 'owner_presence', lambda uid: world.presence)
    monkeypatch.setattr(triggers, 'owner_presence', lambda uid: world.presence)
    monkeypatch.setattr(triggers, 'enqueue_named_task', world.enqueue)
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.test')
    monkeypatch.setattr(service, 'run_blocking', world.blocking)
    monkeypatch.setattr(route, 'run_blocking', world.blocking)
    monkeypatch.setattr(service, 'drain_processing', nothing)
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')
    monkeypatch.setattr(
        service,
        'has_pending',
        lambda uid, skip=(): any(
            r.get('v3_pending') and p[3] not in skip for p, r in strict.rows.items() if len(p) == 4
        ),
    )
    monkeypatch.setattr(
        service.models,
        'outline',
        lambda uid, messages: json.dumps(
            {
                'conversations': [
                    {'first_line': 1, 'kind': 'conversation', 'title': 'Talk', 'line': '', 'people': [], 'sections': []}
                ]
            }
        ),
    )
    monkeypatch.setattr(service.capture_timezone, 'capture_timezone', lambda uid: timezone.utc)
    monkeypatch.setattr(service.visibility, 'hydrate_recognition', lambda *args: None)
    monkeypatch.setattr(service.context, 'outline_sources', lambda *args: ({}, [], []))
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE', 'passes')
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT', '0')
    monkeypatch.setenv(reliability_experiments.ENV, f'instant_live_text,{FLAG}')
    world.server = server
    return world


def off(world):
    world.monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')


async def test_full_plans_for_a_sixty_minute_hidden_recording_on_both_settings(world):
    await world.talk(3600)
    during = len(world.plans)
    await world.quiet(SILENCE + 60)
    # Nobody saw it: no pass at all while speech lasted, then the one its end owes.
    assert (during, len(world.plans)) == (0, 1)
    # One task moved itself from deadline to deadline.
    assert len(world.tasks('hidden')) <= 3600 // SILENCE + 2 and not world.tasks('minute')
    assert world.cards() == [HOUR]


async def test_the_switch_off_plans_every_minute_as_before(world):
    off(world)
    await world.talk(3600)
    assert len(world.plans) >= 55 and not world.tasks('hidden')
    await world.quiet(SILENCE + 60)
    # The same conversation as with the switch on.
    assert world.cards() == [HOUR]


async def test_continued_speech_moves_the_deadline_without_loading_or_planning(world):
    await world.talk(SILENCE + 20)
    assert [outcome for _, outcome in world.outcomes] == ['hidden_wait'] and not world.plans
    first, second = world.tasks('hidden')
    assert first == T0 + seconds(SILENCE) and first < second <= first + seconds(SILENCE)


async def test_real_silence_is_planned_at_its_deadline(world):
    await world.talk(60)
    last = world.now - seconds(10)
    await world.quiet(SILENCE * 2 + 60)
    assert world.plans[0] == last + seconds(SILENCE)
    assert [still_open for *_, still_open in world.cards()] == [False]
    assert not world.strict.rows[path('r')].get('v3_pending')


async def test_two_stretches_with_a_real_silence_between_them(world):
    await world.talk(60)
    await world.quiet(SILENCE + 120)
    await world.talk(60)
    await world.quiet(SILENCE + 60)
    assert [still_open for *_, still_open in world.cards()] == [False, False]


async def test_silence_a_late_task_missed_is_planned_when_speech_resumes(world):
    world.lose = lambda name: '-hidden-' in name
    await world.talk(60)
    await world.quiet(SILENCE + 5)
    assert not world.plans
    world.speak()
    await world.quiet(1)
    assert len(world.plans) == 1 and len(derived(world.strict)) == 2


async def test_a_busy_builder_does_not_drop_the_deadline(world):
    await world.talk(20)
    real, answers = service.reconcile, ['busy']

    async def reconcile(uid, **kwargs):
        return answers.pop() if answers else await real(uid, **kwargs)

    world.monkeypatch.setattr(route.service, 'reconcile', reconcile)
    await world.quiet(SILENCE + 60)
    assert [outcome for _, outcome in world.outcomes][:3] == ['hidden_wait', 409, 'committed']


async def sweep(world):
    """The real sweep over the rows it would find: pending for ten minutes."""

    class Docs:
        def __init__(self, field=None):
            self.field = field

        def where(self, *, filter):
            return Docs(self.field or filter.field_path)

        def order_by(self, *_):
            return self

        def limit(self, *_):
            return self

        def stream(self):
            if self.field != 'v3_pending':
                return []
            return [
                SimpleNamespace(to_dict=lambda r=r: r, reference=SimpleNamespace(path='/'.join(p)))
                for p, r in world.strict.rows.items()
                if len(p) == 4 and r.get('v3_pending') and r['v3_pending_since'] <= world.now - timedelta(minutes=10)
            ]

    from utils.conversations.v3 import memory

    async def nothing(*args, **kwargs):
        return None

    world.monkeypatch.setattr(memory, 'redrive_pending', nothing)
    world.monkeypatch.setattr(store, 'size_quarantined', lambda uid: frozenset())
    with world.monkeypatch.context() as patch:
        patch.setattr(store, 'get_firestore_client', lambda: SimpleNamespace(collection_group=lambda _: Docs()))
        return await service.sweep()


async def test_the_sweep_leaves_a_waiting_owner_alone_and_recovers_a_lost_task(world):
    await world.talk(900)
    assert await sweep(world) == 0 and not world.plans
    # The pending deadline task is lost; speech stops.
    world.queue.clear()
    await world.quiet(SILENCE)
    assert not world.plans
    await world.quiet(hidden_wait.GRACE_SECONDS)
    assert await sweep(world) == 1
    await world.quiet(1)
    assert len(world.plans) == 1 and derived(world.strict)[0]['status'] != 'in_progress'


async def test_the_sweep_still_wakes_for_a_recording_the_wait_does_not_cover(world):
    world.strict.rows[path('old')] = {
        'id': 'old',
        'recording': True,
        'status': 'completed',
        'v3_pending': True,
        'v3_pending_since': T0 - timedelta(hours=1),
    }
    await world.talk(30)
    assert await sweep(world) == 1


async def test_the_sweep_with_the_switch_off_wakes_as_before(world):
    await world.talk(900)
    off(world)
    assert await sweep(world) == 1


async def test_becoming_visible_mid_recording_plans_the_pending_speech(world):
    await world.talk(120)
    assert not world.plans
    world.presence = 'visible'
    triggers.hidden_requested(UID)
    await world.quiet(1)
    assert len(world.plans) == 1 and derived(world.strict)[0]['status'] == 'in_progress'
    # Visible pacing is untouched: writes wake by the minute, and the leftover wait costs one ordinary pass.
    await world.talk(120)
    assert len(world.plans) >= 3


async def test_end_while_speech_is_pending_plans_at_once(world):
    await world.talk(120)
    world.strict.rows[path('r')]['status'] = 'completed'
    triggers.changed(UID, 'r', source='manual_end', manual_end=True)
    await world.quiet(1)
    (card,) = derived(world.strict)
    assert len(world.plans) == 1 and card['manual_end'] and card['status'] != 'in_progress'


async def test_close_wakes_at_once_even_while_another_session_stays_hidden(world):
    await world.talk(60)
    world.strict.rows[path('r')]['status'] = 'completed'
    triggers.changed(UID, 'r', source='finalize')
    await world.quiet(1)
    assert len(world.plans) == 1


async def test_the_window_cap_is_planned_while_speech_continues(world):
    world.monkeypatch.setenv('CONVERSATIONS_V3_MAX_WINDOW_SECONDS', '1200')
    await world.talk(1300)
    assert world.plans and world.plans[0] == T0 + seconds(1200)
    first = derived(world.strict)[0]
    assert first['status'] != 'in_progress' and first['finished_at'] <= T0 + seconds(1200)
    await world.talk(1200)
    assert [still_open for *_, still_open in world.cards()][:2] == [False, False]


async def test_an_open_conversation_keeps_its_own_cap_after_a_requested_plan(world):
    world.monkeypatch.setenv('CONVERSATIONS_V3_MAX_WINDOW_SECONDS', '1200')
    await world.talk(600)
    triggers.hidden_requested(UID)
    await world.talk(700)
    # Without the plan's own start the wait would count 1200 s from the next write.
    assert derived(world.strict)[0]['status'] != 'in_progress'


@pytest.mark.parametrize('presence', ['visible', 'unknown', 'stale', 'no_entry', 'error', 'unconfigured'])
async def test_any_other_presence_behaves_exactly_as_with_the_switch_off(world, presence):
    world.presence = presence
    await world.talk(300)
    admitted, plans = list(world.created), list(world.plans)
    world.strict.rows.clear()
    world.queue, world.names, world.created, world.plans, world.now = [], set(), [], [], T0
    off(world)
    await world.talk(300)
    assert (admitted, plans) == (world.created, world.plans) and plans


async def test_presence_lost_during_the_wait_plans_at_the_waiting_deadline(world):
    await world.talk(290)
    world.presence = 'stale'
    await world.quiet(20)
    assert world.plans == [T0 + seconds(SILENCE)]


async def test_the_switch_turned_off_mid_wait_restores_the_ordinary_wake_and_the_full_pass(world):
    await world.talk(60)
    off(world)
    world.speak()
    await world.quiet(1)
    assert len(world.plans) == 1 and world.tasks('minute')


async def test_audio_changes_on_an_open_recording_wait_for_the_close(world):
    await world.talk(30)
    await world.quiet(SILENCE + 60)
    planned = len(world.plans)
    row = world.strict.rows[path('r')]
    assert not row.get('v3_pending')
    for _ in range(20):
        if not world.strict.rows[path('r')].get('v3_pending'):
            triggers.changed(UID, 'r', source='audio_rearm', capture_open=True)
        await world.quiet(60)
    assert world.strict.rows[path('r')]['v3_pending'] and len(world.plans) == planned
    assert await sweep(world) == 0
    world.strict.rows[path('r')]['status'] = 'completed'
    triggers.changed(UID, 'r', source='finalize')
    await world.quiet(5)
    assert len(world.plans) == planned + 1 and not world.strict.rows[path('r')].get('v3_pending')


@pytest.mark.parametrize(
    'switch, source, extra', [('on', 'audio_rearm', {}), ('off', 'audio_rearm', {'capture_open': True})]
)
async def test_audio_on_a_closed_recording_or_with_the_switch_off_wakes_as_before(world, switch, source, extra):
    if switch == 'off':
        off(world)
    world.strict.rows[path('r')] = {'id': 'r', 'recording': True, 'status': 'completed'}
    triggers.changed(UID, 'r', source='audio_rearm', **extra)
    assert len(world.tasks('minute')) == 1


@pytest.mark.parametrize('source', ['batch_commit', 'sync_assign', 'finalize', 'playback_rebuild'])
def test_only_a_live_capture_s_own_writes_wait(world, source):
    world.strict.rows[path('r')] = {'id': 'r', 'recording': True, 'status': 'in_progress'}
    triggers.changed(UID, 'r', source=source)
    assert world.tasks('minute') and not world.tasks('hidden')


async def test_a_write_without_new_words_does_not_extend_the_wait(world):
    world.speak()
    await world.quiet(200)
    triggers.changed(UID, 'r', source='speech_write', speech=False)
    await world.quiet(101)
    assert world.plans == [T0 + seconds(SILENCE)]


async def test_a_redis_failure_wakes_and_plans_as_before_and_is_counted(world):
    from utils.metrics import OMI_FALLBACK_TOTAL

    def fallbacks():
        return sum(
            s.value
            for m in OMI_FALLBACK_TOTAL.collect()
            for s in m.samples
            if s.labels.get('from_mode') == 'hidden_wait' and s.name.endswith('_total')
        )

    before = fallbacks()
    world.monkeypatch.setattr(hidden_wait, '_redis', lambda: (_ for _ in ()).throw(ConnectionError()))
    world.speak()
    await world.quiet(1)
    assert len(world.plans) == 1 and not world.tasks('hidden') and fallbacks() > before
    assert triggers.hidden_deadline_due(UID) and hidden_wait.covered(UID) == frozenset()


def test_a_deadline_that_cannot_be_scheduled_falls_back_to_the_ordinary_wake(world):
    enqueue = world.enqueue

    def refuse(queue, url, name, payload, **kwargs):
        if '-hidden-' in name:
            raise RuntimeError('queue')
        return enqueue(queue, url, name, payload, **kwargs)

    world.monkeypatch.setattr(triggers, 'enqueue_named_task', refuse)
    world.speak()
    assert len(world.tasks('minute')) == 1


async def test_deliveries_separate_a_moved_wait_from_a_full_pass(world):
    def count(outcome):
        return sum(
            wake_attribution.DELIVERIES.labels('hidden', outcome, writes, 'unknown')._value.get()
            for writes in wake_attribution.DELIVERY_WRITES
        )

    moved, planned = count('hidden_wait'), count('committed')
    await world.talk(SILENCE + 20)
    await world.quiet(SILENCE)
    # Two moves, each to the deadline of the latest speech, then the pass that deadline owes.
    assert (count('hidden_wait') - moved, count('committed') - planned) == (2, 1)


async def test_a_request_plans_pending_speech_once_and_nothing_when_none_waits(world):
    triggers.hidden_requested(UID)
    assert not world.created
    await world.talk(60)
    for _ in range(5):
        triggers.hidden_requested(UID)
    await world.quiet(1)
    assert len(world.plans) == 1


async def test_a_finished_stretch_keeps_its_own_lock_deadline_while_new_speech_waits(world):
    world.monkeypatch.setenv('CONVERSATIONS_V3_LOCK_SECONDS', '900')
    await world.talk(60)
    await world.quiet(SILENCE + 60)
    planned = len(world.plans)
    await world.talk(900)  # hidden speech never stops, yet the first stretch locks on time
    lock = T0 + seconds(50 + 900)
    assert planned and lock in world.plans[planned:]
    assert world.cards()[0][2] is False
