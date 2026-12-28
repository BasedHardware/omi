"""Tests for transactional tombstone/hidden write guards on action_items updates and routers."""

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import action_items as action_items_db
from database.action_items import BatchMutationResult, FirestoreActionItems
from database.space_store import FirestoreSpaceStore
from models.action_item import ActionItemUpdateRequest
from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_REASON
from routers import action_items as action_items_router
from routers import developer as developer_router
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

UID = 'user-tombstone-guard'
TASK_ID = 'task-1'
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def _task_path(task_id: str = TASK_ID) -> tuple[str, ...]:
    return ('users', UID, 'action_items', task_id)


@pytest.fixture(autouse=True)
def _isolate_side_effects(monkeypatch):
    monkeypatch.setattr(action_items_db, 'fenced_action_item_commit', lambda uid: nullcontext())
    monkeypatch.setattr(action_items_db, 'bump_action_items_list_version', MagicMock())
    monkeypatch.setattr(action_items_db, 'mirror_completion_to_conversation', MagicMock())
    monkeypatch.setattr(action_items_db, '_record_followup_completion', MagicMock())


TOMBSTONE_VARIANTS = [
    ('soft_deleted', {'description': 'Old', 'completed': False, 'deleted': True}),
    ('hidden', {'description': 'Old', 'completed': False, 'hidden': True}),
    ('suppressed', {'description': 'Old', 'completed': False, 'suppressed': True}),
    ('quarantined_flag', {'description': 'Old', 'completed': False, QUARANTINE_FIELD: True}),
    ('quarantined_reason', {'description': 'Old', 'completed': False, 'home_hidden_reason': QUARANTINE_REASON}),
]


