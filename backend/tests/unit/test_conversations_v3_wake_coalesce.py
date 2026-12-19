"""SCA-6050 Phase 1: fewer v3 builder wakes for the same owed work (``CONVERSATIONS_V3_WAKE_COALESCE=on``).

* C1: a speech, batch or sync write to a recording owed for more than one wake period is named by its owed
  epoch and a five-minute slot, not by the minute. A fresh mark, owed work younger than 90 s, a deferred
  stamp in the future, an End, a native ready, a held Finish's landing and any keyed wake keep their names.
  A wake that was lost (refused by a finished name, or acknowledged busy) is replaced at the next write in a
  new slot, or at once when a pass moved the epoch; a refused owed write keeps the instant_live_text follow-up.
* C2: a committed pass creates one ordinary wake (race retry, group, held End), the earliest. Every settlement
  deadline keeps its own task as before; one due no later than the earliest ordinary wake carries the pass.
* C3: a paged pass's continuation is named by owner and due time (unvisited: minute; backoff: expiry second), not
  by the pass's lease token.
* C4: the ``instant_live_text`` follow-up is skipped only while the refused task is undispatched and due no later
  than the follow-up.
* Unset or off (the default) keeps every wake as before. Phase 0's counters count the skipped and coalesced wakes
  and classify the new names.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import NotFound, PermissionDenied

from config import conversations_v3, reliability_experiments
from config.conversations_v3 import WAKE_COALESCE_ENV, pass_wakes_coalesced, wake_coalesce_enabled
from database import conversations_v3 as store
from tests.unit.test_conversations_v3_transactions import R, strict  # noqa: F401
from utils import cloud_tasks
from utils.conversations.v3 import outline, service, triggers, wake_attribution, wake_coalesce

UID = 'synthetic'
NOW = datetime(2026, 12, 9, 12, 0, 20, tzinfo=timezone.utc)
PREFIX = 'conversations-v3-' + hashlib.sha256(UID.encode()).hexdigest()[:32]
MINUTE = int(NOW.timestamp()) // 60


class Queue:
    """Cloud Tasks' naming rule: a name is created once, then refused while it is held."""

    def __init__(self):
        self.names = set()
        self.created = []
        self.due = {}  # name -> epoch second it is scheduled for

    def enqueue(self, queue, url, task_id, payload, *, schedule_at=None, **_):
        if task_id in self.names:
            return False
        self.names.add(task_id)
        self.created.append(task_id)
        self.due[task_id] = schedule_at
        return True


class Clock(datetime):
    at = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.at


def as_read(value):
    """A probe answer as ``triggers`` sees it: its ``datetime`` is the test ``Clock``, so times are rebuilt as one."""
    if isinstance(value, tuple):
        return tuple(as_read(part) for part in value)
    if isinstance(value, datetime):
        return Clock(*value.timetuple()[:6], value.microsecond, tzinfo=value.tzinfo)
    return value


@pytest.fixture
def tasks(monkeypatch):
    fake = Queue()
    monkeypatch.setattr(triggers, 'enqueue_named_task', fake.enqueue)
    monkeypatch.setattr(triggers, 'task_base', lambda: 'https://tasks.test')
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setenv(WAKE_COALESCE_ENV, 'on')
    monkeypatch.setattr(triggers, '_late_probe_denied', False)
    Clock.at = NOW
    monkeypatch.setattr(triggers, 'datetime', Clock)
    return fake


@pytest.fixture
def off(monkeypatch):
    monkeypatch.setenv(WAKE_COALESCE_ENV, 'off')


class Marks:
    """``store.mark_pending`` as the recording row answers it, and whether the caller asked for the owed epoch."""

    def __init__(self, owed_since=None):
        self.owed_since = owed_since
        self.calls = []

    def mark(self, uid, cid, *, manual_end=False, owed=None):
        self.calls.append(('owed' if owed is not None else 'plain', manual_end))
        if owed is not None:
            owed['since'] = self.owed_since
        return True


@pytest.fixture
def marks(monkeypatch):
    fake = Marks()
    monkeypatch.setattr(triggers.store, 'mark_pending', fake.mark)
    return fake


def wakes(source, result):
    return wake_attribution.WAKES.labels(source, result)._value.get()


