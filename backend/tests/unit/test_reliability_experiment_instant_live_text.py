"""Experiment ``instant_live_text``: speech that misses its minute's grouping run is grouped within a slot.

``triggers.enqueue`` names the grouping task by owner and wall-clock minute, and Cloud Tasks refuses a
name it has seen for about an hour. A speech write in a minute whose task already ran (or is scheduled
for later in the minute) is therefore dropped as a duplicate and waits for the owner's next scheduled
wake. Off (the default) that stays exactly so. On, the refused write-driven wake enqueues one follow-up
task at the end of its 15 s slot. The experiment also turns on the open conversation's device stamp
(``v3_capture_device_id``), which the app reads to show its own speech recognition.
"""

import asyncio
import hashlib
import re
from datetime import datetime, timedelta, timezone

import fakeredis
import fakeredis.aioredis
import pytest
from unittest.mock import MagicMock

from config import reliability_experiments
from config.conversations_v3 import (
    LATE_CADENCE_RELAX_ENV,
    LATE_FOLLOW_UP_MINUTE_NAME_ENV,
    LATE_FOLLOW_UP_PRESENCE_READ_ENV,
    LATE_FOLLOW_UP_PRESENCE_SKIP_ENV,
)
from redis import exceptions as redis_exceptions
from models.conversation import ConversationsLiveResponse
from routers import conversations as routes
from utils.conversations.v3 import capture_device, triggers, wake_attribution
from utils.stt import demand_presence
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, put_recording, reconcile_at, speech, timing

EXPERIMENT = 'instant_live_text'
PHONE = 'ios_06b76a44'
# 12:00:20 UTC: second 20 of its minute, inside the slot that ends at second 30.
NOW = datetime(2026, 11, 25, 12, 0, 20, tzinfo=timezone.utc)
MINUTE = int(NOW.timestamp()) // 60
SLOT_END = int(NOW.timestamp()) + 10
# Margin 50 W2D: a hidden owner's follow-up waits for the end of the minute (12:01:00).
MINUTE_END = (MINUTE + 1) * 60


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


class Queue:
    """Cloud Tasks' naming rule: a name is created once, then refused."""

    def __init__(self, taken=()):
        self.names = set(taken)
        self.created = []

    def enqueue(self, queue, url, task_id, payload, *, schedule_at=None, **_):
        if task_id in self.names:
            return False
        self.names.add(task_id)
        self.created.append((task_id, schedule_at, url, payload))
        return True


@pytest.fixture
def queue(monkeypatch):
    fake = Queue()
    monkeypatch.setattr(triggers, 'enqueue_named_task', fake.enqueue)
    monkeypatch.setattr(triggers, 'task_base', lambda: 'https://tasks.test')
    monkeypatch.delenv('REDIS_DB_HOST', raising=False)  # hermetic unless a test seats a presence server

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(triggers, 'datetime', Clock)
    return fake


def minute_name(uid='u', minute=MINUTE):
    return f'conversations-v3-{hashlib.sha256(uid.encode()).hexdigest()[:32]}-{minute}'


def next_minute_name(uid='u'):
    """SCA-6050: a hidden owner's relaxed follow-up takes the next minute's ordinary task name."""
    return minute_name(uid, MINUTE + 1)


def test_registered():
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS


def test_any_enabled_reads_each_name(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    assert not reliability_experiments.any_enabled('end_button_by_device', EXPERIMENT)
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    assert reliability_experiments.any_enabled('end_button_by_device', EXPERIMENT)
    with pytest.raises(KeyError):
        reliability_experiments.any_enabled(EXPERIMENT, 'not_registered')


def test_off_a_refused_wake_enqueues_nothing_more(off, queue):
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='speech_write')
    assert [name for name, *_ in queue.created] == [minute_name()]


def test_on_the_first_wake_of_a_minute_is_today_s_task_alone(on, queue):
    triggers.enqueue('u', source='speech_write')
    assert queue.created == [
        (minute_name(), int(NOW.timestamp()), 'https://tasks.test/v1/conversations-v3/reconcile', {'uid': 'u'})
    ]


