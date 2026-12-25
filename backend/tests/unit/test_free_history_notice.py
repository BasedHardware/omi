"""The notice that comes before the free plan hides older notes: who sees it, and that its date is stored once."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import users as users_db
from models.users import Subscription
from routers import announcements as announcements_router
from scripts import record_free_history_notice as script
from utils import free_history_notice, maintenance_notice, omi_flags
from utils.conversations import history_gate
from utils.other import endpoints as auth_endpoints

UID = 'user-1'
RULE = '{"days":30,"audience":"all_free","min_version":{"ios":"1.0.700"}}'
PENDING = '/v1/announcements/pending'
APP = {'app_version': '1.0.700+1', 'platform': 'ios', 'trigger': 'app_launch'}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(user={'subscription': {'plan': 'basic'}}, rollout=100.0, payload=RULE, dismissed=[])

    def snapshot():
        rule = omi_flags.FlagRule(
            key=history_gate.FLAG_KEY, active=True, rollout_percentage=state.rollout, payload=state.payload
        )
        return omi_flags.Snapshot(rules={rule.key: rule} if state.payload else {})

    def account(_uid, fields, **_kwargs):
        if not state.user:
            return None, {}
        sub = state.user.get('subscription')
        return sub and Subscription(**sub), {name: state.user.get(name) for name in fields}

    def record(_uid, at, *, channel):
        state.user.setdefault(users_db.FREE_HISTORY_NOTICE_FIELD, at)
        state.dismissed.append(channel)

    monkeypatch.setattr(omi_flags, 'snapshot', snapshot)
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: 1.0)
    monkeypatch.setattr(users_db, 'get_existing_user_subscription_and_fields', account)
    monkeypatch.setattr(maintenance_notice, 'notice_for_uid', lambda _uid: None)
    monkeypatch.setattr(announcements_router, 'get_pending_announcements', lambda *_a, **_k: [])
    monkeypatch.setattr(announcements_router, 'record_free_history_notice', record)
    monkeypatch.setattr(
        announcements_router, 'dismiss_announcement', lambda _uid, cid, _cta: state.dismissed.append(cid) or True
    )
    app = FastAPI()
    app.include_router(announcements_router.router)
    app.dependency_overrides[auth_endpoints.get_current_user_uid] = lambda: UID
    state.client = TestClient(app)
    return state


def ids(world, **changes):
    answer = world.client.get(PENDING, params={**APP, **changes})
    assert answer.status_code == 200
    return [item['id'] for item in answer.json()]


def test_the_app_shows_the_notice_until_it_is_closed_and_the_rule_waits_for_that(world):
    item = world.client.get(PENDING, params=APP).json()[0]
    assert (item['id'], item['type'], item['display']['dismissible']) == (
        'free-history-notice-v1',
        'announcement',
        True,
    )
    text = item['content']['title'] + ' ' + item['content']['body']
    starts = datetime.now(timezone.utc) + timedelta(days=8)
    assert f'{starts:%B} {starts.day}' in text and 'last 30 days' in text and '{' not in text and '—' not in text
    assert ids(world) == ['free-history-notice-v1'], 'seen but not closed: it comes again'

    assert world.client.post('/v1/announcements/free-history-notice-v1/dismiss', json={}).json()['success'] is True
    assert world.dismissed == ['app', 'free-history-notice-v1'], 'the date is stored before the dismissal'
    assert ids(world) == []
    gate = history_gate.HistoryGate(UID)
    old = {'created_at': gate.now - timedelta(days=90)}
    assert not gate.hides(old)


@pytest.mark.parametrize(
    'state, asked',
    [
        ({'payload': None}, {}),
        ({'payload': '{"days":30,"audience":"all_free"}'}, {}),
        ({'rollout': 0.0}, {}),
        ({'user': {'subscription': {'plan': 'unlimited', 'status': 'active'}}}, {}),
        ({'user': {}}, {}),
        ({'payload': RULE.replace('all_free', 'lapsed_pro')}, {}),
        ({}, {'app_version': '1.0.699+9'}),
        ({}, {'platform': 'android'}),
    ],
    ids=['no rule', 'no minimum', 'control', 'paid', 'unknown account', 'never paid', 'older app', 'other platform'],
)
def test_nobody_else_sees_the_notice(state, asked, world):
    vars(world).update(state)
    assert ids(world, **asked) == []


def test_a_failing_plan_read_never_breaks_the_announcements(world, monkeypatch):
    monkeypatch.setattr(users_db, 'get_existing_user_subscription_and_fields', MagicMock(side_effect=RuntimeError))
    assert ids(world) == []


@pytest.fixture
def user_doc(monkeypatch):
    monkeypatch.setattr(users_db, 'transactional', lambda fn: fn)

    def set_up(stored):
        client = MagicMock()
        ref = client.collection.return_value.document.return_value
        ref.get.return_value = SimpleNamespace(exists=stored is not None, to_dict=lambda: stored)
        return client, client.transaction.return_value

    return set_up


def test_the_first_date_stays(user_doc):
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    client, transaction = user_doc({})
    assert users_db.record_free_history_notice(UID, at, channel='app', firestore_client=client)
    assert transaction.update.call_args.args[1] == {
        'free_history_notice_at': at,
        'free_history_notice_channel': 'app',
    }
    for stored in ({'free_history_notice_at': at}, None):
        client, transaction = user_doc(stored)
        assert not users_db.record_free_history_notice(UID, at, channel='app', firestore_client=client)
        transaction.update.assert_not_called()


def test_the_email_script_stores_dates_only_when_told_to_and_prints_no_ids(monkeypatch, capsys):
    write = MagicMock(side_effect=[True, False])
    monkeypatch.setattr(users_db, 'record_free_history_notice', write)
    monkeypatch.setattr('sys.stdin', ['uid-a\n', 'uid-a\n', '\n', 'uid-b\n'])
    assert script.main(['--sent-at', '2026-12-20T10:00:00Z']) == 0
    write.assert_not_called()
    assert script.main(['--sent-at', '2026-12-20T10:00:00Z', '--apply']) == 0
    assert write.call_count == 2 and write.call_args.kwargs == {'channel': 'email'}
    assert 'uid-' not in capsys.readouterr().out
    for wrong in ('2026-12-20T10:00:00', '2999-01-01T00:00:00Z'):
        with pytest.raises(SystemExit):
            script.main(['--sent-at', wrong, '--apply'])


def test_app_versions_come_from_the_device_records():
    client = MagicMock()
    devices = client.collection.return_value.document.return_value.collection.return_value
    rows = [{'platform': 'ios', 'app_version': '1.0.700+1'}, {'platform': 'web'}, None]
    devices.select.return_value.limit.return_value.stream.return_value = [
        SimpleNamespace(to_dict=lambda row=row: row) for row in rows
    ]
    assert users_db.get_app_versions(UID, firestore_client=client) == [
        ('ios', '1.0.700+1'),
        ('web', None),
        (None, None),
    ]
