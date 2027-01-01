"""A public chat link never shows an answer whose source conversation the owner deleted."""

import copy
import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import InvalidArgument, ServiceUnavailable

from database.conversation_sources import filter_chat_sources
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import chat
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore, FakeQuery
from utils.messaging.undo import edit_receipt_block

UID = 'synthetic-owner'
CREATED = datetime(2026, 12, 24, tzinfo=timezone.utc)
MISSING = {'detail': 'Share link expired or not found'}

# The shapes writers store. The Mac app: ChatContentBlockCodec.swift and ChatResource.swift.
MAC_BLOCKS = {
    'capture-link': {'type': 'captureLink', 'id': 'b', 'conversationId': 'deleted', 'summary': 'A talk'},
    'conversation-link': {'type': 'conversationLink', 'id': 'b', 'conversationId': 'deleted', 'summary': 'A talk'},
    'citation': {
        'type': 'citation',
        'id': 'b',
        'ordinal': 1,
        'kind': 'conversation',
        'sourceId': 'deleted',
        'title': 'A talk',
        'preview': 'What was said',
    },
    'question-card': {
        'type': 'questionCard',
        'id': 'b',
        'questionId': 'q',
        'text': 'Add it?',
        'subject': {'kind': 'capture', 'id': 'deleted'},
        'options': [{'optionId': 'o', 'label': 'Yes', 'preparedAnswer': 'Yes'}],
    },
}
MAC_RESOURCE = {
    'id': 'reference:conversation:deleted',
    'origin': 'conversationReference',
    'title': 'A talk',
    'state': 'ready',
    'referenceKind': 'conversation',
    'sourceID': 'deleted',
    'preview': 'What was said',
}
# What a Mac search returned, kept as text and cut at 2,000 characters on one of its two paths.
FOUND = json.dumps({'sections': [{'name': 'conversations', 'items': [{'title': 'A talk', 'sourceId': 'deleted'}]}]})
TOOL_CALL = {'type': 'toolCall', 'id': 'b', 'name': 'search_conversations', 'status': 'completed'}
TOOL_CALLS = {
    'tool-output': {**TOOL_CALL, 'output': FOUND},
    'cut-tool-output': {**TOOL_CALL, 'output': FOUND[: FOUND.index('deleted') + len('deleted"')]},
    'nested-tool-output': {**TOOL_CALL, 'output': json.dumps({'text': FOUND})},
    'tool-input': {**TOOL_CALL, 'inputSummary': 'A talk', 'inputDetails': '{"conversation_id": "deleted"}'},
}
REFUSED_IDS = ('.', '..', '__default__', 'x' * 1501, 'half\ud83d')  # Firestore or its client refuses each
# Windows: useChat.ts stores the parsed evidence of knowledgeLedger.ts.
WINDOWS_EVIDENCE = {
    'schemaVersion': 1,
    'references': [
        {
            'id': 'e',
            'kind': 'conversation_summary',
            'state': 'available',
            'conversationId': 'deleted',
            'metadata': {},
        }
    ],
}
# The backend: an edit in the app chat, whose answer keeps no memories_id.
EDIT_RECEIPT = edit_receipt_block('a' * 32, 'conversation', 'deleted', {}, {'structured': {'title': 'A talk'}})
# References that can close a public link. Owners keep the answer without deleted previews.
LINKED_ANSWERS = {
    **{name: {'content_blocks': [block]} for name, block in MAC_BLOCKS.items()},
    **{
        f'{name}-in-metadata': {'metadata': json.dumps({'content_blocks': [block]})}
        for name, block in MAC_BLOCKS.items()
    },
    **{name: {'metadata': json.dumps({'content_blocks': [block]})} for name, block in TOOL_CALLS.items()},
    'edit-receipt': {'content_blocks': [EDIT_RECEIPT]},
    'attached-conversation': {'metadata': json.dumps({'resources': [MAC_RESOURCE]})},
    'windows-evidence': {'metadata': json.dumps({'evidence': WINDOWS_EVIDENCE})},
}


class Store(FakeFirestore):
    markers_readable = True

    def get_all(self, references, *, retry, **_options):
        assert retry is FIRESTORE_NO_RETRY  # The default one keeps a stranger's request open for minutes.
        if not self.markers_readable:
            raise ServiceUnavailable('synthetic marker outage')
        if any(reference.path.rsplit('/', 1)[1] in REFUSED_IDS for reference in references):
            raise InvalidArgument('synthetic refused id')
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

    def conversation(self, conversation_id, **fields):
        self.docs[f'users/{UID}/conversations/{conversation_id}'] = {'id': conversation_id, **fields}

    def delete_conversation(self, conversation_id):
        self.docs[f'users/{UID}/deleted_conversations/{conversation_id}'] = {'id': conversation_id}


@pytest.fixture
def store(monkeypatch):
    stream = FakeQuery.stream
    monkeypatch.setattr(FakeQuery, 'stream', lambda query: iter(stream(query)))  # as the Firestore client does
    fake = Store()
    fake.conversation('live')
    fake.conversation('also-live')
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
        {'content_blocks': [{'type': 'itemLink', 'kind': 'conversation', 'id': 'deleted', 'title': 'A talk'}]},
        *LINKED_ANSWERS.values(),
    ],
    ids=['linked-conversations', 'evidence', 'item-link', *LINKED_ANSWERS],
)
def test_one_deleted_source_answers_like_a_missing_link(store, open_link, references):
    store.message('answer', **references)
    store.delete_conversation('deleted')

    response = open_link('answer')

    assert (response.status_code, response.json()) == (404, MISSING)


