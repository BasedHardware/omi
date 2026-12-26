"""A stored pairing date that is later than the account's first Omi recording, and a second Omi."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
from types import SimpleNamespace

from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
import pytest

from database import device_pairing_state, first_omi_use
from models.pre_pairing_quarantine import FIRST_USE_CHECKED_FIELD, FIRST_USE_FIELD, PairingDates, anchor_for
from routers import users
from services.users import data_export
from tests.unit.test_pre_pairing_untrusted_quarantine import _FakeTx
from utils.conversations import pairing_state
from utils.conversations.media_disclosure import PAIRING_FIELDS, pairing_allows
from utils.conversations.pre_pairing_quarantine import resolve_pairing_anchor, should_quarantine_derived

UID = 'owner-synth'
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
CASES = json.loads(
    (
        Path(__file__).resolve().parents[3]
        / 'backend-go/internal/adapters/conversationviews/readmodel/disclosure/testdata/pairing_dates.json'
    ).read_text()
)


class _Rows:
    """One owner's conversations with the order, limit and field mask applied as Firestore does."""

    def __init__(self, db):
        self.db, self.rows, self.fields = db, db.rows, None

    def order_by(self, field):
        self.rows = sorted(self.rows, key=lambda row: row[field])
        return self

    def select(self, fields):
        self.fields = fields
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    def stream(self, timeout=None, retry=None):
        assert timeout and retry is not None
        self.db.queries += 1
        if self.db.error:
            raise self.db.error
        return [SimpleNamespace(to_dict=lambda r=r: {k: r[k] for k in self.fields if k in r}) for r in self.rows]


class _User:
    id = UID

    def __init__(self, db):
        self.db = db

    def get(self, transaction=None, field_paths=None, timeout=None, retry=None):
        if self.db.user is None:
            return SimpleNamespace(exists=False, to_dict=lambda: None)
        data = {k: v for k, v in self.db.user.items() if field_paths is None or k in field_paths}
        return SimpleNamespace(exists=True, to_dict=lambda: data)

    def update(self, fields):
        self.db.user.update(fields)

    def collection(self, name):
        assert name == 'conversations'
        return _Rows(self.db)


class _Db:
    def __init__(self, rows=(), user=None, error=None):
        self.rows, self.error, self.queries = list(rows), error, 0
        self.user = {'first_device_paired_at': NOW} if user is None else user

    def collection(self, name):
        assert name == 'users'
        return SimpleNamespace(document=lambda uid: _User(self))

    def transaction(self, **_):
        return _FakeTx()


class _Redis:
    """SET NX with an expiry that only ``hour_later`` reaches."""

    def __init__(self):
        self.keys = {}

    def set(self, key, value, nx=False, ex=None):
        assert nx and ex == 3600
        if key in self.keys:
            return None
        self.keys[key] = value
        return True

    def hour_later(self):
        self.keys.clear()


@pytest.fixture(autouse=True)
def redis(monkeypatch):
    fake = _Redis()
    monkeypatch.setattr(first_omi_use.redis_db, 'r', fake)
    return fake


def _row(at, **change):
    return {'source': 'omi', 'created_at': at, 'started_at': at, 'arrival_at': at, 'clock': 'device', **change}


def _look(db):
    first_omi_use.remember_first_omi_use(UID, firestore_client=db)


def test_the_first_use_is_stored_with_the_time_of_the_look():
    db = _Db([_row(NOW - 30 * DAY), _row(NOW - 90 * DAY), _row(NOW + DAY)])
    before = datetime.now(timezone.utc)

    _look(db)

    assert db.user[FIRST_USE_FIELD] == NOW - 90 * DAY
    assert before <= db.user[FIRST_USE_CHECKED_FIELD] <= datetime.now(timezone.utc)
    # The free transcription window starts at the pairing date, so that one must not move.
    assert db.user['first_device_paired_at'] == NOW


def test_a_stored_first_use_is_never_looked_up_again(redis):
    db = _Db([_row(NOW - 90 * DAY)])
    _look(db)
    stored = dict(db.user)
    db.rows.append(_row(NOW - 120 * DAY))
    redis.hour_later()

    _look(db)

    assert db.queries == 1 and db.user == stored


@pytest.mark.parametrize('error', [None, ServiceUnavailable('synthetic'), DeadlineExceeded('synthetic')])
def test_a_look_without_an_answer_stores_nothing_and_may_run_again_an_hour_later(redis, error):
    db = _Db([_row(NOW - 90 * DAY)] if error else [], error=error)

    _look(db)
    _look(db)

    assert db.queries == 1 and db.user == {'first_device_paired_at': NOW}

    db.error, db.rows = None, [_row(NOW - 90 * DAY)]
    redis.hour_later()
    _look(db)

    assert db.queries == 2 and db.user[FIRST_USE_FIELD] == NOW - 90 * DAY


def test_no_look_without_the_hourly_claim(monkeypatch):
    def down(*_, **__):
        raise ConnectionError('synthetic')

    monkeypatch.setattr(first_omi_use.redis_db, 'r', SimpleNamespace(set=down))
    db = _Db([_row(NOW - 90 * DAY)])
    _look(db)
    assert db.queries == 0 and FIRST_USE_FIELD not in db.user