def test_the_switch_is_off_unless_set_on(monkeypatch):
    monkeypatch.delenv(WAKE_COALESCE_ENV, raising=False)
    assert not wake_coalesce_enabled()
    for value in ('off', 'false', '0', 'OFF', 'maybe'):
        monkeypatch.setenv(WAKE_COALESCE_ENV, value)
        assert not wake_coalesce_enabled() and not pass_wakes_coalesced()
    for value in ('on', 'true', '1', 'ON'):
        monkeypatch.setenv(WAKE_COALESCE_ENV, value)
        assert wake_coalesce_enabled() and pass_wakes_coalesced()


def test_unset_every_minute_of_writes_wakes_as_on_main(tasks, marks, monkeypatch):
    monkeypatch.delenv(WAKE_COALESCE_ENV)
    marks.owed_since = NOW - timedelta(minutes=4)
    for minute in range(2):
        Clock.at = NOW + timedelta(minutes=minute)
        triggers.changed(UID, 'r', source='speech_write')
    assert tasks.created == [f'{PREFIX}-{MINUTE}', f'{PREFIX}-{MINUTE + 1}']
    assert {call[0] for call in marks.calls} == {'plain'}


# ---- C1: a write to owed work -------------------------------------------------------------------------------


def owed_name(since, at=NOW):
    return f'{PREFIX}-owed-{int(since.timestamp())}-{int(at.timestamp()) // triggers.OWED_SLOT_SECONDS}'


@pytest.mark.parametrize('source', sorted(triggers.OWED_COALESCE_SOURCES))
def test_writes_to_owed_work_share_one_wake_per_epoch_and_slot(tasks, marks, source):
    since = NOW - timedelta(minutes=4)
    marks.owed_since = since
    for minute in range(4):  # four minutes of writes, all inside one five-minute slot
        Clock.at = NOW + timedelta(seconds=10 * minute)
        triggers.changed(UID, 'r', source=source)
    assert tasks.created == [owed_name(since)]
    assert wake_attribution.name_class(tasks.created[0]) == 'owed'
    assert {call[0] for call in marks.calls} == {'owed'}


def test_off_every_minute_of_writes_wakes_again(tasks, marks, off):
    marks.owed_since = NOW - timedelta(minutes=4)
    for minute in range(4):
        Clock.at = NOW + timedelta(minutes=minute)
        triggers.changed(UID, 'r', source='speech_write')
    assert tasks.created == [f'{PREFIX}-{MINUTE + minute}' for minute in range(4)]
    assert {call[0] for call in marks.calls} == {'plain'}  # the mark itself is main's


@pytest.mark.parametrize(
    'owed_since',
    [
        None,  # a fresh mark armed the recording
        NOW - timedelta(seconds=89),  # owed for less than one wake period
        NOW + timedelta(minutes=2),  # a builder's deferred wake time, not owed work
    ],
)
def test_fresh_young_or_deferred_marks_keep_the_minute_wake(tasks, marks, owed_since):
    marks.owed_since = owed_since
    triggers.changed(UID, 'r', source='speech_write')
    assert tasks.created == [f'{PREFIX}-{MINUTE}']


def test_ends_native_ready_keyed_and_other_sources_are_never_coalesced(tasks, marks):
    marks.owed_since = NOW - timedelta(hours=1)
    triggers.changed(UID, 'r', source='manual_end', manual_end=True)
    triggers.changed(UID, 'r', source='playback_rebuild', wake_key='sync-playback:r')
    triggers.changed(UID, 'r', source='audio_rearm')
    triggers.wake_native_manual_ready(UID, 'r', 3)
    assert [wake_attribution.name_class(name) for name in tasks.created] == ['end', 'wake', 'minute', 'native']
    assert marks.calls == [('plain', True), ('plain', False), ('plain', False)]


def test_a_lost_owed_wake_is_replaced_in_the_next_slot(tasks, marks):
    since = NOW - timedelta(minutes=3)
    marks.owed_since = since
    triggers.changed(UID, 'r', source='speech_write')
    # Its task ran (or was acknowledged busy) without clearing the marker: the name is held until it expires.
    Clock.at = NOW + timedelta(minutes=2)
    triggers.changed(UID, 'r', source='speech_write')
    assert tasks.created == [owed_name(since)]
    later = NOW + timedelta(seconds=triggers.OWED_SLOT_SECONDS)
    Clock.at = later
    triggers.changed(UID, 'r', source='speech_write')
    assert tasks.created == [owed_name(since), owed_name(since, later)]


