"""Chat context follows the shared conversation check when it reuses stored text.

Loopback Firestore only. Every name and number is invented.
"""

import asyncio
import json
import os
import threading
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import _client, chat as chat_db, chat_context_prefetch, chat_context_reads, conversation_sources
from database import conversations as conversations_db, live_sources
from database.chat_context import ChatContextStore
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_tombstones import deletion_metadata
from database.messaging import MessagingStore
from testing.pipeline_lab.scenario import budget
from utils import app_integrations, chat as chat_utils
from utils.llm import goals
from utils.mcp_server.handlers import other
from utils.messaging import history
from utils.messaging.context import ContextPreparation, digest_text, refresh

if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
    pytest.skip('Local Firestore emulator not requested', allow_module_level=True)

UID = 'u'
SECRET = 'Quillmarsh'
NOW = datetime.now(timezone.utc)


@pytest.fixture
def db(monkeypatch):
    client = firestore.Client(project='demo-reuse-' + uuid4().hex[:10], credentials=AnonymousCredentials())
    for module in (chat_db, conversations_db):
        monkeypatch.setattr(module, 'db', client)
    for name in ('_firestore_client', '_data_plane_firestore_client'):
        monkeypatch.setattr(_client, name, client)
    client.collection('users').document(UID).set({'name': 'x'})
    yield client
    client.close()


def user(db):
    return db.collection('users').document(UID)


def stored(db, *conversation_ids, **fields):
    for key in conversation_ids:
        user(db).collection('conversations').document(key).set({'id': key, **fields}, merge=True)


def delete(db, conversation_id, *, at=None, created_at=None, **row):
    created_at = created_at or NOW - timedelta(hours=3)
    marker = deletion_metadata(
        conversation_id, {'created_at': created_at, 'started_at': created_at, **row}, at or datetime.now(timezone.utc)
    )
    user(db).collection('deleted_conversations').document(conversation_id).set(marker)


def merge(db, source, target, how):
    """``source`` becomes part of ``target``, in each way a server records that."""
    stored(db, target)
    row = user(db).collection('conversations').document(source)
    marker = user(db).collection('deleted_conversations').document(source)
    if how == 'by_hand':  # The row is removed and its marker names the target.
        row.delete()
        marker.set({'conversation_id': source, 'deleted_at': datetime.now(timezone.utc), 'sync_merged_into': target})
        return
    if how in ('unrecorded', 'joined'):  # Only the merged conversation says what it was made from.
        before = ((row.get().to_dict() or {}).get('external_data') or {}).get('merge_metadata') or {}
        earlier = [key for ids in before.values() for key in ids]
        lists = {'source_conversation_ids': [source], 'earlier_source_ids': earlier}
        if how == 'joined':  # An automatic merge had joined it into a source of a merge by hand.
            lists = {'source_conversation_ids': ['a source'], 'joined_source_ids': [source, *earlier]}
            now = datetime.now(timezone.utc)
            marker.set({'conversation_id': source, 'deleted_at': now, 'kept_by_merge': True})
        stored(db, target, external_data={'merge_metadata': lists})
        row.delete()
        return
    row.set({'deleted': True, 'discarded': True, 'sync_merged_into': target})
    if how == 'refined':  # The marker of an automatic merge names no target and has no time.
        marker.set({'conversation_id': source, 'absorbed_by_refinement': True})


MERGES = pytest.mark.parametrize('how', ['sync', 'refined', 'by_hand', 'unrecorded', 'joined'])


def say(db, key, sender, text, *cited, session='s', minute=0, **fields):
    every = (*cited, *fields.get('cited_conversation_ids', ()))
    stored(db, *filter(conversation_sources.names_a_document, every))
    row = {
        'id': key,
        'chat_session_id': session,
        'plugin_id': None,
        'text': text,
        'sender': sender,
        'type': 'text',
        'memories_id': list(cited),
        'created_at': NOW - timedelta(hours=2) + timedelta(minutes=minute),
        **fields,
    }
    user(db).collection('messages').document(key).set(row)


@pytest.fixture
def chats(db):
    say(db, 'q', 'human', 'Who sells the paint?', minute=1)
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'gone', minute=2)
    say(db, 'b', 'ai', 'The paint shed opens at nine.', 'kept', minute=3)
    say(db, 'c', 'ai', 'I can help with the paint.', minute=4)
    # Six conversations cited, five cards stored: the deleted one is only in the full list.
    cards = [f'k{i}' for i in range(5)]
    say(db, 'd', 'ai', f'Paint: {SECRET} and five others.', *cards, minute=5, cited_conversation_ids=[*cards, 'gone'])
    # The Mac app keeps its source cards in the message and leaves memories_id empty.
    card = {'type': 'citation', 'kind': 'conversation', 'sourceId': 'gone'}
    say(db, 'e', 'ai', f'The paint comes from {SECRET}.', minute=6, content_blocks=[card])
    delete(db, 'gone')
    return db


def texts(rows):
    return ' '.join(row['text'] for row in rows)


