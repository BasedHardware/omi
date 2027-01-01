from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import database.notifications as notification_db

FRESH = timedelta(seconds=5)
OLD = timedelta(minutes=10, seconds=1)


def _record(token: str, age: timedelta | None) -> MagicMock:
    doc = MagicMock(id='ios_device')
    doc.to_dict.return_value = {'token': token}
    if age is not None:
        doc.to_dict.return_value['created_at'] = datetime.now(timezone.utc) - age
    return doc


def _database(monkeypatch, *records: MagicMock) -> MagicMock:
    db = MagicMock()
    db.collection_group.return_value.where.return_value.stream.return_value = records
    monkeypatch.setattr(notification_db, 'db', db)
    return db


@pytest.mark.parametrize(
    'code, age, removed',
    [
        ('NOT_FOUND', FRESH, 0),
        ('UNREGISTERED', FRESH, 0),
        ('NOT_FOUND', OLD, 1),
        ('NOT_FOUND', None, 1),
        ('INVALID_REGISTRATION_TOKEN', FRESH, 1),
    ],
)
def test_only_not_registered_spares_a_token_registered_within_ten_minutes(monkeypatch, code, age, removed):
    db = _database(monkeypatch, _record('t', age))

    assert notification_db.remove_bulk_tokens({'t': code}) == removed
    assert db.batch.return_value.commit.call_count == removed


def test_a_kept_token_is_counted_by_platform(monkeypatch, caplog):
    named, unnamed = _record('t', FRESH), _record('t', FRESH)
    unnamed.id = 'anything_device'
    _database(monkeypatch, named, unnamed)

    notification_db.remove_bulk_tokens({'t': 'NOT_FOUND'})

    assert caplog.messages == ['fresh push token kept platform=ios', 'fresh push token kept platform=other']


def test_each_account_counts_from_its_own_registration(monkeypatch):
    """After an account switch both accounts can hold the token of the same phone."""
    previous, current = _record('t', OLD), _record('t', FRESH)
    db = _database(monkeypatch, previous, current)

    assert notification_db.remove_bulk_tokens({'t': 'NOT_FOUND'}) == 1
    db.batch.return_value.delete.assert_called_once_with(previous.reference)


def test_a_kept_token_does_not_return_to_the_account_it_was_taken_from(monkeypatch):
    """Only the current account's record is left: the grace deletes nothing and writes nothing."""
    db = _database(monkeypatch, _record('t', FRESH))

    assert notification_db.remove_bulk_tokens({'t': 'NOT_FOUND'}) == 0
    assert db.batch.return_value.mock_calls == []
    db.collection.assert_not_called()