def test_a_new_epoch_wakes_at_once(tasks, marks):
    marks.owed_since = NOW - timedelta(minutes=3)
    triggers.changed(UID, 'r', source='speech_write')
    # A pass re-armed the marker (cleared and marked again): a new epoch, so a new name in the same slot.
    marks.owed_since = NOW - timedelta(minutes=2)
    triggers.changed(UID, 'r', source='batch_commit')
    assert tasks.created == [owed_name(NOW - timedelta(minutes=3)), owed_name(NOW - timedelta(minutes=2))]


def test_a_held_finish_landing_still_takes_its_own_wake(tasks, marks, monkeypatch):
    marks.owed_since = NOW - timedelta(hours=1)
    landed = []
    monkeypatch.setattr(triggers, '_wake_held_finish', lambda uid, cid, at: landed.append(at) or True)
    triggers.changed(UID, 'r', source='batch_commit', batch_landed_at=NOW)
    assert landed == [NOW] and tasks.created == []


def probe_answers(monkeypatch, value):
    """``cloud_tasks.named_task_schedule`` as Cloud Tasks would answer for the refused name."""
    probes = []

    def probe(queue, task_id, **_):
        probes.append(task_id)
        if isinstance(value, Exception):
            raise value
        return as_read(value)

    monkeypatch.setattr(triggers, 'named_task_schedule', probe)
    return probes


@pytest.mark.parametrize(
    'ran',
    [
        None,  # the owed task finished: Cloud Tasks holds only its name
        (1, NOW + timedelta(seconds=10)),  # dispatched and answered busy: retrying, dispatch_count > 0
        PermissionDenied('no tasks.get'),
    ],
)
def test_a_write_after_the_owed_task_ran_keeps_a_fast_follow_up(tasks, marks, monkeypatch, ran):
    """Goal Owner C1: the viewer is active (instant_live_text), the slot's owed task already ran, and no later write
    comes. The refused owed write still gets a follow-up within one 15 s follow-up slot."""
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    since = NOW - timedelta(minutes=3)
    marks.owed_since = since
    triggers.changed(UID, 'r', source='batch_commit')  # the slot's owed task; it runs and the marker stays
    Clock.at = NOW + timedelta(minutes=2, seconds=3)  # same five-minute slot
    probes = probe_answers(monkeypatch, ran)
    coalesced = wakes('batch_commit', 'coalesced')
    triggers.changed(UID, 'r', source='batch_commit')
    assert probes == [owed_name(since)]
    assert wakes('batch_commit', 'coalesced') == coalesced + 1
    assert tasks.created[0] == owed_name(since) and len(tasks.created) == 2
    follow_up = tasks.created[1]
    assert follow_up.startswith(owed_name(since) + '-late-')
    assert wake_attribution.name_class(follow_up) == 'owed_late'
    assert 0 < tasks.due[follow_up] - Clock.at.timestamp() <= triggers.FOLLOW_UP_SLOT_SECONDS


