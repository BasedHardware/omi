"""Reprocessing a conversation replaces its tasks; the replaced rows' reminders must go.

`_write_action_items` deletes every task the conversation wrote before, creates the
new extraction (under fresh ids, scheduling a reminder for each dated one), but never
cancelled the replaced rows. The mobile client only cancels a scheduled reminder on
the backend's deletion data message, so after a reprocess the user kept the old
reminders: duplicates for the tasks that survived re-extraction, and stale reminders
for tasks the new extraction dropped.

Same class as #15041 (conversation delete), #15043 (developer API delete), #14983/#14984
(checking a task off inside a conversation) and #15028/#15029 (MCP task writes).
"""

import json
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, call

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from utils import notifications
from utils.conversations import process_conversation

DUE = datetime(2026, 9, 21, 9, tzinfo=timezone.utc)


def _extracted_item(description="Send the budget"):
    return SimpleNamespace(
        description=description,
        completed=False,
        created_at=None,
        updated_at=None,
        due_at=DUE,
        completed_at=None,
    )


def _conversation():
    return SimpleNamespace(
        id="conv-1",
        is_locked=False,
        structured=SimpleNamespace(action_items=[_extracted_item()]),
    )


@pytest.fixture
def writer(monkeypatch):
    """Run the real replacement writer with every I/O seam recorded."""
    monkeypatch.setattr(process_conversation.conversation_capture, "canonical_conversation_fields", lambda *a, **k: {})
    monkeypatch.setattr(process_conversation, "delete_action_item_vectors_batch", MagicMock())
    monkeypatch.setattr(process_conversation, "upsert_action_item_vectors_batch", MagicMock())
    monkeypatch.setattr(process_conversation, "emit_product_event", MagicMock())
    monkeypatch.setattr(process_conversation, "send_action_item_data_message", MagicMock())
    monkeypatch.setattr(process_conversation, "submit_with_context", MagicMock())
    monkeypatch.setattr(process_conversation, "sync_action_item_reminder", MagicMock(), raising=False)
    monkeypatch.setattr(
        process_conversation.action_items_db,
        "create_action_items_batch",
        lambda uid, data, document_ids=None: [(document_ids or [None])[0] or "new-task"][: len(data)],
    )
    monkeypatch.setattr(process_conversation.action_items_db, "delete_action_items_for_conversation", MagicMock())
    monkeypatch.setattr(
        process_conversation.action_items_db,
        "get_action_items_by_ids",
        lambda uid, ids: [
            {'id': item_id, 'description': 'Send the budget', 'completed': False, 'status': 'active', 'due_at': DUE}
            for item_id in ids
        ],
    )
    return process_conversation


def _write(monkeypatch, writer, old_items):
    monkeypatch.setattr(
        writer.action_items_db, "get_action_items_by_conversation", lambda uid, cid, **kw: list(old_items)
    )
    writer._write_action_items("uid-1", _conversation())


def test_replacing_a_conversation_task_cancels_the_replaced_reminder(monkeypatch, writer):
    # A materially different extraction recreates every row and cancels the replaced reminder.
    conversation = _conversation()
    conversation.structured.action_items = [_extracted_item("File the signed receipt")]
    old_items = [
        {"id": "old-open", "description": "Send the budget", "due_at": DUE, "completed": False},
        {"id": "old-done", "description": "Already handled", "due_at": DUE, "completed": True},
        {"id": "old-undated", "description": "No deadline", "due_at": None, "completed": False},
    ]
    monkeypatch.setattr(
        writer.action_items_db, "get_action_items_by_conversation", lambda uid, cid, **kw: list(old_items)
    )
    writer._write_action_items("uid-1", conversation)

    writer.sync_action_item_reminder.assert_called_once_with(
        user_id="uid-1", action_item_id="old-open", description="", completed=True, due_at=None
    )


def test_a_kept_task_is_rescheduled_once_and_only_dropped_rows_are_cancelled(monkeypatch, writer):
    """Identity kept: no separate cancel for the kept id, which FCM could deliver after the reschedule."""
    _write(
        monkeypatch,
        writer,
        [
            {"id": "old-open", "conversation_id": "conv-1", "description": "Send the budget", "due_at": DUE},
            {"id": "old-dropped", "conversation_id": "conv-1", "description": "Dropped", "due_at": DUE},
        ],
    )

    assert writer.sync_action_item_reminder.call_args_list == [
        call(user_id="uid-1", action_item_id="old-dropped", description="", completed=True, due_at=None),
        call(
            user_id="uid-1",
            action_item_id="old-open",
            description="Send the budget",
            completed=False,
            due_at=DUE,
            status='active',
            deleted=False,
            read_at=ANY,
        ),
    ]
    writer.send_action_item_data_message.assert_not_called()


def test_a_first_processing_with_no_previous_tasks_cancels_nothing(monkeypatch, writer):
    _write(monkeypatch, writer, [])

    writer.sync_action_item_reminder.assert_not_called()


def test_a_failing_reminder_cancel_does_not_skip_the_new_tasks(monkeypatch, writer):
    """The old rows are already deleted at this point; the new extraction must still be written."""
    writer.sync_action_item_reminder.side_effect = RuntimeError("fcm unavailable")
    create = MagicMock(return_value=["new-task"])
    monkeypatch.setattr(writer.action_items_db, "create_action_items_batch", create)

    _write(
        monkeypatch,
        writer,
        [{"id": "old-open", "description": "Send the budget", "due_at": DUE, "completed": False}],
    )

    create.assert_called_once()