def unreadable(monkeypatch):
    stream = firestore.Query.stream

    def fails(query, *args, **kwargs):
        if query._parent.id == 'deleted_conversations':
            raise ServiceUnavailable('later')
        return stream(query, *args, **kwargs)

    monkeypatch.setattr(firestore.Query, 'stream', fails)


@pytest.fixture
def reads(db):
    """How many documents of these collections were read so far, by default for the checks."""
    with ExitStack() as stack:
        counter = budget.install(stack, db, budget.OpCounter())
        counter.start()

        def so_far(*collections):
            paths = counter.summary()['by_path']
            names = collections or ('conversations', 'deleted_conversations')
            return sum(paths.get(f'users/{name}', {}).get('reads', 0) for name in names)

        yield so_far


@pytest.fixture
def unhurried(monkeypatch):
    """Time for the last check of a turn on a busy machine, and no wait for the clock margin."""
    from utils.messaging import context

    monkeypatch.setattr(context, 'FENCE_SECONDS', 5)
    monkeypatch.setattr(chat_context_prefetch, 'CLOCK_MARGIN', timedelta(seconds=0.5))


def greeting(monkeypatch, **session):
    """The old messages that go into the greeting of a chat."""
    prompts = []
    for name, stub in {
        'initial_chat_message': lambda uid, app, old: prompts.append(old) or 'Hello',
        'get_available_app_by_id': lambda *args: None,
    }.items():
        monkeypatch.setattr(chat_utils, name, stub)
    monkeypatch.setattr(chat_db, 'add_message', lambda *args, **kwargs: None)
    chat_utils.initial_message_util(UID, **session)
    return prompts[0]


def goal_advice(monkeypatch):
    monkeypatch.setattr(goals, 'vector_search', lambda *args, **kwargs: [])
    monkeypatch.setattr(goals.conversations_db, 'get_conversations', lambda *args, **kwargs: [])
    monkeypatch.setattr(goals.MemoryService, 'read', lambda *args, **kwargs: [])
    return goals._get_goal_context(UID, 'paint')['chat_context']


def reused(db, monkeypatch=None):
    """Everything a new answer can read from old chats."""
    found = {
        'this chat': texts(chat_context_reads.get_cache_aligned_messages(UID, chat_session_id='s')),
        'other chats': digest_text(chat_context_reads.get_recent_activity(UID, exclude_session='another')),
        'search': texts(history.search_history(UID, 'paint')),
    }
    if monkeypatch is not None:
        user(db).collection('chat_sessions').document('s').set({'id': 's'})
        with monkeypatch.context() as patch:
            found['goal advice'] = goal_advice(patch)
            for session in ({}, {'chat_session_id': 's'}):
                found[f'greeting {session}'] = greeting(patch, **session)
    return found


def test_reuse_follows_the_shared_conversation_check(chats, monkeypatch):
    readers = reused(chats, monkeypatch)
    assert len(readers) == 6
    for reader, text in readers.items():
        assert SECRET not in text and 'I can help' in text, reader
        if 'greeting' not in reader:  # A greeting reads the last five messages only.
            assert 'opens at nine' in text and 'Who sells' in text, reader


@MERGES
def test_an_answer_lives_as_long_as_the_conversation_that_took_its_source_over(db, monkeypatch, how):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    delete(db, 'unrelated')
    merge(db, 'first', 'second', how)
    merge(db, 'second', 'kept', how)
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET in text, reader
    delete(db, 'kept')
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET not in text, reader


@pytest.mark.parametrize('others_deleted', [False, True])
@pytest.mark.parametrize('merged', [False, True])
@pytest.mark.parametrize(
    'mark', [{'pre_pairing_quarantined': True}, {'home_hidden_reason': 'pre_account_untrusted_capture'}]
)
def test_an_untrusted_recording_is_never_reused(db, monkeypatch, mark, merged, others_deleted):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'early', minute=1)
    say(db, 'b', 'ai', 'The paint shed opens at nine.', 'kept', minute=2)
    if others_deleted:
        delete(db, 'unrelated')
    if merged:
        merge(db, 'early', 'kept', 'sync')
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET in text, reader
    stored(db, 'early', **mark)
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET not in text and 'opens at nine' in text, reader
    stored(db, 'early', pre_pairing_quarantined=False, home_hidden_reason=None)  # Support opened it.
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET in text, reader


@pytest.mark.parametrize(('hops', 'used'), [(15, True), (16, False), ('circle', False), ('a/b', False)])
def test_an_answer_whose_merges_cannot_be_followed_is_not_reused(db, hops, used):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'c0', minute=1)
    delete(db, 'unrelated')
    if hops == 'circle':
        merge(db, 'c0', 'c1', 'sync')
        merge(db, 'c1', 'c0', 'sync')
    elif hops == 'a/b':  # No conversation can have this id.
        stored(db, 'c0', deleted=True, sync_merged_into=hops)
    else:
        for i in range(hops):
            merge(db, f'c{i}', f'c{i + 1}', 'sync')
    for reader, text in reused(db).items():
        assert (SECRET in text) is used, reader