def test_on_a_refused_wake_gets_one_follow_up_at_the_end_of_its_slot(on, queue):
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='speech_write')
    # A third write of the same slot shares the follow-up: it starts after all of them.
    triggers.enqueue('u', source='speech_write')
    assert [(name, at) for name, at, *_ in queue.created] == [
        (minute_name(), int(NOW.timestamp())),
        (f'{minute_name()}-late-{SLOT_END}', SLOT_END),
    ]
    assert SLOT_END % triggers.FOLLOW_UP_SLOT_SECONDS == 0 and 0 < SLOT_END - int(NOW.timestamp()) <= 15


def test_on_a_write_in_a_later_slot_gets_its_own_follow_up(on, queue, monkeypatch):
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='speech_write')
    later = NOW + timedelta(seconds=15)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later

    monkeypatch.setattr(triggers, 'datetime', Later)
    triggers.enqueue('u', source='speech_write')
    assert [at for _, at, *_ in queue.created] == [int(NOW.timestamp()), SLOT_END, SLOT_END + 15]


def test_on_the_builder_s_scheduled_wakes_and_user_ends_never_chain(on, queue):
    scheduled = NOW + timedelta(seconds=5)
    triggers.enqueue('u', source='self_tail', at=scheduled)
    # The same minute name again, as a scheduled wake: refused, and left at that.
    triggers.enqueue('u', source='self_tail', at=scheduled)
    triggers.enqueue('u', source='manual_end', manual_end_id='cut')
    triggers.enqueue('u', source='manual_end', manual_end_id='cut')
    names = [name for name, *_ in queue.created]
    assert len(names) == 2 and not any('-late-' in name for name in names)


def test_on_another_owner_s_minute_is_not_followed_up(on, queue):
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('other', source='speech_write')
    assert [name for name, *_ in queue.created] == [minute_name(), minute_name('other')]


# ---- SCA-6050: the follow-up measures listen presence; suppression is a default-off switch -------------


class Presence:
    """The listen presence hash on one fake Redis: written by the real heartbeat, read by the real reader."""

    def __init__(self, monkeypatch):
        self.server = fakeredis.FakeServer()
        self.reads = 0
        sync = fakeredis.FakeRedis(server=self.server)
        writer = fakeredis.aioredis.FakeRedis(server=self.server)
        presence = self

        class Counted:
            def eval(self, *args):
                presence.reads += 1
                return sync.eval(*args)

        self.sync = sync
        monkeypatch.setattr(demand_presence, '_client', writer)
        monkeypatch.setattr(demand_presence, 'create_bounded_redis_client', lambda timeout: Counted())
        monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
        monkeypatch.setenv('REDIS_DB_HOST', 'presence.test')
        monkeypatch.delenv(LATE_FOLLOW_UP_PRESENCE_READ_ENV, raising=False)
        monkeypatch.delenv(LATE_FOLLOW_UP_PRESENCE_SKIP_ENV, raising=False)

    def seat(self, socket, state, uid='u'):
        asyncio.run(demand_presence.update_presence(uid, socket, state))

    def stale(self, socket, state='hidden', uid='u'):
        self.sync.hset(demand_presence._key(uid), socket, f'{state}:1')


@pytest.fixture
def presence(monkeypatch):
    return Presence(monkeypatch)


@pytest.fixture
def suppress(monkeypatch):
    monkeypatch.setenv(LATE_FOLLOW_UP_PRESENCE_SKIP_ENV, 'on')


def decisions():
    return {
        d: wake_attribution.LATE_FOLLOW_UP_PRESENCE.labels(d)._value.get() for d in wake_attribution.PRESENCE_DECISIONS
    }


def counted(before):
    """The presence decisions counted since ``before``, without zeros."""
    return {d: n - before[d] for d, n in decisions().items() if n != before[d]}


