import sys
from datetime import datetime, timezone
from types import ModuleType, SimpleNamespace

import pytest

from models.conversation import DeleteActionItemRequest, UpdateActionItemDescriptionRequest
from models.structured import ActionItem
from routers import conversations as conversations_router

UID = 'uid-conversation-task-delete'
DUE = datetime(2026, 9, 22, 15, tzinfo=timezone.utc)


def _delete_task(monkeypatch, tasks, description='Send the budget', rows=None, completed=False, stored=None):
    cancelled = []
    deleted = []
    vectors = []
    conversation = SimpleNamespace(
        structured=SimpleNamespace(action_items=rows or [ActionItem(description=description)])
    )
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda uid, cid: conversation)
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda convo: convo)
    monkeypatch.setattr(
        conversations_router.conversations_db,
        'update_conversation_action_items',
        lambda uid, cid, items: stored.extend(items) if stored is not None else None,
    )
    monkeypatch.setattr(
        conversations_router.action_items_db, 'get_action_items_by_conversation', lambda uid, cid: list(tasks)
    )
    monkeypatch.setattr(
        conversations_router.action_items_db, 'delete_action_item', lambda uid, item_id: deleted.append(item_id)
    )
    monkeypatch.setattr(conversations_router, 'delete_action_item_vector', lambda uid, item_id: vectors.append(item_id))
    notifications = ModuleType('utils.notifications')
    notifications.sync_action_item_reminder = lambda **kwargs: cancelled.append(kwargs)
    monkeypatch.setitem(sys.modules, 'utils.notifications', notifications)

    conversations_router.delete_action_item(
        DeleteActionItemRequest(description=description, completed=completed), 'conv-1', uid=UID
    )
    return deleted, cancelled, vectors


def test_deleting_a_conversation_task_cancels_its_reminder(monkeypatch):
    deleted, cancelled, vectors = _delete_task(
        monkeypatch, [{'id': 'task-1', 'description': 'Send the budget', 'due_at': DUE, 'completed': False}]
    )

    assert deleted == ['task-1']
    assert vectors == ['task-1']
    assert cancelled == [
        {'user_id': UID, 'action_item_id': 'task-1', 'description': '', 'completed': True, 'due_at': None}
    ]


def test_tasks_without_an_armed_reminder_send_nothing(monkeypatch):
    deleted, cancelled, vectors = _delete_task(
        monkeypatch,
        [
            {'id': 'no-due', 'description': 'Send the budget', 'due_at': None, 'completed': False},
            {'id': 'done', 'description': 'Send the budget', 'due_at': DUE, 'completed': True},
            {'id': 'other', 'description': 'Book the venue', 'due_at': DUE, 'completed': False},
        ],
    )

    assert deleted == ['no-due', 'done']
    assert vectors == ['no-due', 'done']
    assert cancelled == []


def _twins(linked):
    rows = [
        ActionItem(description='Call Sam', completed=False, target_task_id='open' if linked else None),
        ActionItem(description='Call Sam', completed=True, target_task_id='done' if linked else None),
    ]
    tasks = [
        {'id': 'done', 'description': 'Call Sam', 'due_at': None, 'completed': True},
        {'id': 'open', 'description': 'Call Sam', 'due_at': None, 'completed': False},
    ]
    return rows, tasks


@pytest.mark.parametrize('linked', [True, False])
@pytest.mark.parametrize('completed,removed', [(False, 'open'), (True, 'done')])
def test_deleting_one_of_two_equal_tasks_keeps_the_other(monkeypatch, linked, completed, removed):
    rows, tasks = _twins(linked)
    stored = []

    deleted, _, _ = _delete_task(monkeypatch, tasks, 'Call Sam', rows=rows, completed=completed, stored=stored)

    assert deleted == [removed]
    assert [row['completed'] for row in stored] == [not completed]


@pytest.mark.parametrize('linked', [True, False])
@pytest.mark.parametrize('idx,renamed_row,renamed_task', [('1', 1, 'done'), ('0', 0, 'open'), ('9', 0, 'open')])
def test_editing_one_of_two_equal_tasks_changes_only_that_one(monkeypatch, linked, idx, renamed_row, renamed_task):
    rows, tasks = _twins(linked)
    stored, renamed = [], []
    conversation = SimpleNamespace(structured=SimpleNamespace(action_items=rows))
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda uid, cid: conversation)
    monkeypatch.setattr(conversations_router, 'deserialize_conversation', lambda convo: convo)
    monkeypatch.setattr(
        conversations_router.conversations_db,
        'update_conversation_action_items',
        lambda uid, cid, items: stored.extend(items),
    )
    monkeypatch.setattr(
        conversations_router.action_items_db, 'get_action_items_by_conversation', lambda uid, cid: list(tasks)
    )
    monkeypatch.setattr(
        conversations_router.action_items_db, 'update_action_item', lambda uid, item_id, data: renamed.append(item_id)
    )

    conversations_router.update_action_item_description(
        'conv-1',
        UpdateActionItemDescriptionRequest(old_description='Call Sam', description='Call Sam at noon'),
        SimpleNamespace(path_params={'action_item_idx': idx}),
        uid=UID,
    )

    assert [i for i, row in enumerate(stored) if row['description'] == 'Call Sam at noon'] == [renamed_row]
    assert renamed == [renamed_task]
