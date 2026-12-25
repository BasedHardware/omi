"""Screen text from released Windows apps never reaches the model or the saved chat."""

import asyncio
import copy
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import chat as chat_db, voice_chat_wake
from database.chat_context import ChatContextStore
from database.chat_context_reads import get_recent_activity
from models.chat import Message, SendMessageRequest
from models.feedback import FeedbackContextPointer, FeedbackContextTurn, FeedbackTargetKind
from routers import chat, chat_sessions, desktop_chat, users
from utils import ai_profile_refresh, app_integrations, chat as chat_util, chat_turn, encryption, feedback_context
from utils.chat_screen_text import drop_screen_text, drop_screen_text_from_messages
from utils.llm import ai_user_profile, goals, persona
from utils.mcp_server.handlers.other import get_chat_messages
from utils.messaging.context import digest_text
from utils.messaging.history import search_history
from utils.retrieval.agentic import _messages_to_anthropic

# `readCurrentScreen` in v1.0.35-windows, byte for byte. Every tagged Windows version ships the same file.
WINDOWS_FIRST_LINE = (
    "[Screen context — OCR of what is on the user's screen right now, provided as background only. "
    "Use it ONLY if the user's message is about what is on their screen. If it is not, ignore this completely: "
    "do not describe, summarize, or mention the screen.]"
)
# `formatContextBlock` and `GUARD_LINE`, the same bytes in all 37 tagged versions.
GUARD = (
    'The Local context above is background reference about this machine, provided only to keep you accurate. '
    'Use it solely when it is relevant to the question. Do NOT recite or list these facts '
    '(especially programming languages or file counts) unless the user actually asks about them, '
    'and do NOT infer relationships between them — e.g. that all projects live in one folder/workspace. '
    'Answer the question naturally, and never introduce technologies, frameworks, or projects that are not listed above.'
)
LOCAL = f'Local context:\nApps:\n- uses VS Code\n\n{GUARD}'


def sent(*parts):
    return '\n\n'.join(parts)


def block(text):
    return f'{WINDOWS_FIRST_LINE}\n{text}'


SCREENS = ['secret balance', 'Inbox\nsecret mail\n[1] row]', 'secret ' * 571 + '…']


@pytest.mark.parametrize('screen', SCREENS)
@pytest.mark.parametrize('question', ['hi', 'first\n\nsecond', '', 'Local context: what is it?'])
def test_only_the_screen_block_is_removed(screen, question):
    assert drop_screen_text(sent(block(screen), question)) == question
    assert drop_screen_text(sent(block(screen), LOCAL, question)) == sent(LOCAL, question)


@pytest.mark.parametrize(
    'text',
    [
        'What is a [Screen context] block?',
        '[Screen shared in chat — OCR of the screen]\nkept, the switch is on\n\nwhat is this?',
        sent(LOCAL, 'hi'),
        sent('why does it send this?', block('pasted'), 'end'),
        block('why do you send this?'),  # the apps always put a blank line after the block
        f"{block('pasted')}\nwhy do you send this?",
        "Why does it say [Screen context — OCR of what is on the user's screen right now, x] here?\nsecond\n\nthird",
    ],
)
def test_other_text_is_untouched(text):
    assert drop_screen_text(text) == text


@pytest.mark.parametrize('screen', SCREENS)
@pytest.mark.parametrize(
    'words',
    [
        sent('MINE0', LOCAL, 'MINE1'),  # looks like a screen text with a blank line and the app's own local context
        sent('Local context:\nmy notes', 'more'),
        sent('first', 'Local context:\nmy notes', 'last'),
        sent('why do you say this?', block('pasted'), 'end'),
    ],
)
def test_no_word_of_the_person_is_lost(screen, words):
    assert drop_screen_text(sent(block(screen), words)) == words
    assert drop_screen_text(sent(block(screen), LOCAL, words)) == sent(LOCAL, words)


def test_a_blank_line_in_the_screen_text_leaves_the_rest_of_it():
    assert drop_screen_text(sent(block('secret'), 'more screen', LOCAL, 'hi')) == sent('more screen', LOCAL, 'hi')


def test_a_block_sent_without_words_leaves_nothing():
    assert drop_screen_text(sent(block('secret'), '')) == ''


def test_every_block_in_one_desktop_turn_is_removed():
    messages = [{'content': sent(block('secret one'), 'a', block(f'secret\n{block("two")}'), 'b')}]
    drop_screen_text_from_messages(messages)
    assert messages == [{'content': sent('a', 'b')}]


