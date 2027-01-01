"""Screen text from released Windows apps never reaches the model or the saved chat."""

import asyncio
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.chat import SendMessageRequest
from routers import chat, desktop_chat
from utils import chat_turn
from utils.chat_screen_text import drop_screen_text, drop_screen_text_from_messages

# `readCurrentScreen` in v1.0.35-windows, byte for byte. Every tagged Windows version ships the same file.
WINDOWS_FIRST_LINE = (
    "[Screen context — OCR of what is on the user's screen right now, provided as background only. "
    "Use it ONLY if the user's message is about what is on their screen. If it is not, ignore this completely: "
    "do not describe, summarize, or mention the screen.]"
)
LOCAL = 'Local context:\n- uses VS Code\nThe Local context above is background reference about this machine.'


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
        "Why does it say [Screen context — OCR of what is on the user's screen right now, x] here?\nsecond\n\nthird",
    ],
)
def test_other_text_is_untouched(text):
    assert drop_screen_text(text) == text


def test_a_block_with_nothing_after_it_leaves_nothing():
    assert drop_screen_text(block('secret')) == ''


def test_every_block_in_one_text_is_removed():
    assert drop_screen_text(sent(block('secret one'), 'a', block(f'secret\n{block("two")}'), 'b')) == sent('a', 'b')


def test_a_hostile_text_takes_no_time():
    text = WINDOWS_FIRST_LINE * 60_000  # 16 MB without a line break
    started = time.perf_counter()
    assert drop_screen_text(text) == text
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


def test_a_sent_message_reaches_the_turn_and_the_saved_chat_without_the_screen(monkeypatch):
    turns = []
    monkeypatch.setattr(chat, 'run_chat_turn', lambda uid, surface, session, data, *a, **k: turns.append(data) or {})
    chat.send_message(
        SendMessageRequest(text=sent(block('secret'), LOCAL, 'hi')), request=SimpleNamespace(headers={}), uid='u'
    )
    assert turns[0].text == sent(LOCAL, 'hi')


def test_blocks_saved_earlier_do_not_reach_the_model_again(monkeypatch):
    def saved(sender, text):
        return dict(id='m', text=text, created_at=datetime.now(timezone.utc), sender=sender, type='text')

    rows = [saved('human', 'next'), saved('ai', 'answer'), saved('human', sent(block('secret'), 'question'))]
    models = []

    async def model(uid, messages, *a, **k):
        models.append([m.text for m in messages])
        yield None

    for name, value in {
        'feature_activity': MagicMock(),
        'enforce_chat_quota': lambda *a, **k: None,
        'resolve_chat_target': lambda *a: SimpleNamespace(app_id=None, session=None),
        '_record_chat_quota_question': lambda *a, **k: None,
        '_persist_message': lambda *a, **k: None,
        'get_available_app_by_id': lambda *a: None,
        'chat_db': SimpleNamespace(get_cache_aligned_messages=lambda *a, **k: rows),
        'execute_chat_stream': model,
    }.items():
        monkeypatch.setattr(chat_turn, name, value)

    async def drain(stream):
        async for _ in stream:
            pass

    sink = SimpleNamespace(response=lambda stream, **k: stream)
    stream = chat_turn.run_chat_turn('u', 'app', None, SendMessageRequest(text='next'), sink, principal=MagicMock())
    asyncio.run(drain(stream))
    assert models == [['question', 'answer', 'next']]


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