class TestUpdateDocumentTombstoneGuard:
    @pytest.mark.parametrize('label,stored_row', TOMBSTONE_VARIANTS)
    def test_non_linked_update_refuses_tombstone_and_writes_nothing(self, monkeypatch, label, stored_row):
        client = StrictFirestore({_task_path(): dict(stored_row)})
        monkeypatch.setattr(action_items_db, 'db', client)

        result = action_items_db.update_action_item(UID, TASK_ID, {'description': 'Mutated', 'completed': True})

        assert result is False, label
        assert client.rows[_task_path()] == stored_row
        action_items_db.bump_action_items_list_version.assert_not_called()
        action_items_db.mirror_completion_to_conversation.assert_not_called()
        action_items_db._record_followup_completion.assert_not_called()

    @pytest.mark.parametrize('label,stored_row', TOMBSTONE_VARIANTS)
    def test_noop_patch_on_tombstone_still_returns_false(self, monkeypatch, label, stored_row):
        row = {**stored_row, 'completed': True, 'status': 'completed'}
        client = StrictFirestore({_task_path(): dict(row)})
        monkeypatch.setattr(action_items_db, 'db', client)

        result = action_items_db.update_action_item(UID, TASK_ID, {'description': 'Old', 'completed': True})

        assert result is False, label
        assert client.rows[_task_path()] == row
        action_items_db._record_followup_completion.assert_not_called()

    @pytest.mark.parametrize('label,stored_row', TOMBSTONE_VARIANTS)
    def test_linked_update_refuses_tombstone_before_relationship_validation(self, monkeypatch, label, stored_row):
        client = StrictFirestore({_task_path(): dict(stored_row)})
        monkeypatch.setattr(action_items_db, 'db', client)
        validate = MagicMock(side_effect=AssertionError('must not validate relationship for tombstone'))
        monkeypatch.setattr(action_items_db, 'validate_task_relationship_in_transaction', validate)

        result = action_items_db.update_action_item(UID, TASK_ID, {'goal_id': 'goal-1', 'description': 'Mutated'})

        assert result is False, label
        assert client.rows[_task_path()] == stored_row
        validate.assert_not_called()
        action_items_db.bump_action_items_list_version.assert_not_called()

    @pytest.mark.parametrize('linked', [False, True])
    def test_external_transaction_update_refuses_tombstone_with_zero_writes(self, monkeypatch, linked):
        stored_row = {'description': 'Deleted', 'completed': False, 'deleted': True}
        client = StrictFirestore({_task_path(): dict(stored_row)})
        if linked:
            monkeypatch.setattr(
                action_items_db,
                'validate_task_relationship_in_transaction',
                MagicMock(side_effect=AssertionError('must not validate')),
            )

        tx = client.transaction()
        tx._begin()
        repo = FirestoreActionItems(UID, firestore_client=client, transaction=tx)
        patch = {'goal_id': 'goal-1', 'description': 'Mutated'} if linked else {'description': 'Mutated'}

        assert repo.update_document(TASK_ID, patch) is False
        assert tx.updates == []
        assert tx.has_written is False
        assert client.rows[_task_path()] == stored_row
        action_items_db.bump_action_items_list_version.assert_not_called()

    def test_expected_chat_state_update_refuses_tombstone(self, monkeypatch):
        stored_row = {'description': 'Deleted', 'completed': False, 'deleted': True}
        client = StrictFirestore({_task_path(): dict(stored_row)})
        apply_update = MagicMock(side_effect=AssertionError('must not call chat_edits.apply_update'))
        monkeypatch.setattr(action_items_db.chat_edits, 'apply_update', apply_update)

        repo = FirestoreActionItems(UID, firestore_client=client)
        state = {'before': {'description': 'Deleted', 'completed': False}}
        assert repo.update_document(TASK_ID, {'description': 'Mutated'}, expected_chat_state=state) is False
        apply_update.assert_not_called()
        assert client.rows[_task_path()] == stored_row

    def test_concurrent_soft_delete_before_transaction_read_is_rejected(self, monkeypatch):
        """Simulate a delete landing after outer dispatch but before the transaction reads the doc."""
        client = StrictFirestore({_task_path(): {'description': 'Live', 'completed': False}})
        monkeypatch.setattr(action_items_db, 'db', client)

        original_transaction = client.transaction

        def transaction_with_concurrent_delete(*args, **kwargs):
            client.rows[_task_path()]['deleted'] = True
            return original_transaction(*args, **kwargs)

        monkeypatch.setattr(client, 'transaction', transaction_with_concurrent_delete)

        result = action_items_db.update_action_item(UID, TASK_ID, {'description': 'Stale edit', 'completed': True})

        assert result is False
        assert client.rows[_task_path()] == {'description': 'Live', 'completed': False, 'deleted': True}
        action_items_db.bump_action_items_list_version.assert_not_called()

    def test_live_document_update_and_soft_delete_still_succeed(self, monkeypatch):
        client = StrictFirestore({_task_path(): {'description': 'Live', 'completed': False}})
        monkeypatch.setattr(action_items_db, 'db', client)

        assert action_items_db.update_action_item(UID, TASK_ID, {'description': 'Updated'}) is True
        assert client.rows[_task_path()]['description'] == 'Updated'

        # Soft-deleting a live task via update_document must still be permitted.
        assert action_items_db.update_action_item(UID, TASK_ID, {'deleted': True, 'deleted_at': NOW}) is True
        assert client.rows[_task_path()]['deleted'] is True

        # Any subsequent update to the newly created tombstone must be rejected.
        assert action_items_db.update_action_item(UID, TASK_ID, {'description': 'Zombie'}) is False
        assert client.rows[_task_path()]['description'] == 'Updated'

    def test_port_update_refuses_tombstone(self):
        stored_row = {'description': 'Deleted', 'completed': False, 'deleted': True}
        client = StrictFirestore({_task_path(): dict(stored_row)})
        store = FirestoreSpaceStore(UID, firestore_client=client)

        changed = store.run(lambda tx: tx.action_items.update(TASK_ID, {'description': 'Zombie'}))

        assert changed is False
        assert client.rows[_task_path()] == stored_row