@pytest.mark.parametrize('others_deleted', [False, True])
def test_an_answer_from_a_conversation_that_is_gone_without_a_trace_is_not_reused(db, monkeypatch, others_deleted):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    call = {'type': 'toolCall', 'name': 'search', 'output': '{"source_id": "a-task"}'}
    say(db, 'b', 'ai', 'The paint shed opens at nine.', minute=2, content_blocks=[call])  # That is no conversation.
    user(db).collection('conversations').document('first').delete()
    if others_deleted:
        delete(db, 'kept')
    for reader, text in reused(db, monkeypatch).items():  # Nothing at all was removed: it is only not saved yet.
        assert (SECRET in text) is not others_deleted and 'opens at nine' in text, reader


def test_an_answer_from_a_row_that_only_says_it_is_deleted_is_not_reused(db, monkeypatch):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    stored(db, 'first', deleted=True)
    delete(db, 'unrelated')
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET not in text, reader


def test_an_answer_ends_when_the_result_of_an_unrecorded_merge_is_deleted_for_good(db, monkeypatch):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    merge(db, 'first', 'kept', 'unrecorded')
    assert SECRET in reused(db)['this chat']
    delete(db, 'kept')
    user(db).collection('conversations').document('kept').delete()
    for reader, text in reused(db, monkeypatch).items():
        assert SECRET not in text, reader


@pytest.mark.parametrize('rich', [False, True])
def test_removed_imports_are_not_reused_and_can_come_back(db, monkeypatch, summaries, rich):
    """Removing them names none of them, so nothing keeps them from being imported again."""
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'imported', minute=1)
    say(db, '1', 'ai', 'The paint shed opens at nine.', 'kept', minute=2)
    say(db, '2', 'human', 'Thanks', minute=3)
    stored(db, 'imported', imported=True, source='limitless', has_photos=rich)
    summaries.write('2')
    assert SECRET in summaries.used()

    conversations_db.delete_imported_limitless_conversations(UID, firestore_client=db)

    for reader, text in reused(db, monkeypatch).items():
        assert SECRET not in text and ('opens at nine' in text), reader
    assert summaries.used() is None
    records = list(user(db).collection('deleted_conversations').stream())
    assert records and 'imported' not in {record.id for record in records}
    assert all('imported' not in record.to_dict().values() for record in records)


def test_an_answer_from_a_damaged_conversation_is_not_reused(db, monkeypatch):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'damaged', minute=1)
    say(db, 'b', 'ai', 'The paint shed opens at nine.', 'kept', minute=2)
    delete(db, 'unrelated')
    stored(db, 'damaged', status='unknown to this server')
    visible = conversations_db.is_visible_conversation

    def shown(row):
        return visible(row) if row.get('status') is None else {}[row['status']]

    with monkeypatch.context() as patch:
        patch.setattr(conversations_db, 'is_visible_conversation', shown)
        for reader, text in reused(db).items():
            assert SECRET not in text and 'opens at nine' in text, reader


OUTPUTS = {
    'an id': ('{"conversation_id": "gone", "title": "x"}', False),
    'escaped': ('[{\\"conversation_id\\":\\"gone\\"}', False),
    'a list': ('{"source_ids": ["kept", "gone"]}', False),
    'cut off': ('... "conversationId": "gone', False),
    'only a mention': ('{"task": "gone"}', True),
    'no source': ('{"source_id": null}', True),
}
# The same for an id that nothing is known of. Only the id a conversation tool calls a conversation must be one.
UNKNOWN = {
    'a conversation': ('{"conversation_id": "unknown"}', False),
    'conversations': ('{"conversation_ids": ["kept", "unknown"]}', False),
    'any source': ('{"source_id": "unknown"}', True),
    'a chat of the Mac': ('{"conversationId": "unknown"}', True),
    'cut off': ('{"conversation_id": "unkn', True),
}
# Cards that name a conversation without linking it.
CARDS = {
    'task card': {'content_blocks': [{'type': 'itemLink', 'kind': 'task', 'id': 't', 'conversation_id': 'gone'}]},
    'evidence': {'metadata': '{"evidence": {"references": [{"kind": "segment", "conversation_id": "gone"}]}}'},
    'a tool call in the trace': {
        'metadata': json.dumps(
            {'trace': {'calls': [{'type': 'toolCall', 'name': 'search', 'output': '{"source_id": "gone"}'}]}}
        )
    },
}


@pytest.mark.parametrize('field', ['output', 'inputDetails'])
@pytest.mark.parametrize(('output', 'used'), OUTPUTS.values(), ids=OUTPUTS)
def test_the_source_a_mac_tool_call_names_counts(db, monkeypatch, output, used, field):
    call = {'type': 'toolCall', 'name': 'get_conversation', field: output}
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', content_blocks=[call])
    delete(db, 'gone')
    for reader, text in reused(db, monkeypatch).items():
        assert (SECRET in text) is used, reader


