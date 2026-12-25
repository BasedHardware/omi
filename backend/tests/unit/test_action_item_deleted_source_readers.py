"""A task whose source conversation was deleted is left out of the ID list, Reminders sync and chat tools."""

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.action_items as action_items_db
from database.conversation_markers import ConversationMarkersUnavailable
import routers.action_items as routes
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore
from utils.other import endpoints
from utils.retrieval.tool_services import action_items as service
from utils.retrieval.tools import action_item_tools as chat

UID = 'user-1'
VISIBLE = ['from-live', 'manual']
CONFIG = {'configurable': {'user_id': UID}}


def _task(task_id, source, **fields):
    return {'id': task_id, 'description': f'task {task_id}', 'completed': False, 'conversation_id': source, **fields}


def _tasks(**fields):
    return [
        _task('from-live', 'live', **fields),
        _task('from-deleted', 'gone', **fields),
        _task('from-deleted-too', 'gone', **fields),
        _task('manual', None, **fields),
    ]


@pytest.fixture
def markers():
    """The deletion records, plus every batch of conversation IDs that was looked up."""

    class Markers:
        def __init__(self):
            self.lookups = []

        def read(self, uid, ids, **kwargs):
            assert uid == UID
            self.lookups.append(sorted(set(ids)))
            return {'gone'} & set(ids)

    fake = Markers()
    with patch('database.conversation_markers.deleted_ids', fake.read):
        yield fake


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[endpoints.get_current_user_uid] = lambda: UID
    with TestClient(app) as http:
        yield http


@pytest.fixture
def stored(monkeypatch):
    def store(rows):
        db = FakeFirestore()
        for row in rows:
            fields = {key: value for key, value in row.items() if key != 'id'}
            db.collection('users').document(UID).collection('action_items').document(row['id']).set(fields)
        monkeypatch.setattr(action_items_db, 'db', db)
        monkeypatch.setattr(action_items_db, 'get_firestore_client', lambda: db)

    return store


@pytest.mark.parametrize('completed', [False, True])
def test_id_list_leaves_out_tasks_from_deleted_conversations(client, stored, markers, completed):
    stored(_tasks(completed=completed))
    response = client.get(f'/v1/action-items/ids?completed={str(completed).lower()}')
    assert response.status_code == 200
    assert response.json()['ids'] == VISIBLE
    assert markers.lookups == [['gone', 'live']]


def test_pending_sync_leaves_out_tasks_from_deleted_conversations(client, stored, markers):
    exported = {'exported': True, 'export_platform': 'apple_reminders', 'apple_reminder_id': 'reminder'}
    stored(
        _tasks(sync_requested=True)
        + [_task('synced-live', 'live', **exported), _task('synced-deleted', 'gone', **exported)]
    )
    body = client.get('/v1/action-items/pending-sync').json()
    assert [item['id'] for item in body['pending_export']] == VISIBLE
    assert [item['id'] for item in body['synced_items']] == ['synced-live']
    assert markers.lookups == [['gone', 'live']]


def test_chat_tool_leaves_out_tasks_from_deleted_conversations(monkeypatch, markers):
    monkeypatch.setattr(chat.action_items_db, 'get_action_items', lambda **kwargs: _tasks())
    result = chat.get_action_items_tool.func(limit=4, config=CONFIG)
    assert 'task from-live' in result and 'task manual' in result
    assert 'from-deleted' not in result
    # Four rows filled the page before two were hidden, so later rows may exist.
    assert '2 shown; more may exist' in result.splitlines()[0]
    assert markers.lookups == [['gone', 'live']]


def test_tools_text_and_sources_leave_out_tasks_from_deleted_conversations(monkeypatch, markers):
    monkeypatch.setattr(service.action_items_db, 'get_action_items', lambda **kwargs: _tasks())
    monkeypatch.setattr('database.notifications.get_user_time_zone', lambda uid: 'UTC')
    sources = []
    result = service.get_action_items_text(uid=UID, source_sink=sources)
    assert '2 total' in result
    assert 'from-deleted' not in result
    assert [source['source_id'] for source in sources] == VISIBLE
    assert markers.lookups == [['gone', 'live']]


def test_id_list_fails_when_deletion_records_cannot_be_read(client, stored):
    stored(_tasks())
    with patch('database.conversation_markers.deleted_ids', side_effect=ConversationMarkersUnavailable()):
        assert client.get('/v1/action-items/ids?completed=false').status_code == 503


def test_id_list_fails_when_only_some_sources_were_checked(client, stored, monkeypatch):
    def partly_checked(uid, rows, *, budget):
        budget.mark_partial()
        return rows[:1]

    stored(_tasks())
    monkeypatch.setattr(routes, 'visible_action_items', partly_checked)
    assert client.get('/v1/action-items/ids?completed=false').status_code == 503