class TestBatchUpdateTombstoneGuard:
    def test_update_documents_treats_deleted_and_hidden_as_missing(self, monkeypatch):
        client = StrictFirestore(
            {
                _task_path('live'): {'description': 'Live', 'sort_order': 1},
                _task_path('deleted'): {'description': 'Deleted', 'sort_order': 2, 'deleted': True},
                _task_path('hidden'): {'description': 'Hidden', 'sort_order': 3, 'hidden': True},
                _task_path('suppressed'): {'description': 'Suppressed', 'sort_order': 4, 'suppressed': True},
                _task_path('quarantined'): {'description': 'Quarantined', 'sort_order': 5, QUARANTINE_FIELD: True},
                _task_path('deleted-noop'): {'description': 'Deleted noop', 'sort_order': 6, 'deleted': True},
            }
        )
        monkeypatch.setattr(action_items_db, 'db', client)

        entries = [
            SimpleNamespace(id='live', sort_order=10, indent_level=None),
            SimpleNamespace(id='deleted', sort_order=20, indent_level=1),
            SimpleNamespace(id='hidden', sort_order=30, indent_level=None),
            SimpleNamespace(id='suppressed', sort_order=40, indent_level=None),
            SimpleNamespace(id='quarantined', sort_order=50, indent_level=None),
            SimpleNamespace(id='absent', sort_order=60, indent_level=None),
            SimpleNamespace(id='deleted-noop', sort_order=None, indent_level=None),
        ]

        result = action_items_db.batch_update_action_items(UID, entries)

        assert isinstance(result, BatchMutationResult)
        assert result.updated_ids == ['live']
        assert result.missing_ids == ['deleted', 'hidden', 'suppressed', 'quarantined', 'absent']
        assert result.noop_ids == ['deleted-noop']
        assert len(client.transactions) == 1
        assert len(client.transactions[0].updates) == 1
        assert client.rows[_task_path('live')]['sort_order'] == 10
        assert client.rows[_task_path('deleted')]['sort_order'] == 2
        assert client.rows[_task_path('hidden')]['sort_order'] == 3
        assert client.rows[_task_path('suppressed')]['sort_order'] == 4
        assert client.rows[_task_path('quarantined')]['sort_order'] == 5

    def test_update_documents_chunks_at_500_per_transaction(self, monkeypatch):
        rows = {_task_path(f't-{i}'): {'description': f'Task {i}', 'sort_order': i} for i in range(501)}
        client = StrictFirestore(rows)
        monkeypatch.setattr(action_items_db, 'db', client)

        entries = [SimpleNamespace(id=f't-{i}', sort_order=i + 1000, indent_level=None) for i in range(501)]
        result = action_items_db.batch_update_action_items(UID, entries)

        assert len(result.updated_ids) == 501
        assert result.missing_ids == []
        assert result.noop_ids == []
        assert len(client.transactions) == 2
        assert len(client.transactions[0].updates) == 500
        assert len(client.transactions[1].updates) == 1

    def test_sync_update_documents_treats_deleted_and_hidden_as_missing(self, monkeypatch):
        client = StrictFirestore(
            {
                _task_path('live'): {'description': 'Live', 'completed': False},
                _task_path('deleted-export'): {'description': 'Deleted export', 'completed': False, 'deleted': True},
                _task_path('deleted-complete'): {
                    'description': 'Deleted complete',
                    'completed': False,
                    'deleted': True,
                },
                _task_path('hidden'): {'description': 'Hidden', 'completed': False, 'hidden': True},
                _task_path('suppressed'): {'description': 'Suppressed', 'completed': False, 'suppressed': True},
                _task_path('quarantined'): {'description': 'Quarantined', 'completed': False, QUARANTINE_FIELD: True},
            }
        )
        monkeypatch.setattr(action_items_db, 'db', client)

        updates = [
            {'id': 'live', 'data': {'exported': True, 'export_platform': 'apple_reminders'}},
            {'id': 'deleted-export', 'data': {'exported': True, 'export_platform': 'apple_reminders'}},
            {'id': 'deleted-complete', 'data': {'completed': True, 'completed_at': NOW}},
            {'id': 'hidden', 'data': {'description': 'Zombie'}},
            {'id': 'suppressed', 'data': {'description': 'Zombie'}},
            {'id': 'quarantined', 'data': {'completed': True}},
            {'id': 'absent', 'data': {'description': 'Zombie'}},
        ]

        result = action_items_db.batch_sync_update_action_items(UID, updates)

        assert result.updated_ids == ['live']
        assert result.missing_ids == [
            'deleted-export',
            'deleted-complete',
            'hidden',
            'suppressed',
            'quarantined',
            'absent',
        ]
        assert len(client.transactions) == 1
        assert len(client.transactions[0].updates) == 1
        assert client.rows[_task_path('live')]['exported'] is True
        assert 'exported' not in client.rows[_task_path('deleted-export')]
        assert client.rows[_task_path('deleted-complete')]['completed'] is False
        assert client.rows[_task_path('hidden')]['description'] == 'Hidden'
        action_items_db._record_followup_completion.assert_not_called()
        action_items_db.mirror_completion_to_conversation.assert_called_once_with(UID, 'live', None)

    def test_sync_update_documents_chunks_at_100_and_all_hidden_writes_nothing(self, monkeypatch):
        rows = {_task_path(f's-{i}'): {'description': f'Sync {i}', 'completed': False} for i in range(101)}
        client = StrictFirestore(rows)
        monkeypatch.setattr(action_items_db, 'db', client)

        updates = [{'id': f's-{i}', 'data': {'exported': True}} for i in range(101)]
        result = action_items_db.batch_sync_update_action_items(UID, updates)

        assert len(result.updated_ids) == 101
        assert result.missing_ids == []
        assert len(client.transactions) == 2
        assert len(client.transactions[0].updates) == 100
        assert len(client.transactions[1].updates) == 1

        hidden_client = StrictFirestore({_task_path('h-1'): {'description': 'Hidden', 'deleted': True}})
        monkeypatch.setattr(action_items_db, 'db', hidden_client)
        action_items_db.bump_action_items_list_version.reset_mock()
        hidden_result = action_items_db.batch_sync_update_action_items(
            UID, [{'id': 'h-1', 'data': {'description': 'Zombie'}}]
        )
        assert hidden_result.updated_ids == []
        assert hidden_result.missing_ids == ['h-1']
        assert len(hidden_client.transactions) == 1
        assert hidden_client.transactions[0].updates == []
        assert hidden_client.transactions[0].has_written is False
        action_items_db.bump_action_items_list_version.assert_not_called()


