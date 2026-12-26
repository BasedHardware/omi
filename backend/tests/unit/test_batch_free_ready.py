"""Cohort free-ready-text: finished text of a free owner is released whole and inside the month's plan minutes."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from cachetools import TTLCache

from config import rollout_cohorts
from database import batch_pipeline_legacy_period as legacy_period
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import backlog_release as gate
from utils.batch_pipeline import free_ready
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import owner_key

OWNER = 'synthetic'
MINUTE = 60.0


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


NOW = at('2026-12-20T12:00')
DEC = at('2026-12-10T12:00')
PARKED = {'state': 'allowance_held', 'merge_pending': False}
SETTLED = {'state': 'quarantined', 'merge_pending': False, 'recovery_state': 'failed_held'}


class World:
    """A free owner with pieces waiting behind the paid-only release."""

    def __init__(self, monkeypatch):
        self.store, self.now = MemoryStore(), NOW
        self.user = {'subscription': {'plan': 'basic'}, 'private_cloud_sync_enabled': True}
        self.used, self.ledgers, self.reads = {}, {}, Mock()
        client = Mock()
        client.collection.return_value.document.return_value.get.side_effect = lambda **_: Mock(
            to_dict=lambda: deepcopy(self.user)
        )
        monkeypatch.setattr(gate, 'get_data_plane_firestore_client', lambda: client)
        monkeypatch.setattr(free_ready, 'get_data_plane_firestore_client', lambda: client)
        monkeypatch.setattr(free_ready, 'read_month', self._month)
        monkeypatch.setattr(
            free_ready,
            'sync_content_document',
            lambda _, uid, content: Mock(
                get=lambda: Mock(to_dict=lambda: self.ledgers.get(content, {'status': 'partial'})),
            ),
        )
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

    def piece(self, name, capture, minutes, *, upload='u1', siblings=None, state='result_ready', **extra):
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
            stt_route={'stt_route': 'provider'},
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
        while entry := OrderedMerge(self.store, catch_up_depth=0).commit_next(OWNER, self.now):
            names.append(entry['segment_id'])
        return names

    def refusal(self):
        return self.refused.labels.call_args.args[0]

    def later(self, monkeypatch, seconds=free_ready.REFUSED_SECONDS + 1):
        self.now += seconds
        free_ready._refused.clear()


@pytest.fixture
def world(monkeypatch):
    gate.paid_owner.cache_clear()
    free_ready._refused.clear()
    free_ready._retry.clear()
    monkeypatch.setattr(
        rollout_cohorts,
        '_membership_resolver',
        lambda uid, name, **_: (uid, name) == (OWNER, rollout_cohorts.FREE_READY_TEXT_COHORT),
    )
    yield World(monkeypatch)
    gate.paid_owner.cache_clear()
    free_ready._refused.clear()
    free_ready._retry.clear()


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
    assert grant['uploads'] == ['u1'] and grant['from'][1] == 'a' and grant['through'][1] == 'b'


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


def test_the_next_recording_waits_for_the_charge_of_the_last(world, monkeypatch):
    world.piece('a', DEC, 100)
    world.piece('b', DEC + 5 * 3600, 150, upload='u2')
    world.used['2026-12'] = 60
    assert world.drain() == ['a']
    # The charge is not there yet: both would fit the 240 minutes the counter still shows.
    assert world.drain() == [] and world.refusal() == 'free_uncharged'
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_at': datetime.fromtimestamp(NOW - 1, timezone.utc)}
    assert world.drain() == [], 'a charge from before the grant does not include it'
    world.ledgers['u1'] = {'status': 'completed'}
    world.used['2026-12'] = 160
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.later(monkeypatch)
    world.used['2026-12'] = 150
    assert world.drain() == ['b']


def test_a_later_partial_charge_also_ends_the_wait(world):
    world.piece('a', DEC, 10)
    world.piece('b', DEC + 5 * 3600, 10, upload='u2')
    assert world.drain() == ['a']
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_at': datetime.fromtimestamp(NOW + 3600, timezone.utc)}
    assert world.drain() == ['b']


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


@pytest.mark.parametrize('back', [PARKED, {**SETTLED, 'recovery_state': 'held'}])
def test_a_piece_that_can_still_come_back_holds_its_upload(world, back):
    """It is not pending, and it would later appear past the limit because the grant covers it."""
    names = ['a', 'q', 'b']
    world.piece('a', DEC, 100, siblings=names)
    world.piece('q', DEC + 100 * MINUTE, 150, siblings=names)
    world.piece('b', DEC + 250 * MINUTE, 100, siblings=names)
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


def test_a_published_piece_of_the_upload_that_is_not_charged_counts(world):
    world.piece('a', DEC, 100, siblings=['a', 'done', 'dead'])
    world.piece('done', DEC - 5 * 3600, 150, siblings=['a', 'done', 'dead'])
    world.piece('dead', DEC - 9 * 3600, 150, siblings=['a', 'done', 'dead'])
    world.store.rows['jobs', 'done']['merge_pending'] = False
    world.store.rows['jobs', 'dead'].update(SETTLED)
    world.put('results', 'done', {'projection_state': 'ready'})
    world.used['2026-12'] = 51
    assert world.drain() == [] and world.refusal() == 'free_minutes'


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
    assert OrderedMerge(world.store, catch_up_depth=0).commit_next(OWNER, world.now)['segment_id'] == 'a'
    # Both before and inside the recording. A ready one is held too: it has no grant and the last is not charged.
    world.piece('early', DEC - 3600, 10, upload='u0', state=state)
    world.piece('inside', DEC + 5 * MINUTE, 1, upload='u3', state=state)
    assert world.drain() == ['b']
    assert world.drain() == []
    world.ledgers['u1'] = {'status': 'completed'}
    assert world.drain() == (['early'] if state == 'result_ready' else [])


def test_a_begun_recording_the_release_refuses_gives_way_to_what_is_in_front(world):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=['a', 'b'])
    world.open()
    merge = OrderedMerge(world.store, catch_up_depth=0)
    assert merge.commit_next(OWNER, world.now)['segment_id'] == 'a'
    world.piece('early', DEC - 3600, 10, upload='u0', state='provider_pending')
    key = owner_key(OWNER)

    def head():
        return world.store.run(lambda tx: free_ready.first_pending(tx, tx.get('owners', key), key, lambda _: True))

    assert head()['segment_id'] == 'b'
    world.store.rows['backlog_release', 'gate'].update(schema_version=2, mode='allowlist_only', owner_keys=[])
    assert merge.commit_next(OWNER, world.now) is None and world.refusal() == 'allowlist'
    assert head()['segment_id'] == 'early'
    assert world.drain() == ['b']


@pytest.mark.parametrize('stop', ['list', 'budget', 'projection'])
def test_a_begun_recording_goes_on_a_minute_after_one_refusal(world, monkeypatch, stop):
    """What is in front is refused at every visit meanwhile, which must not give it another minute."""
    clock = [0.0]
    monkeypatch.setattr(free_ready, '_retry', TTLCache(10_000, free_ready.RETRY_SECONDS, timer=lambda: clock[0]))
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=['a', 'b'])
    world.open()
    merge = OrderedMerge(world.store, catch_up_depth=0)
    assert merge.commit_next(OWNER, world.now)['segment_id'] == 'a'
    world.piece('early', DEC - 3600, 10, upload='u0')
    if stop == 'list':
        world.store.rows['backlog_release', 'gate'].update(schema_version=2, mode='allowlist_only', owner_keys=[])
    elif stop == 'budget':
        world.open()
        world.store.rows['backlog_release', 'gate'].update(rate_per_hour=1, tokens_used=1)
    else:
        world.store.rows['owners', owner_key(OWNER)]['projection_watermark'] = 7
    assert merge.commit_next(OWNER, world.now) is None
    assert world.refusal() == {'list': 'allowlist', 'budget': 'rate', 'projection': 'projection'}[stop]
    world.open()
    world.store.rows['owners', owner_key(OWNER)].pop('projection_watermark', None)
    went = []
    for _ in range(4):  # The pump comes back every 20 seconds.
        entry = merge.commit_next(OWNER, world.now)
        went.append(entry and entry['segment_id'])
        clock[0] += 20
    assert went == [None, None, None, 'b'] and world.refusal() == 'free_uncharged'


def test_a_begun_recording_is_finished_after_the_cohort_or_the_minutes_end(world, monkeypatch):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=['a', 'b'])
    world.piece('next', DEC + 5 * 3600, 1, upload='u2')
    world.open()
    assert OrderedMerge(world.store, catch_up_depth=0).commit_next(OWNER, world.now)['segment_id'] == 'a'
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda *_, **__: False)
    world.used['2026-12'] = 300
    assert world.drain() == ['b']
    world.ledgers['u1'] = {'status': 'completed'}
    assert world.drain() == [] and world.refusal() == 'unpaid'


@pytest.mark.parametrize(
    'ledger',
    [
        {},  # The record of an upload expires after 45 days.
        {'status': 'partial', 'result': {'reason_code': 'source_deleted'}},
    ],
)
def test_an_upload_that_is_never_charged_does_not_hold_the_next_recording(world, ledger):
    world.piece('a', DEC, 10)
    world.piece('b', DEC + 5 * 3600, 10, upload='u2')
    world.ledgers['u1'] = ledger
    assert world.drain() == ['a', 'b']


def test_the_wait_for_a_charge_ends_a_day_after_the_last_piece(world, monkeypatch):
    world.piece('a', DEC, 10, siblings=['a', 'b'])
    world.piece('b', DEC + 11 * MINUTE, 10, siblings=['a', 'b'])
    world.piece('c', DEC + 5 * 3600, 10, upload='u2')
    world.open()
    assert OrderedMerge(world.store, catch_up_depth=0).commit_next(OWNER, world.now)['segment_id'] == 'a'
    world.later(monkeypatch, free_ready.SETTLED_SECONDS - 60)
    assert world.drain() == ['b'] and world.refusal() == 'free_uncharged'
    world.later(monkeypatch, free_ready.SETTLED_SECONDS - 60)
    assert world.drain() == []
    world.later(monkeypatch, 61)
    assert world.drain() == ['c']


@pytest.mark.parametrize(('used', 'released'), [(200, ['a']), (201, [])])
def test_what_an_upload_was_charged_before_is_not_counted_again(world, used, released):
    world.piece('a', DEC, 100, siblings=['a', 'done'])
    world.piece('done', DEC - 5 * 3600, 50, siblings=['a', 'done'])
    world.store.rows['jobs', 'done']['merge_pending'] = False
    world.put('results', 'done', {'projection_state': 'ready'})
    # More than the published piece is long: only its own length is taken off.
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_seconds': 90 * MINUTE}
    world.used['2026-12'] = used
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