def follow_ups():
    return {r: wake_attribution.WAKES.labels('late_follow_up', r)._value.get() for r in wake_attribution.WAKE_RESULTS}


def refused_wake():
    """The minute's task, then a refused write-driven wake of the same minute."""
    triggers.enqueue('u', source='batch_commit')
    triggers.enqueue('u', source='batch_commit')


_PLAIN_MINUTE = re.compile(r'conversations-v3-[0-9a-f]{32}-(\d+)')


def is_follow_up(name):
    """A ``-late-`` follow-up, or (SCA-6050, hidden owner) one named for a minute after the writes' own."""
    plain = _PLAIN_MINUTE.fullmatch(name)
    return '-late-' in name or bool(plain and int(plain[1]) > MINUTE)


def late_names(queue):
    return [name for name, *_ in queue.created if is_follow_up(name)]


def test_on_by_default_a_hidden_owner_is_measured_and_still_followed_up(on, queue, presence):
    presence.seat('phone', 'hidden')
    presence.seat('tablet', 'hidden')
    before, attempts = decisions(), follow_ups()
    refused_wake()
    # Followed up at the minute's end (Margin 50 W2D relaxed cadence), never skipped, under the next minute's name.
    assert [(name, at) for name, at, *_ in queue.created if is_follow_up(name)] == [(next_minute_name(), MINUTE_END)]
    assert counted(before) == {'would_skip': 1}
    # The create attempt is counted as before: measuring changes nothing on the wakes counter.
    assert follow_ups()['created'] - attempts['created'] == 1
    assert presence.reads == 1  # only the refused wake reads presence; the create path never does


def test_suppression_on_a_hidden_owner_gets_no_follow_up_and_no_create_attempt(on, queue, presence, suppress):
    presence.seat('phone', 'hidden')
    before, attempts = decisions(), follow_ups()
    refused_wake()
    assert [name for name, *_ in queue.created] == [minute_name()]
    assert counted(before) == {'skipped': 1}
    assert follow_ups() == attempts


ARRANGEMENTS = [
    pytest.param(lambda p: p.seat('phone', 'visible'), 'visible', id='visible'),
    pytest.param(lambda p: p.seat('phone', 'unknown'), 'unknown', id='unknown'),
    pytest.param(lambda p: (p.seat('phone', 'hidden'), p.seat('desktop', 'visible')), 'visible', id='one_visible'),
    pytest.param(lambda p: (p.seat('phone', 'hidden'), p.seat('old_app', 'unknown')), 'unknown', id='one_unknown'),
    pytest.param(lambda p: p.sync.hset(demand_presence._key('u'), 'bad', 'garbage'), 'unknown', id='malformed'),
    pytest.param(lambda p: None, 'no_entry', id='no_session'),
    # The listen heartbeat stopped (STT_LIVE_DEMAND_ENABLED off on listen, a crashed socket): its lease lapsed.
    pytest.param(lambda p: p.stale('phone'), 'stale', id='stale_only'),
    # The heartbeat's own rule: a stale member is not hidden demand, even beside a fresh hidden one.
    pytest.param(lambda p: (p.seat('phone', 'hidden'), p.stale('gone')), 'stale', id='fresh_hidden_and_stale'),
    pytest.param(lambda p: (p.seat('phone', 'hidden'), p.seat('phone', 'close')), 'no_entry', id='closed'),
    pytest.param(lambda p: p.seat('phone', 'hidden', uid='other'), 'no_entry', id='another_owner_hidden'),
]


@pytest.mark.parametrize('arrange,decision', ARRANGEMENTS)
def test_suppression_on_a_refused_wake_is_followed_up_unless_every_live_session_is_hidden(
    on, queue, presence, suppress, arrange, decision
):
    arrange(presence)
    before = decisions()
    refused_wake()
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}']
    assert counted(before) == {decision: 1}
    assert presence.reads == 1


