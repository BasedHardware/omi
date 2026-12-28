"""Hermetic tests for post-commit dream dirty signaling on action item deletions/retirements.

Verifies all task deletion/retirement paths schedule `database.dream_dirty.notify`
strictly after Firestore commit:
1. Primary preserve-enabled `_remove()` path used by `delete_action_item` and
   `delete_action_items_batch` (signals only existing deleted IDs, never on rollback).
2. `FirestoreActionItems.delete_document`, `delete_documents`,
   `delete_conversation_documents`, and `retire_conversation_documents` (including
   preserve-disabled wrappers and per-batch signaling on 500-item failures).
3. `stage_write('delete')` defers until outer commit and emits nothing on rollback.
4. `purge()` calls `delete_documents(..., notify_dream=False)` so deleted owners skip
   wasted `mark_dirty` rounds.
"""

# pyright: reportUnusedFunction=false, reportPrivateUsage=false
from contextlib import nullcontext
from typing import Any, cast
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

    def to_dict(self):
        return {}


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

    def get_all(self, refs, field_paths=None, transaction=None):
        snaps = []
        for ref in refs:
            snap = MagicMock()
            snap.id = ref.id
            snap.exists = ref.id in self.existing_ids
            snap.reference = ref
            snap.to_dict.return_value = {'description': f'task {ref.id}'} if snap.exists else None
            snaps.append(snap)
        return snaps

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


def test_remove_primary_path_signals_only_existing_ids_after_commit(monkeypatch: pytest.MonkeyPatch):
    """Primary preserve-enabled wrappers route through _remove and signal only existing IDs after commit."""
    fake_db = _FakeDB(existing_ids={'task-1', 'task-2'})
    events: list[tuple[str, object]] = []
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: True)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    def run_tx(_db, fn):
        tx = MagicMock()
        result = fn(tx)
        events.append(('tx_committed', None))
        return result

    monkeypatch.setattr(action_items_db, 'run_in_transaction', run_tx)
    with patch(
        'database.dream_dirty.mark_dirty', side_effect=lambda u, refs: events.append(('mark_dirty', refs)) or True
    ):
        assert action_items_db.delete_action_item('uid-user-1', 'task-1') is True
        assert action_items_db.delete_action_items_batch('uid-user-1', ['task-2', 'task-absent']) == [
            'task-2',
            'task-absent',
        ]

    assert events == [
        ('tx_committed', None),
        ('mark_dirty', [('action_items', 'task-1')]),
        ('tx_committed', None),
        ('mark_dirty', [('action_items', 'task-2')]),
    ]


