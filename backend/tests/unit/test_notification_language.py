"""'<app> says' pushes are written in the user's saved language (#29689).

Two of them carry model text: the answer to a voice question, whose transcript may be in a language the
user never spoke, and the notification generated from an app's prompt. Both run here up to the model call.
"""

import contextlib
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', '0123456789abcdef0123456789abcdef')
os.environ.setdefault('OPENAI_API_KEY', 'sk-test')

import database.voice_chat_wake as voice_chat_wake
import utils.app_integrations as app_integrations
import utils.chat as chat
import utils.llm.chat as llm_chat
import utils.retrieval.agentic as agentic
import utils.retrieval.graph as graph
from config.output_language import EPISODE_OUTPUT_LANGUAGE_PIN_ENV
from database import users as users_db
from utils.observability import langsmith_prompts
from utils.retrieval.chat_mount import chat_request_messages

# What auto-detection can return for a short, noisy clip from someone who speaks no Japanese.
MISHEARD = 'ご視聴ありがとうございました'
MODEL_TEXT = 'Graag gedaan!'


class FakeChatModel:
    """Record the messages the agent loop sends and stream one fixed answer."""

    def __init__(self):
        self.request = []

    def bind(self, **_kwargs):
        return self

    async def astream(self, messages):
        self.request = messages
        yield SimpleNamespace(content=MODEL_TEXT, tool_calls=[], tool_call_chunks=[])


@pytest.fixture
def preference(monkeypatch):
    read = MagicMock(return_value='nl')
    monkeypatch.setattr(users_db, 'get_user_language_preference', read)
    return read


@pytest.fixture
def chat_model(monkeypatch):
    model = FakeChatModel()
    monkeypatch.setattr(agentic, 'get_llm', lambda *_args, **_kwargs: model)
    monkeypatch.setattr(agentic, 'load_app_tools', lambda _uid: [])
    monkeypatch.setattr(graph, '_current_prompt_metadata', AsyncMock(return_value=('<dt/>', 'UTC')))
    monkeypatch.setattr(llm_chat, 'get_user_name', lambda *_args, **_kwargs: 'Alice')
    monkeypatch.setattr(llm_chat.goals_db, 'get_user_goals', lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        langsmith_prompts, 'get_agentic_system_prompt_template', MagicMock(side_effect=RuntimeError('offline'))
    )
    return model


def _stored(message_id, sender, text):
    return {
        'id': message_id,
        'text': text,
        'created_at': datetime(2026, 12, 20, tzinfo=timezone.utc),
        'sender': sender,
        'type': 'text',
    }


@pytest.fixture
def ask_by_voice(monkeypatch, chat_model):
    """Send a voice clip through the stream; return the model request and the pushes that followed."""

    async def ask(transcript, history=()):
        stored = list(history)
        chat_db = MagicMock()
        chat_db.get_chat_session.return_value = None
        chat_db.get_messages.side_effect = lambda *_args, **_kwargs: list(reversed(stored))
        chat_db.add_message.side_effect = lambda _uid, message, **_kwargs: stored.append(message)
        push = AsyncMock(return_value=1)
        monkeypatch.setattr(chat, 'chat_db', chat_db)
        monkeypatch.setattr(chat, 'transcribe_voice_message_segment', lambda *_args, **_kwargs: (transcript, None))
        monkeypatch.setattr(chat, 'send_client_displayed_notification_async', push)
        monkeypatch.setattr(voice_chat_wake, 'publish_voice_message', AsyncMock())

        answers = []
        async for _ in chat.process_voice_message_segment_stream(
            'clip.wav', 'uid-1', 'multi', platform='ios', register_answer=lambda _id, send: answers.append(send)
        ):
            pass
        for send in answers:
            await send()
        return chat_model.request, [call.args[1:3] for call in push.call_args_list]

    return ask


def _turn_instructions(request):
    """System messages next to the question, without the cached system prompt that opens the request."""
    return [message['content'] for message in request[1:] if message['role'] == 'system']


@pytest.mark.parametrize('saved, language', [('nl', 'nl'), ('en', 'en'), ('pt-BR', 'pt-br')])
async def test_misheard_voice_question_asks_for_an_answer_in_the_saved_language(
    preference, ask_by_voice, saved, language
):
    preference.return_value = saved
    request, pushes = await ask_by_voice(MISHEARD)

    assert pushes == [('omi says', MODEL_TEXT)]
    assert request[-1]['role'] == 'user'
    assert request[-2]['role'] == 'system'
    assert f'write the answer and\nany follow-up question in {language}' in request[-2]['content']


