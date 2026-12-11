"""Duplicate merge uses canonical supersede; undo keeps two direct-user tails."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from database import review_changes, review_memory_changes, review_memory_merges as merges, review_store
from models.product_memory import MemoryItem, MemoryTier
from utils.agent_capabilities import reads as dream_reads
from models.review import ReviewChange
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)
UID = 'synthetic-memory-owner'


def memory(key, content):
    return MemoryItem(
        memory_id=key,
        uid=UID,
        version=1,
        tier='long_term',
        status='active',
        processing_state='processed',
        content=content,
        source_state='active',
        sensitivity_labels=[],
        visibility='private',
        user_asserted=True,
        captured_at=NOW,
        updated_at=NOW,
        ledger_schema_version='knowledge_ledger.v1',
        kind='fact',
        intent_backed=True,
        ledger_commit_id="synthetic-ledger-commit",
        ledger_sequence=1,
        write_reason="direct_user_statement",
    )


def test_merge_supersedes_both_original_facts_with_evidence(monkeypatch):
    first, second = memory('one', 'Synthetic fact'), memory('two', 'Duplicate synthetic fact')
    captured = []
    monkeypatch.setattr(merges.store, 'client', lambda: object())
    monkeypatch.setattr(
        merges, 'save_ledger_write', lambda uid, write, **kw: captured.append((uid, write, kw)) or 'merged'
    )
    assert (
        merges._merge(UID, [first.model_dump(), second.model_dump()], 'Synthetic combined fact', 'stable-action')
        == 'merged'
    )
    write = captured[0][1]
    assert write.supersedes == ['one', 'two']
    assert write.provenance.action_id == 'stable-action'
    assert captured[0][2]['required_source_item'] == first


@pytest.mark.parametrize('superseded', [False, True])
def test_undo_appends_two_tails_and_blocks_reapply(monkeypatch, superseded):
    originals = [memory('one', 'First synthetic fact'), memory('two', 'Second synthetic fact')]
    current = memory('merged', 'Synthetic merged fact')
    change = ReviewChange(change_id='synthetic-change', kind='merge_memories', title='Merge duplicates', created_at=NOW)
    data = {
        'change': change.model_dump(mode='python'),
        'created_at': NOW,
        'memory_merge': True,
        'edit_key': 'dream:merge_memories:stable',
        'memory_edit': {'content': current.content},
        'phase': 'applied',
        'before': [row.model_dump() for row in originals],
        'active_memory_ids': ['merged'],
    }
    ref_key = ('users', UID, 'review_changes', review_store.safe_id(change.change_id))
    database = StrictFirestore(
        {ref_key: review_store.encode_doc(UID, data), ('users', UID, 'memory_items', 'merged'): current.model_dump()}
    )
    monkeypatch.setattr(review_store, 'client', lambda: database)
    monkeypatch.setattr(merges.firestore, 'transactional', lambda fn: fn)
    captured = []
    monkeypatch.setattr(
        merges, 'amend_user_fact', lambda *a, **kw: captured.append(('first', a, kw)) or 'restored-first'
    )

    def save_second(*args, **kwargs):
        captured.append(('second', args, kwargs))
        if superseded:
            ref = review_store.user(UID).collection('review_changes').document(review_store.safe_id(change.change_id))
            database.transaction().update(ref, {'revision': 2, 'phase': 'applied', 'active_memory_ids': ['redo']})
        return 'restored-second'

    monkeypatch.setattr(merges, 'save_fact', save_second)
    if superseded:
        with pytest.raises(review_store.ReviewConflict, match='Merge reversal changed'):
            merges.set_undone(UID, change.change_id, True, data)
        journal = review_store.decode_doc(UID, database.rows[ref_key])
        assert journal['active_memory_ids'] == ['redo']
        assert journal['change']['undone'] is False
        return
    result = merges.set_undone(UID, change.change_id, True, data)
    assert result.undone
    assert captured[0][1][2] == originals[0].content
    assert captured[1][1][1] == originals[1].content
    assert captured[0][2]['write_reason'].value == 'direct_user_statement'
    assert captured[1][2]['write_reason'].value == 'direct_user_statement'
    assert captured[1][2]['user_asserted'] is True
    journal = review_store.decode_doc(UID, database.rows[ref_key])
    assert journal['active_memory_ids'] == ['restored-first', 'restored-second']
    assert ('users', UID, 'review_do_not_redo', review_store.safe_id(data['edit_key'])) in database.rows
    # Repeating the completed request performs no additional canonical writes.
    merges.set_undone(UID, change.change_id, True, journal)
    assert len(captured) == 2


def test_completed_edit_retry_keeps_the_committed_journal(monkeypatch):
    from utils.memory import canonical_memory_adapter, knowledge_ledger

    active = memory('one', 'Synthetic fact')
    change = ReviewChange(change_id='synthetic-edit', kind='other', title='Edit', created_at=NOW)
    data = {
        'change': change.model_dump(mode='python'),
        'edit_key': 'synthetic-edit',
        'memory_edit': {'content': 'Edited synthetic fact'},
        'before': active.model_dump(),
        'source': active.model_dump(),
        'active_memory_id': active.memory_id,
        'phase': 'undo',
        'revision': 1,
    }
    ref_key = ('users', UID, 'review_changes', review_store.safe_id(change.change_id))
    database = StrictFirestore({ref_key: review_store.encode_doc(UID, data)})
    monkeypatch.setattr(review_store, 'client', lambda: database)
    monkeypatch.setattr(review_memory_changes.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(canonical_memory_adapter, 'read_canonical_memory_item', lambda *a, **kw: active)

    def finish_elsewhere(*args, **kwargs):
        ref = review_store.user(UID).collection('review_changes').document(review_store.safe_id(change.change_id))
        settled = {'change': dict(data['change'], undone=True), 'phase': 'applied', 'active_memory_id': 'committed'}
        database.transaction().update(ref, review_store.encode_doc(UID, settled))
        return 'late'

    monkeypatch.setattr(knowledge_ledger, 'amend_user_fact', finish_elsewhere)

    assert review_memory_changes.set_memory_undone(UID, change.change_id, True, data).undone
    assert review_store.decode_doc(UID, database.rows[ref_key])['active_memory_id'] == 'committed'


def test_review_change_routes_duplicate_fact_edit_to_merge_journal(monkeypatch):
    change = ReviewChange(change_id='synthetic-change', kind='merge_memories', title='Merge duplicates', created_at=NOW)
    edit = review_memory_changes.MemoryEdit(
        memory_id='one', duplicate_memory_id='two', content='Synthetic combined fact'
    )
    captured = []
    monkeypatch.setattr(review_changes.store, 'require_enabled', lambda uid=None: None)
    monkeypatch.setattr(merges, 'record_merge', lambda *args, **kwargs: captured.append(args) or change)

    assert review_changes.record_agent_change(UID, change, [], edit_key='stable-merge', memory_edit=edit) == change
    assert captured == [(UID, change, edit, 'stable-merge')]


def test_review_change_routes_merge_undo_to_merge_journal(monkeypatch):
    change = ReviewChange(change_id='synthetic-change', kind='merge_memories', title='Merge duplicates', created_at=NOW)
    data = {
        'created_at': NOW,
        'change': change.model_dump(mode='python'),
        'memory_edit': {'memory_id': 'one'},
        'memory_merge': True,
    }

    class Ref:
        def get(self):
            return SimpleNamespace(to_dict=lambda: data)

    monkeypatch.setattr(
        review_changes.store,
        'user',
        lambda _uid: SimpleNamespace(collection=lambda _name: SimpleNamespace(document=lambda _key: Ref())),
    )
    captured = []
    monkeypatch.setattr(merges, 'set_undone', lambda *args, **kwargs: captured.append(args) or change)

    assert review_changes.set_undone(UID, change.change_id, True, now=NOW) == change
    assert captured == [(UID, change.change_id, True, data)]


def test_dream_reads_do_not_surface_archived_canonical_items(monkeypatch):
    archived = memory('archived', 'Synthetic private archive').model_copy(update={'tier': MemoryTier.archive})
    monkeypatch.setattr(dream_reads, 'read_canonical_memory_item', lambda *a, **kw: archived)
    monkeypatch.setattr(dream_reads, 'memory_item_to_memorydb', lambda *a: pytest.fail('archive projected'))
    assert dream_reads.read_record(UID, 'memory_items/archived') is None