@pytest.mark.parametrize('others_deleted', [False, True])
@pytest.mark.parametrize(('output', 'used'), UNKNOWN.values(), ids=UNKNOWN)
def test_an_id_in_a_tool_call_that_nothing_is_known_of(db, output, used, others_deleted):
    call = {'type': 'toolCall', 'name': 'get_conversations', 'output': output}
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', content_blocks=[call])
    stored(db, 'kept')
    if others_deleted:
        delete(db, 'gone')
    for reader, text in reused(db).items():
        assert (SECRET in text) is (used or not others_deleted), reader


@pytest.mark.parametrize('fields', CARDS.values(), ids=CARDS)
def test_a_card_that_only_names_a_conversation_counts(db, fields):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', **fields)
    stored(db, 'gone')
    assert all(SECRET in text for text in reused(db).values())
    delete(db, 'gone')
    for reader, text in reused(db).items():
        assert SECRET not in text, reader


def test_an_odd_reference_does_not_stop_the_others(db):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'a/b', '', '..', '__x__', 'x' * 1501, 'gone', minute=1)
    say(db, 'b', 'ai', 'The paint shed opens at nine.', 'a/b', '', '..', '__x__', 'x' * 1501, 'kept', minute=2)
    delete(db, 'gone')
    for reader, text in reused(db).items():
        assert SECRET not in text and 'opens at nine' in text, reader


def test_an_app_message_follows_the_check_too(chats, monkeypatch):
    say(chats, 'x', 'ai', f'{SECRET} again', 'gone', minute=8, plugin_id='app')
    say(chats, 'y', 'ai', 'Bring a brush', 'kept', minute=9, plugin_id='app')
    prompts = []
    model = SimpleNamespace(invoke=lambda prompt: prompts.append(prompt) or SimpleNamespace(content='A long nudge'))
    app = SimpleNamespace(id='app', name='App', filter_proactive_notification_scopes=lambda params: ['user_chat'])
    app.has_capability = lambda name: True
    for name, value in {
        '_hit_proactive_notification_rate_limits': False,
        'account_deletion_blocks_user_work': False,
        '_proactive_daily_cap_reached': False,
        '_set_proactive_noti_sent_at': None,
        'get_prompt_memories': ('Sam', ''),
        'send_app_notification': None,
        'incr_daily_notification_count': None,
        '_user_day_zone': timezone.utc,
        'get_llm': model,
    }.items():
        monkeypatch.setattr(app_integrations, name, lambda *args, value=value, **kwargs: value)
    data = {'prompt': '{{user_chat}}', 'params': ['user_chat']}
    assert app_integrations._process_proactive_notification(UID, app, data) == 'A long nudge'
    assert 'Bring a brush' in prompts[0] and SECRET not in prompts[0]


def test_the_chat_screen_does_not_change(chats):
    rows = chat_db.get_messages(UID, limit=20, chat_session_id='s')
    assert SECRET in texts(rows) and len(rows) == 6


def test_a_failed_check_leaves_answers_with_a_source_out(chats, monkeypatch):
    unreadable(monkeypatch)
    for reader, text in reused(chats, monkeypatch).items():
        assert SECRET not in text and 'opens at nine' not in text and 'I can help' in text, reader


def test_a_failed_check_keeps_an_answer_that_names_no_conversation(db, monkeypatch):
    call = {'type': 'toolCall', 'name': 'search', 'output': '{"source_id": null, "conversation_id": "None"}'}
    say(db, 'a', 'ai', 'The paint is dry.', content_blocks=[call], minute=1)
    say(db, 'b', 'ai', 'The paint is blue.', '', 'a/b', '__x__', minute=2)
    unreadable(monkeypatch)
    for reader, text in reused(db).items():
        assert 'is dry' in text and 'is blue' in text, reader


def test_a_failed_check_leaves_what_was_prepared_for_a_turn_out(chats, monkeypatch):
    unreadable(monkeypatch)
    messaging, state = MessagingStore(firestore_client=chats), {'prefetch_read_at': datetime.now(timezone.utc)}
    with pytest.raises(ConversationMarkersUnavailable):
        chat_context_prefetch.assert_nothing_deleted(messaging, UID, state, {'gone'}, 5)


def test_a_deletion_from_before_the_turn_costs_the_last_check_one_read(db, reads):
    delete(db, 'before', at=datetime.now(timezone.utc) + timedelta(minutes=1))
    messaging = MessagingStore(firestore_client=db)
    state = {'prefetch_read_at': datetime.now(timezone.utc) + timedelta(minutes=1)}
    chat_context_prefetch.assert_nothing_deleted(messaging, UID, state, {f'c{i}' for i in range(20)}, 5)
    assert reads() == 1


def test_one_unread_source_counts_as_a_failed_check(chats, monkeypatch):
    def read(uid, ids, **options):
        return {key: live_sources.Source(live_sources.State.unread, key) for key in ids}

    monkeypatch.setattr(live_sources, 'read', read)
    for reader, text in reused(chats).items():
        assert SECRET not in text and 'opens at nine' not in text and 'I can help' in text, reader


