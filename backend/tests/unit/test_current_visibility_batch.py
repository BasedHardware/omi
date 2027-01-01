"""Check the conversation's current visibility before returning linked items."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from database import conversation_markers as markers
from utils.agent_capabilities import reads
from utils.action_item_visibility import visible_action_items, visible_projection


@pytest.mark.parametrize('task', [{}, None])
def test_dream_budget(monkeypatch, task):
    budget = MagicMock()
    error = markers.MarkerReadUnavailable()
    error.__cause__ = TimeoutError()
    monkeypatch.setattr(markers, 'deleted_ids', MagicMock(side_effect=error))
    with pytest.raises(reads.ListReadBudgetExhausted):
        reads._marked_sources('u', ['c'], budget, task)
    budget.mark_exhausted.assert_called_once_with('deadline')


def test_probe():
    client = MagicMock()
    collection = client.collection.return_value.document.return_value.collection.return_value
    probe = collection.select.return_value.limit.return_value.stream
    probe.return_value = []
    assert markers.deleted_ids('u', ['a', 'b'], client=client, compact=True) == set()
    probe.assert_called_once()
    client.get_all.assert_not_called()
    probe.return_value = [SimpleNamespace(id='b')]
    collection.where.return_value.select.return_value.stream.return_value = [SimpleNamespace(id='b')]
    assert markers.deleted_ids('u', ['a', 'b'], client=client, compact=True) == {'b'}


def test_budget():
    client = MagicMock()
    client.get_all.side_effect = TimeoutError()
    reserve = MagicMock(return_value=0.5)
    with pytest.raises(markers.ConversationMarkersUnavailable):
        markers.deleted_ids('u', ['c'], client=client, compact=True, reserve=reserve)
    reserve.assert_called_once_with(1)
    client.get_all.assert_called_once()


def test_dream_memory(monkeypatch):
    memory = SimpleNamespace(evidence=[{'conversation_id': 'c'}])
    monkeypatch.setattr(reads, 'read_canonical_memory_item', lambda *args, **kwargs: memory)
    monkeypatch.setattr(reads, 'filter_canonical_default_visible_items', lambda *args, **kwargs: [memory])
    monkeypatch.setattr(reads, 'memory_item_to_memorydb', lambda *args: pytest.fail('unexpected projection'))
    monkeypatch.setattr(markers, 'deleted_ids', lambda uid, ids, **kwargs: set(ids) & {'c'})
    assert reads.read_record('u', 'memory_items/m') is None


def test_all_links_and_primary(monkeypatch, intact_conversation_sources):

    monkeypatch.setattr(markers, 'deleted_ids', lambda *a, **kw: {'c'})
    mixed = {'provenance': [{'kind': 'conversation', 'id': key} for key in ('c', 'other')]}
    primary = {**mixed, 'conversation_id': 'c'}
    single = {'provenance': mixed['provenance'][:1]}
    assert visible_action_items('u', [mixed, primary, single]) == [{'provenance': mixed['provenance'][1:]}]


def test_partial_projection_preserves_standalone(monkeypatch):

    monkeypatch.setattr(markers, 'deleted_ids', MagicMock(side_effect=markers.MarkerReadUnavailable()))
    assert visible_projection('u', [{'conversation_id': 'c'}, {}], []) == ([{}], [], True)


@pytest.mark.parametrize('bad', ['invalid', [None], [{'kind': 'conversation'}]])
def test_source_shape(bad):
    rows = [{'provenance': bad}, {}]
    assert visible_action_items('u', rows) == rows


@pytest.mark.parametrize('merged', [False, True])
def test_event_sources(monkeypatch, merged, intact_conversation_sources):
    refs = [{'kind': 'conversation', 'id': 'c'}]
    if not merged:
        refs.append({'kind': 'conversation', 'id': 'other'})

    def check(uid, ids, **kwargs):
        if merged:
            kwargs['merged'].add('c')
        return {'c'}

    monkeypatch.setattr(markers, 'deleted_ids', check)
    event = MagicMock()
    event.model_dump.return_value = {'evidence_refs': refs}
    assert visible_projection('u', [], [event]) == ([], [event], False)
