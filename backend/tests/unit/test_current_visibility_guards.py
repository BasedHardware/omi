"""Owner-scoped visibility checks using stored conversation records."""

from hashlib import sha256
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import _client, conversation_markers, processing_attention, review_change_sources, review_store
from database import folders as repository
from models.action_item import EvidenceRef
from routers import folders, pending_work, staged_tasks
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_staged_tasks_review_controls import _candidate
from utils.action_item_visibility import visible_action_items, visible_projection

OWNER = ('users', 'u')
MARKER = (*OWNER, 'deleted_conversations', 'c')


@pytest.fixture
def store(monkeypatch):
    db = StrictFirestore(
        {
            MARKER: {'id': 'c'},
            (*OWNER, 'conversations', 'c'): {'id': 'c', 'status': 'completed', 'summary_retryable': True},
        }
    )
    monkeypatch.setattr(_client, 'db', db)
    monkeypatch.setattr(review_store, 'client', lambda: db)
    return db


def test_claim(store):
    with pytest.raises(processing_attention.ClaimRejected, match='not_found'):
        processing_attention.claim_in_transaction(store.transaction(), store.document('users/u/conversations/c'), 'u')


def test_replay(store, monkeypatch):
    key = 'visibility'
    store.rows[(*OWNER, 'processing_retry_batches', sha256(key.encode()).hexdigest())] = {
        'response': {'operations': [{'id': 'item'}], 'remaining': 0}
    }
    store.rows[(*OWNER, 'processing_attention_items', 'item')] = {'conversation_id': 'c'}
    monkeypatch.setattr(pending_work, 'db', store)
    monkeypatch.setattr(processing_attention, 'list_items', lambda uid: [])
    monkeypatch.setattr(
        processing_attention,
        'items_ref',
        lambda uid: store.document('users/u').collection('processing_attention_items'),
    )
    monkeypatch.setattr(pending_work, 'run_transactional', lambda db, fn: fn.to_wrap(db.transaction()))
    result = pending_work.retry_all(pending_work.RetryAllRequest(idempotency_key=key), None, 'u')
    assert result['operations'] == []