def test_remove_rollback_does_not_signal_dirty(monkeypatch: pytest.MonkeyPatch):
    """If run_in_transaction fails on _remove, mark_dirty must not fire."""
    fake_db = _FakeDB(existing_ids={'task-1'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: True)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    def fail_tx(_db, fn):
        fn(MagicMock())
        raise RuntimeError('tx aborted')

    monkeypatch.setattr(action_items_db, 'run_in_transaction', fail_tx)
    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        with pytest.raises(RuntimeError, match='tx aborted'):
            action_items_db.delete_action_item('uid-user-1', 'task-1')
        mock_mark_dirty.assert_not_called()


def test_remove_retry_after_lost_reply_retains_deleted_ids(monkeypatch: pytest.MonkeyPatch):
    """If attempt 1 read existing rows before a lost commit reply and attempt 2 sees none, attempt 1's IDs still signal."""
    fake_db = _FakeDB(existing_ids={'task-1'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: True)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    def retry_tx(_db, fn):
        fn(MagicMock())
        fake_db.existing_ids.clear()
        return fn(MagicMock())

    monkeypatch.setattr(action_items_db, 'run_in_transaction', retry_tx)
    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        assert action_items_db.delete_action_item('uid-user-1', 'task-1') is True
        mock_mark_dirty.assert_called_once_with('uid-user-1', [('action_items', 'task-1')])


def test_delete_action_item_triggers_dream_dirty_signal(monkeypatch: pytest.MonkeyPatch):
    """Preserve-disabled delete_action_item / FirestoreActionItems.delete_document signals dream_dirty on delete."""
    fake_db = _FakeDB(existing_ids={'task-123'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: False)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        success = action_items_db.delete_action_item('uid-user-1', 'task-123')
        assert success is True

        mock_mark_dirty.assert_called_once_with('uid-user-1', [('action_items', 'task-123')])


def test_delete_action_items_batch_triggers_dream_dirty_signal(monkeypatch: pytest.MonkeyPatch):
    """Preserve-disabled delete_action_items_batch / FirestoreActionItems.delete_documents signals all requested IDs."""
    fake_db = _FakeDB(existing_ids={'task-1', 'task-2'})
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: False)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        deleted = action_items_db.delete_action_items_batch('uid-user-1', ['task-1', 'task-2'])
        assert deleted == ['task-1', 'task-2']

        mock_mark_dirty.assert_called_once_with('uid-user-1', [('action_items', 'task-1'), ('action_items', 'task-2')])


def test_delete_action_item_nonexistent_does_not_signal_dirty(monkeypatch: pytest.MonkeyPatch):
    """delete_action_item returning False (item absent) must not signal dream_dirty on either path."""
    fake_db = _FakeDB(existing_ids=set())
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: False)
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


class _FailingSecondCommitDB:
    """Fake Firestore client whose second batch commit fails after the first succeeds."""

    def __init__(self, doc_ids: list[str]):
        self.doc_ids = doc_ids
        self.commit_calls = 0

    def collection(self, name: str):
        col_mock = MagicMock()
        col_mock.document.return_value.collection.return_value = self._action_items_col()
        return col_mock

    def _action_items_col(self):
        col = MagicMock()
        col.document.side_effect = lambda doc_id: _FakeDocRef(doc_id, exists=True)
        col.where.return_value.stream.side_effect = lambda transaction=None: [
            _FakeDoc(doc_id) for doc_id in self.doc_ids
        ]
        return col

    def batch(self):
        batch_mock = MagicMock()
        batch_mock.delete.return_value = None
        batch_mock.update.return_value = None

        def _commit():
            self.commit_calls += 1
            if self.commit_calls == 2:
                raise RuntimeError('simulated second commit failure')

        batch_mock.commit.side_effect = _commit
        return batch_mock


@pytest.mark.parametrize('operation', ['bulk_delete', 'conversation_delete', 'retire'])
def test_500_item_second_commit_failure_signals_only_first_499(monkeypatch: pytest.MonkeyPatch, operation: str):
    """Outside a transaction, commit 1 (499 IDs) signals once even if commit 2 fails; failed item gets no signal."""
    item_ids = [f'task-{i:03d}' for i in range(500)]
    fake_db = _FailingSecondCommitDB(item_ids)
    monkeypatch.setattr(action_items_db, 'db', fake_db)
    monkeypatch.setattr(action_items_db, 'action_item_refresh_preserve_enabled', lambda: False)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        with pytest.raises(RuntimeError, match='simulated second commit failure'):
            if operation == 'bulk_delete':
                action_items_db.delete_action_items_batch('uid-user-1', item_ids)
            elif operation == 'conversation_delete':
                action_items_db.delete_action_items_for_conversation('uid-user-1', 'conv-500')
            else:
                action_items_db.retire_action_items_for_conversation('uid-user-1', 'conv-500', active_ids=[])

        assert fake_db.commit_calls == 2
        mock_mark_dirty.assert_called_once_with('uid-user-1', [('action_items', i) for i in item_ids[:499]])


def test_500_item_transactional_bulk_delete_defers_and_drops_on_rollback(monkeypatch: pytest.MonkeyPatch):
    """A 500-item (499+1) transactional delete must defer both batch signals until outer commit and emit none on rollback."""
    uid = 'uid-tx-500'
    item_ids = [f'tx-{i:03d}' for i in range(500)]
    client = StrictFirestore({})
    store = FirestoreSpaceStore(uid, firestore_client=client)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:

        def abort_after_bulk_delete(tx):
            tx.action_items.delete_batch(item_ids)
            mock_mark_dirty.assert_not_called()
            raise RuntimeError('simulated bulk rollback')

        with pytest.raises(RuntimeError, match='simulated bulk rollback'):
            store.run(abort_after_bulk_delete)

        mock_mark_dirty.assert_not_called()

    events: list[tuple[str, int]] = []
    orig_commit = StrictFirestoreTransaction._commit

    def tracking_commit(tx):
        events.append(('commit', 0))
        return orig_commit(tx)

    def tracking_mark_dirty(_uid, refs):
        events.append(('mark_dirty', len(refs)))
        return True

    monkeypatch.setattr(StrictFirestoreTransaction, '_commit', tracking_commit)
    with patch('database.dream_dirty.mark_dirty', side_effect=tracking_mark_dirty):
        store.run(lambda tx: tx.action_items.delete_batch(item_ids))

    assert events == [('commit', 0), ('mark_dirty', 499), ('mark_dirty', 1)]


def test_stage_write_delete_defers_until_commit_and_drops_on_rollback(monkeypatch: pytest.MonkeyPatch):
    """stage_write('delete') emits dream dirty signal strictly after outer commit and never on rollback."""
    uid = 'uid-stage-1'
    client = StrictFirestore(
        {
            ('users', uid, 'action_items', 'task-stage-rb'): {'description': 'rollback delete'},
            ('users', uid, 'action_items', 'task-stage-ok'): {'description': 'committed delete'},
        }
    )
    store = FirestoreSpaceStore(uid, firestore_client=client)
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:

        def abort_after_stage_delete(tx):
            cast(Any, tx.action_items).stage_write('delete', 'task-stage-rb')
            mock_mark_dirty.assert_not_called()
            raise RuntimeError('stage rollback')

        with pytest.raises(RuntimeError, match='stage rollback'):
            store.run(abort_after_stage_delete)

        mock_mark_dirty.assert_not_called()

    events: list[str] = []
    orig_commit = StrictFirestoreTransaction._commit

    def tracking_commit(tx):
        events.append('commit')
        return orig_commit(tx)

    monkeypatch.setattr(StrictFirestoreTransaction, '_commit', tracking_commit)
    with patch('database.dream_dirty.mark_dirty', side_effect=lambda *a, **k: events.append('mark_dirty') or True):
        store.run(lambda tx: cast(Any, tx.action_items).stage_write('delete', 'task-stage-ok'))

    assert events == ['commit', 'mark_dirty']


def test_purge_skips_dream_dirty_signals(monkeypatch: pytest.MonkeyPatch):
    """Account purge suppresses mark_dirty signals when deleting the owner's action items."""
    fake_db = _FakeDB(existing_ids={'p1', 'p2'})
    monkeypatch.setattr('database.dream_dirty.mode', lambda: 'on')

    repo = action_items_db.FirestoreActionItems('uid-purge', firestore_client=fake_db)
    with patch('database.dream_dirty.mark_dirty') as mock_mark_dirty:
        repo.purge('uid-purge')
        mock_mark_dirty.assert_not_called()
