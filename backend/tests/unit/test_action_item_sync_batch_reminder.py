import types
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import routers.action_items as action_items_router
from routers.action_items import SyncBatchItem, SyncBatchRequest, sync_batch_update


@pytest.fixture(autouse=True)
def _quiet_side_effects(monkeypatch):
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vectors_batch', lambda *_args, **_kwargs: None)


@pytest.fixture
def reminders(monkeypatch):
    calls = []
    monkeypatch.setattr(action_items_router, 'sync_action_item_reminder', lambda **kwargs: calls.append(kwargs))
    return calls


def _batch_result(updated_ids):
    result = types.SimpleNamespace(
        updated_ids=updated_ids,
        missing_ids=[],
        noop_ids=[],
        updated_count=len(updated_ids),
    )
    result.model = lambda: {
        'updated_count': len(updated_ids),
        'updated_ids': updated_ids,
        'missing_ids': [],
        'noop_ids': [],
    }
    return result


def test_completing_a_task_through_the_sync_batch_cancels_its_reminder(reminders):
    due_at = datetime.now(timezone.utc) + timedelta(days=1)
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        before = {
            'id': 't1',
            'description': 'Pay the bill',
            'due_at': due_at,
            'completed': False,
        }
        mock_db.get_action_item.side_effect = [before, {**before, 'completed': True, 'status': 'completed'}]
        mock_db.batch_sync_update_action_items = MagicMock(return_value=_batch_result(['t1']))

        sync_batch_update(SyncBatchRequest(items=[SyncBatchItem(id='t1', completed=True)]), uid='u1')

    assert reminders == [
        {
            'user_id': 'u1',
            'action_item_id': 't1',
            'description': 'Pay the bill',
            'completed': True,
            'due_at': due_at,
            'status': 'completed',
            'deleted': False,
        }
    ]


def test_moving_a_due_date_through_the_sync_batch_reschedules_the_reminder(reminders):
    new_due_at = datetime.now(timezone.utc) + timedelta(days=2)
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        before = {'id': 't1', 'description': 'Call back', 'completed': False}
        mock_db.get_action_item.side_effect = [before, {**before, 'due_at': new_due_at, 'status': 'active'}]
        mock_db.batch_sync_update_action_items = MagicMock(return_value=_batch_result(['t1']))

        sync_batch_update(SyncBatchRequest(items=[SyncBatchItem(id='t1', due_at=new_due_at)]), uid='u1')

    assert [(call['completed'], call['due_at']) for call in reminders] == [(False, new_due_at)]


def test_renaming_a_task_through_the_sync_batch_rearms_the_reminder_with_the_new_title(reminders):
    due_at = datetime.now(timezone.utc) + timedelta(days=1)
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        before = {'id': 't1', 'description': 'Call back', 'due_at': due_at, 'completed': False, 'status': 'active'}
        mock_db.get_action_item.side_effect = [before, {**before, 'description': 'Call back Sam'}]
        mock_db.batch_sync_update_action_items = MagicMock(return_value=_batch_result(['t1']))

        sync_batch_update(SyncBatchRequest(items=[SyncBatchItem(id='t1', description='Call back Sam')]), uid='u1')

    assert reminders == [
        {
            'user_id': 'u1',
            'action_item_id': 't1',
            'description': 'Call back Sam',
            'completed': False,
            'due_at': due_at,
            'status': 'active',
            'deleted': False,
        }
    ]


def test_an_export_only_sync_leaves_the_reminder_alone(reminders):
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        mock_db.get_action_item.return_value = {'id': 't1', 'description': 'Call back', 'completed': False}
        mock_db.batch_sync_update_action_items = MagicMock(return_value=_batch_result(['t1']))

        sync_batch_update(
            SyncBatchRequest(items=[SyncBatchItem(id='t1', exported=True, export_platform='apple_reminders')]),
            uid='u1',
        )

    assert reminders == []


