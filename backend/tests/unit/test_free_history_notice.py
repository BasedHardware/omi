"""The notice that comes before the free plan hides older notes: who sees it, and that its date is stored once."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import free_history as free_history_db
from database import users as users_db
from models.users import Subscription
from routers import announcements as announcements_router
from scripts import free_history_notice as script
from utils import maintenance_notice, omi_flags
from utils.conversations import history_gate
from utils.other import endpoints as auth_endpoints

UID = 'user-1'
TODAY = datetime.now(timezone.utc).date()
SOON = TODAY + timedelta(days=10)
STARTS = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)
DISMISS = '/v1/announcements/free-history-notice-v1/dismiss'


def rule(**changes):
    payload = {
        'days': 30,
        'audience': 'all_free',
        'stage': 'hide',
        'starts_on': SOON,
        'min_version': {'ios': '1.0.700'},
        **changes,
    }
    return json.dumps({key: value for key, value in payload.items() if value is not None}, default=str)


PENDING = '/v1/announcements/pending'
APP = {'app_version': '1.0.700+1', 'platform': 'ios', 'trigger': 'app_launch'}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(user={'subscription': {'plan': 'basic'}}, rollout=100.0, payload=rule())
    state.oldest = datetime.now(timezone.utc) - timedelta(days=90)

    def snapshot():
        stored = omi_flags.FlagRule(
            key=history_gate.FLAG_KEY, active=True, rollout_percentage=state.rollout, payload=state.payload
        )
        return omi_flags.Snapshot(rules={stored.key: stored} if state.payload else {})

    def account(_uid, fields, **_kwargs):
        if not state.user:
            return None, {}
        sub = state.user.get('subscription')
        return sub and Subscription(**sub), {name: state.user.get(name) for name in fields}

    def record(_uid, at, starts_at, *, channel):
        assert channel == 'app'
        state.user.update(free_history_notice_at=at, free_history_starts_at=starts_at)

    monkeypatch.setattr(omi_flags, 'snapshot', snapshot)
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: 1.0)
    monkeypatch.setattr(users_db, 'get_existing_user_subscription_and_fields', account)
    monkeypatch.setattr(maintenance_notice, 'notice_for_uid', lambda _uid: None)
    monkeypatch.setattr(announcements_router, 'get_pending_announcements', lambda *_a, **_k: [])
    monkeypatch.setattr(free_history_db, 'record_notice', record)
    monkeypatch.setattr(free_history_db, 'get_app_versions', lambda _uid: [('ios', '1.0.700+1')])
    monkeypatch.setattr(free_history_db, 'has_note_before', lambda _uid, before: state.oldest < before)
    app = FastAPI()
    app.include_router(announcements_router.router)
    app.dependency_overrides[auth_endpoints.get_current_user_uid] = lambda: UID
    state.client = TestClient(app)
    return state


def ids(world, **changes):
    answer = world.client.get(PENDING, params={**APP, **changes})
    assert answer.status_code == 200
    return [item['id'] for item in answer.json()]


def test_the_app_shows_the_notice_until_ok_and_the_rule_waits_for_the_date_it_named(world):
    item = world.client.get(PENDING, params=APP).json()[0]
    assert (item['id'], item['type'], item['content']['starts_on'], item['content']['days']) == (
        'free-history-notice-v1',
        'announcement',
        SOON.isoformat(),
        30,
    )
    text = item['content']['title'] + ' ' + item['content']['body']
    assert f'Starting {SOON:%B} {SOON.day},' in text and 'last 30 days' in text and '{' not in text and '—' not in text
    assert ids(world) == ['free-history-notice-v1'], 'seen without OK: it comes again'

    assert world.client.post(DISMISS, json={}).json()['success'] is True
    assert world.user['free_history_starts_at'] == history_gate.start_of(SOON)
    assert ids(world) == []
    for days, hidden in ((0, False), (9, False), (11, True)):
        gate = history_gate.HistoryGate(UID)
        gate.now += timedelta(days=days)
        assert gate.hides({'created_at': gate.now - timedelta(days=90)}) is hidden, days


def test_somebody_told_late_reads_and_gets_a_later_date(world):
    world.payload = rule(starts_on=TODAY + timedelta(days=2))
    later = (datetime.now(timezone.utc) + timedelta(days=8)).date()
    assert world.client.get(PENDING, params=APP).json()[0]['content']['starts_on'] == later.isoformat()
    world.client.post(DISMISS, json={})
    assert world.user['free_history_starts_at'] == history_gate.start_of(later)
    assert history_gate.start_of(later) >= datetime.now(timezone.utc) + timedelta(days=7)


def test_an_account_is_told_only_when_a_note_would_be_hidden_on_that_date(world):
    """A new account hears nothing until its first note is about to turn 30 days old, then at least 7 days before."""
    for age, told in ((0, False), (19, False), (22, True)):
        world.oldest = datetime.now(timezone.utc) - timedelta(days=age)
        assert bool(ids(world)) is told, age
    world.payload = rule(starts_on=TODAY - timedelta(days=60))
    world.oldest = datetime.now(timezone.utc) - timedelta(days=24)
    starts = datetime.fromisoformat(world.client.get(PENDING, params=APP).json()[0]['content']['starts_on'])
    assert starts.date() >= TODAY + timedelta(days=8)


def test_without_a_rule_ok_stores_nothing(world):
    world.payload = None
    assert world.client.post(DISMISS, json={}).json()['success'] is False
    assert 'free_history_notice_at' not in world.user


@pytest.mark.parametrize(
    'state, asked',
    [
        ({'payload': None}, {}),
        ({'payload': rule(min_version=None)}, {}),
        ({'payload': rule(stage=None)}, {}),
        ({'payload': rule(starts_on=None)}, {}),
        ({'rollout': 0.0}, {}),
        ({'user': {'subscription': {'plan': 'unlimited', 'status': 'active'}}}, {}),
        ({'user': {}}, {}),
        ({'payload': rule(audience='lapsed_pro')}, {}),
        ({}, {'app_version': '1.0.699+9'}),
        ({}, {'platform': 'android'}),
    ],
    ids=[
        'no rule',
        'no minimum',
        'no stage',
        'no date',
        'control',
        'paid',
        'unknown account',
        'never paid',
        'older app',
        'other platform',
    ],
)
def test_nobody_else_sees_the_notice(state, asked, world):
    vars(world).update(state)
    assert ids(world, **asked) == []


def test_a_failing_plan_read_never_breaks_the_announcements(world, monkeypatch):
    monkeypatch.setattr(users_db, 'get_existing_user_subscription_and_fields', MagicMock(side_effect=RuntimeError))
    assert ids(world) == []


@pytest.fixture
def user_doc(monkeypatch):
    monkeypatch.setattr(free_history_db, 'transactional', lambda fn: fn)

    def set_up(stored):
        client = MagicMock()
        ref = client.collection.return_value.document.return_value
        ref.get.return_value = SimpleNamespace(exists=stored is not None, to_dict=lambda: stored)
        return client, client.transaction.return_value

    return set_up


def test_the_first_date_stays(user_doc):
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    client, transaction = user_doc({})
    assert free_history_db.record_notice(UID, at, STARTS, channel='app', firestore_client=client)
    assert transaction.update.call_args.args[1] == {
        'free_history_notice_at': at,
        'free_history_starts_at': STARTS,
        'free_history_notice_channel': 'app',
    }
    for stored in ({'free_history_notice_at': at}, None):
        client, transaction = user_doc(stored)
        assert not free_history_db.record_notice(UID, at, STARTS, channel='app', firestore_client=client)
        transaction.update.assert_not_called()


def test_the_email_goes_by_the_same_rule_as_the_app(world, monkeypatch, capsys):
    accounts = ''.join(f'uid-{n}\n' for n in range(200))

    def run():
        monkeypatch.setattr('sys.stdin', accounts.splitlines(keepends=True))
        assert script.main(['select']) == 0
        out, err = capsys.readouterr()
        assert 'uid-' not in err
        return out.split()

    assert len(run()) == 200
    world.rollout = 90.0
    chosen = run()
    assert 160 < len(chosen) < 195
    stored = omi_flags.snapshot().rules[history_gate.FLAG_KEY]
    assert all(omi_flags.evaluate(stored, uid).enabled for uid in chosen), 'nobody from the control tenth'
    world.payload = rule(starts_on=TODAY + timedelta(days=5))
    assert run() == [], 'the email names the rule date, so a date that is too near selects nobody'
    world.payload, world.oldest = rule(), datetime.now(timezone.utc)
    assert run() == [], 'no note that would be hidden'
    world.payload = None
    assert run() == []


def test_the_email_script_stores_dates_only_when_told_to_and_prints_no_ids(monkeypatch, capsys):
    write = MagicMock(side_effect=[True, False])
    monkeypatch.setattr(free_history_db, 'record_notice', write)
    monkeypatch.setattr('sys.stdin', ['uid-a\n', 'uid-a\n', '\n', 'uid-b\n'])
    dates = ['record', '--sent-at', '2026-12-20T10:00:00Z', '--starts-on', '2027-01-20']
    assert script.main(dates) == 0
    write.assert_not_called()
    assert script.main([*dates, '--apply']) == 0
    assert write.call_count == 2 and write.call_args.args[2] == STARTS
    assert write.call_args.kwargs == {'channel': 'email'}
    assert 'uid-' not in ''.join(capsys.readouterr())
    for sent, starts in (
        ('2026-12-20T10:00:00', '2027-01-20'),
        ('2999-01-01T00:00:00Z', '2999-02-01'),
        ('2026-12-20T10:00:00Z', '2026-12-26'),
        ('2026-12-20T10:00:00Z', 'soon'),
    ):
        with pytest.raises(SystemExit):
            script.main(['record', '--sent-at', sent, '--starts-on', starts, '--apply'])


def test_only_a_note_its_owner_sees_today_counts_as_an_old_note():
    client = MagicMock()
    query = client.collection.return_value.document.return_value.collection.return_value.where.return_value
    stream = query.order_by.return_value.select.return_value.limit.return_value.stream

    def asked(*rows):
        stream.return_value = [SimpleNamespace(to_dict=lambda row=row: row) for row in rows]
        return free_history_db.has_note_before(UID, STARTS, firestore_client=client)

    unseen = (
        {'discarded': True},
        {'deleted': True},
        {'is_locked': True},
        {'sync_merged_into': 'x'},
        {'recording': True},
    )
    assert not asked() and not asked(*unseen, {'status': 'in_progress'})
    assert asked(*unseen, {'status': 'completed', 'discarded': False})


def test_app_versions_come_from_the_device_records():
    client = MagicMock()
    devices = client.collection.return_value.document.return_value.collection.return_value
    rows = [{'platform': 'ios', 'app_version': '1.0.700+1'}, {'platform': 'web'}, None]
    devices.select.return_value.limit.return_value.stream.return_value = [
        SimpleNamespace(to_dict=lambda row=row: row) for row in rows
    ]
    assert free_history_db.get_app_versions(UID, firestore_client=client) == [
        ('ios', '1.0.700+1'),
        ('web', None),
        (None, None),
    ]