@pytest.fixture
def folder_io(store, monkeypatch):
    store.rows[(*OWNER, 'folders', 'f')] = {'id': 'f'}
    monkeypatch.setattr(repository, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(folders.history_gate, 'HistoryGate', lambda uid: MagicMock(hides=lambda row: False))
    read = MagicMock(side_effect=lambda uid, key, **kw: {'id': key})
    monkeypatch.setattr(folders.conversations_db, 'get_conversation', read)
    write = MagicMock(side_effect=lambda uid, part, folder: len(part))
    monkeypatch.setattr(repository, 'bulk_move_conversations_to_folder', write)
    return read, write


@pytest.mark.parametrize('phase', ['before', 'after', 'bulk'])
def test_folder(store, folder_io, monkeypatch, phase):
    read, bulk = folder_io
    if phase == 'after':
        del store.rows[MARKER]

        def move(*args):
            store.rows[MARKER] = {'id': 'c'}
            return True

        monkeypatch.setattr(repository, 'move_conversation_to_folder', move)
    with pytest.raises(HTTPException) as raised:
        if phase == 'bulk':
            folders.bulk_move_conversations('f', folders.BulkMoveConversationsRequest(conversation_ids=['c']), 'u')
        else:
            folders.move_conversation_to_folder('c', folders.MoveConversationRequest(folder_id=None), 'u')
    assert raised.value.status_code == 404
    bulk.assert_not_called()
    assert read.call_count == (2 if phase == 'after' else 1)
    if phase == 'before':
        assert len(store.transactions) == 1 and not store.transactions[0].has_written


def test_candidate(store, monkeypatch):
    candidate = _candidate('t')
    candidate.evidence_refs = [EvidenceRef(kind='conversation', id='c', scope='canonical')]
    monkeypatch.setattr(staged_tasks, 'load_compatibility_candidates', lambda *a: [candidate])
    monkeypatch.setattr(staged_tasks, '_active_historical_rows', lambda uid: [])
    assert staged_tasks._merged_staged_projection('u', account_generation=7) == []


def test_change(store, monkeypatch):
    row = {'change': {'refs': [{'type': 'conversation', 'id': 'c'}]}}
    with pytest.raises(review_store.ReviewConflict):
        review_change_sources.require_visible_change('u', row, store.transaction())


def test_merge_visibility(store):
    task = {'conversation_id': 'c'}
    assert visible_action_items('u', [task]) == []
    store.rows[MARKER]['kept_by_merge'] = True
    linked = {'provenance': [{'kind': 'conversation', 'id': 'c'}]}
    assert visible_action_items('u', [task, linked]) == [linked]


def test_projection(store):
    event = MagicMock()
    event.model_dump.return_value = {'evidence_refs': [{'kind': 'conversation', 'id': 'c'}]}
    assert visible_projection('u', [{'conversation_id': 'c'}, {}], [event]) == ([{}], [], False)


def test_folder_parts(folder_io, monkeypatch):
    ids = [str(i) for i in range(451)]
    request = folders.BulkMoveConversationsRequest(conversation_ids=[*ids, '0'])
    read, write = folder_io
    check = MagicMock(return_value={'450'})
    monkeypatch.setattr(conversation_markers, 'deleted_ids', check)
    with pytest.raises(HTTPException) as raised:
        folders.bulk_move_conversations('f', request, 'u')
    assert raised.value.status_code == 404
    write.assert_not_called()
    check.return_value = set()
    read.reset_mock()
    assert folders.bulk_move_conversations('f', request, 'u')['moved_count'] == 451
    assert read.call_count == 451
    assert [call.args[1] for call in write.call_args_list] == [ids[:240], ids[240:]]
    write.side_effect = lambda uid, part, folder: len(part) - 1
    with pytest.raises(HTTPException) as raised:
        folders.bulk_move_conversations('f', request, 'u')
    assert raised.value.status_code == 404


def test_a_partly_answered_move_check_changes_nothing(store, monkeypatch):
    get_all = store.get_all
    monkeypatch.setattr(store, 'get_all', lambda refs, **kw: list(get_all(refs, **kw))[:1])
    store.rows[(*OWNER, 'conversations', 'alias')] = {'id': 'c'}
    repo = repository.FirestoreFolders('u', firestore_client=store, transaction=store.transaction())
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


@pytest.mark.parametrize('transactional', [True, False])
def test_review_task_visibility(store, monkeypatch, transactional):
    store.rows[(*OWNER, 'action_items', 't')] = {'conversation_id': 'c'}
    row = {'change': {'refs': [{'type': 'task', 'id': 't'}]}}

    def read():
        return review_change_sources.without_marked(
            'u', [row], transaction=store.transaction() if transactional else None
        )

    assert read() == []
    store.rows[MARKER]['kept_by_merge'] = True
    assert read() == []
    store.rows[(*OWNER, 'action_items', 't')] = {'provenance': [{'kind': 'conversation', 'id': 'c'}]}
    assert read() == [row]


def test_bulk_move_masks(store, monkeypatch):

    store.rows[(*OWNER, 'conversations', 'c')]['transcript_segments'] = [{'text': 'synthetic'}]
    reads = MagicMock(wraps=store.get_all)
    monkeypatch.setattr(store, 'get_all', reads)
    tx = store.transaction()
    repo = repository.FirestoreFolders('u', firestore_client=store, transaction=tx)
    assert repo.bulk_move_conversations(['c'], 'f') == 0
    assert 'folder_id' not in store.rows[(*OWNER, 'conversations', 'c')]
    assert len(reads.call_args_list) == 2
    for call in reads.call_args_list:
        assert call.kwargs['transaction'] is tx
        assert 'id' in call.kwargs['field_paths']
        assert 'transcript_segments' not in call.kwargs['field_paths']


def test_malformed_reference(store):
    assert conversation_markers.list_visibility('u', ['a/b', 'c']) == ({'a/b', 'c'}, set())
    assert visible_action_items('u', [{'conversation_id': 'a/b'}, {'conversation_id': 'c'}, {}]) == [{}]


def test_stored_reference(store):
    store.rows[(*OWNER, 'conversations', 'alias')] = {'id': 'c'}
    assert conversation_markers.linked_deleted_in(store.transaction(), store.document('users/u'), 'alias')
