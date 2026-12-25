"""Real reminder transports admit canonical lifecycle, not just completed=False."""

import inspect
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config.action_item_reminder_policy import should_schedule_action_item_reminder
from config.action_item_reminder_triggers import ACTION_ITEM_REMINDER_FIELDS, action_item_write_affects_reminder
from utils import notifications

READ_AT = datetime(2027, 1, 10, 9, 0, tzinfo=timezone.utc)
DUE = datetime(2027, 1, 15, 9, 0, tzinfo=timezone.utc)


def configure_reminder_transports(monkeypatch):
    """Keep production helper admission, replace only external delivery."""
    fcm = []

    def capture_fcm(user_id, tag, **kwargs):
        fcm.append({'user_id': user_id, 'tag': tag, **kwargs})
        return 1

    monkeypatch.setattr(notifications, '_send_to_user', capture_fcm)
    return SimpleNamespace(fcm=fcm)


@pytest.fixture
def reminder_transports(monkeypatch):
    return configure_reminder_transports(monkeypatch)


@pytest.mark.parametrize(
    'completed,due_at,status,deleted,expected',
    [
        (False, DUE, None, False, True),
        (False, DUE, 'active', False, True),
        (True, DUE, None, False, False),
        (True, DUE, 'active', False, False),
        (False, None, 'active', False, False),
        (False, '', None, False, False),
        (False, DUE, 'completed', False, False),
        (False, DUE, 'cancelled', False, False),
        (False, DUE, 'superseded', False, False),
        (False, DUE, 'future-status', False, False),
        (False, DUE, '', False, False),
        (False, DUE, 'active', True, False),
        (False, DUE, None, True, False),
    ],
)
def test_reminder_admission_uses_canonical_lifecycle(completed, due_at, status, deleted, expected):
    assert (
        should_schedule_action_item_reminder(completed=completed, due_at=due_at, status=status, deleted=deleted)
        is expected
    )


@pytest.mark.parametrize('method', ['sync', 'create'])
@pytest.mark.parametrize(
    'completed,status,deleted',
    [
        (False, 'cancelled', False),
        (False, 'superseded', False),
        (False, 'completed', False),
        (False, 'future-status', False),
        (False, '', False),
        (False, 'active', True),
        (True, 'completed', False),
    ],
)
def test_non_active_tasks_cancel_the_fcm_reminder(reminder_transports, method, completed, status, deleted):
    if method == 'sync':
        notifications.sync_action_item_reminder(
            'test-user', 'task-1', 'Synthetic task', completed, DUE, status=status, deleted=deleted
        )
    else:
        notifications.send_action_item_data_message(
            'test-user',
            'task-1',
            'Synthetic task',
            DUE.isoformat(),
            completed=completed,
            status=status,
            deleted=deleted,
        )

    assert [call['data']['type'] for call in reminder_transports.fcm] == ['action_item_delete']
    assert reminder_transports.fcm[0]['data']['action_item_id'] == 'task-1'


@pytest.mark.parametrize('status', [None, 'active'])
@pytest.mark.parametrize('method', ['sync', 'create'])
def test_active_and_legacy_tasks_arm_the_fcm_reminder(reminder_transports, status, method):
    if method == 'sync':
        notifications.sync_action_item_reminder('test-user', 'task-1', 'Synthetic task', False, DUE, status=status)
        expected_type = 'action_item_update'
    else:
        notifications.send_action_item_data_message(
            'test-user', 'task-1', 'Synthetic task', DUE.isoformat(), status=status
        )
        expected_type = 'action_item_reminder'

    assert len(reminder_transports.fcm) == 1
    data = dict(reminder_transports.fcm[0]['data'])
    assert int(data.pop('sent_at')) > 0
    assert data == {
        'type': expected_type,
        'action_item_id': 'task-1',
        'description': 'Synthetic task',
        'due_at': DUE.isoformat(),
    }
    assert reminder_transports.fcm[0]['is_background'] is True


@pytest.mark.parametrize('due_at', [None, ''])
def test_clearing_due_date_cancels_the_reminder(reminder_transports, due_at):
    notifications.sync_action_item_reminder('test-user', 'task-1', 'Synthetic task', False, due_at, status='active')

    assert [call['data']['type'] for call in reminder_transports.fcm] == ['action_item_delete']


def test_existing_five_positional_sync_call_retains_legacy_active_behavior(reminder_transports):
    notifications.sync_action_item_reminder('test-user', 'task-1', 'Synthetic task', False, DUE.isoformat())

    assert [call['data']['type'] for call in reminder_transports.fcm] == ['action_item_update']


def test_existing_four_positional_create_call_retains_legacy_active_behavior(reminder_transports):
    notifications.send_action_item_data_message('test-user', 'task-1', 'Synthetic task', DUE.isoformat())

    assert [call['data']['type'] for call in reminder_transports.fcm] == ['action_item_reminder']