def test_a_write_that_joins_a_waiting_owed_task_needs_no_follow_up(tasks, marks, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    since = NOW - timedelta(minutes=3)
    marks.owed_since = since
    triggers.changed(UID, 'r', source='speech_write')
    probe_answers(monkeypatch, (0, NOW))  # not dispatched yet and due now: it will read this write
    coalesced, skipped = wakes('speech_write', 'coalesced'), wakes('late_follow_up', 'skipped')
    triggers.changed(UID, 'r', source='speech_write')
    assert tasks.created == [owed_name(since)]
    assert wakes('speech_write', 'coalesced') == coalesced + 1
    assert wakes('late_follow_up', 'skipped') == skipped + 1


def test_a_refused_minute_name_is_still_counted_deduped(tasks, marks):
    marks.owed_since = None
    deduped, coalesced = wakes('speech_write', 'deduped'), wakes('speech_write', 'coalesced')
    triggers.changed(UID, 'r', source='speech_write')
    triggers.changed(UID, 'r', source='speech_write')
    assert wakes('speech_write', 'deduped') == deduped + 1
    assert wakes('speech_write', 'coalesced') == coalesced


def test_the_store_answers_the_owed_epoch_from_its_own_read(strict):  # noqa: F811
    strict.rows[R] = {'recording': True, 'v3_pending': False}
    owed = {}
    assert store.mark_pending(UID, 'r', firestore_client=strict, owed=owed) is True
    assert owed == {'since': None}  # armed by this mark
    since = strict.rows[R]['v3_pending_since']
    assert store.mark_pending(UID, 'r', firestore_client=strict, owed=owed) is True
    assert owed == {'since': since}  # already owed: the stored epoch, unchanged by the mark
    assert strict.rows[R]['v3_pending_since'] == since
    assert store.mark_pending(UID, 'r', firestore_client=strict) is True  # without ``owed``, main's call
    strict.rows[R]['deleted'] = True
    assert store.mark_pending(UID, 'r', firestore_client=strict, owed=owed) is False
    assert owed == {'since': None}


# ---- C2: one wake per committed pass ------------------------------------------------------------------------


class Calls:
    def __init__(self, fail_settlement=False):
        self.wakes = []
        self.fail_settlement = fail_settlement

    def enqueue(self, uid, *, source, at=None, settlement=False, **kwargs):
        if settlement and self.fail_settlement:
            raise RuntimeError('tasks down')
        self.wakes.append((source, at, settlement))
        return True


@pytest.fixture
def builder(monkeypatch):
    calls = Calls()
    monkeypatch.setattr(service, 'enqueue', calls.enqueue)
    monkeypatch.setattr(service, 'settle_older_enabled', lambda uid: True)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    monkeypatch.setattr(service.asyncio, 'sleep', _no_sleep)
    monkeypatch.setenv(WAKE_COALESCE_ENV, 'on')
    return calls


async def _no_sleep(_):
    return None


def group(end, *, finished=False):
    return {'locked': finished, 'finished': finished, 'outline_ready': True, 'end': end}


async def after(groups=(), recordings=None, *, now, moved=(), derive=False, on_open=False, custom_timing=False):
    return await service._after_projection(
        UID,
        'builder',
        'token',
        list(groups),
        recordings or {},
        [],
        {},
        derive=derive,
        on_open=on_open,
        moved=set(moved),
        custom_timing=custom_timing,
        silence_gap=timedelta(minutes=2),
        lock_delay=timedelta(minutes=5),
        now=now,
    )


def owed_pass(now):
    """A pass that owes two group wakes (now + 6 and + 15 min), a hold (+ 3 min) and, when a source moved, a race
    retry (+ 1 min): four wakes before Phase 1."""
    groups = [group(now + timedelta(minutes=1)), group(now + timedelta(minutes=10)), group(now, finished=True)]
    recordings = {'h': {outline.HOLD_UNTIL: now + timedelta(minutes=3)}}
    return groups, recordings


def wall():
    # The race retry is scheduled from the wall clock, the pass's other wakes from its ``now``.
    return datetime.now(timezone.utc)


async def test_a_pass_creates_only_its_earliest_wake(builder):
    now = wall()
    groups, recordings = owed_pass(now)
    skipped = {source: wakes(source, 'skipped') for source in ('self_group', 'self_hold', 'self_race')}
    assert await after(groups, recordings, now=now, moved={'m'}) is False
    # The race retry (one minute) is the earliest; both group wakes and the hold are left to the pass it starts.
    assert [source for source, _, _ in builder.wakes] == ['self_race']
    assert wakes('self_group', 'skipped') == skipped['self_group'] + 2
    assert wakes('self_hold', 'skipped') == skipped['self_hold'] + 1
    assert wakes('self_race', 'skipped') == skipped['self_race']


async def test_the_wake_a_pass_creates_re_derives_the_wakes_it_left_out(builder):
    """Panel F1: the pass the race retry starts loads the same held and pending recordings. It owes the held End
    at its original deadline (now the earliest), and the pass after that owes the first group's original wake."""
    now = wall()
    groups, recordings = owed_pass(now)
    await after(groups, recordings, now=now, moved={'m'})
    assert [source for source, _, _ in builder.wakes] == ['self_race']
    second = builder.wakes[0][1]  # the race retry's pass: same groups, the End still held
    await after(groups, recordings, now=second)
    assert builder.wakes[1] == ('self_hold', now + timedelta(minutes=3), False)
    third = builder.wakes[1][1]  # the hold's pass: its End landed (no longer held), groups still open
    await after(groups, {'h': {}}, now=third)
    assert builder.wakes[2] == ('self_group', now + timedelta(minutes=6), False)
    assert len(builder.wakes) == 3


@pytest.mark.parametrize('on_open, custom_timing', [(True, True), (True, False), (False, True)])
async def test_an_on_open_or_custom_timing_pass_creates_only_its_earliest_wake(builder, on_open, custom_timing):
    now = wall()
    # custom timing waits for a group to lock, not to finish: this one is finished but still unlocked.
    groups = [
        {'locked': False, 'finished': True, 'outline_ready': True, 'end': now + timedelta(minutes=1)},
        group(now + timedelta(minutes=10)),
    ]
    recordings = {'h': {outline.HOLD_UNTIL: now + timedelta(minutes=8)}}
    await after(groups, recordings, now=now, on_open=on_open, custom_timing=custom_timing)
    # Custom timing owes the unlocked group (+6 min) first; otherwise only the open group (+15) and the hold (+8).
    expected = (
        ('self_group', now + timedelta(minutes=6)) if custom_timing else ('self_hold', now + timedelta(minutes=8))
    )
    assert [(source, at) for source, at, _ in builder.wakes] == [expected]


async def test_off_a_pass_creates_every_wake_as_before(builder, off):
    now = wall()
    groups, recordings = owed_pass(now)
    await after(groups, recordings, now=now, moved={'m'})
    assert sorted(source for source, _, _ in builder.wakes) == ['self_group', 'self_group', 'self_hold', 'self_race']


async def test_a_derive_pass_owes_no_wake(builder):
    now = wall()
    groups, recordings = owed_pass(now)
    await after(groups, recordings, now=now, derive=True)
    assert builder.wakes == []


async def test_an_earlier_settlement_deadline_carries_the_pass_and_every_deadline_keeps_its_task(builder):
    now = wall()
    first, later = now + timedelta(seconds=40), now + timedelta(minutes=4)
    recordings = {'a': {outline.SETTLE_UNTIL: first}, 'b': {outline.SETTLE_UNTIL: later}}
    skipped = wakes('self_group', 'skipped')
    assert await after([group(now + timedelta(minutes=8))], recordings, now=now) is False
    # Each held row keeps its own deadline task (#26771); the first, retried while busy, replaces the group wake.
    assert builder.wakes == [('self_settle', first, True), ('self_settle', later, True)]
    assert wakes('self_group', 'skipped') == skipped + 1


async def test_an_earlier_ordinary_wake_is_created_beside_every_settlement_deadline(builder):
    now = wall()
    due = now + timedelta(minutes=6)
    recordings = {'a': {outline.SETTLE_UNTIL: due}, 'b': {outline.SETTLE_UNTIL: due + timedelta(minutes=1)}}
    await after([group(now)], recordings, now=now)
    # The group wake (+5 min) is first; the deadlines keep their own tasks as before.
    assert sorted(builder.wakes, key=lambda wake: wake[1]) == [
        ('self_group', now + timedelta(minutes=5), False),
        ('self_settle', due, True),
        ('self_settle', due + timedelta(minutes=1), True),
    ]


async def test_an_overdue_settlement_is_looked_at_again_in_a_minute(builder):
    now = wall()
    recordings = {'a': {outline.SETTLE_UNTIL: now - timedelta(seconds=5)}}
    await after([], recordings, now=now)
    assert builder.wakes == [('self_settle', now + service.RACE_RETRY, True)]


async def test_a_settlement_wake_that_fails_still_leaves_the_ordinary_wake(builder):
    builder.fail_settlement = True
    now = wall()
    recordings = {'a': {outline.SETTLE_UNTIL: now + timedelta(seconds=30)}}
    # The pass reports unscheduled work (the tail keeps the chain going) and keeps its own continuation.
    assert await after([group(now + timedelta(minutes=3))], recordings, now=now, moved={'m'}) is True
    assert [source for source, _, _ in builder.wakes] == ['self_race']


async def test_settlement_off_for_the_owner_never_carries_the_pass(builder, monkeypatch):
    monkeypatch.setattr(service, 'settle_older_enabled', lambda uid: False)
    now = wall()
    recordings = {'a': {outline.SETTLE_UNTIL: now + timedelta(seconds=30)}}
    await after([group(now + timedelta(minutes=3))], recordings, now=now)
    # No settlement task exists for this owner, so the ordinary wake is kept.
    assert [source for source, _, settlement in builder.wakes if not settlement] == ['self_group']


# ---- C3: a paged pass's continuation ------------------------------------------------------------------------


async def test_a_paged_continuation_is_named_by_owner_and_minute(monkeypatch, tasks):
    calls = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(service.store, 'backoff_state', lambda uid: (None, None))
    page = SimpleNamespace(remaining=True)
    await service._wake_unvisited_unlocked(UID, page, 'token-a')
    await service._wake_after_backoff(UID, page, 'token-a')
    assert [call.get('continuation') for call in calls] == ['unvisited', 'backoff']
    assert not any('wake_key' in call for call in calls)
    monkeypatch.setenv(WAKE_COALESCE_ENV, 'off')
    await service._wake_unvisited_unlocked(UID, page, 'token-b')
    await service._wake_after_backoff(UID, page, 'token-b')
    assert [call.get('wake_key') for call in calls[2:]] == ['token-b', 'token-b']


def test_passes_asking_for_the_same_wake_share_one_continuation(tasks):
    at = NOW + timedelta(minutes=1)
    triggers.enqueue(UID, source='speech_write')  # the plain minute name cannot swallow a continuation
    triggers.enqueue(UID, source='self_unvisited', at=at, continuation='unvisited')
    triggers.enqueue(UID, source='self_unvisited', at=at, continuation='unvisited')  # a second pass's token
    triggers.enqueue(UID, source='self_backoff', at=at, continuation='backoff')
    triggers.enqueue(UID, source='self_backoff', at=at, continuation='backoff')  # the same expiry
    second = int(at.timestamp())
    assert tasks.created == [f'{PREFIX}-{MINUTE}', f'{PREFIX}-{MINUTE + 1}-unvisited', f'{PREFIX}-backoff-{second}']
    assert [wake_attribution.name_class(name) for name in tasks.created] == ['minute', 'unvisited', 'backoff']


@pytest.mark.parametrize('coalesce', ['on', 'off'])
async def test_an_extended_backoff_still_gets_a_wake_after_it_ends(tasks, monkeypatch, coalesce):
    """Goal Owner C3: a backoff wake waits for T1 + 5 s. Another pass parks the owner again before it fires and the
    backoff now ends at T2, later in the same minute. The wake at T1 + 5 s fires inside the backoff and its pass
    stops at the backoff gate without a wake of its own, so a task due after T2 must already exist."""
    monkeypatch.setenv(WAKE_COALESCE_ENV, coalesce)
    minute = (int(datetime.now(timezone.utc).timestamp()) // 60 + 3) * 60
    first, extended = (datetime.fromtimestamp(minute + offset, timezone.utc) for offset in (10, 40))
    until = [first]
    monkeypatch.setattr(service.store, 'backoff_state', lambda uid: (until[0], 'v3_derived_budget'))
    page = SimpleNamespace(remaining=True)
    await service._wake_after_backoff(UID, page, 'token-a')  # the first park
    until[0] = extended
    await service._wake_after_backoff(UID, page, 'token-b')  # the second park, same minute
    assert len(tasks.created) == 2
    due = sorted(tasks.due[name] for name in tasks.created)
    assert due[0] == first.timestamp() + 5 and due[0] // 60 == due[1] // 60  # a minute name would have collided
    assert due[1] == extended.timestamp() + 5  # the wake after the extended backoff
    # The first wake fires at T1 + 5 s inside the backoff; the wake after T2 is still queued under its own name.
    assert tasks.created[0] != tasks.created[1]


async def test_a_backoff_wake_reparked_while_it_runs_wakes_again_after_the_new_expiry(tasks, monkeypatch):
    """The backoff wake's own pass runs (an early bounded retry), is parked again, and asks for a wake while its
    task still holds its name: the new expiry is a later second, so the name is fresh."""
    start = datetime.now(timezone.utc)
    until = [None]  # an early bounded retry reports no backoff: the wake is five seconds out
    monkeypatch.setattr(service.store, 'backoff_state', lambda uid: (until[0], 'v3_derived_budget'))
    page = SimpleNamespace(remaining=True)
    await service._wake_after_backoff(UID, page, 'token-a')
    until[0] = datetime.fromtimestamp(tasks.due[tasks.created[0]], timezone.utc) + timedelta(seconds=20)
    await service._wake_after_backoff(UID, page, 'token-b')  # inside the running wake, parked to a later expiry
    assert len(set(tasks.created)) == 2
    assert tasks.due[tasks.created[1]] >= until[0].timestamp() + 5 > start.timestamp()


def test_off_each_pass_names_its_continuation_by_token(tasks, off):
    at = NOW + timedelta(minutes=1)
    triggers.enqueue(UID, source='self_unvisited', at=at, wake_key='token-a')
    triggers.enqueue(UID, source='self_unvisited', at=at, wake_key='token-b')
    assert [wake_attribution.name_class(name) for name in tasks.created] == ['wake', 'wake']


def test_an_unknown_continuation_is_refused(tasks):
    with pytest.raises(ValueError):
        triggers.enqueue(UID, source='self_unvisited', continuation='other')


# ---- C4: the instant_live_text follow-up --------------------------------------------------------------------


@pytest.fixture
def late(monkeypatch, tasks):
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    probes = []

    def answer(value):
        def probe(queue, task_id, **_):
            probes.append(task_id)
            if isinstance(value, Exception):
                raise value
            return as_read(value)

        monkeypatch.setattr(triggers, 'named_task_schedule', probe)

    triggers.enqueue(UID, source='speech_write')  # takes this minute's name
    return SimpleNamespace(answer=answer, probes=probes)


# The follow-up of a write at NOW (12:00:20) is due at the end of its 15 s slot, 12:00:30.
FOLLOW_UP_DUE = NOW.replace(second=30)


def follow_ups(tasks):
    return [name for name in tasks.created if wake_attribution.name_class(name) == 'late']


@pytest.mark.parametrize('due', [NOW - timedelta(seconds=20), NOW, FOLLOW_UP_DUE])
def test_no_follow_up_while_the_refused_task_waits_undispatched_and_due_in_time(tasks, late, due):
    late.answer((0, due))
    skipped = wakes('late_follow_up', 'skipped')
    triggers.enqueue(UID, source='speech_write')
    assert late.probes == [f'{PREFIX}-{MINUTE}']
    assert follow_ups(tasks) == []
    assert wakes('late_follow_up', 'skipped') == skipped + 1


@pytest.mark.parametrize(
    'answer',
    [
        (0, FOLLOW_UP_DUE + timedelta(seconds=1)),  # undispatched but due after the follow-up (a later at= wake)
        (0, NOW + timedelta(seconds=40)),
        (1, NOW),  # dispatched: running, or retrying after a busy answer
        (3, FOLLOW_UP_DUE),
        None,  # no task holds the name: it finished
        (0, None),  # no due time in the answer
        (0, datetime(1970, 1, 1, tzinfo=timezone.utc)),  # an unset time read back as the epoch
        (0, NOW.replace(tzinfo=None)),  # a naive time is not a due time
        (None, NOW),
        (False, NOW),
        'unexpected',
        RuntimeError('unavailable'),
        TimeoutError(),
    ],
)
def test_a_dispatched_late_finished_or_ambiguous_task_keeps_the_follow_up(tasks, late, answer):
    late.answer(answer)
    skipped = wakes('late_follow_up', 'skipped')
    triggers.enqueue(UID, source='speech_write')
    assert len(late.probes) == 1
    assert len(follow_ups(tasks)) == 1
    assert tasks.due[follow_ups(tasks)[0]] == FOLLOW_UP_DUE.timestamp()
    assert wakes('late_follow_up', 'skipped') == skipped


def test_a_denied_probe_stops_probing_and_keeps_the_follow_up(tasks, late, monkeypatch):
    fallbacks = []
    monkeypatch.setattr(triggers, 'record_fallback', lambda **kw: fallbacks.append(kw))
    late.answer(PermissionDenied('no tasks.get'))
    triggers.enqueue(UID, source='speech_write')
    Clock.at = NOW + timedelta(seconds=15)  # the next slot: a second follow-up name
    triggers.enqueue(UID, source='speech_write')
    assert len(late.probes) == 1
    assert len(follow_ups(tasks)) == 2
    assert [fallback['reason'] for fallback in fallbacks] == ['auth']


def test_off_never_probes(tasks, late, off):
    late.answer((0, NOW))
    triggers.enqueue(UID, source='speech_write')
    assert late.probes == []
    assert len(follow_ups(tasks)) == 1


def test_the_builders_own_wakes_never_probe(tasks, late):
    late.answer((0, NOW))
    triggers.enqueue(UID, source='self_tail', at=NOW + timedelta(seconds=5))
    assert late.probes == [] and follow_ups(tasks) == []


def test_passes_coalesces_only_the_builders_own_wakes(tasks, marks, late, monkeypatch):
    """``passes`` (the reconcile runtime's first stage): C2 and C3 on; C1 and C4 stay with the writers' own ``on``."""
    monkeypatch.setenv(WAKE_COALESCE_ENV, 'passes')
    evaluations = []
    monkeypatch.setattr(conversations_v3, 'record_evaluation', lambda name, on: evaluations.append((name, on)))
    assert pass_wakes_coalesced() and not wake_coalesce_enabled()
    assert evaluations == [(WAKE_COALESCE_ENV, True)] * 2  # the canary is visible in omi_flag_evaluations_total
    assert wake_coalesce.OrdinaryWakes(derive=False).coalesce  # C2
    assert wake_coalesce.continuation_name('unvisited', 'token') == {'continuation': 'unvisited'}  # C3
    marks.owed_since = NOW - timedelta(minutes=5)
    late.answer((0, NOW))
    triggers.changed(UID, 'cid', source='speech_write')  # C1 off: no owed epoch asked; the minute name is refused
    assert marks.calls == [('plain', False)]
    assert late.probes == [] and len(follow_ups(tasks)) == 1  # C4 off: the follow-up is created unprobed


# ---- the wakes reach the attribution counters ---------------------------------------------------------------


@pytest.mark.parametrize('result', ['skipped', 'coalesced'])
def test_skipped_and_coalesced_are_wake_results(result):
    assert result in wake_attribution.WAKE_RESULTS
    before = wakes('self_group', result)
    wake_attribution.wake('self_group', result)
    assert wakes('self_group', result) == before + 1


class TasksClient:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def task_path(self, project, location, queue, task_id):
        return f'projects/{project}/locations/{location}/queues/{queue}/tasks/{task_id}'

    def get_task(self, *, request, retry, timeout):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize(
    'task, expected',
    [
        (cloud_tasks.tasks_v2.Task(dispatch_count=0, schedule_time=NOW), (0, NOW)),
        (cloud_tasks.tasks_v2.Task(dispatch_count=2, schedule_time=NOW), (2, NOW)),
        (cloud_tasks.tasks_v2.Task(dispatch_count=0), (0, None)),
        (NotFound('gone'), None),
    ],
)
def test_the_probe_reads_dispatch_count_and_schedule_time_in_the_basic_view(monkeypatch, task, expected):
    client = TasksClient(task)
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'p')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'l')
    monkeypatch.setattr(cloud_tasks, '_get_tasks_client', lambda: client)
    assert cloud_tasks.named_task_schedule('q', 't') == expected
    assert client.requests[0].response_view == cloud_tasks.tasks_v2.Task.View.BASIC


def test_the_probe_raises_any_other_error(monkeypatch):
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'p')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'l')
    monkeypatch.setattr(cloud_tasks, '_get_tasks_client', lambda: TasksClient(PermissionDenied('no tasks.get')))
    with pytest.raises(PermissionDenied):
        cloud_tasks.named_task_schedule('q', 't')


@pytest.mark.parametrize(
    'name, expected',
    [
        (f'{PREFIX}-owed-1765281600-5884272', 'owed'),
        (f'{PREFIX}-29413560-unvisited', 'unvisited'),
        (f'{PREFIX}-backoff-1765281605', 'backoff'),
        (f'{PREFIX}-owed-1765281600-5884272-late-1765281630', 'owed_late'),
        (f'{PREFIX}-29413560-late-1765281630', 'late'),
        (f'{PREFIX}-29413560', 'minute'),
        (f'{PREFIX}-owed-x-1', 'unknown'),
    ],
)
def test_the_new_names_have_their_delivery_class(name, expected):
    assert wake_attribution.name_class(name) == expected
    assert wake_attribution.name_class(f'projects/p/locations/l/queues/q/tasks/{name}') == expected
