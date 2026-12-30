"""Check the conversation's current visibility before returning linked items."""

from typing import Any
from unittest.mock import MagicMock
import pytest

from database import conversation_markers as markers, conversation_task_links as links, home_feed
from tests.unit.test_home_feed import store, conversation, drain
from tests.unit import test_conversation_task_filter as tasks


@pytest.fixture
def checked(monkeypatch):
    def check(uid, ids, **kwargs):
        return set(ids) & {'c', 'previous'}

    monkeypatch.setattr(markers, 'deleted_ids', check)


def test_home_partial(monkeypatch, store):
    store.put('users/u/conversations/c', conversation())
    drain(store)
    monkeypatch.setattr(markers, 'deleted_ids', MagicMock(side_effect=markers.MarkerReadUnavailable()))
    page = home_feed.feed('u', firestore_client=store)
    assert page['incomplete'] and page['items'] == []


def test_home(checked, store):
    store.put('users/u/conversations/c', conversation())
    drain(store)
    assert home_feed.feed('u', firestore_client=store)['items'] == []


def test_browse(checked, monkeypatch):
    doc = MagicMock(id='c')
    doc.to_dict.return_value = tasks.row('c')
    monkeypatch.setattr(links, 'budgeted_stream_iter', lambda *args: [doc])
    monkeypatch.setattr(links, 'document_data_with_revision', lambda doc: doc.to_dict())
    monkeypatch.setattr(links, 'encode_cursor', lambda *args: 'next')
    monkeypatch.setattr(links, 'is_visible_conversation', lambda *args, **kwargs: True)
    monkeypatch.setattr(links, 'prepare_conversation_for_read', lambda row, *args, **kwargs: row)
    result = links.browse_candidate_page(
        'u',
        tasks.TaskConversationPageRequest(),
        after=None,
        scope='s',
        budget=tasks.budget(),
        firestore_client=MagicMock(),
    )
    assert result == ([('next', None)], False)


def test_rating(checked, monkeypatch):
    from routers import users

    monkeypatch.setattr(users, 'get_conversation_summary_rating_score', lambda key: {'uid': 'u', 'value': 1})
    monkeypatch.setattr(users.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {'id': 'c'})
    assert users.get_memory_summary_rating('c', 'u') == {'has_rating': False}


@pytest.mark.asyncio
@pytest.mark.parametrize('checked_count', [0, 1])
async def test_browse_checkpoint(monkeypatch, checked_count):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic')
    docs = [MagicMock(id=str(i)) for i in range(3)]
    for doc in docs:
        doc.to_dict.return_value = tasks.row(doc.id)
    monkeypatch.setattr(links, 'budgeted_stream_iter', lambda *args: docs)
    monkeypatch.setattr(links, 'document_data_with_revision', lambda doc: doc.to_dict())
    monkeypatch.setattr(links, 'encode_cursor', lambda stamp, key, scope: key)
    monkeypatch.setattr(links, 'prepare_conversation_for_read', lambda row, *args, **kwargs: row)
    monkeypatch.setattr(markers, 'list_visibility', lambda *a, **kw: (set(), {d.id for d in docs[checked_count:]}))
    budget = tasks.budget()
    filters = tasks.TaskConversationPageRequest()
    calls = []

    async def browse(after, scope):
        calls.append(after)
        assert len(calls) == 1
        return links.browse_candidate_page(
            'u', filters, after=after, scope=scope, budget=budget, firestore_client=MagicMock()
        )

    callbacks: dict[str, Any] = tasks.source([tasks.row(i) for i in range(3)], {'1', '2'})
    page = tasks.task_conversation_page(
        'u',
        filters,
        budget=budget,
        browse_page=browse,
        search_page=callbacks['search_page'],
        presence=callbacks['presence'],
    )
    if not checked_count:
        with pytest.raises(tasks.TaskFilterUnavailable):
            await page
        return
    result = await page
    assert result['partial'] and result['next_cursor']
    resumed = await tasks.task_conversation_page(
        'u', filters.model_copy(update={'cursor': result['next_cursor']}), budget=tasks.budget(), **callbacks
    )
    assert [row['id'] for row in resumed['items']] == ['1', '2']