def test_read_classes_agree_with_the_heartbeat_verdict(presence):
    """``hidden`` from the read is exactly the heartbeat's own 0 verdict (``_VERDICT``) on a non-empty hash."""
    verdict = "local key = KEYS[1]\nlocal now = tonumber(redis.call('TIME')[1])" + demand_presence._VERDICT
    key = demand_presence._key('u')
    values = ['hidden:9999999999', 'hidden:1', 'visible:9999999999', 'unknown:9999999999', 'visible:1', 'x']
    for first in values:
        for second in values + [None]:
            presence.sync.delete(key)
            presence.sync.hset(key, 'a', first)
            if second is not None:
                presence.sync.hset(key, 'b', second)
            read = presence.sync.eval(demand_presence.READ, 1, key).decode()
            assert (read == 'hidden') == (presence.sync.eval(verdict, 1, key) == 0), (first, second, read)


@pytest.mark.parametrize(
    'failure',
    [
        pytest.param(ConnectionError('refused'), id='connection'),
        pytest.param(redis_exceptions.TimeoutError('slow'), id='timeout'),
        pytest.param(redis_exceptions.ResponseError('NOSCRIPT'), id='redis_error'),
    ],
)
def test_suppression_on_a_redis_failure_follows_up_and_reports_once(
    on, queue, presence, suppress, monkeypatch, failure
):
    presence.seat('phone', 'hidden')

    class Down:
        def eval(self, *args):
            raise failure

    fallback = MagicMock()
    monkeypatch.setattr(demand_presence, 'create_bounded_redis_client', lambda timeout: Down())
    monkeypatch.setattr(demand_presence, 'record_fallback', fallback)
    monkeypatch.setattr(demand_presence, '_last_read_unavailable', None)
    before = decisions()
    refused_wake()
    triggers.enqueue('u', source='batch_commit')  # a second refusal in the same interval
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}']
    assert counted(before) == {'error': 2}
    assert fallback.call_count == 1
    assert fallback.call_args.kwargs == {
        'component': 'conversations_v3',
        'from_mode': 'demand_presence',
        'to_mode': 'late_follow_up',
        'reason': 'gate_unavailable',
        'outcome': 'recovered',
    }


def test_suppression_on_a_malformed_redis_answer_follows_up(on, queue, presence, suppress, monkeypatch):
    monkeypatch.setattr(demand_presence, 'create_bounded_redis_client', lambda timeout: MagicMock(eval=lambda *a: b'0'))
    monkeypatch.setattr(demand_presence, 'record_fallback', MagicMock())
    before = decisions()
    refused_wake()
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}']
    assert counted(before) == {'error': 1}


@pytest.mark.parametrize(
    'unset,decision',
    [
        pytest.param(lambda m: m.delenv('OMI_ENV_STAGE'), 'unconfigured', id='stage_missing'),
        pytest.param(lambda m: m.delenv('REDIS_DB_HOST'), 'unconfigured', id='redis_unconfigured'),
        pytest.param(lambda m: m.setenv(LATE_FOLLOW_UP_PRESENCE_READ_ENV, 'off'), 'disabled', id='measurement_off'),
    ],
)
def test_suppression_on_without_a_presence_read_a_refused_wake_is_followed_up(
    on, queue, presence, suppress, monkeypatch, unset, decision
):
    presence.seat('phone', 'hidden')
    unset(monkeypatch)
    before = decisions()
    refused_wake()
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}']
    assert counted(before) == {decision: 1}
    assert presence.reads == 0


def test_no_presence_read_outside_the_refused_write_driven_wake(on, queue, presence, suppress, monkeypatch):
    presence.seat('phone', 'hidden')
    monkeypatch.setattr(triggers, 'settle_older_enabled', lambda uid: True)
    before = decisions()
    triggers.enqueue('u', source='speech_write')  # the normal create path: the minute's first wake
    assert presence.reads == 0
    scheduled = NOW + timedelta(seconds=5)
    for _ in range(2):  # the first of each creates its task, the second is refused
        triggers.enqueue('u', source='speech_write', wake_key='w')
        triggers.enqueue('u', source='self_tail', at=scheduled)
        triggers.enqueue('u', source='manual_end', manual_end_id='cut')
        triggers.enqueue('u', source='self_settle', at=scheduled, settlement=True)
        triggers.enqueue('u', source='native_ready', native_manual_ready=('c', 1))
        triggers.enqueue('u', source='finish_landed', finish_wake=('cut', NOW))
    assert presence.reads == 0 and counted(before) == {}
    assert not late_names(queue)


