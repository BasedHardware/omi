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
    db.collection.assert_called_once_with('users')


def _run_fenced(monkeypatch, *, deleting: set[str] | None = None):
    deleting_uids = deleting or set()
    tx = MagicMock()

    def fake_require(transaction, client, uid):
        assert transaction is tx
        if uid in deleting_uids:
            raise notification_db.AccountUnavailable('account deleting', status='pending_deletion')

    def fake_run(client, callback, **kwargs):
        return callback(tx)

    monkeypatch.setattr(notification_db, 'require_active_account', fake_require)
    monkeypatch.setattr(notification_db, 'run_transactional', fake_run)
    return tx


def test_dead_legacy_token_is_removed_without_deleting_profile(monkeypatch):
    db = _database(monkeypatch)
    tx = _run_fenced(monkeypatch)
    users = db.collection.return_value
    profile = MagicMock(id='u', exists=True)
    profile.to_dict.return_value = {'fcm_token': 'dead', 'name': 'kept'}
    user_ref = users.document.return_value
    user_ref.get.return_value = profile
    users.where.return_value.stream.return_value = [profile]

    def apply_update(ref, patch):
        assert ref is user_ref
        assert patch == {'fcm_token': notification_db.DELETE_FIELD}
        del profile.to_dict.return_value['fcm_token']

    tx.update.side_effect = apply_update
    assert notification_db.get_all_tokens('u') == ['dead']
    assert notification_db.remove_bulk_tokens({'dead': 'UNREGISTERED'}) == 1
    assert notification_db.get_all_tokens('u') == []
    assert profile.to_dict() == {'name': 'kept'}
    tx.delete.assert_not_called()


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


def test_deleting_account_legacy_token_is_not_written(monkeypatch):
    db = _database(monkeypatch)
    tx = _run_fenced(monkeypatch, deleting={'deleting-u'})
    deleting_doc = MagicMock(id='deleting-u', exists=True)
    deleting_doc.to_dict.return_value = {'fcm_token': 'dead'}
    active_doc = MagicMock(id='active-u', exists=True)
    active_doc.to_dict.return_value = {'fcm_token': 'dead'}
    refs = {'deleting-u': MagicMock(), 'active-u': MagicMock()}
    refs['deleting-u'].get.return_value = deleting_doc
    refs['active-u'].get.return_value = active_doc
    db.collection.return_value.document.side_effect = lambda uid: refs[uid]
    db.collection.return_value.where.return_value.stream.return_value = [deleting_doc, active_doc]

    assert notification_db.remove_bulk_tokens({'dead': 'NOT_FOUND'}) == 1
    tx.update.assert_called_once_with(refs['active-u'], {'fcm_token': notification_db.DELETE_FIELD})


def test_rotated_profile_does_not_block_sibling_cleanup(monkeypatch):
    db = _database(monkeypatch)
    tx = _run_fenced(monkeypatch)
    rotated_query_doc = MagicMock(id='u-rotated', exists=True)
    rotated_query_doc.to_dict.return_value = {'fcm_token': 'dead'}
    rotated_live_doc = MagicMock(id='u-rotated', exists=True)
    rotated_live_doc.to_dict.return_value = {'fcm_token': 'newer-token'}
    stale_doc = MagicMock(id='u-stale', exists=True)
    stale_doc.to_dict.return_value = {'fcm_token': 'dead'}
    refs = {'u-rotated': MagicMock(), 'u-stale': MagicMock()}
    refs['u-rotated'].get.return_value = rotated_live_doc
    refs['u-stale'].get.return_value = stale_doc
    db.collection.return_value.document.side_effect = lambda uid: refs[uid]
    db.collection.return_value.where.return_value.stream.return_value = [rotated_query_doc, stale_doc]

    assert notification_db.remove_bulk_tokens({'dead': 'NOT_FOUND'}) == 1
    tx.update.assert_called_once_with(refs['u-stale'], {'fcm_token': notification_db.DELETE_FIELD})


def test_fresh_grace_survives_monkeypatched_datetime_subclass(monkeypatch):
    now = datetime(2024, 1, 1, tzinfo=timezone.utc)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(notification_db, 'datetime', Frozen)
    doc = MagicMock(id='ios_device')
    doc.to_dict.return_value = {'token': 'fresh', 'created_at': now - timedelta(seconds=599)}
    db = _database(monkeypatch, doc)
    assert notification_db.remove_bulk_tokens({'fresh': 'NOT_FOUND'}) == 0
    assert db.batch.return_value.mock_calls == []