@pytest.mark.parametrize('kind', LINKED_ANSWERS)
def test_owner_keeps_answer_without_deleted_previews(store, kind):
    references = LINKED_ANSWERS[kind]
    row = {'id': 'answer', **copy.deepcopy(references)}
    store.delete_conversation('deleted')

    filter_chat_sources(UID, [row], client=store)

    expected = references
    if kind in ('capture-link', 'conversation-link', 'citation'):
        expected = {'content_blocks': []}
    elif kind in ('capture-link-in-metadata', 'conversation-link-in-metadata', 'citation-in-metadata'):
        expected = {'metadata': json.dumps({'content_blocks': []})}
    elif kind == 'attached-conversation':
        expected = {'metadata': json.dumps({'resources': []})}
    elif kind == 'windows-evidence':
        expected = {'metadata': json.dumps({'evidence': {**WINDOWS_EVIDENCE, 'references': []}})}
    assert row == {'id': 'answer', **expected}


@pytest.mark.parametrize(
    'references',
    [
        {'memories_id': None},
        {'memories_id': ['not/a-document-id']},
        {'content_blocks': [{**MAC_BLOCKS['citation'], 'sourceId': 'not/a-document-id'}]},
        {'metadata': json.dumps({'resources': None, 'evidence': None})},
        {'metadata': '{not json'},
        *({'memories_id': [key]} for key in REFUSED_IDS),
        *({'content_blocks': [{**TOOL_CALL, 'output': json.dumps({'resource_id': key})}]} for key in REFUSED_IDS),
    ],
)
def test_a_malformed_reference_does_not_close_the_link(store, open_link, references):
    store.message('answer', **references)
    store.message('sourced', content_blocks=[{**MAC_BLOCKS['capture-link'], 'conversationId': 'live'}])

    assert open_link('answer', 'sourced').json()['messages'] == [shown('answer'), shown('sourced')]

    store.markers_readable = False
    assert open_link('answer', 'sourced').status_code == 503

    store.markers_readable = True
    store.delete_conversation('live')
    assert open_link('answer', 'sourced').status_code == 404


def test_the_messages_around_a_hidden_answer_are_hidden_too(store, open_link):
    store.message('question', sender='human')
    store.message('answer', memories_id=['deleted'])
    store.message('follow-up')
    store.delete_conversation('deleted')

    response = open_link('question', 'answer', 'follow-up')

    assert (response.status_code, response.json()) == (404, MISSING)


def test_an_unreadable_marker_shows_nothing(store, open_link, caplog):
    store.message('no-references')
    store.message('answer', memories_id=['live'])
    store.markers_readable = False

    response = open_link('no-references', 'answer')

    assert (response.status_code, response.json()) == (503, {'detail': 'Shared chat unavailable'})
    assert [r.getMessage() for r in caplog.records if r.name == 'routers.chat'] == [
        'shared chat unavailable error_type=MarkerReadUnavailable'
    ]


def test_a_merged_source_follows_the_conversation_it_became(store, open_link):
    store.conversation('first', deleted=True, sync_merged_into='second')
    store.conversation('second', deleted=True, sync_merged_into='merged')
    store.conversation('merged')
    store.message('answer', memories_id=['first'])

    assert open_link('answer').json()['messages'] == [shown('answer')]

    store.delete_conversation('merged')
    assert (open_link('answer').status_code, open_link('answer').json()) == (404, MISSING)


@pytest.mark.parametrize(
    'row',
    [
        None,
        {'deleted': True},
        {'deleted': True, 'sync_merged_into': 'erased'},
        {'pre_pairing_quarantined': True},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
    ],
    ids=['erased-by-a-manual-merge', 'hidden', 'merged-into-an-erased-one', 'early', 'early-by-its-reason'],
)
def test_a_source_that_is_gone_without_a_marker_closes_the_link(store, open_link, row):
    if row:
        store.conversation('source', **row)
    store.message('answer', memories_id=['live', 'source'])

    response = open_link('answer')

    assert (response.status_code, response.json()) == (404, MISSING)


def test_a_tool_call_may_mention_things_that_are_no_conversation(store, open_link):
    memory = '5b2ff1c8-06a1-4c0e-9d1a-0c5a3f0a7b11'
    store.message('answer', content_blocks=[{**TOOL_CALL, 'output': f'{{"sourceId": "a-task"}} {memory}'}])

    assert open_link('answer').json()['messages'] == [shown('answer')]

    store.delete_conversation(memory)
    assert open_link('answer').status_code == 404


def test_the_owner_still_reads_the_hidden_answer(store, open_link):
    store.message('answer', memories_id=['live', 'deleted'])
    store.delete_conversation('deleted')

    assert open_link('answer').status_code == 404
    result = chat.chat_db.get_message(UID, 'answer')
    assert result is not None
    message, _ = result

    assert (message.text, message.memories_id) == ('text of answer', ['live'])