def test_off_a_refused_wake_never_reads_presence(off, queue, presence, suppress):
    presence.seat('phone', 'hidden')
    before = decisions()
    refused_wake()
    assert presence.reads == 0 and not late_names(queue) and counted(before) == {}


def test_suppressed_write_stays_pending_and_turning_visible_wakes_nothing(on, queue, presence, suppress, monkeypatch):
    """The owner's ask (a): the minute's task already ran, a write is refused and its follow-up suppressed,
    then the session turns visible with no new write.

    ``changed`` marks the recording pending before it enqueues, so the write is durable pending work. Turning
    visible only rewrites the presence hash; it enqueues nothing. The pending work is then woken by, in order:
    the builder's own continuation if the minute's pass scheduled one (``self_group`` for an unfinished group,
    at least a minute later; ``self_race`` / ``self_tail``), else the owner's next write-driven wake (as this
    test shows, which once visible gets its 15 s follow-up again), else the */5 ``service.sweep``, which wakes an
    owner whose ``v3_pending_since`` is at least 10 minutes old: up to about 15 minutes. That worst case is the
    same as with instant_live_text off; suppression never makes it longer.
    """
    pending = []
    monkeypatch.setattr(triggers.store, 'mark_pending', lambda uid, cid, manual_end=False: pending.append(cid) or True)
    queue.names.add(minute_name())  # the minute's task already ran before this write
    presence.seat('phone', 'hidden')
    before = decisions()
    triggers.changed('u', 'rec', source='speech_write')
    assert pending == ['rec'] and queue.created == [] and counted(before) == {'skipped': 1}

    presence.seat('phone', 'visible')  # the transcript is on screen again, no new write
    assert queue.created == []

    triggers.changed('u', 'rec', source='speech_write')  # the next write: followed up within its slot
    assert pending == ['rec', 'rec']
    assert [name for name, *_ in queue.created] == [f'{minute_name()}-late-{SLOT_END}']
    assert counted(before) == {'skipped': 1, 'visible': 1}


def test_enqueue_named_task_says_whether_it_created_the_task(monkeypatch):
    from google.api_core.exceptions import AlreadyExists
    from utils import cloud_tasks

    class Client:
        def __init__(self):
            self.seen = set()

        def queue_path(self, *parts):
            return '/'.join(parts)

        def task_path(self, *parts):
            return '/'.join(parts)

        def create_task(self, *, parent, task):
            if task.name in self.seen:
                raise AlreadyExists('duplicate')
            self.seen.add(task.name)

    client = Client()
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'p')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'l')
    monkeypatch.setattr(cloud_tasks, '_get_tasks_client', lambda: client)
    monkeypatch.setattr(cloud_tasks, '_invoker_sa', lambda: 'sa@test')
    monkeypatch.setattr(cloud_tasks, '_oidc_audience', lambda: 'https://tasks.test')
    assert cloud_tasks.enqueue_named_task('q', 'https://tasks.test/x', 'name', {}) is True
    assert cloud_tasks.enqueue_named_task('q', 'https://tasks.test/x', 'name', {}) is False


