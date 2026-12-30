"""Cohort free-ready-text: finished text of a free owner is released whole and inside the month's plan minutes."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from config import rollout_cohorts
from database import batch_pipeline_legacy_period as legacy_period
from tests.unit.test_batch_backlog_release import Facts, exclude
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import backlog_release as gate
from utils.batch_pipeline import backlog_release_checks as checks
from utils.batch_pipeline import free_ready
from utils.batch_pipeline import free_ready_unpaid as unpaid
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import owner_key

OWNER, KEY = 'synthetic', owner_key('synthetic')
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
DELETED_AUDIO = {**SETTLED, 'recovery': {'refusal': {'reason': 'audio_deleted'}}}
# A year and more later: the hold ended, so it is in the queue again, and nothing takes it out of it.
QUEUED_AGAIN = [
    {**EXPIRED, 'recovery': DELETED_AUDIO['recovery']},
    {**EXPIRED, 'recovery': {'refusal': {'reason': 'retained_digest_changed'}}},
    {'state': 'privacy_blocked', 'merge_pending': True},
]
ROUTES = ['provider', 'parakeet']  # Only a piece of our own recogniser can be parked, and it is not a held one.


class World:
    """A free owner on the release list, with pieces that nothing speaks against. A test changes what it is about."""

    def __init__(self, monkeypatch):
        self.store, self.now = MemoryStore(), NOW
        began = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.user = {'subscription': {'plan': 'basic'}, 'private_cloud_sync_enabled': True}
        self.dates = {'created_at': began, 'first_pairing_seen_at': began}
        self.facts = Facts()
        self.facts.user = lambda uid: self.user and {**self.dates, **self.user}
        self.used, self.ledgers, self.reads = {}, {}, Mock()
        client = Mock()
        client.collection.return_value.document.return_value.get.side_effect = lambda **_: Mock(
            to_dict=lambda: deepcopy(self.user)
        )
        client.get_all.side_effect = lambda refs: [ref.get() for ref in refs]
        for module in (gate, free_ready, unpaid):
            monkeypatch.setattr(module, 'get_data_plane_firestore_client', lambda: client)
        monkeypatch.setattr(free_ready, 'read_month', self._month)
        monkeypatch.setattr(gate, 'HINT_SECONDS', 0)
        monkeypatch.setattr(
            unpaid,
            'sync_content_document',
            lambda _, uid, content: Mock(
                get=lambda: Mock(id=content, to_dict=lambda: self.ledgers.get(content, {'status': 'partial'})),
            ),
        )
        self.over_cap_in_go = False
        monkeypatch.setattr(unpaid, 'open_in_go', lambda *_: self.over_cap_in_go)
        self.refused, self.over = Mock(), Mock()
        monkeypatch.setattr(gate, 'REFUSED', self.refused)
        monkeypatch.setattr(checks, 'PASSED_OVER', self.over)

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
            owner_key=KEY,
            capture_at=capture,
            enqueued_at=capture + 600,
            audio_uri=f'gs://synthetic/owners/audio/{name}.enc#1',
            duration_seconds=minutes * MINUTE,
            protocol_version=1,
            priority=1,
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
                'client_device_id': name,  # Of a phone of its own, so that no two pieces are one recording twice.
                'private_cloud_sync_enabled': True,
            },
            **extra,
        )
        self.put('jobs', name, row)

    def put(self, table, key, row):
        self.store.run(lambda tx: tx.put(table, key, row))

    def tx(self):
        return MemoryTransaction(self.store.rows)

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
                schema_version=gate.OPEN_VERSION,
                mode='allowlist_only',
                owner_keys=[KEY],
            ),
        )
        exclude(self.store, self.now)

    def drain(self):
        """Commit until nothing more goes, a day after the last attempt; the names in order."""
        self.look_again()
        self.over.reset_mock()
        self.open()
        names = []
        while entry := self.attempt():
            names.append(entry['segment_id'])
        return names

    def attempt(self):
        unpaid._asked.clear()
        return OrderedMerge(self.store, catch_up_depth=0, release_facts=self.facts).commit_next(OWNER, self.now)

    def look_again(self):
        """What was passed over for a reason that can end is judged again."""
        progress = self.store.rows.get(('owners', KEY), {}).get(checks.FIELD)
        if progress:
            progress.update(after=None, again=None)

    def begin(self, *names):
        """The first piece of a recording of these is released."""
        for index, name in enumerate(names):
            self.piece(name, DEC + index * 11 * MINUTE, 10, siblings=list(names))
        self.open()
        assert self.attempt()['segment_id'] == names[0]

    def grant(self):
        return self.store.rows['owners', KEY][unpaid.FIELD]['pieces']

    def passed(self):
        """Why pieces were passed over, in order."""
        return [call.args[0] for call in self.over.labels.call_args_list]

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
        """Why the last piece was passed over, or the account refused."""
        last = self.refused.labels.call_args.args[0]
        return self.passed()[-1] if last in ('done', 'passed_over') else last


def ten_minutes_later():
    unpaid._answers.clear()


def forget():
    unpaid._asked.clear()
    unpaid._answers.clear()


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
    assert world.grant() == []


@pytest.mark.parametrize('user', [{'language': 'en'}, {'subscription': {}}, {'subscription': {'plan': 'free'}}])
def test_no_stored_plan_and_the_old_name_are_the_free_one(world, user):
    world.user = user
    world.piece('a', DEC, 10)
    before = gate.FREE_COMMITTED._value.get()
    assert world.drain() == ['a'] and gate.FREE_COMMITTED._value.get() == before + 1


def test_a_paid_owner_is_not_judged_nor_counted_here(world):
    world.user['subscription'] = {'plan': 'plus', 'status': 'active', 'current_period_end': 4102444800}
    world.piece('a', DEC, 110)
    world.used['2026-12'] = 300
    before = gate.FREE_COMMITTED._value.get()
    assert world.drain() == ['a'] and gate.FREE_COMMITTED._value.get() == before
    world.reads.assert_not_called()


@pytest.mark.parametrize(('speech', 'released'), [(200, ['a']), (201, [])])
def test_the_larger_of_the_two_counters_of_the_month_counts(world, monkeypatch, speech, released):
    hours = [('a', {'speech_seconds': speech * MINUTE, 'transcription_seconds': 60})]
    monkeypatch.setattr(free_ready, 'read_month', lambda *_, **__: hours)
    world.piece('a', DEC, 100)
    assert world.drain() == released


@pytest.mark.parametrize('reason', ['free_unfinished', 'free_uncharged'])
def test_what_was_passed_over_is_judged_again_a_day_later(world, reason):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 5 * 3600, 60, upload='u2')
    world.piece('c', DEC + 6 * 3600, 50, upload='u3', state='provider_pending')
    world.used['2026-12'] = 100
    if reason == 'free_uncharged':
        world.store.rows['jobs', 'c']['state'] = 'result_ready'
        world.store.rows['jobs', 'c']['capture_at'] = DEC + 6 * 3600 - 2 * MINUTE
    assert world.drain() == ['a'] and world.passed()[0] == reason
    world.store.rows['jobs', 'c']['state'] = 'result_ready'
    world.charge('u1', 150)
    assert world.attempt() is None
    world.now += checks.LOOK_AGAIN_SECONDS + 1
    world.open()
    assert world.attempt()['segment_id'] == 'b'


def test_a_long_piece_reaches_over_short_ones_inside_it(world):
    world.piece('long', DEC, 60)
    world.piece('short', DEC + 5 * MINUTE, 1, upload='u2')
    world.piece('late', DEC + 62 * MINUTE, 10, upload='u3')
    world.used['2026-12'] = 235
    assert world.drain() == [] and world.passed() == ['free_minutes'], '71 of 65: one recording'


@pytest.mark.parametrize('broken', ['a', 'b', 'c'])
@pytest.mark.parametrize(
    ('field', 'value'), [('duration_seconds', None), ('duration_seconds', -600.0), ('projection_binding', None)]
)
def test_a_piece_without_a_length_does_not_stop_the_account(world, broken, field, value):
    """No worker makes one. The checks refuse it for good, and what is left of its recording goes."""
    for index, name in enumerate('abc'):
        world.piece(name, DEC + index * MINUTE, 1, upload=f'u-{name}')
    world.piece('next', DEC + 5 * 3600, 10, upload='u3')
    row = world.store.rows['jobs', broken]
    row[field] = value
    for reason in (None, *checks.TEMPORARY):  # Not refused for good.
        early = {broken: reason}.get
        rows, whole = free_ready._recording(
            world.tx(), {}, world.store.rows['jobs', 'a'], lambda row: early(row['segment_id']), whole=True
        )
        assert not whole and [row['segment_id'] for row in rows] == ['a', 'b', 'c'], 'its length is not guessed'
    if field == 'projection_binding' and broken != 'a':  # Not refused by the first checks: its recording waits.
        assert world.drain() == ['next'] and world.passed() == ['free_unfinished']
        return
    assert world.drain() == [name for name in ('a', 'b', 'c', 'next') if name != broken]
    assert world.passed() == ['sync_off' if field == 'projection_binding' else 'malformed']


def test_a_refused_piece_in_front_does_not_join_its_recording_with_the_next(world):
    names = ['x', 'a']
    world.piece('x', DEC - 3600, 10, siblings=names)
    world.store.rows['jobs', 'x']['projection_binding']['private_cloud_sync_enabled'] = False
    world.piece('a', DEC, 10, siblings=names)
    world.piece('next', DEC + 5 * 3600, 100, upload='u2')
    world.used['2026-12'] = 270
    assert world.drain() == ['a'] and world.passed() == ['sync_off', 'free_minutes']


@pytest.mark.parametrize(('used', 'reason'), [(130, None), (131, 'free_minutes')])
def test_a_piece_in_front_that_goes_without_asking_counts_with_its_upload(world, used, reason):
    names = ['x', 'a']
    world.piece('x', DEC - 5 * 3600, 60, siblings=names, route='parakeet')
    world.piece('a', DEC, 110, siblings=names)
    world.used['2026-12'] = used
    unpaid.read(world.store, OWNER, NOW)
    tx, job = MemoryTransaction(world.store.rows), world.store.rows['jobs', 'a']
    assert free_ready.judge(tx, {}, job, None, world.user, NOW, lambda row: None, world.store) == (
        reason,
        (DEC, 'a'),
    )


def test_a_recording_that_does_not_fit_shows_nothing(world):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 100 * MINUTE + 60, 100, upload='u2')
    world.used['2026-12'] = 101
    before = {name: deepcopy(world.store.rows['jobs', name]) for name in ('a', 'b')}
    assert world.drain() == [] and world.passed() == ['free_minutes'], 'both at once'
    assert {name: world.store.rows['jobs', name] for name in before} == before
    assert not [row for row in world.store.rows if row[0] == 'results']


def test_one_that_does_not_fit_does_not_stop_the_others(world):
    """Nor is any of its pieces taken for the start of a shorter recording."""
    pieces = [f'l{index}' for index in range(12)]
    for index, name in enumerate(pieces):
        world.piece(name, DEC + index * 20 * MINUTE, 20, upload=f'v{index}')
    world.piece('november', at('2026-11-10T12:00'), 100, upload='u1')
    world.piece('short', DEC + 8 * 3600, 10, upload='u2')
    world.used['2026-12'] = 280
    assert world.drain() == ['november', 'short'] and world.passed() == ['free_minutes']
    assert world.attempt() is None and world.passed() == ['free_minutes'], 'it is not looked at again before a day'
    world.now += checks.LOOK_AGAIN_SECONDS + 1
    world.used['2026-12'] = 60 - 10
    world.open()
    ten_minutes_later()
    assert world.attempt()['segment_id'] == 'l0'


def test_a_long_pause_ends_the_recording(world):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 100 * MINUTE + 301, 110, upload='u2')
    world.used['2026-12'] = 100
    assert world.drain() == ['a']
    assert world.refusal() == 'free_uncharged'


def test_the_next_recording_does_not_take_the_minutes_the_last_still_has_to_pay(world):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 5 * 3600, 110, upload='u2')
    world.used['2026-12'] = 100
    assert world.drain() == ['a']
    # The charge is not there yet: each would fit the 200 minutes the counter still shows.
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged'
    world.write('a', 91)
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_seconds': 90 * MINUTE}
    ten_minutes_later()
    assert world.drain() == [], 'a charge without all of its speech is followed by another'
    world.charge('u1', 191)
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.charge('u1', 190)
    assert world.drain() == ['b']


def test_recordings_that_fit_together_do_not_wait_for_a_charge(world):
    for index, minutes in enumerate((100, 100, 90, 11)):
        world.piece(f'p{index}', DEC + index * 5 * 3600, minutes, upload=f'u{index}')
    assert world.drain() == ['p0', 'p1', 'p2'] and world.refusal() == 'free_uncharged'


def test_running_again_releases_nothing_twice(world):
    world.piece('a', DEC, 10)
    assert world.drain() == ['a']
    world.ledgers['u1'] = {'status': 'completed'}
    kept = {key: deepcopy(row) for key, row in world.store.rows.items() if key[0] in ('jobs', 'results')}
    assert world.drain() == [] and world.passed() == []
    assert {key: row for key, row in world.store.rows.items() if key[0] in ('jobs', 'results')} == kept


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


def test_a_piece_received_lately_holds_its_recording(world):
    """The release takes nothing before 72 hours, and the charge then goes to the month of the recording."""
    world.piece('a', DEC, 10)
    world.piece('b', DEC + 11 * MINUTE, 10, upload='u2')
    world.store.rows['jobs', 'b']['enqueued_at'] = NOW - 71 * 3600
    assert world.drain() == [] and world.refusal() == 'free_unfinished'
    world.now += 3600
    assert world.drain() == ['a', 'b']


@pytest.mark.parametrize('first', [True, False])
@pytest.mark.parametrize('state', ['provider_pending', 'allowance_held', 'retry'])
def test_an_unfinished_piece_holds_its_recording(world, state, first):
    world.piece('a', DEC, 10, state=state if first else 'result_ready')
    world.piece('b', DEC + 10 * MINUTE, 10, upload='u2', state='result_ready' if first else state)
    world.piece('next', DEC + 3600, 10, upload='u3')
    assert world.drain() == ['next'] and world.passed() == ['not_ready' if first else 'free_unfinished']


@pytest.mark.parametrize(
    'back', [PARKED, {**SETTLED, 'recovery_state': 'held'}, {**SETTLED, 'duration_seconds': None}, EXPIRED]
)
def test_a_piece_that_can_still_come_back_holds_its_upload(world, back):
    names = ['a', 'q', 'b']
    world.piece('a', DEC, 100, siblings=names)
    world.piece('b', DEC + 100 * MINUTE, 100, siblings=names)
    world.piece('q', DEC + 9 * 3600, 100, siblings=names)
    world.store.rows['jobs', 'q'].update(back)
    world.used['2026-12'] = 100
    assert world.drain() == [] and world.refusal() == 'free_unfinished'
    world.piece('next', DEC + 5 * 3600, 10, upload='u2')
    assert world.drain() == ([] if back.get('merge_pending') else ['next']) and world.passed() == ['free_unfinished']


@pytest.mark.parametrize('seconds', [None, 6000])
@pytest.mark.parametrize('ended', [{'state': 'privacy_blocked'}, {'state': 'provider_superseded'}, DELETED_AUDIO])
def test_a_piece_that_ended_for_good_does_not_hold_the_rest_of_its_upload(world, ended, seconds):
    """It takes no minutes either: the other two fill the month."""
    names = ['a', 'q', 'b']
    world.piece('a', DEC, 100, siblings=names)
    world.piece('b', DEC + 100 * MINUTE, 100, siblings=names)
    world.piece('q', DEC + 9 * 3600, 100, siblings=names)
    world.store.rows['jobs', 'q'].update({'merge_pending': False, 'duration_seconds': seconds, **ended})
    world.used['2026-12'] = 100
    assert world.drain() == ['a', 'b'] and world.grant() == []


@pytest.mark.parametrize('result', [None, {'projection_state': 'erased'}])
def test_a_deleted_piece_of_the_upload_holds_nothing(world, result):
    """Its conversation was deleted, and its row with it. The other pieces still name it."""
    world.piece('a', DEC, 100, siblings=['a', 'q'])
    world.piece('next', DEC + 5 * 3600, 10, upload='u2')
    if result:
        world.put('results', 'q', result)
    world.used['2026-12'] = 190
    assert world.drain() == ['a', 'next'] and world.grant() == []


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('state', QUEUED_AGAIN)
@pytest.mark.parametrize('capture', [-9 * 3600, -11 * MINUTE, 11 * MINUTE, 9 * 3600])
@pytest.mark.parametrize('upload', ['u1', 'u9'])
def test_a_piece_that_is_queued_again_but_never_comes_holds_nothing(world, monkeypatch, route, state, capture, upload):
    """Not its recording, not its upload, not the ones after it, and no minutes, wherever it lies."""
    monkeypatch.setattr(free_ready, 'PAGE_ROWS', 1)
    names = ['a', 'q', 'b'] if upload == 'u1' else ['a', 'b']
    world.piece('a', DEC, 10, siblings=names)
    world.piece('b', DEC + 22 * MINUTE, 10, siblings=names)
    world.piece('q', DEC + capture, 60, siblings=names if upload == 'u1' else None, upload=upload, route=route)
    world.store.rows['jobs', 'q'].update(state)
    world.piece('next', DEC + 5 * 3600, 10, upload='u2')
    world.used['2026-12'] = 270
    assert world.drain() == ['a', 'b', 'next'] and world.passed() == ['gone'] and world.grant() == []


@pytest.mark.parametrize('state', QUEUED_AGAIN)
def test_a_piece_that_was_let_through_and_is_gone_gives_its_minutes_back(world, state):
    world.begin('a', 'q')
    assert world.grant() == ['q']
    world.store.rows['jobs', 'q'].update(state)
    world.piece('next', DEC + 5 * 3600, 60, upload='u2')
    ten_minutes_later()
    world.charge('u1', 240)
    assert world.drain() == ['next'] and world.passed() == ['gone'] and world.grant() == []


def test_a_piece_that_an_operator_sent_again_is_judged_like_any_other(world):
    """The row still says why it was refused before."""
    world.piece('a', DEC, 10, siblings=['a', 'q'])
    world.piece('q', DEC + 11 * MINUTE, 10, siblings=['a', 'q'])
    world.store.rows['jobs', 'q'].update(recovery_state='failed_held', recovery=DELETED_AUDIO['recovery'])
    world.used['2026-12'] = 281
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.used['2026-12'] = 280
    assert world.drain() == ['a', 'q']


def test_a_piece_whose_repair_can_start_again_holds_its_upload(world):
    """``partial_retired`` is not final: a repair takes such a recording up again."""
    names = ['a', 'q']
    world.piece('a', DEC, 10, siblings=names)
    world.piece('q', DEC + 9 * 3600, 10, siblings=names, state='partial_retired')
    world.store.rows['jobs', 'q']['merge_pending'] = False
    assert world.drain() == [] and world.refusal() == 'free_unfinished'


@pytest.mark.parametrize(
    ('capture', 'minutes', 'released'),
    [(-4, 1, []), (10, 1, []), (24, 1, []), (-90, 86, []), (-900, 1, ['a', 'b']), (26, 1, ['a', 'b'])],
)
def test_a_parked_piece_of_another_upload_holds_the_recording_it_belongs_to(
    world, monkeypatch, capture, minutes, released
):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 10 * MINUTE, 10, siblings=['a', 'b'])
    world.piece('q', DEC + capture * MINUTE, minutes, upload='u2')
    world.store.rows['jobs', 'q'].update(PARKED)
    world.put('allowance_holds', KEY, {'held_count': 1})
    # As many as are looked at: there may be more, so nothing goes.
    for looked_at, goes in [(1, []), (2, released)] if released and capture < 0 else [(100, released)]:
        monkeypatch.setattr(free_ready, 'PAGE_ROWS', looked_at)
        assert world.drain() == goes


def test_a_piece_refused_for_good_is_left_out_of_its_recording(world):
    """As for a paid owner. It takes no minutes, wherever it is."""
    names = ['x', 'a', 'y', 'b']
    for index, name in enumerate(names):
        world.piece(name, DEC + index * 11 * MINUTE, 10, siblings=names)
    for name in ('x', 'y'):
        world.store.rows['jobs', name]['projection_binding']['private_cloud_sync_enabled'] = False
    world.used['2026-12'] = 270  # ``y`` is not known to be refused before its turn, so three must fit.
    assert world.drain() == ['a', 'b'] and world.passed() == ['sync_off', 'sync_off'] and world.grant() == []
    world.piece('next', DEC + 5 * 3600, 10, upload='u2')
    ten_minutes_later()
    assert world.drain() == ['next'], '270 and 30: nothing is kept for the two'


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
    world.store.rows['jobs', 'done'].update(state='committed', merge_pending=False)
    world.store.rows['jobs', 'dead'].update(SETTLED)
    world.put('results', 'done', {})
    world.write('done', 120)
    world.used['2026-12'] = used
    assert world.drain() == released
    assert not released or world.grant() == ['dead'], 'only what is still to come'


@pytest.mark.parametrize(
    'user',
    [
        {'subscription': {'plan': 'basic'}, 'transcription_preferences': {'uses_custom_stt': True}},
        {'subscription': {'plan': 'basic', 'status': 'trialing'}},
        {'subscription': {'plan': 'basic', 'trial_end': int(NOW + 60)}},
        {'subscription': {'plan': 'plus', 'current_period_end': 1}},
        {'subscription': {'plan': 'unheard-of'}},
    ],
)
def test_only_a_known_free_plan(world, user):
    world.piece('a', DEC, 1)
    world.user = user
    before = deepcopy(world.store.rows['jobs', 'a'])
    assert world.drain() == [] and world.refusal() == 'unpaid' and world.passed() == []
    assert world.store.rows['jobs', 'a'] == before and ('owners', KEY) not in world.store.rows


@pytest.mark.parametrize('left', [-60, 60])
def test_a_plan_given_for_a_time_is_no_free_one(left):
    """The gate knew the owner as free a moment ago."""
    gift = {'plan': 'plus', 'status': 'active', 'expires_at': int(NOW + left)}
    assert free_ready._free({'subscription': {'plan': 'basic'}, 'subscription_promo': gift}, NOW) is (left < 0)


@pytest.mark.parametrize('free', [True, False])
def test_cloud_storage_turned_off_or_no_account(world, free):
    world.piece('a', DEC, 1)
    world.user = {**world.user, 'private_cloud_sync_enabled': False} if free else None
    assert world.drain() == [] and world.refusal() == ('sync_off' if free else 'deletion')


def test_a_recording_with_too_many_pieces_stays_held(world, monkeypatch):
    monkeypatch.setattr(free_ready, 'PAGE_ROWS', 2)
    for index in range(9):
        world.piece(f'p{index}', DEC + index * MINUTE, 1, upload=f'v{index}')
    world.piece('next', DEC + 3600, 1)
    for limit, goes in ((4, ['next']), (9, [f'p{index}' for index in range(9)])):
        monkeypatch.setattr(free_ready, 'MAX_ROWS', limit)
        assert world.drain() == goes, 'none of them starts another'
        assert limit == 9 or world.passed() == ['free_unfinished']


def test_an_upload_of_too_many_pieces_does_not_stop_the_account(world, monkeypatch):
    """None of its pieces goes, also not one that comes hours later. What was recorded after it does."""
    names = ['a', 'b', 'c']
    for index, name in enumerate(names):
        world.piece(name, DEC + index * 3600, 1, siblings=names)
    world.piece('next', DEC + 9 * 3600, 1, upload='u2')
    for limit, goes in ((2, ['next']), (3, names)):
        monkeypatch.setattr(free_ready, 'MAX_SIBLINGS', limit)
        assert world.drain() == goes
        assert limit == 3 or world.passed() == ['free_unfinished'] * 3


def test_a_piece_without_a_length_is_not_asked_where_it_ends(world):
    """A parked piece of the account makes the release look at the ends of the recording."""
    for index, name in enumerate('abc'):
        world.piece(name, DEC + index * MINUTE, 1, upload=f'u-{name}')
    world.store.rows['jobs', 'c']['duration_seconds'] = None
    world.piece('q', DEC - 5 * 3600, 1, upload='u2')
    world.store.rows['jobs', 'q'].update(PARKED)
    world.put('allowance_holds', KEY, {'held_count': 1})
    assert world.drain() == ['a', 'b'] and world.passed() == ['malformed']


@pytest.mark.parametrize('state', ['provider_pending', 'result_ready'])
def test_a_piece_that_comes_in_front_later_does_not_stop_a_begun_recording(world, state):
    world.begin('a', 'b')
    # Both before and inside the recording. A ready one was not let through with it: it is judged for itself.
    world.piece('early', DEC - 3600, 10, upload='u0', state=state)
    world.piece('inside', DEC + 5 * MINUTE, 1, upload='u3', state=state)
    ready = state == 'result_ready'
    assert [world.attempt()['segment_id'] for _ in range(1 + ready)] == (['inside', 'b'] if ready else ['b'])
    assert world.drain() == (['early'] if ready else [])


def test_an_upload_around_a_begun_recording_waits_for_its_end(world):
    world.begin('a', 'b')
    for name, minutes in (('x', 5), ('y', 25)):
        world.piece(name, DEC + minutes * MINUTE, 1, upload='u3', siblings=['x', 'y'])
    assert world.attempt()['segment_id'] == 'b' and world.passed() == ['free_unfinished']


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
    assert world.attempt()['segment_id'] == 'a' and world.grant() == (
        ['q', 'b'] if capture < 0 else ['q', 'b'][:: 1 if capture < 11 else -1]
    )
    world.store.rows['jobs', 'q'] = {**parked, 'state': 'provider_pending'}
    world.used['2026-12'] = 300
    assert world.drain() == ['b'] and world.grant() == ['q']
    world.piece('early', DEC - 3600, 10, upload='u0')
    world.charge('u1', 286)
    assert world.drain() == [] and world.passed() == ['free_uncharged', 'not_ready']
    world.store.rows['jobs', 'q']['state'] = 'result_ready'
    assert world.drain() == ['q'] and world.passed() == ['free_uncharged']
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged', 'the charge does not include it yet'
    world.charge('u1', 290)
    assert world.drain() == ['early']


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('upload', ['u1', 'u9'])
def test_a_piece_back_from_quarantine_never_takes_the_next_recording_past_the_month(world, route, upload):
    """190 minutes used, 60 of the returned piece and 110 of the next recording would be 360 of 300."""
    names = ['a', 'q'] if upload == 'u1' else None
    world.piece('a', DEC, 40, siblings=names)
    world.piece('q', DEC + 40 * MINUTE, 60, siblings=names, upload=upload, route=route)
    world.piece('next', DEC + 5 * 3600, 110, upload='u2')
    returned = deepcopy(world.store.rows['jobs', 'q'])
    world.used['2026-12'] = 150
    if upload == 'u1':
        world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
        assert world.drain() == ['a']
        world.charge('u1', 190)
        assert world.drain() == [] and world.refusal() == 'free_uncharged', 'it is still parked, its minutes are kept'
        world.store.rows['jobs', 'q'] = returned
    assert world.drain() == (['q'] if upload == 'u1' else ['a', 'q'])
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged', 'the counter does not show it yet'
    world.charge('u9', 0)
    world.charge('u1', 250)
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.charge('u1', 190)  # There was no speech in it: now the next one fits.
    assert world.drain() == ['next']


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('state', [LANGUAGE_PARKED, RECOVERING, SETTLED, PARKED, DEAD])
def test_a_piece_that_may_still_come_back_keeps_its_minutes_and_its_place(world, route, state):
    world.piece('a', DEC, 10, siblings=['a', 'q'])
    world.piece('q', DEC + 11 * MINUTE, 60, siblings=['a', 'q'], route=route)
    world.piece('next', DEC + 5 * 3600, 100, upload='u2', siblings=['next', 'rest'])
    world.piece('rest', DEC + 7 * 3600, 20, upload='u2', siblings=['next', 'rest'])
    world.piece('third', DEC + 12 * 3600, 120, upload='u3')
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
    world.charge('u1', 180)
    assert world.drain() == ['third']
    assert world.grant() == []


ON_A_CARD = {'projection_state': 'ready', 'projection': {'state': 'ready', 'speech_seconds': 60 * MINUTE}}


@pytest.mark.parametrize(
    ('row', 'result', 'ledger', 'kept'),
    [
        ({}, {'projection_state': 'pending'}, {}, 60),
        # Held on the way to a card: the partial charge leaves it out, a later release brings it in.
        ({'recovery_state': 'held'}, {'projection': {'state': 'quarantined'}}, {}, 60),
        ({}, ON_A_CARD, {}, 70),  # Written after that charge: the whole upload counts until the next.
        # The alias of another upload whose own sound is recognised after all (``source_fallback``).
        ({'state': 'provider_pending', 'merge_pending': True, 'source_alias_fallback': {'log_slot': 1}}, None, {}, 60),
        ({}, ON_A_CARD, {'usage_committed_seconds': 70 * MINUTE}, 0),
        ({}, ON_A_CARD, {'status': 'processing', 'usage_committed_seconds': 70 * MINUTE}, 70),  # Not charged yet.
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
    assert world.drain() == [] and world.passed()[0] == ('free_uncharged' if kept else 'free_minutes')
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
    world.put('owners', KEY, {unpaid.FIELD: {'at': NOW - 60, 'pieces': lost}})
    assert world.drain() == [] and world.refusal() == 'free_uncounted'
    del world.store.rows['jobs', 'q0']  # Erased by its owner.
    ten_minutes_later()
    assert world.drain() == ['next']


@pytest.mark.parametrize('capture', [-3600, 5 * 3600])
def test_a_parked_piece_whose_hold_expired_keeps_its_minutes(world, capture):
    """It is pending again without a result, until the nightly redrive or an operator runs it."""
    world.piece('a', DEC, 10, siblings=['a', 'q'])
    world.piece('q', DEC + 11 * MINUTE, 10, siblings=['a', 'q'])
    ready = deepcopy(world.store.rows['jobs', 'q'])
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    assert world.drain() == ['a']
    world.store.rows['jobs', 'q'].update(EXPIRED)
    world.piece('next', DEC + capture, 10, upload='u0')
    world.charge('u1', 281)
    assert world.drain() == [] and sorted(world.passed()) == ['free_uncharged', 'not_ready']
    world.charge('u1', 280)
    assert world.drain() == ['next'] and world.passed() == ['not_ready']
    world.store.rows['jobs', 'q'] = ready
    world.used['2026-12'] = 300
    assert world.drain() == ['q']


def test_the_rest_of_a_record_unit_waits_for_a_parked_piece_that_returns(world):
    """Pieces of one go in order."""
    names = ['a', 'q', 'b']
    for index, name in enumerate(names):
        world.piece(name, DEC + index * 11 * MINUTE, 10, siblings=names)
        world.store.rows['jobs', name]['projection_binding']['native_record'] = True
    returned = {**deepcopy(world.store.rows['jobs', 'q']), 'state': 'provider_pending'}
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    world.open()
    assert world.attempt()['segment_id'] == 'a'
    world.store.rows['jobs', 'q'] = returned
    world.used['2026-12'] = 300
    assert world.drain() == [] and world.passed() == ['not_ready', 'order'] and world.grant() == ['q', 'b']
    world.store.rows['jobs', 'q']['state'] = 'result_ready'
    assert world.drain() == ['q', 'b']


@pytest.mark.parametrize(('used', 'released'), [(150, ['a']), (151, [])])
def test_a_parked_piece_of_the_upload_counts_with_its_length(world, used, released):
    world.piece('a', DEC, 100, siblings=['a', 'q'])
    world.piece('q', DEC + 100 * MINUTE, 50, siblings=['a', 'q'])
    world.store.rows['jobs', 'q'].update(LANGUAGE_PARKED)
    world.used['2026-12'] = used
    assert world.drain() == released


def test_a_begun_recording_is_finished_when_the_minutes_are_gone_and_stops_with_the_cohort(world, monkeypatch):
    world.begin('a', 'b', 'c')
    world.piece('next', DEC + 5 * 3600, 1, upload='u2')
    world.used['2026-12'] = 300
    assert world.attempt()['segment_id'] == 'b'
    with monkeypatch.context() as patch:
        patch.setattr(rollout_cohorts, '_membership_resolver', lambda *_, **__: False)
        assert world.drain() == [] and world.refusal() == 'unpaid' and world.grant() == ['c']
    world.ledgers['u1'] = {'status': 'completed'}
    assert world.drain() == ['c'] and world.refusal() == 'free_minutes'


@pytest.mark.parametrize(('used', 'released'), [(200, ['a']), (201, [])])
def test_what_an_upload_was_charged_before_is_not_counted_again(world, used, released):
    world.piece('a', DEC, 100, siblings=['a', 'done'])
    world.piece('done', DEC - 5 * 3600, 50, siblings=['a', 'done'])
    world.store.rows['jobs', 'done']['merge_pending'] = False
    world.put('results', 'done', {})
    world.charge('u1', used)
    assert world.drain() == released


def test_the_month_stamped_on_the_piece_goes_before_the_one_of_its_upload(world):
    world.piece('a', at('2026-11-10T12:00'), 100)
    world.store.rows['jobs', 'a'][legacy_period.FIELD] = '2026-10'
    world.put('intakes', 'job-u1', {'usage_period': '2026-12'})
    world.used['2026-10'] = 201
    assert world.drain() == [] and world.refusal() == 'free_minutes'


def test_an_unreadable_record_refuses_and_the_next_attempt_works(world, monkeypatch):
    world.piece('a', DEC, 1)
    with monkeypatch.context() as patch:
        patch.setattr(free_ready, 'read_month', Mock(side_effect=RuntimeError))
        assert world.drain() == [] and world.refusal() == 'unavailable'
    assert world.drain() == ['a']


def test_the_release_list_and_pace_still_decide(world):
    for name in ('a', 'b'):
        world.piece(name, DEC, 1)
    world.open()
    for fields, reason in (({'owner_keys': []}, 'allowlist'), ({'owner_keys': [KEY], 'rate_per_hour': 1}, None)):
        world.store.rows['backlog_release', 'gate'].update(fields)
        entry = world.attempt()
        assert entry['segment_id'] == 'a' if reason is None else entry is None and world.refusal() == reason
    assert world.attempt() is None and world.refusal() == 'rate'


def test_the_checks_of_the_release_still_decide(world):
    for index, name in enumerate(('a', 'b')):
        world.piece(name, DEC + index * 3600, 1, upload=name)
    world.facts.cut['a'] = 'deletion'
    assert world.drain() == ['b'] and world.passed() == ['deletion']
    world.piece('c', DEC + 7200, 1)
    world.facts.on_legal_hold = True
    assert world.drain() == [] and world.refusal() == 'hold'