def test_a_hostile_text_takes_no_time():
    text = WINDOWS_FIRST_LINE * 60_000  # 16 MB without a line break
    started = time.perf_counter()
    messages = [{'content': text}]
    drop_screen_text_from_messages(messages)
    assert drop_screen_text(text) == messages[0]['content'] == text
    assert time.perf_counter() - started < 2


def test_every_turn_of_a_desktop_history_is_cleaned():
    wrapped = sent('<context>earlier turns</context>', block('secret one'), LOCAL, 'question one')
    messages = [
        {'role': 'user', 'content': wrapped},
        {'role': 'assistant', 'content': None, 'tool_calls': []},
        {
            'role': 'user',
            'content': [{'type': 'text', 'text': sent(block('secret two'), 'question two')}, {'type': 'x'}],
        },
        'not a message',
    ]
    drop_screen_text_from_messages(messages)
    assert 'secret' not in json.dumps(messages)
    assert messages[0]['content'] == sent('<context>earlier turns</context>', LOCAL, 'question one')
    assert messages[2]['content'][0]['text'] == 'question two'


@pytest.mark.parametrize('messages', [None, 'x', [], [None]])
def test_a_malformed_history_is_left_to_the_route(messages):
    drop_screen_text_from_messages(messages)


@pytest.mark.parametrize('platform', ['windows', None])
@pytest.mark.parametrize(
    'text, kept',
    [
        (sent(block('secret'), LOCAL, 'hi'), sent(LOCAL, 'hi')),
        (sent(block('secret'), 'MINE0', LOCAL, 'MINE1'), sent('MINE0', LOCAL, 'MINE1')),
        (block('why do you send this?'), block('why do you send this?')),
    ],
)
def test_a_windows_message_reaches_the_turn_and_the_saved_chat_without_the_screen(monkeypatch, platform, text, kept):
    assert text_after_sending(monkeypatch, platform, text) == kept


@pytest.mark.parametrize('platform', ['ios', 'android', 'web', 'macos'])
def test_a_block_pasted_in_another_app_is_saved_whole(monkeypatch, platform):
    text = sent(f"{block('pasted')}\ntyped under it", 'question')
    assert text_after_sending(monkeypatch, platform, text) == text
    assert text_after_sending(monkeypatch, 'windows', text) == 'question'


def text_after_sending(monkeypatch, platform, text):
    turns = []
    monkeypatch.setattr(chat, 'run_chat_turn', lambda uid, surface, session, data, *a, **k: turns.append(data) or {})
    request = SimpleNamespace(headers={})
    chat.send_message(SendMessageRequest(text=text), request=request, uid='u', x_app_platform=platform)
    return turns[0].text


def test_only_the_apps_own_saved_block_is_cut_from_the_history_the_model_reads(monkeypatch):
    rows = saved_rows()
    rows[3]['text'] = sent(block('secret'), block('pasted'), 'question')
    store(monkeypatch, rows)
    models = []

    async def model(uid, messages, *a, **k):
        models.append([m.text for m in messages])
        yield None

    for name, value in {
        'feature_activity': MagicMock(),
        'enforce_chat_quota': lambda *a, **k: None,
        'resolve_chat_target': lambda *a: SimpleNamespace(app_id=None, session=None),
        '_record_chat_quota_question': lambda *a, **k: None,
        '_persist_message': lambda *a: None,
        'get_available_app_by_id': lambda *a: None,
        'chat_db': SimpleNamespace(get_cache_aligned_messages=chat_db.get_cache_aligned_messages),
        'execute_chat_stream': model,
    }.items():
        monkeypatch.setattr(chat_turn, name, value)

    async def drain(stream):
        async for _ in stream:
            pass

    sink = SimpleNamespace(response=lambda stream, **k: stream)
    stream = chat_turn.run_chat_turn('u', 'app', None, SendMessageRequest(text='next'), sink, principal=MagicMock())
    asyncio.run(drain(stream))
    assert models == [[QUESTION, 'the old answer', '', sent(block('pasted'), 'question')]]


