"""Conversation-scoped Ask Omi never selects the Home session, or vice versa."""

from unittest.mock import MagicMock, Mock

import database.chat as chat_db
import pytest
import routers.chat as chat_router
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from utils import chat_turn

from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

SOURCE = ('users', 'owner', 'conversations', 'dinner')
THREAD = ('users', 'owner', 'chat_sessions', 'conv_dinner')


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch):
    client = StrictFirestore({SOURCE: {'id': 'dinner'}, (*SOURCE[:3], 'walk'): {'id': 'walk'}})
    monkeypatch.setattr(chat_db, 'get_firestore_client', lambda: client)
    return client


@pytest.fixture
def calls():
    return Mock(
        get_chat_session=Mock(return_value={'id': 'home'}),
        get_messages=Mock(return_value=[]),
        clear_chat=Mock(return_value=None),
        initial_message_util=Mock(
            return_value={
                'id': 'greeting',
                'text': 'Hello',
                'sender': 'ai',
                'type': 'text',
                'created_at': '2026-12-12T00:00:00Z',
            }
        ),
    )


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, store: StrictFirestore, calls: Mock):
    app = FastAPI()
    app.include_router(chat_router.router)
    for route in chat_router.router.routes:
        if isinstance(route, APIRoute) and route.path == '/v2/messages':
            for dep in route.dependant.dependencies:
                if dep.name == 'uid':
                    assert dep.call is not None
                    app.dependency_overrides[dep.call] = lambda: 'owner'
    monkeypatch.setattr(chat_db, 'get_chat_session', calls.get_chat_session)
    monkeypatch.setattr(chat_db, 'get_messages', calls.get_messages)
    monkeypatch.setattr(chat_db, 'clear_chat', calls.clear_chat)
    monkeypatch.setattr(chat_router, 'delete_session_files', Mock())
    monkeypatch.setattr(chat_router, 'initial_message_util', calls.initial_message_util)
    return TestClient(app)


def test_resume_does_not_replace_links_or_enter_the_home_index(store: StrictFirestore):
    first = chat_db.get_or_create_conversation_chat_session('owner', 'dinner')
    assert first is not None
    assert first['id'] == 'conv_dinner'
    assert 'plugin_id' not in store.rows[THREAD] and 'app_id' not in store.rows[THREAD]
    store.rows[THREAD]['message_ids'] = ['question']
    again = chat_db.get_chat_session_by_id('owner', first['id'])
    assert again is not None
    assert again['message_ids'] == ['question']
    assert again['created_at'] == first['created_at']
    assert sum(len(tx.creates) for tx in store.transactions) == 1
    assert chat_db.get_chat_session_by_id('other', first['id']) is None


@pytest.mark.parametrize('cid', ['', ' ', '.', '..', 'a/b/c', '__bad__', 'x' * 196, 'unowned'])
def test_invalid_or_unowned_never_falls_back(api: TestClient, calls: Mock, store: StrictFirestore, cid: str):
    assert api.get('/v2/messages', params={'conversation_id': cid}).status_code == 404
    calls.get_chat_session.assert_not_called()
    calls.get_messages.assert_not_called()
    assert not any(tx.creates for tx in store.transactions)


@pytest.mark.parametrize('removed', ['deleted', 'pre_pairing_quarantined', 'marker', 'missing'])
def test_named_session_rechecks_source_even_after_first_open(
    api: TestClient, calls: Mock, store: StrictFirestore, removed: str
):
    assert api.get('/v2/messages?conversation_id=dinner').status_code == 200
    if removed == 'marker':
        store.rows[('users', 'owner', 'deleted_conversations', 'dinner')] = {}
    elif removed == 'missing':
        del store.rows[SOURCE]
    else:
        store.rows[SOURCE][removed] = True
    assert api.get('/v2/messages?chat_session_id=conv_dinner').status_code == 404
    assert api.delete('/v2/messages?conversation_id=dinner').status_code == 404
    calls.clear_chat.assert_not_called()
    calls.get_messages.assert_called_once()


