"""Hermetic tests for post-commit dream dirty signaling on action item deletions/retirements.

Verifies `FirestoreActionItems.delete_document`, `delete_documents`,
`delete_conversation_documents`, and `retire_conversation_documents` (plus their
module-level wrappers) schedule `database.dream_dirty.notify` via
`self._post_commit(...)`, so:
1. Deletes signal `mark_dirty` with exact `('action_items', item_id)` refs.
2. Nonexistent `delete_document` calls do not signal.
3. Transactional deletes staged inside an owning `FirestoreSpaceStore` /
   `FirestoreSpaceTx` unit of work do NOT signal when the transaction rolls back,
   and signal strictly after commit when it succeeds.
"""

# pyright: reportUnusedFunction=false, reportPrivateUsage=false
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import fakeredis
import pytest

import database.action_item_versions as versions
import database.action_items as action_items_db
from database.space_store import FirestoreSpaceStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreTransaction


class _FakeDocRef:
    def __init__(self, doc_id: str, exists: bool = True):
        self.id = doc_id
        self._exists = exists

    def get(self, transaction=None):
        mock_snapshot = MagicMock()
        mock_snapshot.exists = self._exists
        mock_snapshot.id = self.id
        return mock_snapshot

    def delete(self):
        pass


class _FakeDoc:
    def __init__(self, doc_id: str):
        self.id = doc_id
        self.reference = _FakeDocRef(doc_id, exists=True)


class _FakeCollection:
    def __init__(self, existing_ids: set[str]):
        self.existing_ids = existing_ids

    def document(self, doc_id: str):
        return _FakeDocRef(doc_id, exists=(doc_id in self.existing_ids))

    def where(self, *args, **kwargs):
        return self

    def stream(self, transaction=None):
        return [_FakeDoc(doc_id) for doc_id in sorted(self.existing_ids)]


class _FakeDB:
    def __init__(self, existing_ids: set[str]):
        self.existing_ids = existing_ids

    def collection(self, name: str):
        col_mock = MagicMock()
        col_mock.document.return_value.collection.return_value = _FakeCollection(self.existing_ids)
        return col_mock

    def batch(self):
        batch_mock = MagicMock()
        batch_mock.delete.return_value = None
        batch_mock.update.return_value = None
        batch_mock.commit.return_value = None
        return batch_mock

    def transaction(self):
        return MagicMock()


@pytest.fixture(autouse=True)
def _stub_dependencies(monkeypatch: pytest.MonkeyPatch):
    """Keep tests hermetic by stubbing Redis fences, proactivity purge, and list version bumps."""
    fake_redis = fakeredis.FakeRedis()
    monkeypatch.setattr(versions, '_redis', lambda: fake_redis)
    monkeypatch.setattr(action_items_db, 'bump_action_items_list_version', lambda uid: None)
    monkeypatch.setattr(action_items_db, '_purge_proactivity_source', lambda uid, item_id: None)
    monkeypatch.setattr(action_items_db, 'fenced_action_item_commit', lambda uid: nullcontext())


def test_delete_action_item_triggers_dream_dirty_signal(monkeypatch: pytest.MonkeyPatch):
    """delete_action_item / FirestoreActionItems.delete_document signals dream_dirty on delete."""
    fake_db = _FakeDB(existing_ids={'task-123'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        success = action_items_db.delete_action_item('uid-user-1', 'task-123')
        assert success is True

        mock_mark_dirty.assert_called_once_with('uid-user-1', [('action_items', 'task-123')])


def test_delete_action_items_batch_triggers_dream_dirty_signal(monkeypatch: pytest.MonkeyPatch):
    """delete_action_items_batch / FirestoreActionItems.delete_documents signals all deleted IDs."""
    fake_db = _FakeDB(existing_ids={'task-1', 'task-2'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        deleted = action_items_db.delete_action_items_batch('uid-user-1', ['task-1', 'task-2'])
        assert deleted == ['task-1', 'task-2']

        mock_mark_dirty.assert_called_once_with('uid-user-1', [('action_items', 'task-1'), ('action_items', 'task-2')])


def test_delete_action_item_nonexistent_does_not_signal_dirty(monkeypatch: pytest.MonkeyPatch):
    """delete_action_item returning False (item absent) must not signal dream_dirty."""
    fake_db = _FakeDB(existing_ids=set())
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        success = action_items_db.delete_action_item('uid-user-1', 'nonexistent-task')
        assert success is False
        mock_mark_dirty.assert_not_called()


def test_delete_action_items_for_conversation_triggers_dream_dirty_signal(monkeypatch: pytest.MonkeyPatch):
    """delete_action_items_for_conversation / delete_conversation_documents notifies deleted item IDs."""
    fake_db = _FakeDB(existing_ids={'task-conv-1', 'task-conv-2'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        total = action_items_db.delete_action_items_for_conversation('uid-user-1', 'conv-100')
        assert total == 2

        mock_mark_dirty.assert_called_once_with(
            'uid-user-1', [('action_items', 'task-conv-1'), ('action_items', 'task-conv-2')]
        )


def test_retire_action_items_for_conversation_triggers_dream_dirty_signal(monkeypatch: pytest.MonkeyPatch):
    """retire_action_items_for_conversation / retire_conversation_documents notifies retired item IDs."""
    fake_db = _FakeDB(existing_ids={'task-retire-1', 'task-retire-2'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        total = action_items_db.retire_action_items_for_conversation('uid-user-1', 'conv-200', active_ids=[])
        assert total == 2

        mock_mark_dirty.assert_called_once_with(
            'uid-user-1', [('action_items', 'task-retire-1'), ('action_items', 'task-retire-2')]
        )


def test_delete_in_rolled_back_transaction_does_not_signal_dirty(monkeypatch: pytest.MonkeyPatch):
    """Transactional deletes inside FirestoreSpaceStore must not emit mark_dirty on rollback and must defer until commit."""
    uid = 'uid-tx-1'
    client = StrictFirestore(
        {
            ('users', uid, 'action_items', 'task-tx'): {'description': 'staged delete'},
            ('users', uid, 'action_items', 'task-tx-commit'): {'description': 'committed delete'},
        }
    )
    store = FirestoreSpaceStore(uid, firestore_client=client)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:

        def abort_after_delete(tx):
            assert tx.action_items.delete('task-tx') is True
            mock_mark_dirty.assert_not_called()
            raise RuntimeError('simulated rollback')

        with pytest.raises(RuntimeError, match='simulated rollback'):
            store.run(abort_after_delete)

        mock_mark_dirty.assert_not_called()

    # Now commit cleanly and prove mark_dirty fires strictly after _commit.
    events: list[str] = []
    orig_commit = StrictFirestoreTransaction._commit

    def tracking_commit(tx):
        events.append('commit')
        return orig_commit(tx)

    monkeypatch.setattr(StrictFirestoreTransaction, '_commit', tracking_commit)
    with patch('database.dream_dirty.mark_dirty', side_effect=lambda *a, **k: events.append('mark_dirty') or True):
        assert store.run(lambda tx: tx.action_items.delete('task-tx-commit')) is True

    assert events == ['commit', 'mark_dirty']