def test_old_desktop_apps_send_saved_messages_for_the_profile_and_the_screen_is_cut(monkeypatch):
    sources = []
    answer = SimpleNamespace(profile_text='p', data_sources_used=[], item_count=0)
    monkeypatch.setattr(users, 'generated_compute_configured', lambda: False)
    monkeypatch.setattr(
        ai_user_profile, 'synthesize_ai_user_profile', lambda uid, given, **k: sources.append(given) or answer
    )
    # `fetchMessages` in v1.0.35-windows trims each line, so a block alone arrives without its blank line.
    lines = [f"[human] {sent(block('secret'), LOCAL, 'question')}", f"[human] {block('secret alone')}", '[ai] answer']
    asyncio.run(users.synthesize_ai_profile(users.SynthesizeAIUserProfileRequest(messages=lines), uid='u'))
    assert sources[0].messages == [f"[human] {sent(LOCAL, 'question')}", '[human] ', '[ai] answer']


def test_the_desktop_route_answers_from_the_cleaned_text(monkeypatch):
    seen = []
    monkeypatch.setattr(desktop_chat, 'llm_stub_enabled', lambda: True)
    monkeypatch.setattr(
        desktop_chat, 'stub_chat_completions_json', lambda body: seen.append(json.dumps(body)) or {'choices': []}
    )
    app = FastAPI()
    app.include_router(desktop_chat.router)
    app.dependency_overrides[desktop_chat.auth.get_current_user_uid] = lambda: 'u'
    body = {'model': 'omi-sonnet', 'messages': [{'role': 'user', 'content': sent(block('secret'), 'hi')}]}
    assert TestClient(app).post('/v2/chat/completions', json=body).status_code == 200
    assert len(seen) == 1 and 'secret' not in seen[0] and '"hi"' in seen[0]


# Readers of blocks that were saved before the server cut them.


class SavedMessages:
    """`users/u/messages` without a write method. Rows are live, so an edit in place shows in the stored copy."""

    def __init__(self, rows):
        self.rows = rows

    def _with(self, rows):
        return SavedMessages(list(rows))

    def where(self, field=None, _op=None, value=None, *, filter=None):
        if filter is not None:  # every reader here filters by equality
            field, value = filter.field_path, filter.value
        return self._with(row for row in self.rows if row.get(field) == value)

    def order_by(self, field, direction=None):
        if field == '__name__':
            return self
        return self._with(sorted(self.rows, key=lambda row: row[field], reverse=direction == 'DESCENDING'))

    def limit(self, count):
        return self._with(self.rows[:count])

    def select(self, _fields):
        return self

    def end_before(self, boundary):
        return self._with(self.rows[: self.rows.index(boundary.to_dict())])

    def start_after(self, document):
        return self._with(self.rows[self.rows.index(document.to_dict()) + 1 :])

    def stream(self, **_options):
        return iter([SimpleNamespace(id=row['id'], to_dict=lambda row=row: row) for row in self.rows])


SAVED_AT = datetime(2026, 12, 1, tzinfo=timezone.utc)
QUESTION = 'the old question'
UNTOUCHED = 'What is a [Screen context] block?'


def saved_rows():
    """Oldest first: an encrypted block with a question, an answer, a block alone, a message without a block."""
    texts = [
        ('human', encryption.encrypt(sent(block('secret balance'), QUESTION), 'u')),
        ('ai', 'the old answer'),
        ('human', sent(block('secret alone'), '')),
        ('human', UNTOUCHED),
    ]
    rows = [
        dict(id=f'm{i}', text=text, sender=sender, type='text', created_at=SAVED_AT + timedelta(minutes=i))
        | dict(plugin_id=None, chat_session_id='s')
        for i, (sender, text) in enumerate(texts)
    ]
    rows[0]['data_protection_level'] = 'enhanced'
    return rows


def replace(monkeypatch, target, **values):
    for name, value in values.items():
        monkeypatch.setattr(target, name, value)


def store(monkeypatch, rows):
    client = MagicMock()
    client.collection.return_value.document.return_value.collection.side_effect = lambda name: {
        'messages': SavedMessages(rows)
    }[name]
    replace(monkeypatch, chat_db, db=client)
    replace(monkeypatch, feedback_context, get_firestore_client=lambda: client)


@pytest.fixture
def saved(monkeypatch):
    """The stored rows. Whatever the test reads, they must be the same afterwards."""
    rows = saved_rows()
    before = copy.deepcopy(rows)
    store(monkeypatch, rows)
    yield rows
    assert rows == before


def read_goal_advice(monkeypatch):
    replace(
        monkeypatch, goals, vector_search=lambda *a, **k: [], conversations_db=MagicMock(), MemoryService=MagicMock()
    )
    return goals._get_goal_context('u', 'title')['chat_context']