def test_reconcile_fields_are_exactly_what_a_reminder_is_armed_from(reminder_transports):
    # The phone keeps whatever the armed message carried; the admission predicate reads the rest.
    # A field added to either side must also make task writers reconcile the reminder.
    notifications.sync_action_item_reminder('test-user', 'task-1', 'Synthetic task', False, DUE, status='active')
    shown_fields = set(reminder_transports.fcm[0]['data']) - {'type', 'action_item_id', 'sent_at'}
    lifecycle_fields = set(inspect.signature(should_schedule_action_item_reminder).parameters)

    assert ACTION_ITEM_REMINDER_FIELDS == shown_fields | lifecycle_fields


@pytest.mark.parametrize(
    'update_data,expected',
    [
        ({'description': 'Renamed task'}, True),
        ({'due_at': None}, True),
        ({'completed': True, 'completed_at': DUE}, True),
        ({'status': 'cancelled'}, True),
        ({'deleted': True, 'deleted_at': DUE}, True),
        ({'sort_order': 3, 'indent_level': 1}, False),
        ({'exported': True, 'export_platform': 'apple_reminders'}, False),
    ],
)
def test_only_writes_to_armed_fields_reconcile_the_reminder(update_data, expected):
    assert action_item_write_affects_reminder(update_data) is expected


def _batch(count, description='Synthetic task'):
    return [
        {'id': f'task-{n}', 'description': f'{description} {n}', 'due_at': DUE + timedelta(hours=n), 'status': 'active'}
        for n in range(count)
    ]


def _send_batch(batch):
    for item in batch:
        notifications.send_action_item_data_message(
            'test-user', item['id'], item['description'], item['due_at'].isoformat(), batch=batch, read_at=READ_AT
        )


def test_any_one_message_of_a_batch_carries_every_reminder(reminder_transports):
    batch = _batch(5)
    _send_batch(batch)

    assert [call['data']['action_item_id'] for call in reminder_transports.fcm] == [item['id'] for item in batch]
    for call, item in zip(reminder_transports.fcm, batch):
        # Released apps read these fields only, exactly as before.
        assert (call['data']['description'], call['data']['due_at']) == (
            item['description'],
            item['due_at'].isoformat(),
        )
        carried = {other['id']: other['due_at'] for other in json.loads(call['data']['items'])}
        carried[call['data']['action_item_id']] = call['data']['due_at']
        assert carried == {other['id']: other['due_at'].isoformat() for other in batch}


def test_batch_carries_only_tasks_that_should_remind(reminder_transports):
    batch = _batch(5)
    batch[1]['completed'] = True
    batch[2]['deleted'] = True
    batch[3]['due_at'] = None
    batch[4]['status'] = 'cancelled'
    notifications.send_action_item_data_message(
        'test-user', 'task-0', 'Only', DUE.isoformat(), batch=batch, read_at=READ_AT
    )

    assert 'items' not in reminder_transports.fcm[0]['data']


def test_a_large_batch_stays_under_the_payload_limit_and_reaches_every_task_twice(reminder_transports):
    batch = _batch(40, description='\u00e9' * 100)
    _send_batch(batch)

    carried = [[other['id'] for other in json.loads(call['data']['items'])] for call in reminder_transports.fcm]
    for call in reminder_transports.fcm:
        assert sum(len(k.encode()) + len(v.encode()) for k, v in call['data'].items()) <= 3400
    assert all(sum(item['id'] in ids for ids in carried) >= 2 for item in batch)


def test_messages_about_one_task_share_a_slot_so_an_offline_phone_gets_the_newest(reminder_transports):
    notifications.send_action_item_data_message('test-user', 'task-1', 'Synthetic task', DUE.isoformat())
    notifications.sync_action_item_reminder('test-user', 'task-1', 'Synthetic task', False, DUE)
    notifications.sync_action_item_reminder('test-user', 'task-1', 'Synthetic task', True, DUE)
    notifications.send_action_item_deletion_message('test-user', 'task-2')

    tags = [call['tag'] for call in reminder_transports.fcm]
    assert len(set(tags[:3])) == 1
    assert tags[3] != tags[0]
    sent = [int(call['data']['sent_at']) for call in reminder_transports.fcm]
    assert sent == sorted(sent)


def test_bulk_deletion_says_when_it_was_sent(reminder_transports):
    notifications.send_action_items_batch_deletion_message('test-user', ['task-1', 'task-2'])

    assert int(reminder_transports.fcm[0]['data']['sent_at']) > 0


def test_a_batch_without_the_time_it_was_read_is_not_carried(reminder_transports):
    notifications.send_action_item_data_message('test-user', 'task-0', 'Only', DUE.isoformat(), batch=_batch(2))

    assert 'items' not in reminder_transports.fcm[0]['data']


@pytest.mark.parametrize('completed', [False, True])
@pytest.mark.parametrize('method', ['sync', 'create'])
def test_every_message_built_from_an_earlier_read_carries_its_time(reminder_transports, method, completed):
    if method == 'sync':
        notifications.sync_action_item_reminder('test-user', 'task-1', 'Task', completed, DUE, read_at=READ_AT)
    else:
        notifications.send_action_item_data_message(
            'test-user', 'task-1', 'Task', DUE.isoformat(), completed=completed, read_at=READ_AT
        )

    assert reminder_transports.fcm[0]['data']['sent_at'] == str(int(READ_AT.timestamp() * 1000))