def test_failed_post_commit_read_keeps_batch_receipt_and_reconciles_other_rows(monkeypatch, reminders):
    due_at = datetime(2027, 1, 15, 9, tzinfo=timezone.utc)
    before = {'description': 'Synthetic saved task', 'completed': False, 'due_at': due_at, 'status': 'active'}
    fallback = MagicMock()
    monkeypatch.setattr(action_items_router, 'record_fallback', fallback)
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        mock_db.get_action_item.side_effect = [
            {**before, 'id': 't1'},
            {**before, 'id': 't2'},
            RuntimeError('synthetic post-commit read unavailable'),
            {**before, 'id': 't2', 'completed': True, 'status': 'completed'},
        ]
        mock_db.batch_sync_update_action_items.return_value = _batch_result(['t1', 't2'])

        receipt = sync_batch_update(
            SyncBatchRequest(items=[SyncBatchItem(id='t1', completed=True), SyncBatchItem(id='t2', completed=True)]),
            uid='u1',
        )

    assert receipt == {'status': 'ok', 'updated_count': 2}
    assert len(reminders) == 2
    # The unreadable row was committed as completed: its reminder is still cancelled.
    assert reminders[0] == {
        'user_id': 'u1',
        'action_item_id': 't1',
        'description': '',
        'completed': True,
        'due_at': None,
    }
    assert reminders[1]['action_item_id'] == 't2'
    assert reminders[1]['completed'] is True
    assert reminders[1]['status'] == 'completed'
    fallback.assert_called_once_with(
        component='other',
        from_mode='task_reminder_state_read',
        to_mode='task_write_only',
        reason='other',
        outcome='degraded',
    )


def test_failed_post_commit_read_on_a_rename_does_not_cancel_the_reminder(monkeypatch, reminders):
    before = {'id': 't1', 'description': 'Synthetic task', 'completed': False}
    monkeypatch.setattr(action_items_router, 'record_fallback', MagicMock())
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        mock_db.get_action_item.side_effect = [before, RuntimeError('synthetic post-commit read unavailable')]
        mock_db.batch_sync_update_action_items.return_value = _batch_result(['t1'])

        sync_batch_update(SyncBatchRequest(items=[SyncBatchItem(id='t1', description='Renamed task')]), uid='u1')

    assert reminders == []


def test_failed_reminder_cancel_after_failed_read_keeps_batch_receipt(monkeypatch, reminders):
    before = {'id': 't1', 'description': 'Synthetic task', 'completed': False}
    monkeypatch.setattr(action_items_router, 'record_fallback', MagicMock())

    def _raise(**_kwargs):
        raise RuntimeError('synthetic fcm unavailable')

    monkeypatch.setattr(action_items_router, 'sync_action_item_reminder', _raise)
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        mock_db.get_action_item.side_effect = [before, RuntimeError('synthetic post-commit read unavailable')]
        mock_db.batch_sync_update_action_items.return_value = _batch_result(['t1'])

        receipt = sync_batch_update(SyncBatchRequest(items=[SyncBatchItem(id='t1', completed=True)]), uid='u1')

    assert receipt == {'status': 'ok', 'updated_count': 1}


def test_failed_post_commit_read_after_explicit_due_clear_cancels_reminder(monkeypatch, reminders):
    before = {'id': 't1', 'completed': False, 'due_at': datetime(2027, 1, 15, tzinfo=timezone.utc)}
    monkeypatch.setattr(action_items_router, 'record_fallback', MagicMock())
    with patch.object(action_items_router, 'action_items_db') as mock_db:
        mock_db.get_action_item.side_effect = [before, RuntimeError('post-commit read unavailable')]
        mock_db.batch_sync_update_action_items.return_value = _batch_result(['t1'])
        request = SyncBatchRequest(items=[SyncBatchItem(id='t1', due_at=None)])
        receipt = sync_batch_update(request, uid='u1')

    assert receipt == {'status': 'ok', 'updated_count': 1}
    assert reminders == [
        {'user_id': 'u1', 'action_item_id': 't1', 'description': '', 'completed': False, 'due_at': None}
    ]