@pytest.mark.parametrize(
    'status,completed,deleted',
    [('cancelled', False, False), ('superseded', False, False), ('active', False, True), ('completed', True, False)],
)
def test_created_reminders_use_saved_lifecycle_not_extraction(monkeypatch, writer, status, completed, deleted):
    saved = {
        'id': 'new-task',
        'description': 'Saved task',
        'due_at': DUE,
        'completed': completed,
        'status': status,
        'deleted': deleted,
    }
    monkeypatch.setattr(writer.action_items_db, 'get_action_items_by_ids', lambda uid, ids: [saved])
    _write(monkeypatch, writer, [])
    writer.send_action_item_data_message.assert_called_once_with(
        user_id='uid-1',
        action_item_id='new-task',
        description='Saved task',
        due_at=DUE.isoformat(),
        completed=completed,
        status=status,
        deleted=deleted,
        batch=[saved],
        read_at=ANY,
    )


def test_failed_post_create_reminder_read_does_not_fail_committed_processing(monkeypatch, writer):
    def unavailable_saved_state(*_args, **_kwargs):
        raise RuntimeError('synthetic post-create read unavailable')

    monkeypatch.setattr(writer.action_items_db, 'get_action_items_by_ids', unavailable_saved_state)
    fallback = MagicMock()
    monkeypatch.setattr(writer, 'record_fallback', fallback)

    _write(monkeypatch, writer, [])

    writer.send_action_item_data_message.assert_not_called()
    writer.sync_action_item_reminder.assert_not_called()
    writer.upsert_action_item_vectors_batch.assert_called_once_with(
        'uid-1', [{'action_item_id': 'new-task', 'description': 'Send the budget'}]
    )
    writer.submit_with_context.assert_called_once()
    fallback.assert_called_once_with(
        component='other',
        from_mode='task_reminder_state_read',
        to_mode='task_write_only',
        reason='other',
        outcome='degraded',
    )


@pytest.mark.parametrize('kept', [False, True], ids=['new', 'kept'])
def test_a_later_message_of_the_batch_never_outranks_a_cancellation_sent_in_between(monkeypatch, writer, kept):
    """Each message copies the tasks as they were read, so it must not claim to be newer than the cancellation."""
    rows = [{'id': i, 'description': i, 'completed': False, 'status': 'active', 'due_at': DUE} for i in ('a', 'b')]

    def read(uid, ids):
        time.sleep(0.003)
        return rows

    sent = []

    def deliver(uid, tag, *, data, **_kwargs):
        sent.append(data)
        if len(sent) == 1:  # both tasks are deleted now, before the second message is built
            time.sleep(0.003)
            notifications.send_action_items_batch_deletion_message('uid-1', ['a', 'b'])

    monkeypatch.setattr(writer.action_items_db, 'get_action_items_by_ids', read)
    monkeypatch.setattr(notifications, '_send_to_user', deliver)
    monkeypatch.setattr(writer, 'send_action_item_data_message', notifications.send_action_item_data_message)
    monkeypatch.setattr(writer, 'sync_action_item_reminder', notifications.sync_action_item_reminder)
    identity = writer.ReplacementPlan(rows, None, ['added', 'added'], {'b': True} if kept else {}, False)
    writer._deliver_written_action_items('uid-1', _conversation(), identity, ['a', 'b'])

    assert [data['type'] for data in sent] == [
        'action_item_reminder',
        'action_item_batch_delete',
        'action_item_update' if kept else 'action_item_reminder',
    ]
    finished = int(sent[1]['sent_at'])
    assert int(sent[0]['sent_at']) < finished
    assert int(sent[2]['sent_at']) < finished
    if not kept:
        assert [item['id'] for item in json.loads(sent[2]['items'])] == ['a']


@pytest.mark.parametrize('kept', [False, True], ids=['new', 'kept'])
def test_an_offline_phone_still_gets_the_cancellation_of_a_task_finished_after_the_read(monkeypatch, writer, kept):
    """FCM holds only the newest message per tag, so an older copy must never take the cancellation's place."""
    rows = [{'id': i, 'description': i, 'completed': False, 'status': 'active', 'due_at': DUE} for i in ('a', 'b')]
    waiting = {}

    def deliver(uid, tag, *, data, **_kwargs):
        waiting[tag] = data

    def read_then_finish(uid, ids):
        time.sleep(0.003)
        notifications.sync_action_item_reminder('uid-1', 'a', 'a', True, DUE)
        return rows

    monkeypatch.setattr(writer.action_items_db, 'get_action_items_by_ids', read_then_finish)
    monkeypatch.setattr(notifications, '_send_to_user', deliver)
    monkeypatch.setattr(writer, 'send_action_item_data_message', notifications.send_action_item_data_message)
    monkeypatch.setattr(writer, 'sync_action_item_reminder', notifications.sync_action_item_reminder)
    kept_reminders = {'a': True, 'b': True} if kept else {}
    identity = writer.ReplacementPlan(rows, None, ['added', 'added'], kept_reminders, False)
    writer._deliver_written_action_items('uid-1', _conversation(), identity, ['a', 'b'])

    about_a = [d for d in waiting.values() if d['action_item_id'] == 'a' or '"id":"a"' in d.get('items', '')]
    newest = max(about_a, key=lambda data: int(data['sent_at']))
    assert len(about_a) > 1, 'the older copy was sent too'
    assert newest['type'] == 'action_item_delete'