class TestRouterConcurrentTombstoneReturns404Not500:
    def test_patch_action_item_returns_404_when_update_returns_false(self, monkeypatch):
        monkeypatch.setattr(
            action_items_router,
            '_get_valid_action_item',
            lambda uid, tid: {'id': tid, 'description': 'Live', 'completed': False},
        )
        monkeypatch.setattr(action_items_router.task_links, 'validate_task_links', lambda *a, **kw: None)
        monkeypatch.setattr(action_items_router.action_items_db, 'update_action_item', lambda *a, **kw: False)

        with pytest.raises(HTTPException) as exc_info:
            action_items_router.update_action_item(
                TASK_ID,
                ActionItemUpdateRequest(description='Edit'),
                uid=UID,
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Action item not found'

    def test_patch_action_item_returns_404_when_post_read_missing(self, monkeypatch):
        monkeypatch.setattr(
            action_items_router,
            '_get_valid_action_item',
            lambda uid, tid: {'id': tid, 'description': 'Live', 'completed': False},
        )
        monkeypatch.setattr(action_items_router.task_links, 'validate_task_links', lambda *a, **kw: None)
        monkeypatch.setattr(action_items_router.action_items_db, 'update_action_item', lambda *a, **kw: True)
        monkeypatch.setattr(action_items_router.action_items_db, 'get_action_item', lambda *a, **kw: None)

        with pytest.raises(HTTPException) as exc_info:
            action_items_router.update_action_item(
                TASK_ID,
                ActionItemUpdateRequest(completed=True),
                uid=UID,
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Action item not found'

    def test_toggle_completion_returns_404_when_update_returns_false(self, monkeypatch):
        monkeypatch.setattr(
            action_items_router,
            '_get_valid_action_item',
            lambda uid, tid: {'id': tid, 'description': 'Live', 'completed': False},
        )
        monkeypatch.setattr(action_items_router.action_items_db, 'mark_action_item_completed', lambda *a, **kw: False)

        with pytest.raises(HTTPException) as exc_info:
            action_items_router.toggle_action_item_completion(TASK_ID, completed=True, uid=UID)

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Action item not found'

    def test_developer_patch_returns_404_when_update_returns_false(self, monkeypatch):
        monkeypatch.setattr(
            developer_router.action_items_db,
            'get_action_item',
            lambda uid, tid: {'id': tid, 'description': 'Live', 'completed': False, 'is_locked': False},
        )
        monkeypatch.setattr(developer_router.action_items_db, 'update_action_item', lambda *a, **kw: False)

        with pytest.raises(HTTPException) as exc_info:
            developer_router.update_action_item(
                TASK_ID,
                developer_router.UpdateActionItemRequest(description='Edit'),
                uid=UID,
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Action item not found'

    def test_developer_patch_returns_404_when_post_read_missing(self, monkeypatch):
        reads = iter([{'id': TASK_ID, 'description': 'Live', 'completed': False, 'is_locked': False}, None])
        monkeypatch.setattr(developer_router.action_items_db, 'get_action_item', lambda uid, tid: next(reads))
        monkeypatch.setattr(developer_router.action_items_db, 'update_action_item', lambda *a, **kw: True)

        with pytest.raises(HTTPException) as exc_info:
            developer_router.update_action_item(
                TASK_ID,
                developer_router.UpdateActionItemRequest(description='Edit'),
                uid=UID,
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Action item not found'
