"""A task ticked outside its conversation is ticked in the conversation's own copy too."""

from types import SimpleNamespace
from unittest.mock import Mock

from database import action_items as items
from database import conversations


def test_ticking_a_task_ticks_the_conversations_copy(monkeypatch):
    task = {'id': 't', 'description': 'Buy water', 'conversation_id': 'c'}
    rows = [
        {'description': 'Buy water', 'completed': False},
        {'description': 'Call Dan', 'completed': False},
        {'description': 'Buy water', 'completed': False, 'target_task_id': 'another'},
    ]
    writes = []

    monkeypatch.setattr(items, 'get_action_item', lambda uid, key: dict(task))
    monkeypatch.setattr(conversations, 'get_conversation', lambda uid, cid: {'structured': {'action_items': rows}})
    monkeypatch.setattr(
        conversations, 'update_conversation_action_items', lambda uid, cid, new: writes.append((cid, new))
    )
    mirror = items._mirror_completion_to_conversation

    mirror('u', 't', True)
    ((cid, new),) = writes
    # The row with the task's wording follows it; a row linked to another task does not.
    assert cid == 'c' and [row['completed'] for row in new] == [True, False, False]
    assert new[0]['completed_at'] is not None

    # Already in step, or a write that was not about completion: the conversation is left alone.
    mirror('u', 't', True)
    mirror('u', 't', None)
    assert len(writes) == 1

    # The store hands over the row it had already read, and the task is not read again.
    monkeypatch.setattr(items, 'get_action_item', lambda uid, key: 1 / 0)
    mirror('u', 't', False, dict(task))
    assert writes[-1][1][0]['completed'] is False and writes[-1][1][0]['completed_at'] is None

    # A task of no conversation, a recording row, a deleted conversation and one that cannot be read:
    # nothing is written, nothing raised.
    mirror('u', 't', True, {'id': 't', 'description': 'Buy water'})
    for stored in ({'recording': True}, {'deleted': True}):
        row = {'structured': {'action_items': [{'description': 'Buy water', 'completed': False}]}, **stored}
        monkeypatch.setattr(conversations, 'get_conversation', lambda uid, cid, row=row: row)
        mirror('u', 't', True, dict(task))
    monkeypatch.setattr(conversations, 'get_conversation', lambda uid, cid: 1 / 0)
    mirror('u', 't', True, dict(task))
    assert len(writes) == 2


def test_completing_a_task_through_the_store_updates_its_conversation(monkeypatch):
    row = {'description': 'Buy water', 'completed': False, 'conversation_id': 'c'}
    ref = Mock()
    ref.get.side_effect = lambda **kwargs: SimpleNamespace(exists=True, to_dict=lambda: dict(row))
    fake = SimpleNamespace(
        collection=lambda _: SimpleNamespace(
            document=lambda _: SimpleNamespace(collection=lambda _: SimpleNamespace(document=lambda _: ref))
        ),
        transaction=Mock(),
    )
    monkeypatch.setattr(items, 'db', fake)
    monkeypatch.setattr(items, 'bump_action_items_list_version', Mock())
    monkeypatch.setattr(items, '_record_followup_completion', Mock())
    rows = [{'description': 'Buy water', 'completed': False}]
    monkeypatch.setattr(conversations, 'get_conversation', lambda uid, cid: {'structured': {'action_items': rows}})
    written = Mock()
    monkeypatch.setattr(conversations, 'update_conversation_action_items', written)

    assert items.mark_action_item_completed('owner', 'task', True) is True

    ref.update.assert_called_once()
    (uid, conversation_id, new), _ = written.call_args
    assert (uid, conversation_id) == ('owner', 'c')
    assert new[0]['completed'] is True and new[0]['completed_at'] is not None