@pytest.mark.asyncio
async def test_on_the_open_conversation_names_the_device_behind_its_latest_speech(on, strict, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    timing(monkeypatch, 900, 900)
    segments = speech(4)
    landed = T0 + timedelta(seconds=segments[-1]['end'] + 30)
    put_recording(strict, segments, status='in_progress', landed=landed)
    strict.rows[path('r')]['client_device_id'] = PHONE
    assert await reconcile_at(strict, monkeypatch, landed) == 'committed'
    (row,) = derived(strict)
    assert row['tile_state'] == 'live' and row[capture_device.FIELD] == PHONE


def serve(monkeypatch, **extra):
    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    row = {
        'id': 'open',
        'status': 'in_progress',
        'created_at': now,
        'started_at': now,
        'finished_at': now,
        'v3_derived': True,
        'tile_state': 'live',
        'structured': {'title': 'Plan', 'emoji': '🌳'},
        'v3_recording_ids': ['r'],
        **extra,
    }
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(routes.conversations_v3_live, 'recent_windows', lambda uid, **kw: ([row], 1))
    monkeypatch.setattr(routes.v3_client_capability, 'note_capable', lambda uid: None)
    result = routes.get_live_conversation('u', 'store')
    return ConversationsLiveResponse(**result).model_dump(exclude_unset=True)['conversation']


def test_on_the_live_read_serves_the_device(on, monkeypatch):
    assert serve(monkeypatch, **{capture_device.FIELD: PHONE})[capture_device.FIELD] == PHONE


def test_off_the_live_read_serves_no_device(off, monkeypatch):
    assert capture_device.FIELD not in serve(monkeypatch, **{capture_device.FIELD: PHONE})


# ---- Margin 50 W2D: a hidden owner's follow-up is due at the minute's end, not the 15 s slot's -------------


def at(when):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when

    return Clock


def speak_for_a_minute(monkeypatch, *, every=5):
    """Continuous speech from 12:00:00 to 12:00:55: the minute's task, then a refused write every ``every`` s."""
    start = NOW.replace(second=0)
    for second in range(0, 60, every):
        monkeypatch.setattr(triggers, 'datetime', at(start + timedelta(seconds=second)))
        triggers.enqueue('u', source='speech_write')


def late_due(queue):
    return [at for name, at, *_ in queue.created if is_follow_up(name)]


def test_relaxed_cadence_cuts_a_hidden_minute_of_follow_ups_by_at_least_half(on, queue, presence, monkeypatch):
    presence.seat('phone', 'hidden')
    speak_for_a_minute(monkeypatch)
    relaxed = late_due(queue)
    assert relaxed == [MINUTE_END]  # one follow-up for the whole minute, due when it ends

    monkeypatch.setenv(LATE_CADENCE_RELAX_ENV, 'off')  # the kill switch restores the 15 s slots
    fast = Queue()
    monkeypatch.setattr(triggers, 'enqueue_named_task', fast.enqueue)
    speak_for_a_minute(monkeypatch)
    assert late_due(fast) == [MINUTE * 60 + 15, MINUTE * 60 + 30, MINUTE * 60 + 45, MINUTE_END]
    assert len(relaxed) <= len(late_due(fast)) / 2


@pytest.mark.parametrize('arrange,decision', ARRANGEMENTS)
def test_relaxed_cadence_keeps_the_15_s_slot_unless_every_live_session_is_hidden(
    on, queue, presence, arrange, decision
):
    arrange(presence)
    refused_wake()
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}']


@pytest.mark.parametrize('relax', ['on', 'off'])
def test_relaxed_cadence_never_delays_ends_finishes_or_native_ready(on, queue, presence, monkeypatch, relax):
    monkeypatch.setenv(LATE_CADENCE_RELAX_ENV, relax)
    presence.seat('phone', 'hidden')
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='manual_end', manual_end_id='rec')
    triggers.enqueue('u', source='finish_landed', finish_wake=('cut', NOW))
    triggers.enqueue('u', source='native_ready', native_manual_ready=('rec', 1))
    assert all(at == int(NOW.timestamp()) for _, at, *_ in queue.created)
    assert len(queue.created) == 4 and not late_names(queue)


def test_relaxed_cadence_needs_the_presence_read(on, queue, presence, monkeypatch):
    presence.seat('phone', 'hidden')
    monkeypatch.setenv(LATE_FOLLOW_UP_PRESENCE_READ_ENV, 'off')
    refused_wake()
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}'] and presence.reads == 0