def test_search_looks_further_when_answers_drop_out(db):
    for i in range(30):
        say(db, f'old{i}', 'ai', f'paint {i}', 'kept', minute=i)
        say(db, f'new{i}', 'ai', f'paint {SECRET}', 'gone', minute=60 + i)
    delete(db, 'gone')
    rows = history.search_history(UID, 'paint')
    assert len(rows) == 20 and SECRET not in texts(rows)


def test_search_asks_for_twenty_answers_at_a_time(db, reads):
    for i in range(119):
        say(db, str(i), 'ai', f'paint {i}', 'kept' if i >= 100 else 'gone', minute=i)
    delete(db, 'gone')
    assert len(history.search_history(UID, 'paint')) == 19
    assert reads() <= 6 * 6


def test_search_stops_looking_after_a_fixed_number_of_matches(db, monkeypatch):
    monkeypatch.setattr(history, 'MAX_CHECKED', 40)
    for i in range(45):
        say(db, f'new{i}', 'ai', f'paint {SECRET}', 'gone', minute=60 + i)
    say(db, 'old', 'ai', 'paint is dry', 'kept', minute=1)
    delete(db, 'gone')
    assert history.search_history(UID, 'paint') == []  # The older one is past the limit.


@pytest.mark.parametrize(
    ('records', 'age', 'most'),
    [(0, 0, 2), (200, 45, 2), (1, 0, 45), (200, 0, 64)],
    ids=['no record', 'old records', 'one new record', 'many new records'],
)
def test_a_check_costs_two_reads_unless_something_was_removed_lately(db, reads, records, age, most):
    for i in range(20):
        say(db, str(i), 'ai', f'paint {i}', f'c{i}', minute=i)
    at = datetime.now(timezone.utc) - timedelta(days=age)
    batch = db.batch()
    for i in range(records):
        batch.set(user(db).collection('deleted_conversations').document(f'other{i}'), {'deleted_at': at})
    batch.commit()
    for read, answers in (
        (lambda: chat_context_reads.get_cache_aligned_messages(UID, chat_session_id='s'), 12),
        (lambda: chat_context_reads.get_recent_activity(UID, exclude_session='another'), 20),
    ):
        before = reads()
        assert len(read()) == answers  # Deletions of other conversations take nothing away.
        assert reads() - before <= most


@pytest.mark.parametrize('merged', [False, True])
def test_a_check_stops_at_its_limit_and_keeps_the_newest_answers(db, reads, merged):
    for i in range(20):
        say(db, str(i), 'ai', f'paint {i}.', *(f'c{i}-{n}' for n in range(5)), minute=i)
        for n in range(5) if merged else ():
            merge(db, f'c{i}-{n}', f'whole{i}-{n}', 'by_hand')
    delete(db, 'unrelated')
    kept = [row['text'] for row in chat_context_reads.get_recent_activity(UID, exclude_session='another')]
    # With merges the documents run out before it is known where the words are now, so nothing is certain.
    assert kept == ([] if merged else [f'paint {i}.' for i in range(10, 20)])
    assert reads() <= conversation_sources.CHECK_READS


def test_a_whole_turn_reads_a_limited_number_of_documents(db, reads, unhurried, summaries):
    for i in range(20):
        say(db, f's{i:02}', 'ai', f'paint {i}.', *(f's{i}-{n}' for n in range(5)), minute=i)
        say(db, f'h{i:02}', 'ai', f'brush {i}.', *(f'h{i}-{n}' for n in range(5)), minute=30 + i)
        say(db, f'x{i:02}', 'ai', f'shed {i}.', *(f'x{i}-{n}' for n in range(5)), session='other', minute=60 + i)
    delete(db, 'earlier')
    summaries.write('h00')  # Not part of the turn. It looks at every source, or the summary would have a gap.
    assert len(summaries.store.load(UID, 's')['sources']['ids']) == 100
    batch = db.batch()
    for i in range(200):
        record = {'deleted_at': datetime.now(timezone.utc)}
        batch.set(user(db).collection('deleted_conversations').document(f'unrelated{i}'), record)
    batch.commit()
    time.sleep(1)
    before = reads()

    async def turn():
        turn = ContextPreparation(UID, 's', ['h00'], store=summaries.store, timeout=10)
        await asyncio.gather(*turn.tasks)
        delete(db, 'during the turn')
        try:
            return await turn.checked_take()
        finally:
            await turn.close()

    history_rows = chat_context_reads.get_cache_aligned_messages(UID, chat_session_id='s')
    assert history_rows and all(row['text'].startswith('brush') for row in history_rows)
    first = reads() - before
    taken = asyncio.run(turn())
    assert taken == {'summary': '', 'digest': ''}  # More sources than the last check may look at.
    assert reads() - before <= 700 and first <= 150


