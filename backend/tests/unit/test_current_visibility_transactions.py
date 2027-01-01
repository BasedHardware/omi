"""Check the conversation's current visibility before returning linked items."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import conversation_markers as markers, conversations, review_store
from routers import pending_work, review
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


@pytest.mark.parametrize('title', [True, False])
def test_edit(monkeypatch, title):
    row = ('users', 'u', 'conversations', 'c')
    db = StrictFirestore({row: {'id': 'other'}, ('users', 'u', 'deleted_conversations', 'other'): {'id': 'other'}})
    monkeypatch.setattr(conversations, 'db', db)
    monkeypatch.setattr(conversations.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(
        conversations, '_sync_conversation_search_index', lambda *args: pytest.fail('unexpected indexing')
    )
    edit = conversations.update_conversation_title if title else conversations.set_conversation_starred
    assert edit('u', 'c', 'Title' if title else True) is False
    assert db.rows[row] == {'id': 'other'}


@pytest.mark.parametrize('failure', [True, False])
def test_dismiss(monkeypatch, failure):
    item = ('users', 'u', 'processing_attention_items', 'item')
    db = StrictFirestore(
        {item: {'conversation_id': 'c', 'active': True}, ('users', 'u', 'deleted_conversations', 'c'): {'id': 'c'}}
    )
    monkeypatch.setattr(pending_work, 'db', db)
    monkeypatch.setattr(
        pending_work.store,
        'items_ref',
        lambda uid: db.collection('users').document(uid).collection('processing_attention_items'),
    )
    monkeypatch.setattr(pending_work.firestore, 'transactional', lambda fn: fn)
    if failure:
        monkeypatch.setattr(markers, 'deleted_in', MagicMock(side_effect=markers.MarkerReadUnavailable()))
    with pytest.raises(HTTPException) as error:
        pending_work.dismiss('item', 'u')
    assert error.value.status_code == (503 if failure else 404)
    assert db.rows[item]['active']


@pytest.mark.parametrize('failure', [True, False])
def test_answer(monkeypatch, failure):
    doc = {'state': 'answered', 'answer_hash': 'a', 'source': {'evidence_refs': [{'kind': 'conversation', 'id': 'c'}]}}
    monkeypatch.setattr(review_store, 'client', MagicMock())
    monkeypatch.setattr(review_store, 'decode_doc', lambda uid, row: doc)
    monkeypatch.setattr(
        review_store, 'run_with_transaction_contention_retry', lambda factory, fn, **kwargs: fn.to_wrap(MagicMock())
    )
    monkeypatch.setattr(
        markers,
        'deleted_in',
        MagicMock(side_effect=markers.MarkerReadUnavailable()) if failure else MagicMock(return_value=True),
    )
    with pytest.raises(HTTPException) as error:
        review._call(review_store.begin_answer, 'u', 'task:t', 'a')
    assert error.value.status_code == (503 if failure else 404)


def test_retry(monkeypatch):
    ref = MagicMock()
    ref.get.return_value.to_dict.return_value = {'conversation_id': 'c'}
    monkeypatch.setattr(pending_work.store, 'items_ref', lambda uid: MagicMock(document=lambda key: ref))
    monkeypatch.setattr(
        pending_work.store, 'claim', MagicMock(return_value=({'operation_id': 'o', 'state': 'in_progress'}, True))
    )
    monkeypatch.setattr(pending_work, 'run_claimed_retry', MagicMock(side_effect=markers.MarkerReadUnavailable()))
    with pytest.raises(HTTPException) as error:
        pending_work.retry('i', MagicMock(), 'u', None)
    assert error.value.status_code == 503


@pytest.mark.parametrize('merged', [False, True])
def test_answer_sources(monkeypatch, merged):
    db = StrictFirestore({('users', 'u', 'deleted_conversations', 'c'): {'kept_by_merge': merged}})
    refs = [{'kind': 'conversation', 'id': 'c'}]
    if not merged:
        refs.append({'kind': 'conversation', 'id': 'other'})
    db.rows[('users', 'u', 'review_answers', review_store.safe_id('task:t'))] = {
        'state': 'answered',
        'answer_hash': 'a',
        'source': {'evidence_refs': refs},
    }
    monkeypatch.setattr(review_store, 'client', lambda: db)
    assert review_store.begin_answer('u', 'task:t', 'a')['retry']
