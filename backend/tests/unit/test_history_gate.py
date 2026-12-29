"""The free-history decision: who it reaches, what it blanks, and that every doubt shows the notes."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import free_history as free_history_db
from database import users as users_db
from utils import omi_flags, product_telemetry
from utils.conversations import history_gate
from utils.conversations.render import redact_conversation_for_list

NOW = datetime.now(timezone.utc)
OLD, RECENT = NOW - timedelta(days=31), NOW - timedelta(days=29)
CASES = json.loads((Path(__file__).parents[1] / 'fixtures' / 'history_gate_cases.json').read_text())
RULE = '{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01","min_version":{"ios":"1.0.700"}}'
READY = [('ios', '1.0.700+1')]
FIXTURE_NOW = datetime.fromisoformat(CASES['now'].replace('Z', '+00:00'))


def stored(value):
    """Fixture JSON as Firestore returns it."""
    if isinstance(value, dict):
        if '$t' in value:
            return datetime.fromisoformat(value['$t'].replace('Z', '+00:00'))
        return {key: stored(item) for key, item in value.items()}
    return value


def note(**fields):
    return {
        'id': 'note',
        'created_at': OLD,
        'started_at': OLD,
        'finished_at': OLD + timedelta(minutes=5),
        'status': 'completed',
        'source': 'omi',
        'structured': {
            'title': 'Secret title',
            'overview': 'Secret overview',
            'emoji': '🧠',
            'category': 'work',
            'action_items': [{'description': 'Secret task'}],
            'events': [{'title': 'Secret event'}],
        },
        'transcript_segments': [{'text': 'Secret words', 'start': 0, 'end': 1}],
        'apps_results': [{'content': 'Secret app'}],
        'geolocation': {'address': 'Secret street'},
        'external_data': {'note': 'Secret data'},
        **fields,
    }


@pytest.fixture
def account(monkeypatch):
    """The stored flag rule and user document, behind the two real reads. Returns the document reader."""
    reader = MagicMock()

    def set_up(
        user, *, payload=RULE, rollout=100.0, active=True, rule=True, age=1.0, told=OLD, starts=OLD, devices=READY
    ):
        user = None if user is None else {'free_history_notice_at': told, 'free_history_starts_at': starts, **user}
        rules = {}
        if rule:
            rules[history_gate.FLAG_KEY] = omi_flags.FlagRule(
                key=history_gate.FLAG_KEY, active=active, rollout_percentage=rollout, payload=payload
            )
        monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(rules=rules))
        monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: age)
        reader.get.return_value = SimpleNamespace(
            exists=user is not None,
            to_dict=lambda: deepcopy(user) or {},
            reference=SimpleNamespace(path='users/u'),
            id='u',
        )
        client = MagicMock()
        client.collection.return_value.document.return_value = reader
        monkeypatch.setattr(users_db, 'db', client)
        monkeypatch.setattr(free_history_db, 'get_app_versions', MagicMock(return_value=devices))
        reader.get.reset_mock()
        return reader

    return set_up


@pytest.mark.parametrize('case', CASES['payloads'], ids=lambda case: case['payload'] or 'empty')
def test_shared_payload_cases(case):
    assert (history_gate.parse_settings(case['payload']) is not None) is case['valid']


@pytest.mark.parametrize('case', CASES['conversations'], ids=lambda case: case['name'])
def test_shared_conversation_cases(case, account):
    account({'subscription': {'plan': 'basic'}})
    gate = history_gate.HistoryGate('u')
    gate.now = FIXTURE_NOW
    assert gate.hides(stored(case['conversation'])) is case['old']


@pytest.mark.parametrize('audience', history_gate.AUDIENCES)
@pytest.mark.parametrize('case', CASES['users'], ids=lambda case: case['name'])
def test_shared_account_cases(case, audience, account, monkeypatch):
    user = case['user'] if case['user'] is None else {**CASES['reached'], **case['user']}
    account(stored(user), payload=json.dumps({**json.loads(RULE), 'audience': audience}))
    fixture_clock(monkeypatch)
    gate = history_gate.HistoryGate('u')
    gate.now = FIXTURE_NOW
    assert gate.hides({'created_at': FIXTURE_NOW - timedelta(days=31), 'status': 'completed'}) is case[audience]


def fixture_clock(monkeypatch):
    class AnyDatetime(type):
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class Clock(datetime, metaclass=AnyDatetime):
        @classmethod
        def now(cls, tz=None):
            return FIXTURE_NOW

    monkeypatch.setattr(users_db, 'datetime', Clock)


@contextmanager
def asked_by(platform, version):
    with product_telemetry.product_telemetry_context(headers={'x-app-platform': platform, 'x-app-version': version}):
        yield


@pytest.mark.parametrize('case', CASES['clients'], ids=lambda case: case['name'])
def test_shared_client_cases(case, account, monkeypatch):
    devices = [(row['platform'], row.get('app_version')) for row in case.get('devices', CASES['devices'])]
    account(stored({**CASES['reached'], **case['user']}), payload=CASES['rule'], devices=devices)
    fixture_clock(monkeypatch)
    with asked_by(**case['client']):
        gate = history_gate.HistoryGate('u')
        gate.now = FIXTURE_NOW
        assert gate.hides({'created_at': FIXTURE_NOW - timedelta(days=31), 'status': 'completed'}) is case['hidden']


def test_an_app_too_old_costs_no_account_read_and_a_new_one_no_device_read(account):
    reader = account({'subscription': {'plan': 'basic'}})
    with asked_by('ios', '1.0.699+9'):
        assert not history_gate.hides('u', note())
    reader.get.assert_not_called()
    with asked_by('ios', '1.0.700+1'):
        assert history_gate.hides('u', note())
    free_history_db.get_app_versions.assert_not_called()


def test_an_unreadable_device_list_shows_the_notes(account, monkeypatch):
    account({'subscription': {'plan': 'basic'}})
    monkeypatch.setattr(free_history_db, 'get_app_versions', MagicMock(side_effect=RuntimeError('down')))
    assert not history_gate.hides('u', note())


def test_nothing_is_hidden_until_seven_days_after_the_notice(account):
    account({'subscription': {'plan': 'basic'}}, told=None)
    assert not history_gate.hides('u', note())
    account({'subscription': {'plan': 'basic'}}, told=NOW - timedelta(days=6, hours=23))
    assert not history_gate.hides('u', note())
    account({'subscription': {'plan': 'basic'}}, told=NOW - timedelta(days=7))
    assert history_gate.hides('u', note())


def test_nothing_is_hidden_before_any_date_the_account_was_shown(account):
    free = {'subscription': {'plan': 'basic'}}
    account(free, starts=NOW + timedelta(hours=1))
    assert not history_gate.hides('u', note())
    account(free, starts=None)
    assert not history_gate.hides('u', note())
    later = (NOW + timedelta(days=2)).date().isoformat()
    account(free, payload=RULE.replace('2026-12-01', later))
    assert not history_gate.hides('u', note()), 'the rule moved its date back: everybody waits'


def test_a_hidden_note_carries_no_content_and_leaves_the_stored_row_alone(account):
    account({'subscription': {'plan': 'basic'}})
    row = note(folder_id='f', starred=True)
    before = deepcopy(row)
    hidden = history_gate.apply('u', [row])[0]
    assert row == before
    assert 'Secret' not in json.dumps(hidden, default=str)
    assert hidden['is_locked'] is True and hidden['lock_reason'] == 'history'
    assert (hidden['id'], hidden['folder_id'], hidden['starred'], hidden['created_at']) == ('note', 'f', True, OLD)
    redact_conversation_for_list(hidden)
    assert hidden['structured']['title'] == '' and hidden['structured']['overview'] == ''


def test_a_quota_locked_note_keeps_its_own_lock(account):
    reader = account({'subscription': {'plan': 'basic'}})
    row = note(is_locked=True)
    assert history_gate.apply('u', [row]) == [row]
    reader.get.assert_not_called()


@pytest.mark.parametrize(
    'setup',
    [
        {'rule': False},
        {'active': False},
        {'rollout': 0.0},
        {'payload': None},
        {'payload': '{"days":30}'},
        {'payload': RULE.replace('hide', 'notice')},
        {'payload': '{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01"}'},
        {'age': 3600.0},
        {'age': float('inf')},
    ],
    ids=[
        'no rule',
        'inactive',
        'zero percent',
        'no payload',
        'half a payload',
        'notice stage',
        'no minimum version',
        'stale store',
        'store unreadable',
    ],
)
def test_no_clear_rule_shows_everything_without_an_account_read(setup, account):
    reader = account({'subscription': {'plan': 'basic'}}, **setup)
    row = note()
    assert history_gate.apply('u', [row])[0] is row
    gate = history_gate.HistoryGate('u')
    assert (gate.cutoff(), gate.floor(None), gate.floor_timestamp(None), gate.floor_timestamp(7)) == (
        None,
        None,
        None,
        7,
    )
    reader.get.assert_not_called()


def test_a_failing_flag_store_shows_the_notes(account, monkeypatch):
    account({'subscription': {'plan': 'basic'}})
    monkeypatch.setattr(omi_flags, 'snapshot', MagicMock(side_effect=RuntimeError('down')))
    row = note()
    assert history_gate.apply('u', [row])[0] is row


def test_a_failing_account_read_shows_the_notes(account):
    account({'subscription': {'plan': 'basic'}}).get.side_effect = RuntimeError('down')
    row = note()
    assert history_gate.apply('u', [row])[0] is row
    assert history_gate.HistoryGate('u').cutoff() is None


def test_a_reviewer_sees_everything(account, monkeypatch):
    account({'subscription': {'plan': 'basic'}})
    monkeypatch.setenv('MARKETPLACE_APP_REVIEWERS', 'someone, u')
    assert not history_gate.hides('u', note())


def test_the_control_arm_is_a_stable_tenth(account):
    account({'subscription': {'plan': 'basic'}}, rollout=90.0)
    uids = [f'account-{n}' for n in range(600)]
    hidden = [uid for uid in uids if history_gate.hides(uid, note())]
    assert 0.86 < len(hidden) / len(uids) < 0.94
    assert hidden == [uid for uid in uids if history_gate.hides(uid, note())]


def test_the_account_is_read_once_per_request_and_only_for_an_old_note(account):
    reader = account({'subscription': {'plan': 'basic'}})
    assert history_gate.apply('u', [note(created_at=RECENT)])[0]['structured']['title'] == 'Secret title'
    reader.get.assert_not_called()
    gate = history_gate.HistoryGate('u')
    assert all(row['is_locked'] for row in gate.rows([note(id=str(n)) for n in range(5)]))
    assert reader.get.call_count == 1


def test_upgrading_shows_the_notes_on_the_next_read(account):
    account({'subscription': {'plan': 'basic', 'stripe_subscription_id': 'sub_x'}})
    assert history_gate.hides('u', note())
    end = int((NOW + timedelta(days=30)).timestamp())
    account({'subscription': {'plan': 'unlimited', 'status': 'active', 'current_period_end': end}})
    assert not history_gate.hides('u', note())


def test_searches_start_at_the_cutoff(account):
    account({'subscription': {'plan': 'basic'}})
    gate = history_gate.HistoryGate('u')
    cutoff = gate.cutoff()
    assert abs(cutoff - (NOW - timedelta(days=30))) < timedelta(minutes=5)
    assert gate.floor(None) == cutoff == gate.floor(OLD) and gate.floor(RECENT) == RECENT
    assert gate.floor_timestamp(None) == int(cutoff.timestamp())
    assert gate.floor_timestamp(int(RECENT.timestamp())) == int(RECENT.timestamp())
    assert cutoff.date().isoformat() in history_gate.search_note(cutoff) and history_gate.search_note(None) == ''


def test_the_refusal_is_the_known_lock_plus_a_reason_header(account):
    account({'subscription': {'plan': 'basic'}})
    with pytest.raises(HTTPException) as refused:
        history_gate.require_readable('u', note())
    assert refused.value.status_code == 402
    assert refused.value.detail == 'A paid plan is required to access this conversation.'
    assert refused.value.headers == {'X-Omi-Lock-Reason': 'history'}
    history_gate.require_readable('u', note(created_at=RECENT))
    history_gate.require_readable('u', None)