def test_the_check_of_a_summary_stops_at_its_limit(db, reads, summaries, monkeypatch):
    monkeypatch.setattr(chat_context_prefetch, 'RPC_SECONDS', 10)  # The documents run out, not the time.
    for i in range(20):
        say(db, f's{i:02}', 'ai', f'paint {i}.', *(f's{i}-{n}' for n in range(5)), minute=i)
    say(db, 'next', 'human', 'Thanks', minute=30)
    summaries.write('next')
    state = summaries.store.load(UID, 's')
    assert len(state['sources']['ids']) == 100
    for i in range(20):
        for n in range(5):
            merge(db, f's{i}-{n}', f'whole{i}-{n}', 'by_hand')
    delete(db, 'unrelated')
    before = reads()
    assert not summaries.store.load(UID, 's').get('summary')  # It can't be known in time, so it is written again.
    assert reads() - before <= chat_context_prefetch.SUMMARY_READS + 20


def test_records_that_the_server_writes_itself_cost_no_look_at_each_source(db, reads):
    say(db, 'a', 'ai', 'paint', *(f'c{i}' for i in range(30)))
    for i in range(3):
        merge(db, f'part{i}', 'whole', 'by_hand')
    assert texts(chat_context_reads.get_cache_aligned_messages(UID, chat_session_id='s')) == 'paint'
    assert reads() == 4  # The three records, and one look for a recording that is set aside.


@pytest.mark.parametrize('dated', [timedelta(), timedelta(hours=20), None])
def test_an_answer_with_a_wrong_or_no_date_still_ends(db, dated):
    """A phone or a Mac dates its own messages, and its clock can be ahead."""
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'gone')
    row = user(db).collection('messages').document('a')
    at = datetime.now(timezone.utc) + (dated or timedelta())
    row.update({'created_at': at if dated is not None else at.isoformat()})
    delete(db, 'gone')
    kept = conversation_sources.reusable_messages(UID, [row.get().to_dict()], client=db)
    assert kept == []


@pytest.mark.parametrize('dated', [True, False])
def test_the_oldest_answer_decides_how_far_back_to_look(db, dated):
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=3)
    say(db, 'new', 'ai', 'The shed opens at nine.', 'kept', created_at=now)
    say(db, 'old', 'ai', f'{SECRET} sells the paint.', 'gone', created_at=old if dated else old.isoformat())
    delete(db, 'gone', at=now - timedelta(days=2))
    rows = [user(db).collection('messages').document(key).get().to_dict() for key in ('new', 'old')]
    assert texts(conversation_sources.reusable_messages(UID, rows, client=db)) == 'The shed opens at nine.'


@pytest.mark.parametrize('live', ['source_conversation_ids', 'earlier_source_ids', 'joined_source_ids'])
def test_a_source_that_a_live_and_a_deleted_conversation_list_is_live(db, live):
    say(db, 'a', 'ai', f'{SECRET} sells the paint.', 'first')
    user(db).collection('conversations').document('first').delete()
    lists = ('source_conversation_ids', 'earlier_source_ids', 'joined_source_ids')
    for i, field in enumerate(lists):
        fields = {'external_data': {'merge_metadata': {field: ['first']}}}
        stored(db, f'part{i}', deleted=field != live, **fields)
    delete(db, 'unrelated')
    for reader, text in reused(db).items():
        assert SECRET in text, reader
    stored(db, f'part{lists.index(live)}', deleted=True)
    for reader, text in reused(db).items():
        assert SECRET not in text, reader
    assert live_sources.read(UID, ['first'], client=db)['first'].state is live_sources.State.gone  # Not just missing.


@pytest.fixture
def summaries(db):
    """The rolling summary of chat ``s``; its text is what it was made from."""
    user(db).collection('chat_sessions').document('s').set({'id': 's'})
    store = ChatContextStore(messaging=MessagingStore(firestore_client=db))

    async def text(uid, text):
        return text[-4000:]

    def write(up_to, summary=text):
        asyncio.run(refresh(UID, 's', [up_to], store=store, summary=summary))

    def used():
        """Both readers of the summary must agree."""
        loaded = [read(UID, 's').get('summary') for read in (store.load, store.load_for_turn)]
        assert loaded[0] == loaded[1]
        return loaded[0]

    return SimpleNamespace(store=store, write=write, used=used)


def test_a_summary_is_written_again_when_a_source_changes(db, summaries):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'gone', minute=1)
    say(db, '1', 'ai', 'The shed opens at nine.', 'kept', minute=2)
    say(db, '2', 'human', 'Thanks', minute=3)
    summaries.write('2')
    assert SECRET in summaries.used()

    delete(db, 'unrelated')
    assert SECRET in summaries.used()

    delete(db, 'gone')
    assert summaries.used() is None

    summaries.write('2')
    assert SECRET not in summaries.used() and 'opens at nine' in summaries.used()

    # One stored before sources were kept can't be checked, so it isn't used.
    store = summaries.store
    state = store.load(UID, 's')
    revision = state['revision']
    store.save(UID, 's', {'generation': state['generation'], 'summary': SECRET}, revision)
    assert 'summary' not in store.load_for_turn(UID, 's')


def test_a_summary_ends_when_a_source_is_gone_without_a_trace(db, summaries):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    summaries.write('1')
    user(db).collection('conversations').document('first').delete()
    assert SECRET in summaries.used()  # Without any record there is nothing to compare it with.
    delete(db, 'unrelated')
    assert summaries.used() is None


