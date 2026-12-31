"""The notice that comes before the free plan hides older notes: who sees it, and that its date is stored once."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import free_history as free_history_db
from database import users as users_db
from models.users import Subscription
from scripts import free_history_notice as script
from utils import omi_flags
from utils.conversations import history_gate

UID = 'user-1'
TODAY = datetime.now(timezone.utc).date()
SOON = TODAY + timedelta(days=10)
STARTS = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)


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

    monkeypatch.setattr(omi_flags, 'snapshot', snapshot)
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: 1.0)
    monkeypatch.setattr(users_db, 'get_existing_user_subscription_and_fields', account)
    monkeypatch.setattr(free_history_db, 'get_app_versions', lambda _uid: [('ios', '1.0.700+1')])
    monkeypatch.setattr(free_history_db, 'has_note_before', lambda _uid, before: state.oldest < before)
    return state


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
