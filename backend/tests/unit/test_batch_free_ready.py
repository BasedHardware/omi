"""Cohort free-ready-text: finished text of a free owner is released whole and inside the month's plan minutes."""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from config import rollout_cohorts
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
            'sync_content_ledger_ref',
            lambda _, uid, content: Mock(
                get=lambda: Mock(to_dict=lambda: self.ledgers.get(content)),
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
        """Commit until nothing more goes; the names in order."""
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
    monkeypatch.setattr(
        rollout_cohorts,
        '_membership_resolver',
        lambda uid, name, **_: (uid, name) == (OWNER, rollout_cohorts.FREE_READY_TEXT_COHORT),
    )
    yield World(monkeypatch)
    gate.paid_owner.cache_clear()
    free_ready._refused.clear()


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
    world.ledgers['u1'] = {'status': 'partial', 'usage_committed_at': datetime.fromtimestamp(NOW + 5, timezone.utc)}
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
    for name in ('done', 'dead'):
        world.store.rows['jobs', name]['merge_pending'] = False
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


def test_the_release_list_and_pace_still_decide(world):
    world.piece('a', DEC, 1)
    world.open()
    world.store.rows['backlog_release', 'gate'].update(schema_version=2, mode='allowlist_only', owner_keys=[])
    assert OrderedMerge(world.store, catch_up_depth=0).commit_next(OWNER, world.now) is None
    assert world.refusal() == 'allowlist'