def test_a_deleted_account_is_not_written_again():
    db = _Db([_row(NOW - 90 * DAY)])
    db.user = None
    _look(db)
    assert db.user is None and db.queries == 0


@pytest.mark.parametrize(
    'change',
    [
        {'capture_time_trust': 'untrusted'},
        {'clock': 'estimated_device'},
        {'clock': 'imported'},
        {'source': 'desktop'},
        {'source': 'phone'},
        {'source': None},
        {'pre_pairing_quarantined': True},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
        # An Omi with an earlier owner: their recordings reach the new account long after they were made.
        {'arrival_at': NOW},
        {'arrival_at': None, 'created_at': NOW},
    ],
)
def test_only_the_accounts_own_recording_with_a_trusted_clock_is_a_first_use(redis, change):
    db = _Db([_row(NOW - 90 * DAY, **change)])
    _look(db)
    assert db.user == {'first_device_paired_at': NOW}

    db.rows.append(_row(NOW + DAY))
    redis.hour_later()
    _look(db)
    assert db.user[FIRST_USE_FIELD] == NOW + DAY


@pytest.mark.parametrize('mark_paired', [False, True])
def test_the_route_answers_without_waiting_for_the_look(monkeypatch, mark_paired):
    state = {'previously_paired': True, 'first_device_paired_at': NOW.isoformat()}
    monkeypatch.setattr(device_pairing_state, 'get_or_update_device_pairing_state', lambda *_, **__: state)
    started, release = threading.Event(), threading.Event()

    def slow(uid):
        started.set()
        release.wait(30)

    monkeypatch.setattr(first_omi_use, 'remember_first_omi_use', slow)
    body = users.DevicePairingStateRequest(device_key='AA:BB', mark_paired=mark_paired)
    try:
        assert asyncio.run(users.device_pairing_state(body, uid=UID)) == state
        assert started.wait(30)
    finally:
        release.set()


def test_the_route_does_not_look_while_no_pairing_is_stored(monkeypatch):
    state = {'previously_paired': False, 'first_device_paired_at': None}
    monkeypatch.setattr(device_pairing_state, 'get_or_update_device_pairing_state', lambda *_, **__: state)
    monkeypatch.setattr(pairing_state, 'submit_with_context', lambda *_: pytest.fail('looked'))
    asyncio.run(users.device_pairing_state(users.DevicePairingStateRequest(device_key='AA:BB'), uid=UID))


def test_both_dates_are_in_the_data_export(monkeypatch):
    """Account deletion erases the same record whole."""
    user = {FIRST_USE_FIELD: NOW - 90 * DAY, FIRST_USE_CHECKED_FIELD: NOW}
    monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: user)
    parts = data_export._iter_user_data_export_from_spool(UID, None)
    next(parts)
    profile = json.loads('{' + next(parts).rstrip().rstrip(',') + '}')['profile']
    assert {key: datetime.fromisoformat(value) for key, value in profile.items()} == user


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['name'])
def test_shared_cases(case):
    """The same cases hold the Go writer and the Go readers."""
    start = datetime.fromisoformat(case['started_at'])
    row = {
        'capture_time_trust': 'untrusted',
        'client_device_id': 'phone',
        'v3_derived': True,
        'started_at': start,
        'finished_at': start + timedelta(minutes=1),
        'arrival_at': case['arrival_at'],
    }
    db = _Db(user=case['user'])

    anchor = resolve_pairing_anchor(UID, recordings=[row], firestore_client=db)

    assert should_quarantine_derived(row, [row], anchor) is case['hidden']
    assert pairing_allows(UID, row, firestore_client=db) is not case['hidden']
    assert pairing_allows(UID, {**row, 'v3_derived': False}, firestore_client=db) is not case['hidden']


def test_a_card_follows_its_strictest_recording():
    dates = PairingDates((NOW,), NOW - 90 * DAY, NOW)
    with_pairing, later = {'arrival_at': NOW + timedelta(hours=1)}, {'arrival_at': NOW + 5 * DAY}
    assert anchor_for(dates, [later]) == NOW - 90 * DAY
    assert anchor_for(dates, [later, with_pairing]) == NOW
    assert anchor_for(dates, []) == NOW
    assert anchor_for(dates, [later, {'arrival_at': NOW - DAY}]) == NOW
    assert anchor_for(dates, [later, {}]) == NOW


def test_a_card_built_again_from_marked_recordings_stays_marked():
    start = NOW - 10 * DAY
    card = {'v3_derived': True, 'started_at': start, 'finished_at': start}
    marked = {'capture_time_trust': 'untrusted', 'arrival_at': NOW + 5 * DAY, 'pre_pairing_quarantined': True}
    open_ = {**marked, 'pre_pairing_quarantined': False}
    dates = PairingDates((NOW,), NOW - 90 * DAY, NOW)
    assert should_quarantine_derived(card, [marked], dates)
    assert not should_quarantine_derived(card, [marked, open_], dates)
    assert not should_quarantine_derived({**card, 'manual_end': True}, [marked], dates)


def test_readers_load_the_arrival():
    assert 'arrival_at' in PAIRING_FIELDS
