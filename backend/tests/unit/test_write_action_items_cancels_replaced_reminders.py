"""Reprocessing a conversation replaces its tasks; the replaced rows' reminders must go.

`_write_action_items` replaced the tasks the conversation wrote before with the new
extraction (scheduling a reminder for each dated one), but never cancelled the
replaced rows. The mobile client only cancels a scheduled reminder on
the backend's deletion data message, so after a reprocess the user kept the old
reminders: duplicates for the tasks that survived re-extraction, and stale reminders
for tasks the new extraction dropped.

Same class as #15041 (conversation delete), #15043 (developer API delete), #14983/#14984
(checking a task off inside a conversation) and #15028/#15029 (MCP task writes).
"""

import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import ServiceUnavailable

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from database import action_item_refresh, action_items
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.fixtures.task_rewrite import stub_rewrite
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
        "get_action_items_by_ids",
        lambda uid, ids: [
            {'id': item_id, 'description': 'Send the budget', 'completed': False, 'status': 'active', 'due_at': DUE}
            for item_id in ids
        ],
    )
    return process_conversation


def _write(monkeypatch, writer, removed):
    stub_rewrite(monkeypatch, writer, lambda uid, rows: ["new-task"], removed=removed)
    writer._write_action_items("uid-1", _conversation())


def test_replacing_a_conversation_task_cancels_the_replaced_reminder(monkeypatch, writer):
    removed = [
        {"id": "old-open", "description": "Send the draft", "due_at": DUE, "completed": False},
        {"id": "old-undated", "description": "No deadline", "due_at": None, "completed": False},
    ]
    _write(monkeypatch, writer, removed)

    writer.sync_action_item_reminder.assert_called_once_with(
        user_id="uid-1", action_item_id="old-open", description="", completed=True, due_at=None
    )
    writer.delete_action_item_vectors_batch.assert_called_once_with("uid-1", ["old-open", "old-undated"])


def test_a_first_processing_with_no_previous_tasks_cancels_nothing(monkeypatch, writer):
    _write(monkeypatch, writer, [])

    writer.sync_action_item_reminder.assert_not_called()


def test_a_failing_reminder_cancel_does_not_skip_the_delivery_of_new_tasks(monkeypatch, writer):
    writer.sync_action_item_reminder.side_effect = RuntimeError("fcm unavailable")

    _write(
        monkeypatch,
        writer,
        [{"id": "old-open", "description": "Send the budget", "due_at": DUE, "completed": False}],
    )

    writer.send_action_item_data_message.assert_called_once()
    writer.submit_with_context.assert_called_once()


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


def test_empty_vector_batch_is_not_a_failure(monkeypatch, writer):
    monkeypatch.setattr(writer, 'vector_index_available', lambda: True)
    writer.upsert_action_item_vectors_batch.return_value = 0
    writer._deliver_written_action_items('uid-1', _conversation(), action_item_refresh.Rewrite(), after_vectors=True)
    writer.upsert_action_item_vectors_batch.assert_called_once_with('uid-1', [])
    writer.submit_with_context.assert_called_once()


class TestDeletionMarker:
    """The real commit reads the marker itself, so the old tasks never go without the new ones."""

    @pytest.fixture
    def rows(self, monkeypatch, writer):
        user = ('users', 'uid-1')
        store = StrictFirestore(
            {
                (*user, 'conversations', 'conv-1'): {'id': 'conv-1'},
                (*user, 'action_items', 'old-open'): {
                    'conversation_id': 'conv-1',
                    'source': 'conversation',
                    'updated_at': datetime.now(timezone.utc),
                    'description': 'Send the draft',
                    'due_at': DUE,
                    'completed': False,
                },
            }
        )
        monkeypatch.setattr(action_item_refresh, 'get_firestore_client', lambda: store)
        monkeypatch.setattr(action_items, 'bump_action_items_list_version', MagicMock())
        monkeypatch.setattr(action_items, '_purge_proactivity_source', MagicMock())
        monkeypatch.setattr(action_item_refresh, 'notify', MagicMock())
        return store.rows

    @staticmethod
    def tasks(rows):
        return {path[-1]: row['description'] for path, row in rows.items() if path[2] == 'action_items'}

    def test_failed_vector_batch_after_commit_stops_rewrite_delivery(self, monkeypatch, writer, rows):
        monkeypatch.setattr(writer, 'vector_index_available', lambda: True)

        def failed_batch(uid, items):
            assert self.tasks(rows) == {items[0]['action_item_id']: 'Send the budget'}
            return 0

        writer.upsert_action_item_vectors_batch.side_effect = failed_batch
        with pytest.raises(
            RuntimeError, match='Action item vector batch upsert failed for uid=uid-1 conversation=conv-1'
        ):
            writer._write_action_items('uid-1', _conversation())
        writer.submit_with_context.assert_not_called()

    @pytest.mark.parametrize('available, indexed', [(False, 0), (True, 1)])
    def test_disabled_or_successful_vector_batch_allows_delivery(self, monkeypatch, writer, rows, available, indexed):
        monkeypatch.setattr(writer, 'vector_index_available', lambda: available)
        writer.upsert_action_item_vectors_batch.return_value = indexed
        writer._write_action_items('uid-1', _conversation())
        writer.upsert_action_item_vectors_batch.assert_called_once()
        writer.submit_with_context.assert_called_once()

    def test_a_live_conversation_gets_the_new_tasks_in_place_of_its_old_ones(self, writer, rows):
        writer._write_action_items("uid-1", _conversation())
        assert list(self.tasks(rows).values()) == ['Send the budget'] and 'old-open' not in self.tasks(rows)
        writer.sync_action_item_reminder.assert_called_once()

    def test_a_kept_task_is_rescheduled_once_and_only_dropped_rows_are_cancelled(self, writer, rows):
        tasks = ('users', 'uid-1', 'action_items')
        rows[(*tasks, 'kept')] = {**rows[(*tasks, 'old-open')], 'description': 'Send the budget'}
        writer._write_action_items('uid-1', _conversation())
        assert self.tasks(rows) == {'kept': 'Send the budget'}
        writer.sync_action_item_reminder.assert_called_once_with(
            user_id='uid-1', action_item_id='old-open', description='', completed=True, due_at=None
        )
        writer.send_action_item_data_message.assert_called_once_with(
            user_id='uid-1',
            action_item_id='kept',
            description='Send the budget',
            due_at=DUE.isoformat(),
            completed=False,
            status='active',
            deleted=False,
        )

    def test_old_tasks_stay_while_the_marker_cannot_be_read(self, monkeypatch, writer, rows):
        down = MagicMock(side_effect=ServiceUnavailable('down'))
        monkeypatch.setattr(action_item_refresh, 'conversation_tombstoned', down)
        with pytest.raises(ServiceUnavailable):
            writer._write_action_items("uid-1", _conversation())
        assert self.tasks(rows) == {'old-open': 'Send the draft'}
        writer.delete_action_item_vectors_batch.assert_not_called()
        writer.sync_action_item_reminder.assert_not_called()

    def test_a_deleted_conversation_gets_no_new_tasks_in_place_of_its_old_ones(self, writer, rows):
        rows[('users', 'uid-1', 'deleted_conversations', 'conv-1')] = {}
        writer._write_action_items("uid-1", _conversation())
        assert self.tasks(rows) == {'old-open': 'Send the draft'}
        writer.delete_action_item_vectors_batch.assert_not_called()
        writer.sync_action_item_reminder.assert_not_called()
        writer.emit_product_event.assert_not_called()
