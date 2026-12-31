"""The owner keeps chat answers and cards after a source conversation is deleted."""

import copy
import json
from datetime import datetime, timezone

import pytest
from google.api_core.exceptions import InvalidArgument, ServiceUnavailable

from database.conversation_sources import filter_chat_sources
from database.firestore_retry import FIRESTORE_NO_RETRY
import database.chat as chat_db
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore, FakeQuery
from utils.messaging.undo import edit_receipt_block

UID = 'synthetic-owner'
CREATED = datetime(2026, 12, 24, tzinfo=timezone.utc)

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
# References the owner's own chat keeps showing after the deletion.
KEPT_FOR_OWNER = {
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
    monkeypatch.setattr(chat_db, 'db', fake)
    return fake


@pytest.mark.parametrize('references', KEPT_FOR_OWNER.values(), ids=KEPT_FOR_OWNER)
def test_the_owner_keeps_the_cards_that_hide_the_link(store, references):
    row = {'id': 'answer', **copy.deepcopy(references)}
    store.delete_conversation('deleted')

    filter_chat_sources(UID, [row], client=store)

    assert row == {'id': 'answer', **references}


def test_the_owner_still_reads_the_hidden_answer(store):
    store.message('answer', memories_id=['live', 'deleted'])
    store.delete_conversation('deleted')

    message, _ = chat_db.get_message(UID, 'answer')

    assert (message.text, message.memories_id) == ('text of answer', ['live'])
