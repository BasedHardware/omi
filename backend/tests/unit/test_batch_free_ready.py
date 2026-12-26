"""Cohort free-ready-text: finished text of a free owner is released whole and inside the month's plan minutes."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from cachetools import TTLCache

from config import rollout_cohorts
from database import batch_pipeline_legacy_period as legacy_period
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import backlog_release as gate
from utils.batch_pipeline import free_ready
from utils.batch_pipeline import free_ready_unpaid as unpaid
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import owner_key
from utils.sync import cap_hold_reservations

OWNER = 'synthetic'
MINUTE = 60.0


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


NOW = at('2026-12-20T12:00')
DEC = at('2026-12-10T12:00')
PARKED = {'state': 'allowance_held', 'merge_pending': False}
LANGUAGE_PARKED = {'state': 'quarantine_parked', 'merge_pending': False, 'recovery_state': 'parked'}
SETTLED = {'state': 'quarantined', 'merge_pending': False, 'recovery_state': 'failed_held'}
RECOVERING = {'state': 'quarantined', 'merge_pending': False, 'recovery_state': 'running'}
DEAD = {'state': 'dead', 'merge_pending': False}
EXPIRED = {
    'state': 'dead',
    'merge_pending': True,
    'recovery_state': 'failed_held',
    'dead_letter_reason': 'held_expired',
}
ROUTES = ['provider', 'parakeet']  # Only a piece of our own recogniser can be parked, and it is not a held one.


class World:
    """A free owner with pieces waiting behind the paid-only release."""

    def __init__(self, monkeypatch):
        self.store, self.now, self.clock = MemoryStore(), NOW, 0.0
        self.user = {'subscription': {'plan': 'basic'}, 'private_cloud_sync_enabled': True}
        self.used, self.ledgers, self.reads = {}, {}, Mock()
        client = Mock()
        client.collection.return_value.document.return_value.get.side_effect = lambda **_: Mock(
            to_dict=lambda: deepcopy(self.user)
        )
        monkeypatch.setattr(gate, 'get_data_plane_firestore_client', lambda: client)
        monkeypatch.setattr(free_ready, 'get_data_plane_firestore_client', lambda: client)
        monkeypatch.setattr(unpaid, 'get_data_plane_firestore_client', lambda: client)
        monkeypatch.setattr(free_ready, 'read_month', self._month)
        monkeypatch.setattr(free_ready, 'monotonic', lambda: self.clock)
        retry = TTLCache(10_000, free_ready.RETRY_SECONDS, timer=lambda: self.clock)
        monkeypatch.setattr(free_ready, '_retry', retry)
        monkeypatch.setattr(
            unpaid,
            'sync_content_document',
            lambda _, uid, content: Mock(
                get=lambda: Mock(to_dict=lambda: self.ledgers.get(content, {'status': 'partial'})),
            ),
        )
        self.over_cap_in_go = False
        monkeypatch.setattr(cap_hold_reservations, 'open_in_go', lambda _: self.over_cap_in_go)
        self.refused = Mock()
        monkeypatch.setattr(gate, 'REFUSED', self.refused)

    def _month(self, uid, begin, launch, *, firestore_client=None):
        assert begin == launch and begin.day == 1
        self.reads(begin.strftime('%Y-%m'))
        seconds = self.used.get(begin.strftime('%Y-%m'), 0) * MINUTE
        return [
            ('a', {'transcription_seconds': seconds / 2, 'speech_seconds': 1}),
            ('b', {'transcription_seconds': seconds / 2}),
        ]

    def piece(
        self, name, capture, minutes, *, upload='u1', siblings=None, state='result_ready', route='provider', **extra
    ):
        row = dict(
            segment_id=name,
            owner_id=OWNER,
            owner_key=owner_key(OWNER),
            capture_at=capture,
            enqueued_at=capture + 600,
            duration_seconds=minutes * MINUTE,
            protocol_version=1,
            merge_pending=True,
            state=state,
            ready_at=capture + 900,
            fresh_capture=False,
            stt_route={'stt_route': route},
            result={},
            projection_binding={
                'content_id': upload,
                'job_id': f'job-{upload}',
                'segment_ids': list(siblings or [name]),
            },
            **extra,
        )
        self.put('jobs', name, row)

    def put(self, table, key, row):
        self.store.run(lambda tx: tx.put(table, key, row))

    def open(self):
        # A counter set back to zero below a block that is already prepaid reads as closed.
        for row in [row for row in self.store.rows if row[0] == 'backlog_release' and row[1] != 'gate']:
            del self.store.rows[row]
        self.put(
            'backlog_release',
            'gate',
            dict(
                state='open',
                rate_per_hour=1000,
                reach_seconds=0,
                window=int(self.now // 3600),
                tokens_used=0,
                updated_at=self.now,
            ),
        )

    def drain(self):
        """Commit until nothing more goes, a minute after the last attempt; the names in order."""
        free_ready._retry.clear()
        self.open()
        names = []
        while entry := self.attempt():
            names.append(entry['segment_id'])
        return names

    def attempt(self):
        """One attempt; a second one when the first only asked what the owner still has to pay."""
        unpaid._asked.clear()
        refused = self.refused.labels.call_count
        entry = OrderedMerge(self.store, catch_up_depth=0).commit_next(OWNER, self.now)
        if entry is None and self.refused.labels.call_count > refused and self.refusal() == free_ready.UNREAD:
            entry = OrderedMerge(self.store, catch_up_depth=0).commit_next(OWNER, self.now)
        return entry

    def visit(self):
        """One visit of the pump, which comes back every 20 seconds."""
        entry = self.attempt()
        self.clock += 20
        return entry and entry['segment_id']

    def begin(self, *names):
        """The first piece of a recording of these is released."""
        for index, name in enumerate(names):
            self.piece(name, DEC + index * 11 * MINUTE, 10, siblings=list(names))
        self.open()
        assert self.visit() == names[0]

    def write(self, name, speech=None):
        """The text of a published piece is on a card."""
        row = self.store.rows['jobs', name]
        seconds = row['duration_seconds'] if speech is None else speech * MINUTE
        self.store.rows['results', name]['projection'] = {'state': 'ready', 'speech_seconds': seconds}
        return seconds

    def charge(self, upload, used, *, status='partial'):
        """Every published piece of the upload is on a card and charged, and the month shows these minutes."""
        ten_minutes_later()
        names = [key for table, key in self.store.rows if table == 'results']
        own = [n for n in names if self.store.rows['jobs', n]['projection_binding']['content_id'] == upload]
        self.ledgers[upload] = {'status': status, 'usage_committed_seconds': sum(map(self.write, own))}
        self.used['2026-12'] = used

    def refusal(self):
        return self.refused.labels.call_args.args[0]

    def later(self, monkeypatch, seconds=free_ready.REFUSED_SECONDS + 1):
        self.now += seconds
        ten_minutes_later()


def ten_minutes_later():
    free_ready._refused.clear()
    unpaid._answers.clear()


def forget():
    for memory in (free_ready._refused, free_ready._offered, unpaid._asked, unpaid._answers, unpaid._wanted):
        memory.clear()


@pytest.fixture
def world(monkeypatch):
    gate.paid_owner.cache_clear()
    forget()
    monkeypatch.setattr(
        rollout_cohorts,
        '_membership_resolver',
        lambda uid, name, **_: (uid, name) == (OWNER, rollout_cohorts.FREE_READY_TEXT_COHORT),
    )
    yield World(monkeypatch)
    gate.paid_owner.cache_clear()
    forget()


def test_off_a_free_owner_stays_held(world, monkeypatch):
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda *_, **__: False)
    world.piece('a', DEC, 1)
    assert world.drain() == [] and world.refusal() == 'unpaid'
    world.reads.assert_not_called()


def test_a_recording_that_fits_is_released_whole_and_marked_old(world):
    world.piece('a', DEC, 100, siblings=['a', 'b'])
    world.piece('b', DEC + 100 * MINUTE + 60, 100, siblings=['a', 'b'])
    world.used['2026-12'] = 100
    assert world.drain() == ['a', 'b']
    assert all(world.store.rows['results', name]['backlog_release'] is True for name in ('a', 'b'))
    grant = world.store.rows['owners', owner_key(OWNER)]['free_ready']
    assert grant['uploads'] == {'u1': ['a', 'b']} and grant['pieces'] == []


def test_a_recording_that_does_not_fit_shows_nothing(world):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 100 * MINUTE + 60, 100, upload='u2')
    world.used['2026-12'] = 101
    before = deepcopy(world.store.rows)
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    assert {key: row for key, row in world.store.rows.items() if key[0] != 'backlog_release'} == before


def test_a_long_pause_ends_the_recording(world):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 100 * MINUTE + 301, 250, upload='u2')
    assert world.drain() == ['a']
    assert world.refusal() == 'free_uncharged'


def test_the_next_recording_does_not_take_the_minutes_the_last_still_has_to_pay(world):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 5 * 3600, 150, upload='u2')
    world.used['2026-12'] = 60
    assert world.drain() == ['a']
    # The charge is not there yet: both would fit the 240 minutes the counter still shows.
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged'
    world.write('a', 91)
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_seconds': 90 * MINUTE}
    ten_minutes_later()
    assert world.drain() == [], 'a charge without all of its speech is followed by another'
    world.charge('u1', 151)
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.charge('u1', 150)
    assert world.drain() == ['b']


def test_recordings_that_fit_together_do_not_wait_for_a_charge(world):
    for index, minutes in enumerate((100, 100, 90, 11)):
        world.piece(f'p{index}', DEC + index * 5 * 3600, minutes, upload=f'u{index}')
    assert world.drain() == ['p0', 'p1', 'p2'] and world.refusal() == 'free_uncharged'


def test_running_again_releases_nothing_twice(world):
    world.piece('a', DEC, 10)
    assert world.drain() == ['a']
    world.ledgers['u1'] = {'status': 'completed'}
    kept = {key: deepcopy(row) for key, row in world.store.rows.items() if key[0] != 'backlog_release'}
    assert world.drain() == []
    assert {key: row for key, row in world.store.rows.items() if key[0] != 'backlog_release'} == kept


@pytest.mark.parametrize(
    ('used', 'released'),
    [
        ({}, True),
        ({'2026-11': 280, '2026-12': 270}, True),
        ({'2026-11': 281}, False),  # The month before is full: nothing of the recording is shown.
        ({'2026-12': 271}, False),
    ],
)
def test_a_recording_over_midnight_of_the_month_is_charged_to_both(world, used, released):
    end = at('2026-12-01T00:00')
    world.piece('a', end - 20 * MINUTE, 20, siblings=['a', 'b'])
    world.piece('b', end, 30, siblings=['a', 'b'])
    world.used.update(used)
    assert world.drain() == (['a', 'b'] if released else [])
    assert {call.args[0] for call in world.reads.call_args_list} <= {'2026-11', '2026-12'}


def test_only_the_month_of_the_recording_counts(world):
    world.piece('a', at('2026-11-10T12:00'), 100)
    world.used.update({'2026-11': 200, '2026-12': 300})
    assert world.drain() == ['a']


def test_a_month_chosen_at_upload_is_the_one_checked(world):
    world.piece('a', at('2026-11-10T12:00'), 100, siblings=['a'])
    world.store.rows['jobs', 'a']['enqueued_at'] = at('2026-12-02T12:00')
    world.put('intakes', 'job-u1', {'usage_period': '2026-12'})
    world.used['2026-12'] = 201
    assert world.drain() == [] and world.refusal() == 'free_minutes'


@pytest.mark.parametrize('full', ['2026-11', '2026-12'])
def test_a_piece_received_lately_must_fit_this_month_and_its_own(world, full):
    # It is charged to now while it is new and to its own month once it is 72 hours old.
    world.piece('a', at('2026-11-10T12:00'), 100)
    world.store.rows['jobs', 'a']['enqueued_at'] = NOW - 3600
    world.used[full] = 201
    assert world.drain() == [] and world.refusal() == 'free_minutes'


@pytest.mark.parametrize('state', ['provider_pending', 'allowance_held', 'retry'])
def test_an_unfinished_piece_holds_its_recording(world, state):
    world.piece('a', DEC, 10)
    world.piece('b', DEC + 10 * MINUTE, 10, upload='u2', state=state)
    assert world.drain() == [] and world.refusal() == 'free_unfinished'


@pytest.mark.parametrize('back', [PARKED, {**SETTLED, 'recovery_state': 'held'}, EXPIRED])
def test_a_piece_that_can_still_come_back_holds_its_upload(world, back):
    names = ['a', 'q', 'b']
    world.piece('a', DEC, 100, siblings=names)
    world.piece('b', DEC + 100 * MINUTE, 100, siblings=names)
    world.piece('q', DEC + 9 * 3600, 150, siblings=names)
    world.store.rows['jobs', 'q'].update(back)
    world.used['2026-12'] = 100
    assert world.drain() == [] and world.refusal() == 'free_unfinished'


@pytest.mark.parametrize(('capture', 'released'), [(-4, []), (10, []), (24, []), (-900, ['a', 'b']), (26, ['a', 'b'])])
def test_a_parked_piece_of_another_upload_holds_the_recording_it_belongs_to(world, capture, released):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 10 * MINUTE, 10, siblings=['a', 'b'])
    world.piece('q', DEC + capture * MINUTE, 1, upload='u2')
    world.store.rows['jobs', 'q'].update(PARKED)
    world.put('allowance_holds', owner_key(OWNER), {'held_count': 1})
    assert world.drain() == released


def test_nothing_is_released_behind_an_unfinished_earlier_piece(world):
    world.piece('start', DEC - 3600, 10, upload='u0', state='provider_pending')
    world.piece('a', DEC, 10)
    assert world.drain() == []
    world.reads.assert_not_called()


def test_an_upload_is_judged_as_a_whole(world):
    """It is charged at once, so its other recording counts, and so does what is in between."""
    world.piece('a', DEC, 100, siblings=['a', 'c'])
    world.piece('b', DEC + 3 * 3600, 100, upload='u2')
    world.piece('c', DEC + 6 * 3600, 100, siblings=['a', 'c'])
    world.used['2026-12'] = 1
    assert world.drain() == [] and world.refusal() == 'free_minutes'


@pytest.mark.parametrize(('used', 'released'), [(50, ['a']), (51, [])])
def test_a_published_piece_of_the_upload_that_is_not_charged_counts_with_its_speech(world, used, released):
    names = ['a', 'done', 'dead']
    world.piece('a', DEC, 100, siblings=names)
    world.piece('done', DEC - 5 * 3600, 150, siblings=names)
    world.piece('dead', DEC - 9 * 3600, 30, siblings=names)
    world.store.rows['jobs', 'done']['merge_pending'] = False
    world.store.rows['jobs', 'dead'].update(SETTLED)
    world.put('results', 'done', {})
    world.write('done', 120)
    world.used['2026-12'] = used
    assert world.drain() == released


@pytest.mark.parametrize(
    'user',
    [
        None,
        {},
        {'subscription': {'plan': 'basic'}, 'private_cloud_sync_enabled': False},
        {'subscription': {'plan': 'basic'}, 'transcription_preferences': {'uses_custom_stt': True}},
        {'subscription': {'plan': 'basic', 'status': 'trialing'}},
        {'subscription': {'plan': 'basic', 'trial_end': int(NOW + 60)}},
        {'subscription': {'plan': 'plus', 'current_period_end': 1}},
        {'subscription': {'plan': 'unheard-of'}},
    ],
)
def test_only_a_known_free_plan_with_cloud_storage(world, user):
    world.piece('a', DEC, 1)
    world.user = user
    assert world.drain() == [] and world.refusal() == 'unpaid'


def test_a_recording_with_too_many_pieces_stays_held(world, monkeypatch):
    monkeypatch.setattr(free_ready, 'MAX_ROWS', 4)
    monkeypatch.setattr(free_ready, 'PAGE_ROWS', 2)
    for index in range(5):
        world.piece(f'p{index}', DEC + index * MINUTE, 1, upload=f'u{index}')
    assert world.drain() == [] and world.refusal() == 'free_unfinished'
    monkeypatch.setattr(free_ready, 'MAX_ROWS', 6)
    world.later(monkeypatch)
    assert len(world.drain()) == 5


def test_a_refused_recording_is_not_read_at_every_attempt(world):
    world.piece('a', DEC, 301)
    assert world.drain() == [] and world.drain() == [] and world.refusal() == 'free_minutes'
    world.reads.assert_called_once_with('2026-12')


@pytest.mark.parametrize('state', ['provider_pending', 'result_ready'])
def test_a_piece_that_comes_in_front_later_does_not_stop_a_begun_recording(world, state):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=['a', 'b'])
    world.open()
    assert world.attempt()['segment_id'] == 'a'
    # Both before and inside the recording. A ready one is held too: it has no grant.
    world.piece('early', DEC - 3600, 10, upload='u0', state=state)
    world.piece('inside', DEC + 5 * MINUTE, 1, upload='u3', state=state)
    assert world.drain() == (['b', 'early', 'inside'] if state == 'result_ready' else ['b'])


@pytest.mark.parametrize('stop', ['list', 'budget', 'projection', 'privacy', 'meter'])
def test_a_begun_recording_that_is_refused_shares_the_visits_with_what_is_in_front(world, monkeypatch, stop):
    """Whatever refuses it, and it goes on by itself once nothing does."""
    world.begin('a', 'b')
    world.piece('early', DEC - 3600, 10, upload='u0', state='provider_pending')
    key, gate_row = owner_key(OWNER), world.store.rows['backlog_release', 'gate']
    offered = []

    def look():
        row = world.store.run(lambda tx: free_ready.first_pending(tx, tx.get('owners', key), key, lambda _: True))
        offered.append(row['segment_id'])

    with monkeypatch.context() as patch:
        if stop == 'list':
            gate_row.update(schema_version=2, mode='allowlist_only', owner_keys=[])
        elif stop == 'budget':
            gate_row.update(rate_per_hour=1, tokens_used=1)
        elif stop == 'projection':
            world.store.rows['owners', key]['projection_watermark'] = 7
        elif stop == 'privacy':
            patch.setattr(gate, 'mark', Mock(side_effect=BatchPrivacyBlocked('recording_privacy_changed')))
        else:
            patch.setenv('BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED', 'false')
        for _ in range(8):
            look()
            assert world.visit() is None
    assert offered == ['b', 'b', 'early', 'early', 'early', 'b', 'b', 'early']
    world.store.rows['owners', key].pop('projection_watermark', None)
    world.open()
    assert [world.visit() for _ in range(4)] == [None, None, 'b', None]


def test_a_begun_recording_is_never_given_up_for_the_next(world, monkeypatch):
    """The release stood still for days."""
    world.begin('a', 'b')
    world.piece('early', DEC - 3600, 10, upload='u0')
    world.later(monkeypatch, 3 * 86400)
    free_ready._retry[owner_key(OWNER), world.store.rows['owners', owner_key(OWNER)]['free_ready']['at']] = 'refused'
    world.open()
    assert [world.visit() for _ in range(4)] == [None, None, None, 'b'] and world.refusal() == 'free_uncharged'


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('capture', [-20, 5, 30])
def test_a_parked_piece_that_returns_is_finished_with_its_recording(world, capture, route):
    names = ['a', 'b', 'q']
    world.piece('a', DEC, 10, siblings=names)
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=names)
    world.piece('q', DEC + capture * MINUTE, 5, siblings=names, route=route)
    parked = deepcopy(world.store.rows['jobs', 'q'])
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    world.used['2026-12'] = 275
    world.open()
    assert world.visit() == 'a'
    world.store.rows['jobs', 'q'] = {**parked, 'state': 'provider_pending'}
    world.used['2026-12'] = 300
    assert world.drain() == ['b']
    world.piece('early', DEC - 3600, 10, upload='u0')
    world.charge('u1', 0)
    assert world.drain() == [] and world.refusal() == 'free_uncharged', 'one recording at a time'
    world.store.rows['jobs', 'q']['state'] = 'result_ready'
    world.used['2026-12'] = 286
    ten_minutes_later()
    assert world.drain() == ['q'] and world.refusal() == 'free_uncharged', 'the charge does not include it yet'
    world.charge('u1', 290)
    assert world.drain() == ['early']


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('upload', ['u1', 'u9'])
def test_a_piece_back_from_quarantine_never_takes_the_next_recording_past_the_month(world, route, upload):
    """140 minutes used, 60 of the returned piece and 160 of the next recording would be 360 of 300."""
    names = ['a', 'q'] if upload == 'u1' else None
    world.piece('a', DEC, 40, siblings=names)
    world.piece('q', DEC + 40 * MINUTE, 60, siblings=names, upload=upload, route=route)
    world.piece('next', DEC + 5 * 3600, 160, upload='u2')
    returned = deepcopy(world.store.rows['jobs', 'q'])
    world.used['2026-12'] = 100
    if upload == 'u1':
        world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
        assert world.drain() == ['a']
        world.charge('u1', 140)
        assert world.drain() == [] and world.refusal() == 'free_uncharged', 'it is still parked, its minutes are kept'
        world.store.rows['jobs', 'q'] = returned
    assert world.drain() == (['q'] if upload == 'u1' else ['a', 'q'])
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged', 'the counter does not show it yet'
    world.charge('u9', 0)
    world.charge('u1', 200)
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.charge('u1', 140)  # There was no speech in it: now the next one fits.
    assert world.drain() == ['next']


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('state', [LANGUAGE_PARKED, RECOVERING, SETTLED, PARKED, DEAD])
def test_a_piece_that_may_still_come_back_keeps_its_minutes_and_its_place(world, route, state):
    world.piece('a', DEC, 10, siblings=['a', 'q'])
    world.piece('q', DEC + 11 * MINUTE, 60, siblings=['a', 'q'], route=route)
    world.piece('next', DEC + 5 * 3600, 100, upload='u2', siblings=['next', 'rest'])
    world.piece('rest', DEC + 7 * 3600, 20, upload='u2', siblings=['next', 'rest'])
    world.piece('third', DEC + 12 * 3600, 100, upload='u3')
    returned = deepcopy(world.store.rows['jobs', 'q'])
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    world.used['2026-12'] = 230
    assert world.drain() == ['a']
    world.store.rows['jobs', 'q'] = {**returned, **state}
    world.charge('u1', 121)
    assert world.drain() == [] and world.refusal() == 'free_uncharged'
    world.charge('u1', 120)
    assert world.drain() == ['next', 'rest']
    world.charge('u2', 141)
    assert world.drain() == [] and world.refusal() == 'free_uncharged', 'kept for every later recording'
    # It finishes the first recording, whatever the month shows, and the third waits for its charge.
    world.store.rows['jobs', 'q'] = returned
    world.used['2026-12'] = 300
    assert world.drain() == ['q']
    world.used['2026-12'] = 141
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged'
    world.charge('u1', 200)
    assert world.drain() == ['third']
    grant = world.store.rows['owners', owner_key(OWNER)]['free_ready']
    assert grant['pieces'] == [] and grant['uploads'] == {'u3': ['third']}


ON_A_CARD = {'projection_state': 'ready', 'projection': {'state': 'ready', 'speech_seconds': 60 * MINUTE}}


@pytest.mark.parametrize(
    ('row', 'result', 'ledger', 'kept'),
    [
        ({}, {'projection_state': 'pending'}, {}, 60),
        # Held on the way to a card: the partial charge leaves it out, a later release brings it in.
        ({'recovery_state': 'held'}, {'projection': {'state': 'quarantined'}}, {}, 60),
        ({}, ON_A_CARD, {}, 70),  # Written after that charge: the whole upload counts until the next.
        # The alias of another upload whose own sound is recognised after all (``source_fallback``).
        ({'state': 'provider_pending', 'merge_pending': True}, None, {}, 60),
        ({}, ON_A_CARD, {'usage_committed_seconds': 70 * MINUTE}, 0),
        ({}, ON_A_CARD, {'status': 'completed'}, 0),
        ({}, ON_A_CARD, {'result': {'reason_code': 'source_deleted'}}, 0),
        ({}, ON_A_CARD, None, 0),  # The record of an upload expires after 45 days, and nothing is charged without.
        ({}, {'projection_state': 'erased'}, {}, 10),  # What was charged is not told apart then: until it completes.
        (None, None, {}, 0),
    ],
)
def test_a_published_piece_keeps_its_minutes_until_the_charge_includes_it(world, row, result, ledger, kept):
    """However it was published: only the rows ``prepare_accounting`` charges from are read."""
    world.piece('a', DEC, 10, siblings=['a', 'q'])
    world.piece('q', DEC + 11 * MINUTE, 60, siblings=['a', 'q'])
    assert world.drain() == ['a', 'q']
    world.piece('early', DEC - 5 * 3600, 100, upload='u0')
    world.charge('u1', 201 - kept)
    charged = {**world.ledgers['u1'], 'usage_committed_seconds': 10 * MINUTE}
    world.ledgers['u1'] = {} if ledger is None else charged | ledger
    if row is None:
        del world.store.rows['jobs', 'q']
    else:
        world.store.rows['jobs', 'q'].update(row)
    del world.store.rows['results', 'q']
    if result is not None:
        world.put('results', 'q', result)
    assert world.drain() == [] and world.refusal() == ('free_uncharged' if kept else 'free_minutes')
    world.used['2026-12'] = 200 - kept
    ten_minutes_later()
    assert world.drain() == ['early']


def test_an_erased_piece_does_not_hide_one_that_is_not_charged(world):
    world.piece('a', DEC, 60, siblings=['a', 'q'])
    world.piece('q', DEC + 61 * MINUTE, 50, siblings=['a', 'q'])
    assert world.drain() == ['a', 'q']
    world.write('q')
    world.store.rows['results', 'a']['projection_state'] = 'erased'
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_seconds': 60 * MINUTE}
    world.used['2026-12'] = 151
    world.piece('early', DEC - 5 * 3600, 100, upload='u0')
    assert world.drain() == [] and world.refusal() == 'free_uncharged'


def test_too_many_pieces_that_may_come_back_hold_the_next_recording(world):
    lost = [f'q{index}' for index in range(free_ready.MAX_ROWS + 1)]
    for name in lost:
        world.piece(name, DEC, 0.1, siblings=lost)
        world.store.rows['jobs', name].update(LANGUAGE_PARKED)
    world.piece('next', DEC + 5 * 3600, 10, upload='u2')
    world.put('owners', owner_key(OWNER), {'free_ready': {'at': NOW - 60, 'uploads': {'u1': lost}, 'pieces': lost}})
    assert world.drain() == [] and world.refusal() == 'free_unfinished'
    del world.store.rows['jobs', 'q0']  # Erased by its owner.
    ten_minutes_later()
    assert world.drain() == ['next']


@pytest.mark.parametrize(('capture', 'released'), [(-3600, ['next']), (5 * 3600, [])])
def test_a_parked_piece_whose_hold_expired_holds_only_what_comes_after_it(world, capture, released):
    """It is pending again and stands in front of later pieces, of a paid owner too, until the nightly redrive."""
    world.piece('a', DEC, 10, siblings=['a', 'q'])
    world.piece('q', DEC + 11 * MINUTE, 10, siblings=['a', 'q'])
    ready = deepcopy(world.store.rows['jobs', 'q'])
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    assert world.drain() == ['a']
    world.store.rows['jobs', 'q'].update(EXPIRED)
    world.piece('next', DEC + capture, 10, upload='u0')
    world.charge('u1', 281)
    assert world.drain() == [], 'its minutes are kept'
    world.charge('u1', 280)
    assert world.drain() == released
    world.store.rows['jobs', 'q'] = ready
    assert world.drain() == (['q'] if released else ['q', 'next'])


def test_a_parked_piece_that_returns_does_not_block_the_rest_of_a_record_unit(world):
    """Pieces of one go in order, so the last waits for the returned one, which goes as soon as it is ready."""
    names = ['a', 'q', 'b']
    for index, name in enumerate(names):
        world.piece(name, DEC + index * 11 * MINUTE, 10, siblings=names)
        world.store.rows['jobs', name]['projection_binding']['native_record'] = True
    returned = {**deepcopy(world.store.rows['jobs', 'q']), 'state': 'provider_pending'}
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    world.open()
    assert world.visit() == 'a'
    world.store.rows['jobs', 'q'] = returned
    world.piece('early', DEC - 3600, 10, upload='u0', state='provider_pending')
    world.used['2026-12'] = 300
    assert world.drain() == []
    world.store.rows['jobs', 'q']['state'] = 'result_ready'
    world.clock += free_ready.RETRY_SECONDS
    assert world.drain() == ['q', 'b']


@pytest.mark.parametrize(('used', 'released'), [(150, ['a']), (151, [])])
def test_a_parked_piece_of_the_upload_counts_with_its_length(world, used, released):
    world.piece('a', DEC, 100, siblings=['a', 'q'])
    world.piece('q', DEC + 100 * MINUTE, 50, siblings=['a', 'q'])
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    world.used['2026-12'] = used
    assert world.drain() == released


def test_a_begun_recording_is_finished_after_the_cohort_or_the_minutes_end(world, monkeypatch):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=['a', 'b'])
    world.piece('next', DEC + 5 * 3600, 1, upload='u2')
    world.open()
    assert world.attempt()['segment_id'] == 'a'
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda *_, **__: False)
    world.used['2026-12'] = 300
    assert world.drain() == ['b']
    world.ledgers['u1'] = {'status': 'completed'}
    assert world.drain() == [] and world.refusal() == 'unpaid'


@pytest.mark.parametrize(('used', 'released'), [(200, ['a']), (201, [])])
def test_what_an_upload_was_charged_before_is_not_counted_again(world, used, released):
    world.piece('a', DEC, 100, siblings=['a', 'done'])
    world.piece('done', DEC - 5 * 3600, 50, siblings=['a', 'done'])
    world.store.rows['jobs', 'done']['merge_pending'] = False
    world.put('results', 'done', {})
    world.charge('u1', used)
    assert world.drain() == released


@pytest.mark.parametrize('full', ['2026-12', '2027-01'])
def test_a_piece_released_at_the_end_of_a_month_must_fit_the_next_too(world, full):
    world.now = at('2026-12-30T12:00')
    world.piece('a', DEC, 100)
    world.store.rows['jobs', 'a']['enqueued_at'] = world.now - 3600
    world.used[full] = 201
    assert world.drain() == [] and world.refusal() == 'free_minutes'


def test_the_month_stamped_on_the_piece_goes_before_the_one_of_its_upload(world):
    world.piece('a', at('2026-11-10T12:00'), 100)
    world.store.rows['jobs', 'a'].update({'idle_backlog': {'period': '2026-11'}, legacy_period.FIELD: '2026-10'})
    world.used['2026-10'] = 201
    assert world.drain() == [] and world.refusal() == 'free_minutes'


def test_an_unreadable_record_refuses_and_the_next_attempt_works(world, monkeypatch):
    world.piece('a', DEC, 1)
    with monkeypatch.context() as patch:
        patch.setattr(free_ready, 'read_month', Mock(side_effect=RuntimeError))
        assert world.drain() == [] and world.refusal() == 'error'
    assert world.drain() == ['a']


def test_the_release_list_and_pace_still_decide(world):
    world.piece('a', DEC, 1)
    world.open()
    world.store.rows['backlog_release', 'gate'].update(schema_version=2, mode='allowlist_only', owner_keys=[])
    assert OrderedMerge(world.store, catch_up_depth=0).commit_next(OWNER, world.now) is None
    assert world.refusal() == 'allowlist'
