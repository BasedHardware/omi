from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition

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
    db.collection.assert_called_once_with('users')


def test_dead_legacy_token_is_removed_without_deleting_profile(monkeypatch):
    db = _database(monkeypatch)
    users = db.collection.return_value
    profile = users.document.return_value.get.return_value
    profile.to_dict.return_value = {'fcm_token': 'dead', 'name': 'kept'}
    users.where.return_value.stream.return_value = [profile]
    batch = db.batch.return_value

    def commit():
        assert batch.update.call_args.args == (profile.reference, {'fcm_token': notification_db.DELETE_FIELD})
        assert batch.update.call_args.kwargs['option']._last_update_time == profile.update_time
        del profile.to_dict.return_value['fcm_token']

    batch.commit.side_effect = commit
    assert notification_db.get_all_tokens('u') == ['dead']
    assert notification_db.remove_bulk_tokens({'dead': 'UNREGISTERED'}) == 1
    assert notification_db.get_all_tokens('u') == []
    assert profile.to_dict() == {'name': 'kept'}
    batch.delete.assert_not_called()


def test_malformed_records_do_not_interrupt_cleanup(monkeypatch):
    records = [MagicMock() for _ in range(5)]
    for doc, token in zip(records, [None, '', [], 'other', 'dead']):
        doc.to_dict.return_value = {'token': token, 'created_at': 'bad'} if token is not None else {}
    fresh = _record('dead', FRESH)
    fresh.to_dict.return_value['created_at'] = fresh.to_dict.return_value['created_at'].replace(tzinfo=None)
    sibling = _record('dead', OLD)
    db = _database(monkeypatch, *records, fresh, sibling)
    assert notification_db.remove_bulk_tokens({'dead': 'UNREGISTERED'}) == 2
    assert [call.args[0] for call in db.batch.return_value.delete.call_args_list] == [
        records[-1].reference,
        sibling.reference,
    ]


def test_parent_updates_are_batched(monkeypatch):
    db = _database(monkeypatch)
    doc = MagicMock()
    doc.to_dict.return_value = {'fcm_token': 'dead'}
    db.collection.return_value.where.return_value.stream.return_value = [doc] * 501
    devices, first, second = MagicMock(), MagicMock(), MagicMock()
    db.batch.side_effect = [devices, first, second]
    assert notification_db.remove_bulk_tokens({'dead': 'NOT_FOUND'}) == 501
    assert first.update.call_count == 500
    assert second.update.call_count == 1
    first.commit.assert_called_once()
    second.commit.assert_called_once()


def test_rotated_profile_does_not_block_sibling_cleanup(monkeypatch):
    db = _database(monkeypatch)
    rotated, stale = MagicMock(), MagicMock()
    for doc in (rotated, stale):
        doc.to_dict.return_value = {'fcm_token': 'dead'}
    db.collection.return_value.where.return_value.stream.return_value = [rotated, stale]
    db.batch.return_value.commit.side_effect = FailedPrecondition('changed')
    rotated.reference.update.side_effect = FailedPrecondition('changed')
    assert notification_db.remove_bulk_tokens({'dead': 'NOT_FOUND'}) == 1
    stale.reference.update.assert_called_once()
    for doc in (rotated, stale):
        assert doc.reference.update.call_args.kwargs['option']._last_update_time == doc.update_time
