"""A public chat link never shows an answer whose source conversation the owner deleted."""

import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from routers import chat
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore, FakeQuery

UID = 'synthetic-owner'
CREATED = datetime(2026, 12, 24, tzinfo=timezone.utc)
MISSING = {'detail': 'Share link expired or not found'}


class Store(FakeFirestore):
    markers_readable = True

    def get_all(self, references, **_options):
        if not self.markers_readable:
            raise ServiceUnavailable('synthetic marker outage')
        return [reference.get() for reference in references]

    def message(self, message_id, sender='ai', **references):
        self.docs[f'users/{UID}/messages/{message_id}'] = {
            'id': message_id,
            'text': f'text of {message_id}',
            'sender': sender,
            'type': 'text',
            'created_at': CREATED,
            **references,
        }

    def delete_conversation(self, conversation_id):
        self.docs[f'users/{UID}/deleted_conversations/{conversation_id}'] = {'id': conversation_id}


@pytest.fixture
def store(monkeypatch):
    stream = FakeQuery.stream
    monkeypatch.setattr(FakeQuery, 'stream', lambda query: iter(stream(query)))  # as the Firestore client does
    fake = Store()
    monkeypatch.setattr(chat.chat_db, 'db', fake)
    monkeypatch.setattr(chat, 'account_deletion_blocks_user_work', lambda _uid: False)
    return fake


@pytest.fixture
def open_link(monkeypatch):
    app = FastAPI()
    app.include_router(chat.router)
    client = TestClient(app, raise_server_exceptions=False)

    def get(*message_ids):
        share = {'uid': UID, 'display_name': 'Owner', 'message_ids': list(message_ids)}
        monkeypatch.setattr(chat, 'get_chat_share', lambda token: share if token == 'link' else None)
        return client.get('/v2/messages/shared/link')

    return get


def shown(message_id, sender='ai'):
    return {'id': message_id, 'text': f'text of {message_id}', 'sender': sender, 'created_at': CREATED.isoformat()}


def test_a_share_without_a_deleted_source_is_unchanged(store, open_link):
    store.message('question', sender='human')
    store.message('answer', memories_id=['live', 'also-live'])
    store.message('no-references')
    store.delete_conversation('unrelated')

    response = open_link('question', 'answer', 'removed-message', 'no-references')

    assert response.status_code == 200
    assert response.json() == {
        'sender_name': 'Owner',
        'messages': [shown('question', sender='human'), shown('answer'), shown('no-references')],
        'count': 3,
    }


@pytest.mark.parametrize(
    'references',
    [
        {'memories_id': ['live', 'deleted', 'also-live']},
        {'evidence': {'references': [{'conversation_id': 'live'}, {'conversation_id': 'deleted'}]}},
        {'content_blocks': [{'type': 'captureLink', 'conversation_id': 'deleted'}]},
        {'metadata': json.dumps({'content_blocks': [{'type': 'conversationLink', 'conversation_id': 'deleted'}]})},
    ],
    ids=['linked-conversations', 'evidence', 'content-blocks', 'legacy-metadata'],
)
def test_one_deleted_source_answers_like_a_missing_link(store, open_link, references):
    store.message('answer', **references)
    store.delete_conversation('deleted')

    response = open_link('answer')

    assert (response.status_code, response.json()) == (404, MISSING)


def test_the_messages_around_a_hidden_answer_are_hidden_too(store, open_link):
    store.message('question', sender='human')
    store.message('answer', memories_id=['deleted'])
    store.message('follow-up')
    store.delete_conversation('deleted')

    response = open_link('question', 'answer', 'follow-up')

    assert (response.status_code, response.json()) == (404, MISSING)


def test_an_unreadable_marker_shows_nothing(store, open_link):
    store.message('no-references')
    store.message('answer', memories_id=['live'])
    store.markers_readable = False

    response = open_link('no-references', 'answer')

    assert (response.status_code, response.json()) == (503, {'detail': 'Shared chat unavailable'})


def test_a_merged_conversation_counts_as_deleted_only_with_its_own_marker(store, open_link):
    store.docs[f'users/{UID}/conversations/merged-away'] = {'deleted': True, 'sync_merged_into': 'survivor'}
    store.docs[f'users/{UID}/conversations/survivor'] = {'id': 'survivor'}
    store.message('answer', memories_id=['merged-away'])

    assert open_link('answer').json()['messages'] == [shown('answer')]

    store.delete_conversation('merged-away')
    response = open_link('answer')

    assert (response.status_code, response.json()) == (404, MISSING)


def test_the_owner_still_reads_the_hidden_answer(store, open_link):
    store.message('answer', memories_id=['live', 'deleted'])
    store.delete_conversation('deleted')

    assert open_link('answer').status_code == 404
    message, _ = chat.chat_db.get_message(UID, 'answer')

    assert (message.text, message.memories_id) == ('text of answer', ['live'])
