"""Initial saves stage the message and its session projection in one transaction.

The shared fixture proves write shape and read-before-write ordering only.
Rollback, real Increment arithmetic, create collisions and retries are covered
by test_chat_message_save_atomic_emulator.py, not by this in-memory fixture.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from google.cloud.firestore_v1 import DELETE_FIELD

from database import chat
from utils import encryption
from utils.other.portability_read import (
    PortabilityReadContext,
    PortabilityReadVerificationError,
    portability_read_scope,
)
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

SESSION = ('users', 'synthetic-uid', 'chat_sessions', 'synthetic-session')


@pytest.mark.parametrize('keyed', [False, True])
@pytest.mark.parametrize('session_exists', [False, True])
@pytest.mark.parametrize('text', ['', 'x' * 200])
def test_new_message_and_existing_session_share_one_read_before_write_transaction(keyed, session_exists, text):
    store = StrictFirestore({SESSION: {'message_count': 0}} if session_exists else {})
    result = chat.save_message(
        'synthetic-uid',
        text=text,
        sender='ai',
        app_id='synthetic-app',
        session_id='synthetic-session',
        metadata='{"synthetic":true}',
        content_blocks=[{'type': 'text', 'text': text}],
        client_message_id='synthetic-turn' if keyed else None,
        journal_revision=4 if keyed else None,
        firestore_client=store,
    )
    assert result['created'] is True
    assert len(store.transactions) == 1
    transaction = store.transactions[0]
    writes = transaction.creates if keyed else transaction.sets
    assert len(writes) == 1
    assert (transaction.sets if keyed else transaction.creates) == []
    path, message = writes[0]
    assert path == ('users', 'synthetic-uid', 'messages', result['id'])
    assert message['chat_session_id'] == message['session_id'] == result['session_id'] == 'synthetic-session'
    assert message['plugin_id'] == message['app_id'] == 'synthetic-app'
    assert message['metadata'] == '{"synthetic":true}'
    assert message['content_blocks'] == [{'type': 'text', 'text': text}]
    assert message['type'] == 'text' and message['from_external_integration'] is False
    if session_exists:
        assert len(transaction.updates) == 1
        session_path, patch = transaction.updates[0]
        assert session_path == SESSION
        assert patch['message_count'].value == 1
        assert patch['preview'] is None
        protected = patch['preview_encrypted']
        if text:
            assert encryption.decrypt(protected, 'synthetic-uid') == text[:100]
        else:
            assert protected is DELETE_FIELD, 'a message without words leaves no earlier line behind'
        assert patch['updated_at'] == message['created_at']
    else:
        assert transaction.updates == []
        assert SESSION not in store.rows


def test_idempotent_replay_does_not_stage_another_message_or_counter_increment():
    store = StrictFirestore({SESSION: {'message_count': 0}})
    args = dict(
        text='hello',
        sender='ai',
        session_id='synthetic-session',
        client_message_id='synthetic-turn',
        firestore_client=store,
    )
    first = chat.save_message('synthetic-uid', **args)
    retry = chat.save_message('synthetic-uid', **args)
    assert first['created'] is True and retry['created'] is False
    assert retry['id'] == first['id']
    assert len(store.transactions) == 2
    assert store.transactions[1].creates == store.transactions[1].sets == store.transactions[1].updates == []


def test_auto_acquired_session_does_not_replace_requested_identity(monkeypatch):
    store = StrictFirestore({SESSION: {'message_count': 0}})
    acquired = []
    monkeypatch.setattr(
        chat, 'acquire_chat_session', lambda *args, **kwargs: acquired.append(True) or 'synthetic-session'
    )
    args = dict(text='hello', sender='ai', client_message_id='synthetic-turn', firestore_client=store)
    first = chat.save_message('synthetic-uid', **args)
    replay = chat.save_message('synthetic-uid', **args)
    assert acquired == [True]
    assert replay['session_id'] == first['session_id'] == 'synthetic-session'
    assert replay['created'] is False
    with pytest.raises(chat.ClientMessageIdPayloadConflict):
        chat.save_message('synthetic-uid', session_id='synthetic-session', **args)


@pytest.mark.parametrize('level', [None, 'enhanced', 'standard'])
def test_stored_text_follows_the_account_protection_level(level):
    profile = {'data_protection_level': level} if level else {'language': 'en'}
    store = StrictFirestore({('users', 'synthetic-uid'): profile, SESSION: {'message_count': 0}})
    message = ('users', 'synthetic-uid', 'messages', 'synthetic-turn')

    def save(text, revision):
        return chat.save_message(
            'synthetic-uid',
            text=text,
            sender='ai',
            session_id='synthetic-session',
            client_message_id='synthetic-turn',
            journal_revision=revision,
            firestore_client=store,
        )

    for text, revision in (('first words', 1), ('longer words', 2)):
        assert save(text, revision)['journal_revision'] == revision
        assert save(text, revision)['updated'] is False
        row = store.rows[message]
        assert row['data_protection_level'] == (level or 'enhanced')
        assert (row['text'] == text) is (level == 'standard')
        assert chat.decrypt_message_payload(row, 'synthetic-uid')['text'] == text

    session = store.rows[SESSION]
    assert ('first' in str(session)) is (level == 'standard')
    assert chat._normalize_chat_session({**session}, 'synthetic-uid')['preview'] == 'first words'
    assert 'preview_encrypted' not in chat._normalize_chat_session({**session}, 'synthetic-uid')


def test_a_channel_session_in_the_list_shows_its_line(monkeypatch):
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    channel = {
        'id': 'channel-session',
        'updated_at': now,
        'preview': None,
        'preview_encrypted': encryption.encrypt('from a channel', 'synthetic-uid'),
    }
    monkeypatch.setattr(chat, 'visible_sessions', lambda uid: [channel])
    empty = MagicMock()
    empty.collection.return_value.document.return_value.collection.return_value.order_by.return_value = empty
    empty.where.return_value = empty.offset.return_value = empty.limit.return_value = empty
    empty.stream.return_value = []
    monkeypatch.setattr(chat, 'db', empty)

    [row] = chat.get_chat_sessions('synthetic-uid')
    assert row['preview'] == 'from a channel' and 'preview_encrypted' not in row


def test_a_retry_of_a_protected_row_without_a_payload_hash_is_recognised():
    row = {
        'text': encryption.encrypt('hello', 'synthetic-uid'),
        'data_protection_level': 'enhanced',
        'sender': 'ai',
        'app_id': None,
        'session_id': 'synthetic-session',
        'metadata': None,
    }
    store = StrictFirestore({('users', 'synthetic-uid', 'messages', 'synthetic-turn'): row})
    args = dict(sender='ai', session_id='synthetic-session', client_message_id='synthetic-turn', firestore_client=store)
    assert chat.save_message('synthetic-uid', text='hello', **args)['created'] is False
    with pytest.raises(chat.ClientMessageIdPayloadConflict):
        chat.save_message('synthetic-uid', text='other', **args)


def test_a_row_edited_by_a_server_that_stores_it_plain_stays_readable_and_exportable():
    row = {'text': 'edited later', 'data_protection_level': 'enhanced'}
    with portability_read_scope(PortabilityReadContext()):
        assert chat.decrypt_message_payload(row, 'synthetic-uid')['text'] == 'edited later'
        foreign = encryption.encrypt('hello', 'another-uid')
        for damaged in (foreign, foreign[:-3]):
            with pytest.raises(PortabilityReadVerificationError):
                chat.decrypt_message_payload({**row, 'text': damaged}, 'synthetic-uid')


def test_a_plain_list_line_is_newer_than_the_protected_one_next_to_it():
    session = {'preview': 'newer', 'preview_encrypted': encryption.encrypt('older', 'synthetic-uid')}
    assert chat._normalize_chat_session(session, 'synthetic-uid')['preview'] == 'newer'


@pytest.mark.parametrize(('count', 'line'), [(0, None), (1, 'a line')])
def test_an_empty_chat_shows_no_protected_list_line(count, line):
    session = {'message_count': count, 'preview': None}
    session['preview_encrypted'] = encryption.encrypt('a line', 'synthetic-uid')
    assert chat._normalize_chat_session(session, 'synthetic-uid')['preview'] == line