def test_scope_and_explicit_session_resolve_identically_and_home_is_unchanged(
    api: TestClient, calls: Mock, store: StrictFirestore
):
    for query, expected in [
        ('?conversation_id=dinner', 'conv_dinner'),
        ('?chat_session_id=conv_walk', 'conv_walk'),
        ('?chat_session_id=conv_dinner', 'conv_dinner'),
        ('', 'home'),
    ]:
        assert api.get('/v2/messages' + query).json() == []
        assert calls.get_messages.call_args.kwargs['chat_session_id'] == expected
    calls.get_chat_session.assert_called_once_with('owner', app_id=None)
    assert api.delete('/v2/messages?conversation_id=dinner&chat_session_id=home').status_code == 400
    calls.clear_chat.assert_not_called()
    assert api.delete('/v2/messages?conversation_id=dinner').status_code == 200
    calls.clear_chat.assert_called_once_with('owner', app_id=None, chat_session_id='conv_dinner')
    calls.initial_message_util.assert_called_once_with('owner', None, chat_session_id='conv_dinner')
    assert THREAD in store.rows


def test_send_links_both_sides_to_the_requested_thread_even_at_quota(
    api: TestClient, calls: Mock, monkeypatch: pytest.MonkeyPatch
):
    refusal = HTTPException(402, {'error': 'quota_exceeded', 'plan': 'Free', 'unit': 'questions', 'limit': 30})
    monkeypatch.setattr(chat_turn, 'enforce_chat_quota', Mock(side_effect=refusal))
    monkeypatch.setattr(chat_db, 'add_message', calls.add_message)
    monkeypatch.setattr(chat_db, 'add_message_to_chat_session', Mock())
    response = api.post('/v2/messages?conversation_id=dinner', json={'text': 'Make this shorter'})
    assert response.status_code == 200
    rows = [call.args[1] for call in calls.add_message.call_args_list]
    assert [row['sender'] for row in rows] == ['human', 'ai']
    assert all(row['chat_session_id'] == 'conv_dinner' for row in rows)
    calls.get_chat_session.assert_not_called()


def test_home_fallback_filter_excludes_persisted_thread_rows_and_clear_is_scoped(monkeypatch: pytest.MonkeyPatch):
    client = MagicMock()
    monkeypatch.setattr(chat_db, 'db', client)
    rows = []
    monkeypatch.setattr(chat_db, 'set_for_account', lambda uid, ref, data, **kw: rows.append(data.copy()))
    for session in [None, 'home', 'conv_dinner', 'conv_walk']:
        chat_db.add_message(
            'owner',
            {
                'id': str(session),
                'chat_session_id': session,
                'app_id': None,
                'plugin_id': None,
                'memories': [],
                'data_protection_level': 'standard',
            },
        )

    user = client.collection.return_value.document.return_value
    collection = user.collection.return_value

    def select(*, filter):
        query = MagicMock()
        query.order_by.return_value = query
        query.limit.return_value = query
        # Firestore equality-to-null requires that the field exists.
        documents = [
            Mock(to_dict=lambda r=row: r.copy())
            for row in rows
            if filter.field_path in row and row[filter.field_path] == filter.value
        ]
        query.stream.return_value = documents
        return query

    collection.where.side_effect = select
    assert [m['id'] for m in chat_db.get_messages('owner')] == ['None', 'home']
    assert [m['id'] for m in chat_db.get_messages('owner', chat_session_id='conv_walk')] == ['conv_walk']
    invalidate = Mock()
    monkeypatch.setattr(chat_db, 'invalidate_sessions', invalidate)
    chat_db.batch_delete_messages(user, chat_session_id='conv_dinner')
    invalidate.assert_called_once_with(client.batch.return_value, user, ['conv_dinner'])
