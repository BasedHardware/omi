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

import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations import export_marker, process_conversation
from utils.conversations.processing_trigger import ProcessingTrigger

DUE = datetime(2026, 9, 21, 9, tzinfo=timezone.utc)
REPLACED = {'old-dropped': [], 'old-open': []}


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
    monkeypatch.setattr(process_conversation, "replaceable", MagicMock(return_value=REPLACED))
    monkeypatch.setattr(process_conversation, "record_replaced", MagicMock())
    monkeypatch.setattr(process_conversation, "upsert_action_item_vectors_batch", MagicMock())
    monkeypatch.setattr(process_conversation, "emit_product_event", MagicMock())
    monkeypatch.setattr(process_conversation, "send_action_item_data_message", MagicMock())
    monkeypatch.setattr(process_conversation, "submit_with_context", MagicMock())
    monkeypatch.setattr(process_conversation, "sync_action_item_reminder", MagicMock(), raising=False)
    monkeypatch.setattr(
        process_conversation.action_items_db,
        "create_action_items_batch",
        lambda uid, data, document_ids=None, **kw: [(document_ids or [None])[0] or "new-task"][: len(data)],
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


def _write(monkeypatch, writer, old_items, trigger=None):
    monkeypatch.setattr(
        writer.action_items_db, "get_action_items_by_conversation", lambda uid, cid, **kw: list(old_items)
    )
    writer._write_action_items("uid-1", _conversation(), trigger)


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
        ),
    ]
    writer.send_action_item_data_message.assert_not_called()
    forgotten, recorded = writer.record_replaced.call_args_list
    assert forgotten.args == ("uid-1", "conv-1", REPLACED, None)
    assert recorded.args[:3] == ("uid-1", "conv-1", REPLACED) and "old-open" in recorded.args[3]


def test_a_first_processing_with_no_previous_tasks_cancels_nothing(monkeypatch, writer):
    _write(monkeypatch, writer, [])

    writer.sync_action_item_reminder.assert_not_called()


@pytest.mark.parametrize(
    'trigger', ['capture_end', 'client_finalize', 'first_open', 'sync_update', 'smart_merge', None]
)
def test_a_first_processing_does_not_ask_for_a_record(monkeypatch, writer, trigger):
    """After a refresh there is none: ``preserve`` left the tasks to this writer because it found nothing."""
    monkeypatch.setattr(writer, 'preserve_refresh_tasks', lambda *a, **k: False)
    trigger = trigger and ProcessingTrigger(trigger)
    _write(monkeypatch, writer, [], trigger)
    writer.replaceable.assert_not_called()
    monkeypatch.setenv('ACTION_ITEM_REFRESH_PRESERVE_ENABLED', 'false')  # Then nothing has looked yet.
    _write(monkeypatch, writer, [], trigger)
    assert writer.replaceable.called == (trigger in (ProcessingTrigger.SYNC_UPDATE, ProcessingTrigger.SMART_MERGE))


def test_a_reprocess_asks_for_the_record_without_old_tasks_too(monkeypatch, writer):
    """Their owner may have removed them all."""
    _write(monkeypatch, writer, [], ProcessingTrigger.USER_REPROCESS)
    writer.replaceable.assert_called_once()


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
    monkeypatch.setattr(
        writer.action_items_db,
        'get_action_items_by_ids',
        lambda uid, ids: [
            {
                'id': ids[0],
                'description': 'Saved task',
                'due_at': DUE,
                'completed': completed,
                'status': status,
                'deleted': deleted,
            }
        ],
    )
    _write(monkeypatch, writer, [])
    writer.send_action_item_data_message.assert_called_once_with(
        user_id='uid-1',
        action_item_id='new-task',
        description='Saved task',
        due_at=DUE.isoformat(),
        completed=completed,
        status=status,
        deleted=deleted,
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


OLD = [{"id": "old-open", "description": "Send the budget", "due_at": DUE, "completed": False}]


def test_old_tasks_stay_while_the_deletion_marker_cannot_be_read(monkeypatch, writer):
    monkeypatch.setattr(export_marker, 'deleted_ids', MagicMock(side_effect=ConversationMarkersUnavailable('down')))
    monkeypatch.setattr(export_marker.time, 'sleep', lambda _seconds: None)
    with pytest.raises(ConversationMarkersUnavailable):
        _write(monkeypatch, writer, OLD)
    writer.action_items_db.delete_action_items_for_conversation.assert_not_called()
    writer.delete_action_item_vectors_batch.assert_not_called()
    writer.sync_action_item_reminder.assert_not_called()


def test_a_deleted_conversation_gets_no_new_tasks_in_place_of_its_old_ones(monkeypatch, writer):
    monkeypatch.setattr(export_marker, 'deleted_ids', lambda _uid, ids: set(ids))
    _write(monkeypatch, writer, OLD)
    writer.action_items_db.delete_action_items_for_conversation.assert_not_called()
    writer.emit_product_event.assert_not_called()
