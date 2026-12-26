"""A stored pairing date that is later than the account's first Omi recording, and a second Omi."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database.device_pairing_state import get_or_update_device_pairing_state
from models.pre_pairing_quarantine import FIRST_USE_FIELD, PairingDates, anchor_for
from tests.unit.test_pre_pairing_untrusted_quarantine import _FakeTx
from utils.conversations.media_disclosure import PAIRING_FIELDS, pairing_allows
from utils.conversations.pre_pairing_quarantine import resolve_pairing_anchor, should_quarantine_derived

UID = 'owner-synth'
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
OMI, SECOND_OMI = 'AA:BB:CC:DD:EE:FF', '11:22:33:44:55:66'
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
        data = dict(self.db.user)
        if field_paths is not None:
            data = {key: data[key] for key in field_paths if key in data}
        return SimpleNamespace(exists=True, to_dict=lambda: data)

    def update(self, fields):
        self.db.user.update(fields)

    def collection(self, name):
        assert name == 'conversations'
        return _Rows(self.db)


class _Db:
    def __init__(self, rows=(), user=None, error=None):
        self.rows, self.error, self.queries = list(rows), error, 0
        self.user = user if user is not None else {'created_at': NOW - 200 * DAY}

    def collection(self, name):
        assert name == 'users'
        return SimpleNamespace(document=lambda uid: _User(self))

    def transaction(self, **_):
        return _FakeTx()


def _row(at, **change):
    return {'source': 'omi', 'created_at': at, 'started_at': at, 'clock': 'device', **change}


def _pair(db, key=OMI, now=NOW):
    return get_or_update_device_pairing_state(UID, key, mark_paired=True, now=now, firestore_client=db)


def test_first_pairing_stores_an_older_first_use_and_keeps_the_pairing_date():
    db = _Db([_row(NOW - 30 * DAY), _row(NOW - 90 * DAY), _row(NOW - DAY)])

    answer = _pair(db)

    assert db.user[FIRST_USE_FIELD] == NOW - 90 * DAY
    # The free transcription window starts at the pairing date, so that one must not move.
    assert db.user['first_device_paired_at'] == NOW
    assert answer['first_device_paired_at'] == NOW.isoformat()


def test_first_use_is_looked_up_only_with_the_first_pairing():
    db = _Db([_row(NOW - 90 * DAY)])
    _pair(db)
    db.rows.append(_row(NOW - 120 * DAY))

    _pair(db)
    _pair(db, SECOND_OMI, NOW + DAY)

    assert db.queries == 1
    assert db.user[FIRST_USE_FIELD] == NOW - 90 * DAY


@pytest.mark.parametrize(
    'row',
    [
        _row(NOW - 90 * DAY, capture_time_trust='untrusted'),
        _row(NOW - 90 * DAY, clock='estimated_device'),
        _row(NOW - 90 * DAY, clock='imported'),
        _row(NOW - 90 * DAY, source='desktop'),
        _row(NOW - 90 * DAY, source='phone'),
        _row(NOW - 90 * DAY, source=None),
        _row(NOW - 90 * DAY, pre_pairing_quarantined=True),
        _row(NOW - 90 * DAY, home_hidden_reason='pre_account_untrusted_capture'),
        _row(NOW + DAY),
    ],
)
def test_only_an_omi_recording_with_a_trusted_clock_is_a_first_use(row):
    db = _Db([row])
    _pair(db)
    assert FIRST_USE_FIELD not in db.user and db.user['first_device_paired_at'] == NOW


def test_a_failed_look_still_stores_the_pairing():
    db = _Db([_row(NOW - 90 * DAY)], error=ServiceUnavailable('synthetic'))
    _pair(db)
    assert FIRST_USE_FIELD not in db.user and db.user['first_device_paired_at'] == NOW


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
    dates = PairingDates((NOW,), NOW - 90 * DAY)
    with_pairing, later = {'arrival_at': NOW + timedelta(hours=1)}, {'arrival_at': NOW + 5 * DAY}
    assert anchor_for(dates, [later]) == NOW - 90 * DAY
    assert anchor_for(dates, [later, with_pairing]) == NOW
    assert anchor_for(dates, []) == NOW


def test_a_card_built_again_from_marked_recordings_stays_marked():
    start = NOW - 10 * DAY
    card = {'v3_derived': True, 'started_at': start, 'finished_at': start}
    marked = {'capture_time_trust': 'untrusted', 'arrival_at': NOW + 5 * DAY, 'pre_pairing_quarantined': True}
    open_ = {**marked, 'pre_pairing_quarantined': False}
    dates = PairingDates((NOW,), NOW - 90 * DAY)
    assert should_quarantine_derived(card, [marked], dates)
    assert not should_quarantine_derived(card, [marked, open_], dates)
    assert not should_quarantine_derived({**card, 'manual_end': True}, [marked], dates)


def test_readers_load_the_arrival():
    assert 'arrival_at' in PAIRING_FIELDS