def read_summary(monkeypatch):
    store = ChatContextStore(messaging=SimpleNamespace(user=lambda uid: chat_db.db.collection('users').document(uid)))
    store.assert_access = lambda uid, session: None
    messages, _, _ = store.source_page('u', 's', 'm3')
    assert [m['role'] for m in messages] == ['user', 'assistant']  # the block alone is skipped
    return json.dumps(messages) + UNTOUCHED


def read_feedback_admin(monkeypatch):
    turns = [
        FeedbackContextTurn(
            message_id=f'm{i}', sender='human', created_at=SAVED_AT, position='before', seconds_from_rated=0
        )
        for i in range(4)
    ]
    pointer = FeedbackContextPointer(
        event_id='e', uid='u', target_kind=FeedbackTargetKind.chat_message, target_id='m1', turns=turns
    )
    shown = feedback_context.hydrate_context(pointer)
    assert not shown.unavailable and shown.turns[2].text == ''
    return shown.model_dump_json()


def read_shared_link(monkeypatch):
    share = {'uid': 'u', 'display_name': 'U', 'message_ids': ['m0', 'm1', 'm2', 'm3']}
    replace(monkeypatch, chat, get_chat_share=lambda token: share, account_deletion_blocks_user_work=lambda uid: False)
    shared = chat.get_shared_chat_messages('token')
    assert shared['count'] == 4
    return json.dumps(shared)


def read_app_notification(monkeypatch):
    prompts = []

    def model(prompt):
        prompts.append(prompt)
        return SimpleNamespace(content='')

    # The app's own chat is read by app id; the saved rows belong to the main one.
    app = SimpleNamespace(
        id=None,
        name='App',
        has_capability=lambda name: True,
        filter_proactive_notification_scopes=lambda params: params,
    )
    replace(
        monkeypatch,
        app_integrations,
        account_deletion_blocks_user_work=lambda uid: False,
        generated_compute_allowed=lambda *a: True,
        _hit_proactive_notification_rate_limits=lambda *a: False,
        _proactive_daily_cap_reached=lambda uid: False,
        get_prompt_memories=lambda uid: ('', ''),
        track_usage=MagicMock(),
        get_llm=lambda feature: SimpleNamespace(invoke=model),
    )
    app_integrations._process_proactive_notification('u', app, {'prompt': '{{user_chat}}', 'params': ['user_chat']})
    return prompts[0]


READERS = {
    'mcp and developer reads': lambda _: json.dumps(get_chat_messages('u', {}), default=str),
    'app notification': read_app_notification,
    'shared link': read_shared_link,
    'chat history': lambda _: json.dumps(chat_db.get_cache_aligned_messages('u', chat_session_id='s'), default=str),
    'rolling summary': read_summary,
    'activity digest': lambda _: digest_text(get_recent_activity('u')),
    'goal advice': read_goal_advice,
    'ai profile': lambda _: '\n'.join(ai_profile_refresh._messages('u')),
    'feedback admin': read_feedback_admin,
}


@pytest.mark.parametrize('reader', READERS)
def test_a_saved_block_is_cut_for_every_reader(saved, monkeypatch, reader):
    text = READERS[reader](monkeypatch)
    assert 'secret' not in text and 'OCR of what is on' not in text
    assert QUESTION in text and 'the old answer' in text and UNTOUCHED in text


def test_a_message_that_was_only_a_block_keeps_its_place_in_mcp_pages(saved):
    first = get_chat_messages('u', {'limit': 2})
    second = get_chat_messages('u', {'limit': 2, 'cursor': first['next_cursor']})
    assert [(m['id'], m['text']) for m in first['messages']] == [('m3', UNTOUCHED), ('m2', '')]
    assert [m['id'] for m in second['messages']] == ['m1', 'm0'] and 'next_cursor' not in second


def test_chat_search_does_not_match_or_return_a_saved_block(saved):
    assert search_history('u', 'secret') == []
    assert [row['text'] for row in search_history('u', 'old question')] == [QUESTION]