def test_a_task_that_an_answer_names_does_not_end_the_summary(db, summaries):
    call = {'type': 'toolCall', 'name': 'search', 'output': '{"source_id": "a-task"}'}
    say(db, '0', 'ai', 'The shed opens at nine.', 'kept', minute=1, content_blocks=[call])
    call = {'type': 'toolCall', 'name': 'search', 'output': '{"source_id": "gone"}'}
    say(db, '1', 'ai', 'The brush is blue.', minute=2, content_blocks=[call])
    say(db, '2', 'human', 'Thanks', minute=3)
    summaries.write('2')
    delete(db, 'unrelated')
    assert summaries.used()
    delete(db, 'gone')
    assert summaries.used() is None


@pytest.mark.parametrize('others_deleted', [False, True])
def test_a_summary_ends_when_a_source_becomes_untrusted(db, summaries, others_deleted):
    call = {'type': 'toolCall', 'name': 'search', 'output': '{"source_id": "a-task"}'}
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'early', minute=1, content_blocks=[call])
    say(db, '1', 'ai', 'The shed opens at nine.', 'kept', minute=2)
    say(db, '2', 'human', 'Thanks', minute=3)
    if others_deleted:
        delete(db, 'unrelated')
    summaries.write('2')
    stored(db, 'other', pre_pairing_quarantined=True)
    assert SECRET in summaries.used()
    stored(db, 'early', pre_pairing_quarantined=True)
    assert summaries.used() is None
    summaries.write('2')
    assert SECRET not in summaries.used() and 'opens at nine' in summaries.used()


@pytest.mark.parametrize('summary', [True, False])
@pytest.mark.parametrize('deleted', ['gone', 'another one', None])
def test_a_deletion_while_a_turn_is_prepared_leaves_old_words_out(db, unhurried, summaries, deleted, summary):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'gone', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    say(db, 'x', 'ai', f'{SECRET} again.', 'kept' if summary else 'gone', session='another', minute=3)
    if summary:
        summaries.write('1')
    delete(db, 'before', at=datetime.now(timezone.utc) - timedelta(minutes=5))

    async def turn():
        turn = ContextPreparation(UID, 's', ['1'], store=summaries.store, timeout=10)
        await asyncio.gather(*turn.tasks)
        if deleted:
            delete(db, deleted)
        else:  # The server's own records remove no words.
            user(db).collection('deleted_conversations').document('m').set(
                {'deleted_at': datetime.now(timezone.utc), 'empty_recording': True}
            )
        try:
            return await turn.checked_take()
        finally:
            await turn.close()

    time.sleep(1)  # The earlier deletion is older than the margin.
    taken = asyncio.run(turn())
    if deleted == 'gone':
        assert taken == {'summary': '', 'digest': ''}
    else:
        assert (SECRET in taken['summary']) is summary and SECRET in taken['digest']


def test_activity_that_arrives_during_the_last_check_is_not_used(db, monkeypatch, summaries):
    from utils.messaging import context

    say(db, 'x', 'ai', f'{SECRET} sells the paint.', 'gone', session='another')
    read, validate = context.recent_activity, summaries.store.validate_for_turn
    started, checking = threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        rows = read(*args, **kwargs)
        started.set()
        assert checking.wait(5)
        return rows

    def check(*args, **kwargs):
        checking.set()
        time.sleep(0.05)  # Long enough for the activity to arrive.
        return validate(*args, **kwargs)

    monkeypatch.setattr(context, 'recent_activity', slow)
    summaries.store.validate_for_turn = check

    async def turn():
        turn = ContextPreparation(UID, 's', ['1'], store=summaries.store, timeout=10)
        try:
            await turn.tasks[0]
            assert await asyncio.to_thread(started.wait, 5)
            delete(db, 'gone')
            taken = await turn.checked_take()
            assert SECRET in await turn.tasks[1]  # It did arrive.
            return taken
        finally:
            await turn.close()

    assert asyncio.run(turn()) == {'summary': '', 'digest': ''}


@pytest.mark.parametrize('merged_first', [True, False])
@MERGES
def test_a_summary_follows_its_sources_through_merges(db, summaries, how, merged_first):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    if merged_first:
        merge(db, 'first', 'kept', how)
    summaries.write('1')
    if not merged_first:
        merge(db, 'first', 'kept', how)
    delete(db, 'unrelated')
    assert SECRET in summaries.used()
    delete(db, 'kept')
    assert summaries.used() is None


def test_a_summary_remembers_where_its_sources_went(db, summaries):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'first', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    merge(db, 'first', 'kept', 'by_hand')
    summaries.write('1')
    user(db).collection('deleted_conversations').document('first').delete()  # Nothing names the merge any more.
    delete(db, 'kept')
    assert summaries.used() is None