async def test_voice_language_rule_follows_earlier_wrong_language_messages(preference, ask_by_voice):
    history = [_stored('m1', 'human', MISHEARD), _stored('m2', 'ai', 'どういたしまして！')]
    request, _ = await ask_by_voice('Wat staat er morgen gepland?', history)

    assert [message['role'] for message in request] == ['system', 'user', 'assistant', 'system', 'user']
    assert "The user's language is nl" in request[-2]['content']


@pytest.mark.parametrize('saved', ['', None, 'multi'])
async def test_voice_question_without_a_saved_language_is_unchanged(preference, ask_by_voice, saved):
    preference.return_value = saved
    request, _ = await ask_by_voice(MISHEARD)

    assert _turn_instructions(request) == []


async def test_voice_question_is_answered_when_the_preference_read_fails(preference, ask_by_voice):
    preference.side_effect = RuntimeError('firestore unavailable')
    request, pushes = await ask_by_voice(MISHEARD)

    assert _turn_instructions(request) == []
    assert pushes == [('omi says', MODEL_TEXT)]


async def test_typed_question_is_unchanged(preference, chat_model):
    message = chat.Message(**_stored('m1', 'human', '¿Qué tengo mañana?'))
    async for _ in graph.execute_chat_stream('uid-1', [message], platform='ios', typed_message_id='m1'):
        pass

    assert chat_model.request[-1]['role'] == 'user'
    assert _turn_instructions(chat_model.request) == []
    preference.assert_not_called()


def test_language_rule_and_chat_scope_share_one_system_message():
    scope = {'start_date': '2026-12-20T00:00:00+00:00', 'end_date': '2026-12-20T23:59:59+00:00'}
    turn = {'chat_scope': scope, 'answer_language': 'nl'}
    request = chat_request_messages([{'role': 'user', 'content': 'hoi'}], turn)

    assert [message['role'] for message in request] == ['system', 'user']
    assert '2026-12-20' in request[0]['content']
    assert "The user's language is nl" in request[0]['content']


@pytest.fixture
def app_notification(monkeypatch):
    """Generate a push from an app's prompt; return the prompt the model received and the pushed text."""

    def generate(prompt):
        app = MagicMock(id='app-1')
        app.name = 'Omi'
        app.filter_proactive_notification_scopes.return_value = []
        llm = MagicMock()
        llm.invoke.return_value.content = MODEL_TEXT
        push = MagicMock()
        for name, value in {
            'generated_compute_allowed': lambda *_args: True,
            'account_deletion_blocks_user_work': lambda _uid: False,
            '_hit_proactive_notification_rate_limits': lambda *_args: False,
            '_proactive_daily_cap_reached': lambda _uid: False,
            '_set_proactive_noti_sent_at': MagicMock(),
            '_user_day_zone': lambda _uid: timezone.utc,
            'incr_daily_notification_count': MagicMock(),
            'get_prompt_memories': lambda _uid: ('Alice', ''),
            'track_usage': lambda *_args: contextlib.nullcontext(),
            'get_llm': lambda _feature: llm,
            'send_app_notification': push,
        }.items():
            monkeypatch.setattr(app_integrations, name, value)
        app_integrations._process_proactive_notification('uid-1', app, {'prompt': prompt})
        push.assert_called_once_with('uid-1', 'Omi', 'app-1', MODEL_TEXT)
        return llm.invoke.call_args.args[0]

    return generate


def test_app_notification_prompt_ends_with_the_saved_language(preference, app_notification):
    sent = app_notification(f'Give brief advice about this conversation: {MISHEARD}')

    assert sent.startswith('Give brief advice about this conversation')
    assert 'Write the notification in nl' in sent.split(MISHEARD)[1]


def test_app_notification_without_a_saved_language_is_unchanged(preference, app_notification):
    preference.return_value = ''

    assert app_notification('Give brief advice.') == 'Give brief advice.'


async def test_the_output_language_kill_switch_covers_both(preference, ask_by_voice, app_notification, monkeypatch):
    monkeypatch.setenv(EPISODE_OUTPUT_LANGUAGE_PIN_ENV, 'off')
    request, _ = await ask_by_voice(MISHEARD)

    assert _turn_instructions(request) == []
    assert app_notification('Give brief advice.') == 'Give brief advice.'
