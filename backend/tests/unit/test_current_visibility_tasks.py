"""Check the conversation's current visibility before returning linked items."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from database import conversation_markers as markers, review_change_sources, review_queue
from routers import staged_tasks
from utils.agent_capabilities import reads
from utils.retrieval.tool_services import action_items
from utils.retrieval.tools import action_item_tools


@pytest.fixture(autouse=True)
def checked(monkeypatch):
    monkeypatch.setattr(markers, 'deleted_ids', lambda uid, ids, **kwargs: set(ids) & {'c'})


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr(
        action_items.action_items_db,
        'get_action_items',
        lambda *a, **kw: [{'id': 't', 'description': 'sample', 'conversation_id': 'c'}],
    )
    monkeypatch.setattr(action_items, 'clock_for_uid', MagicMock())
    monkeypatch.setattr(action_item_tools, 'clock_for_config', MagicMock())


def test_task_tool(chat):
    sink = []
    result = action_items.get_action_items_text('u', source_sink=sink)
    assert result.startswith('No') and sink == []


def test_chat_tool(chat):
    tool = action_item_tools.get_action_items_tool
    result = getattr(tool, 'func', tool)(config={'configurable': {'user_id': 'u'}})
    assert result.startswith('No')


@pytest.mark.parametrize('collection', ['action_items', 'candidates'])
def test_dream_task(monkeypatch, collection):
    row = (
        {'conversation_id': 'c'}
        if collection == 'action_items'
        else {'evidence_refs': [{'kind': 'conversation', 'id': 'c'}]}
    )
    monkeypatch.setattr(reads.action_items, 'get_action_item', lambda *args: row)
    candidate = SimpleNamespace(
        account_generation=0, status=SimpleNamespace(value='pending'), model_dump=lambda **kwargs: row
    )
    monkeypatch.setattr(reads.candidates, 'get_candidate', lambda *args: candidate)
    assert reads.read_record('u', collection + '/t', control_cache={'generation': 0}) is None


def test_review_queue():
    row = {'review_id': 'r', 'status': 'pending', 'candidate': {'evidence': [{'conversation_id': 'c'}]}}
    assert not any(review_queue._authoritative_canonical_review_page('u', [row]))


def test_change(monkeypatch):
    monkeypatch.setattr(review_change_sources, '_stored', lambda *args, **kwargs: {})
    monkeypatch.setattr(review_change_sources.store, 'client', MagicMock())
    row = {'change': {'refs': [{'type': 'conversation', 'id': 'c'}]}}
    assert review_change_sources.without_marked('u', [row]) == []


def test_staged(monkeypatch):
    monkeypatch.setattr(staged_tasks, 'load_compatibility_candidates', lambda *args: [])
    monkeypatch.setattr(staged_tasks, '_active_historical_rows', lambda uid: [{'id': 't', 'conversation_id': 'c'}])
    assert staged_tasks._merged_staged_projection('u', account_generation=0) == []


def test_task_tool_retry(chat, monkeypatch):
    monkeypatch.setattr(markers, 'deleted_ids', MagicMock(side_effect=markers.MarkerReadUnavailable()))
    sink = []
    assert action_items.get_action_items_text('u', source_sink=sink).startswith('Error retrieving action items')
    assert not sink


def test_full_page(chat):
    assert 'More tasks' in action_items.get_action_items_text('u', limit=1)


def test_update_visibility(chat, monkeypatch):
    monkeypatch.setattr(
        action_items.action_items_db, 'get_action_item', lambda *a: {'conversation_id': 'c', 'description': 'sample'}
    )
    monkeypatch.setattr(action_item_tools, 'resolve_edit_ref', lambda *a, **kw: ('t', None))
    write = MagicMock()
    monkeypatch.setattr(action_items.action_items_db, 'update_action_item', write)
    assert 'not found' in action_items.update_action_item_text('u', 't', completed=True)
    tool = action_item_tools.update_action_item_tool
    assert 'not found' in getattr(tool, 'func', tool)(
        action_item_id='t', completed=True, config={'configurable': {'user_id': 'u'}}
    )
    write.assert_not_called()