@pytest.mark.parametrize('minute_name_switch,name_class', [('on', 'minute'), ('off', 'late')])
def test_relaxed_cadence_names_take_the_minute_class_unless_switched_off(
    on, queue, presence, monkeypatch, minute_name_switch, name_class
):
    monkeypatch.setenv(LATE_FOLLOW_UP_MINUTE_NAME_ENV, minute_name_switch)
    presence.seat('phone', 'hidden')
    refused_wake()
    assert [wake_attribution.name_class(name) for name in late_names(queue)] == [name_class]


def test_a_hidden_write_after_the_minute_turns_gets_the_next_minute_s_follow_up(on, queue, presence, monkeypatch):
    presence.seat('phone', 'hidden')
    refused_wake()
    monkeypatch.setattr(triggers, 'datetime', at(NOW + timedelta(seconds=45)))  # 12:01:05
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='speech_write')
    assert late_due(queue) == [MINUTE_END, MINUTE_END + 60]


# ---- SCA-6050: a hidden owner's follow-up and the next minute's first write share one pass ------------------


def speak_across_minutes(monkeypatch, minutes, *, every=5):
    """Continuous speech for ``minutes`` minutes from 12:00:00, a write every ``every`` s."""
    start = NOW.replace(second=0)
    for second in range(0, 60 * minutes, every):
        monkeypatch.setattr(triggers, 'datetime', at(start + timedelta(seconds=second)))
        triggers.enqueue('u', source='speech_write')


def passes(queue):
    """The builder passes the queue would deliver, in due order: (due second, payload)."""
    return sorted((due, tuple(sorted(payload.items()))) for _, due, _, payload in queue.created)


def test_hidden_speech_buys_one_pass_a_minute_instead_of_two(on, queue, presence, monkeypatch):
    """would_skip fixture: three minutes of hidden speech. Off, each minute boundary has two passes a second
    apart (the follow-up at :00 and the next minute's first write); on, one. Every pass that remains is due at
    the same second as before with the same payload, and the last write is still followed up at its minute's end.
    """
    presence.seat('phone', 'hidden')
    speak_across_minutes(monkeypatch, 3)
    merged = passes(queue)

    monkeypatch.setenv(LATE_FOLLOW_UP_MINUTE_NAME_ENV, 'off')  # the kill switch: today's -late- names
    before = Queue()
    monkeypatch.setattr(triggers, 'enqueue_named_task', before.enqueue)
    speak_across_minutes(monkeypatch, 3)
    separate = passes(before)

    start = MINUTE * 60
    assert [due for due, _ in separate] == [start, start + 60, start + 60, start + 120, start + 120, start + 180]
    assert [due for due, _ in merged] == [start, start + 60, start + 120, start + 180]
    assert set(merged) <= set(separate)  # identical due seconds and payloads; only duplicates are gone
    assert {(name, due) for name, due, *_ in queue.created} == {
        (minute_name(minute=MINUTE + k), start + 60 * k) for k in range(4)
    }


@pytest.mark.parametrize('switch', ['on', 'off'])
def test_a_visible_owner_s_follow_ups_are_unchanged(on, queue, presence, monkeypatch, switch):
    """needs-work fixture: a visible owner keeps today's 15 s follow-ups, names and payloads, switch on or off."""
    monkeypatch.setenv(LATE_FOLLOW_UP_MINUTE_NAME_ENV, switch)
    presence.seat('phone', 'visible')
    speak_for_a_minute(monkeypatch)
    assert [name for name, *_ in queue.created] == [minute_name()] + [
        f'{minute_name()}-late-{MINUTE * 60 + s}' for s in (15, 30, 45, 60)
    ]