def isolate_voice_and_greetings(monkeypatch, seen):
    async def stream(uid, messages, *a, **k):
        seen.append([m.text for m in messages])
        yield None

    replace(
        monkeypatch,
        chat_util,
        transcribe_voice_message_segment=lambda *a, **k: ('spoken', 'en'),
        execute_graph_chat=lambda uid, messages, app: seen.append([m.text for m in messages]) or ('ok', False, []),
        execute_graph_chat_stream=stream,
        send_chat_message_notification=MagicMock(),
        get_available_app_by_id=lambda *a: None,
        initial_chat_message=lambda uid, app, history: seen.append(history) or 'hello',
        track_usage=MagicMock(),
    )
    session = {'id': 's', 'created_at': SAVED_AT}
    replace(
        monkeypatch,
        chat_db,
        add_message=MagicMock(),
        add_message_to_chat_session=MagicMock(),
        get_chat_session=lambda *a, **k: session,
        get_chat_session_by_id=lambda *a: session,
    )
    replace(monkeypatch, voice_chat_wake, publish_voice_message=AsyncMock())


def test_voice_chat_answers_without_a_saved_block(saved, monkeypatch):
    seen = []
    isolate_voice_and_greetings(monkeypatch, seen)
    chat_util.process_voice_message_segment('a.wav', 'u', 'en')

    async def drain():
        async for _ in chat_util.process_voice_message_segment_stream('a.wav', 'u', 'en', register_answer=MagicMock()):
            pass

    asyncio.run(drain())
    assert seen == [[QUESTION, 'the old answer', UNTOUCHED]] * 2


@pytest.mark.parametrize('session', [None, 's'])
def test_a_greeting_is_written_without_a_saved_block(saved, monkeypatch, session):
    seen = []
    isolate_voice_and_greetings(monkeypatch, seen)
    chat_util.initial_message_util('u', chat_session_id=session)
    assert 'secret' not in seen[0] and QUESTION in seen[0] and UNTOUCHED in seen[0]


def test_no_chat_model_gets_an_empty_message_for_a_block_alone(saved, monkeypatch):
    calls = []
    model = SimpleNamespace(invoke=lambda messages, *a: calls.append(messages) or SimpleNamespace(content='hi'))
    replace(monkeypatch, persona, get_llm=lambda *a, **k: model, track_usage=MagicMock())
    history = [Message(**row) for row in reversed(chat_db.get_messages('u', chat_session_id='s'))]
    app = MagicMock(persona_prompt='persona')
    kept = [QUESTION, 'the old answer', UNTOUCHED]

    assert [m['content'] for m in _messages_to_anthropic(history)] == kept
    persona.initial_persona_chat_message('u', app, history)
    persona.answer_persona_question_stream('u', app, history, [])
    assert [m.content for m in calls[0]][1:-1] == [m.content for m in calls[1]][1:] == kept

    history[2].files_id = ['f']  # a file sent without words is still a turn
    assert len(_messages_to_anthropic(history)) == 4
    persona.answer_persona_question_stream('u', app, history, [])
    assert len(calls[2]) == 5


def test_the_owner_and_the_export_still_get_everything_that_is_stored(saved, monkeypatch):
    replace(monkeypatch, chat, resolve_chat_target=lambda *a: SimpleNamespace(app_id=None, session_id='s'))
    replace(monkeypatch, chat_db, filter_chat_sources=lambda *a, **k: set())
    stored = [UNTOUCHED, sent(block('secret alone'), ''), 'the old answer', sent(block('secret balance'), QUESTION)]
    page = dict(app_id=None, limit=10, offset=0, uid='u')
    # `include_conversations` reads other collections; the rows themselves come from the same page.
    client = chat_db.db
    client.get_all.return_value = []
    client.collection.return_value.document.return_value.collection.side_effect = lambda name: (
        SavedMessages(copy.deepcopy(saved)) if name == 'messages' else MagicMock()
    )
    assert [m.text for m in chat.get_messages(plugin_id=None, chat_session_id='s', **page)] == stored
    assert [m.text for m in chat_sessions.get_messages(session_id='s', **page)] == stored
    assert [m['text'] for m in chat_db.iter_all_messages('u')] == stored


def test_a_protection_change_writes_the_whole_message_back(monkeypatch):
    row = saved_rows()[2]
    client = MagicMock()
    client.get_all.return_value = [SimpleNamespace(exists=True, id='m2', reference='ref', to_dict=lambda: row)]
    replace(monkeypatch, chat_db, db=client)
    chat_db.migrate_chats_level_batch('u', ['m2'], 'enhanced')
    written = client.batch.return_value.update.call_args.args[1]
    assert encryption.decrypt(written['text'], 'u') == row['text']
