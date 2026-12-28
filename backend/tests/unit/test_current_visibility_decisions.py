"""Decisions on a memory change whose linked conversation goes away part way."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import _client, conversation_markers, review_memory_changes, review_memory_merges, review_queue
from database import folders, review_store
from models.review import ReviewChange
from routers import memories, staged_tasks
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_dream_memory_merge import NOW, UID, memory
from utils.memory import canonical_memory_adapter, knowledge_ledger

OWNER = ('users', UID)
MARKER = (*OWNER, 'deleted_conversations', 'c')
REF = [{'type': 'conversation', 'id': 'c', 'label': 'Synthetic'}]


@pytest.fixture
def store(monkeypatch):
    db = StrictFirestore({(*OWNER, 'conversations', 'c'): {'id': 'c'}})
    monkeypatch.setattr(_client, 'db', db)
    monkeypatch.setattr(review_store, 'client', lambda: db)
    return db


@pytest.mark.parametrize('merged', [False, True])
def test_a_written_memory_always_settles_its_change(store, monkeypatch, merged):
    one = memory('one', 'Synthetic fact')
    change = ReviewChange(change_id='edit', kind='other', title='Edit', created_at=NOW).model_dump(mode='python')
    data = {
        'change': {**change, 'refs': REF},
        'edit_key': 'edit',
        'memory_edit': {'content': 'Edited fact'},
        'before': [one.model_dump()] * 2 if merged else one.model_dump(),
        'active_memory_id': 'one',
        'active_memory_ids': ['one'],
        'phase': 'applied',
    }
    key = (*OWNER, 'review_changes', review_store.safe_id('edit'))
    store.rows[key] = review_store.encode_doc(UID, data)
    store.rows[(*OWNER, 'memory_items', 'one')] = one.model_dump()

    def write(*args, **kwargs):
        store.rows[MARKER] = {'id': 'c'}
        return 'two'

    module = review_memory_merges if merged else knowledge_ledger
    monkeypatch.setattr(module, 'amend_user_fact', write)
    monkeypatch.setattr(review_memory_merges, 'save_fact', write)
    monkeypatch.setattr(canonical_memory_adapter, 'read_canonical_memory_item', lambda *args, **kwargs: one)
    undo = review_memory_merges.set_undone if merged else review_memory_changes.set_memory_undone
    with pytest.raises(review_store.ReviewConflict):
        undo(UID, 'edit', True, data)
    saved = review_store.decode_doc(UID, store.rows[key])
    assert saved['phase'] == 'applied' and saved['change']['undone']
    assert saved['active_memory_ids' if merged else 'active_memory_id'] == (['two', 'two'] if merged else 'two')
    with pytest.raises(review_store.ReviewConflict):
        undo(UID, 'edit', False, saved)


@pytest.mark.parametrize('source', [{'evidence': [{'conversation_id': 'c'}]}, {'source_conversation_id': 'c'}])
@pytest.mark.parametrize('state', ['visible', 'gone', 'unreadable'])
def test_a_review_decision_needs_its_conversation(store, monkeypatch, state, source):
    candidate = {'id': 'f', **source}
    item = {'review_id': 'r', 'status': 'pending', 'candidate': candidate}
    store.rows[(*OWNER, 'memory_review_queue', 'r')] = item
    if state == 'gone':
        store.rows[MARKER] = {'id': 'c'}
    monkeypatch.setattr(review_queue, 'db', store)
    if state == 'unreadable':

        def fail(*args, **kwargs):
            raise conversation_markers.ConversationMarkersUnavailable()

        monkeypatch.setattr(conversation_markers, 'deleted_ids', fail)
    written = []
    monkeypatch.setattr(review_queue, 'append_resolution_commit', lambda *args: written.append(args) or {})
    monkeypatch.setattr(review_queue, '_persist_non_active_review_resolution', lambda *args: None)
    request = memories.ReviewResolutionRequest(decision='accept')
    if state == 'visible':
        assert memories.resolve_memory_review_item('r', request, UID)['status'] == 'resolved'
        assert len(written) == 1
        return
    with pytest.raises(HTTPException) as raised:
        memories.resolve_memory_review_item('r', request, UID)
    assert raised.value.status_code == (404 if state == 'gone' else 503)
    assert not written


def test_a_partly_answered_move_check_changes_nothing(store, monkeypatch):
    get_all = store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, **kw: list(get_all(refs, **kw))[:1])
    store.rows[MARKER] = {'id': 'c'}
    store.rows[(*OWNER, 'conversations', 'alias')] = {'id': 'c'}
    repo = folders.FirestoreFolders(UID, firestore_client=store, transaction=store.transaction())
    with pytest.raises(conversation_markers.MarkerReadUnavailable):
        repo.bulk_move_conversations(['alias'], 'f')
    assert 'folder_id' not in store.rows[(*OWNER, 'conversations', 'alias')]


def test_a_partial_projection_is_not_an_empty_one(monkeypatch):
    monkeypatch.setattr(staged_tasks, '_control', lambda uid: MagicMock(account_generation=7))
    monkeypatch.setattr(staged_tasks, 'load_compatibility_candidates', lambda *args: [])
    monkeypatch.setattr(staged_tasks, '_active_historical_rows', lambda uid: [])
    monkeypatch.setattr(staged_tasks, 'visible_projection', lambda *args: ([], [], True))
    monkeypatch.setattr(staged_tasks, 'load_projection', lambda uid, generation, loader: loader())
    with pytest.raises(HTTPException) as raised:
        staged_tasks.promote_staged_task('u')
    assert raised.value.status_code == 503