def test_a_builder_task_already_due_next_minute_absorbs_the_hidden_follow_up(on, queue, presence, monkeypatch):
    """A builder wake already holding the next minute's name runs after every write of this minute: the follow-up
    joins it (deduped) and no extra task is created."""
    presence.seat('phone', 'hidden')
    triggers.enqueue('u', source='self_group', at=datetime.fromtimestamp(MINUTE_END + 20, timezone.utc))
    refused_wake()
    assert [(name, due) for name, due, *_ in queue.created] == [
        (next_minute_name(), MINUTE_END + 20),
        (minute_name(), int(NOW.timestamp())),
    ]


def test_the_minute_name_needs_the_relaxed_cadence(on, queue, presence, monkeypatch):
    monkeypatch.setenv(LATE_CADENCE_RELAX_ENV, 'off')
    presence.seat('phone', 'hidden')
    refused_wake()
    assert late_names(queue) == [f'{minute_name()}-late-{SLOT_END}']


def _segment(i, start, end):
    return {'id': f's{i}', 'text': 'word ' * 12, 'start': start, 'end': end, 'is_user': True}


def _card_state(strict):
    """What reconcile produced, without the clocks of the pass that wrote it."""
    return [
        {
            key: row.get(key)
            for key in ('started_at', 'finished_at', 'status', 'title', 'home_hidden', 'tile_state', 'manual_end')
        }
        | {'speech': [s['id'] for s in row.get('transcript_segments') or []]}
        for row in derived(strict)
    ]


async def _replay(strict, monkeypatch, events):
    """Run writes and builder passes in order on a fresh store: each checkpoint's card state and pass outcome."""
    strict.rows.clear()
    seen = {}
    for kind, when, value in events:
        if kind == 'write':
            put_recording(strict, value, status='in_progress', landed=when)
        elif kind == 'finish':
            put_recording(strict, value, status='completed', landed=when)
        else:
            outcome = await reconcile_at(strict, monkeypatch, when)
            if value:
                seen[value] = (outcome, _card_state(strict))
    return seen


@pytest.mark.asyncio
async def test_dropping_the_duplicate_minute_pass_leaves_the_built_cards_identical(strict, monkeypatch):
    """Builder-level proof for SCA-6050 on a would_skip (hidden) and a needs-work timeline.

    Today a hidden owner's follow-up runs at the minute's first second (12:02:00) and the next minute's first
    write (12:02:01) buys a second pass. With the minute name that write joins the follow-up, so its speech is
    grouped by the next follow-up (12:03:00) instead. Every pass both timelines share sees the same store, and the
    cards they leave at 12:03:00 and after the recording completes are identical.
    """
    timing(monkeypatch, 300, 300)
    base = speech(4)  # speech to 10:01:58 (T0 + 118 s)
    tail = base + [_segment(4, 119.0, 120.5)]  # lands 10:02:01, the next minute's first write
    more = tail + [_segment(5, 140.0, 149.5)]  # lands 10:02:30, refused: followed up at 10:03:00
    common = [
        ('write', T0 + timedelta(seconds=119), base),
        ('pass', T0 + timedelta(seconds=120), 'follow_up'),  # the hidden follow-up, due 10:02:00
        ('write', T0 + timedelta(seconds=121), tail),
    ]
    rest = [
        ('write', T0 + timedelta(seconds=150), more),
        ('pass', T0 + timedelta(seconds=180), 'next_follow_up'),
        ('finish', T0 + timedelta(seconds=181), more),
        ('pass', T0 + timedelta(hours=1), 'finished'),
    ]
    duplicate = [('pass', T0 + timedelta(seconds=121), 'duplicate')]  # today: the next minute's own task

    today = await _replay(strict, monkeypatch, common + duplicate + rest)
    merged = await _replay(strict, monkeypatch, common + rest)
    assert today.pop('duplicate')[0] == 'committed'  # the pass removed is a real builder pass (it had work)
    assert today == merged
    for outcome, cards in merged.values():
        assert outcome == 'committed' and cards
    assert [card['speech'] for card in merged['next_follow_up'][1]] == [['s0', 's1', 's2', 's3', 's4', 's5']]
    assert merged['finished'][1][0]['status'] == 'processing'  # completed and owed its summary in both