def test_a_longer_summary_keeps_the_sources_of_the_shorter_one(db, summaries):
    for i in range(4):
        say(db, str(i), 'ai', f'Answer {i}', f'c{i}', minute=i)
    summaries.write('1')
    summaries.write('3')
    assert summaries.store.load(UID, 's')['sources']['ids'] == ['c0', 'c1', 'c2']
    delete(db, 'c0')
    assert summaries.used() is None


@pytest.mark.parametrize('more', [False, True])
def test_a_summary_of_too_many_conversations_ends_with_any_deletion(db, summaries, more):
    for i in range(20):
        say(db, str(i), 'ai', f'Answer {i}', *(f'c{i}-{n}' for n in range(5)), minute=i)
    say(db, 'q', 'ai', 'One more', *(['another'] if more else []), minute=30)
    say(db, 'y', 'human', 'Thanks', minute=31)
    say(db, 'z', 'human', 'Bye', minute=32)
    summaries.write('y')
    summaries.write('z')  # The next one has no list to start from, so it keeps none.
    listed = summaries.store.load(UID, 's')['sources']['ids']
    assert listed is None if more else len(listed) == 100
    assert summaries.used()
    turn = summaries.store.load_for_turn(UID, 's')
    delete(db, 'unrelated')
    assert bool(summaries.used()) is not more
    with pytest.raises(PermissionError):  # Without a list, or with more than the last check may look at.
        chat_context_prefetch.assert_nothing_deleted(summaries.store.messaging, UID, turn, set(), 5)


def test_a_summary_that_was_cut_short_knows_the_sources_it_has(db, summaries):
    for i in range(45):
        say(db, f'm{i:02}', 'ai', f'Answer {i}', f'c{i}', minute=i)
    pages = []

    async def interrupted(uid, text):
        pages.append(text)
        if len(pages) == 2:
            raise TimeoutError
        return text[-4000:]

    with pytest.raises(TimeoutError):
        summaries.write('m44', interrupted)
    assert len(summaries.store.load(UID, 's')['sources']['ids']) == 40 and summaries.used()
    delete(db, 'c39')
    assert summaries.used() is None


def test_a_deletion_while_the_summary_is_written_ends_it(db, summaries):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'gone', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)

    async def during(uid, text):
        delete(db, 'gone')
        return text

    summaries.write('1', during)
    assert summaries.used() is None
    summaries.write('1')
    assert SECRET not in summaries.used() and 'Thanks' not in summaries.used()


def test_a_server_whose_clock_is_behind_still_ends_a_summary(db, summaries):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'gone', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    summaries.write('1')
    delete(db, 'gone', at=datetime.now(timezone.utc) - timedelta(seconds=30))
    assert summaries.used() is None


def test_a_failed_check_leaves_no_gap_in_the_summary(db, summaries, monkeypatch):
    say(db, '0', 'ai', 'The shed opens at nine.', 'kept', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    say(db, '2', 'ai', 'The brush is blue.', 'kept', minute=3)
    say(db, '3', 'human', 'Bye', minute=4)
    delete(db, 'unrelated')
    summaries.write('1')
    before = summaries.store.load(UID, 's')
    with monkeypatch.context() as patch:
        unreadable(patch)
        with pytest.raises(ConversationMarkersUnavailable):
            summaries.write('3')
    assert summaries.store.load(UID, 's') == before
    summaries.write('3')
    assert 'opens at nine' in summaries.used() and 'brush is blue' in summaries.used()


def test_an_unreadable_check_of_a_stored_summary_raises(db, summaries, monkeypatch):
    say(db, '0', 'ai', f'{SECRET} sells the paint.', 'gone', minute=1)
    say(db, '1', 'human', 'Thanks', minute=2)
    summaries.write('1')
    delete(db, 'unrelated')
    unreadable(monkeypatch)
    for read in (summaries.store.load, summaries.store.load_for_turn):
        with pytest.raises(ConversationMarkersUnavailable):
            read(UID, 's')


@pytest.mark.parametrize('withheld', [98, 338])
def test_an_older_mcp_client_costs_one_pass_over_the_chat(db, reads, withheld):
    batch = db.batch()
    for i in range(withheld + 2):
        row = {
            'id': str(i),
            'text': f'text {i}',
            'memories_id': ['gone' if i < withheld else 'kept'],
            'sender': 'ai',
            'plugin_id': None,
            'type': 'text',
            'created_at': NOW - timedelta(minutes=i),
        }
        batch.set(user(db).collection('messages').document(str(i)), row)
    # Newer than all of them, and neither is part of the chat a client reads.
    for key, fields in {'p': {'message_source': 'proactive_notification'}, 'r': {'reported': True}}.items():
        row = {**row, 'id': key, 'text': key, 'memories_id': [], 'created_at': NOW + timedelta(minutes=1)}
        batch.set(user(db).collection('messages').document(key), {**row, **fields})
    batch.commit()
    stored(db, 'kept')
    delete(db, 'gone')
    answer = other.get_chat_messages_by_received(UID, 1, 0)
    assert [row['text'] for row in answer['messages']] == [f'text {withheld}'] and answer['next_cursor']
    assert reads('messages') == withheld + 4  # No row twice.
