"""Somebody else can chat with a persona without reading the prompt Omi wrote for it.

Phone, web and Windows chats send the persona's id and the server loads the stored prompt. These tests call the
real chat routes as another person and read what the model was given, next to what the app route returned.
"""

# test-fidelity: allow the real chat routes run end to end; the patches replace only the database, the model and quota

import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import utils.chat as chat_utils
import utils.chat_turn as chat_turn
import utils.llm.chat as llm_chat
import utils.llm.persona as persona_llm
import utils.retrieval.agentic as agentic
import utils.retrieval.graph as graph
from models.persona_sources import short_persona_prompt
from routers import apps, chat, chat_generation
from utils import apps as apps_utils
from utils.chat_session_target import ResolvedChatTarget
from utils.observability import langsmith_prompts

FACTS = 'Ada works at a harbour.'
FULL_PROMPT = f'You are Ada. {FACTS} Personal Facts and Context: sails on Sundays'


@pytest.fixture
def persona():
    return {
        'id': 'p',
        'uid': 'owner',
        'name': 'Ada',
        'username': 'ada',
        'author': 'Ada',
        'description': 'A sailor',
        'image': '',
        'status': 'approved',
        'approved': True,
        'private': False,
        'category': 'personality-emulation',
        'capabilities': ['persona'],
        'connected_accounts': ['omi'],
        'persona_prompt': FULL_PROMPT,
    }


@pytest.fixture
def routes(monkeypatch, persona):
    """The real app and chat routes. The database holds one persona, and ``told`` collects what the model is given."""
    state = SimpleNamespace(viewer='other', told=[])

    def invoke(messages, *_args, **_kwargs):
        first = messages[0]
        state.told.append(first['content'] if isinstance(first, dict) else first.content)
        return SimpleNamespace(content='ahoy')

    async def run_agent(system_prompt, _messages, _schemas, _registry, callback, answer, _guard, _config):
        state.told.append(system_prompt)
        answer.append('ahoy')
        await callback.put_data('ahoy')
        await callback.end()

    def no_template():
        raise RuntimeError('no remote template')

    # The stored persona, and nothing else about apps.
    monkeypatch.setattr(apps_utils, 'get_app_by_id_db', lambda app_id: copy.deepcopy(persona))
    monkeypatch.setattr(apps_utils, 'get_persona_by_username_db', lambda username: copy.deepcopy(persona))
    monkeypatch.setattr(apps_utils, 'get_app_cache_by_id', lambda app_id: None)
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh=False: uid == 'deleted')
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: True)
    monkeypatch.setattr(apps_utils, 'get_app_reviews', lambda app_id: {})
    monkeypatch.setattr(apps_utils, 'get_app_money_made_amount', lambda app_id: 0)
    monkeypatch.setattr(apps_utils, 'get_app_usage_count', lambda app_id: 0)
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda uid: set())
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda ids: {})
    monkeypatch.setattr(apps, 'get_is_user_paid_app', lambda app_id, uid: False)
    monkeypatch.setattr(apps, 'require_generated_compute', lambda uid, feature: None)

    # The model.
    monkeypatch.setattr(persona_llm, 'get_llm', lambda *args, **kwargs: SimpleNamespace(invoke=invoke))
    monkeypatch.setattr(agentic, '_run_openai_agent_stream', run_agent)
    monkeypatch.setattr(agentic, 'load_app_tools', lambda uid: [])
    monkeypatch.setattr(agentic, 'get_mobile_city', AsyncMock(return_value=None))
    monkeypatch.setattr(graph, '_current_prompt_metadata', AsyncMock(return_value=('<dt/>', 'UTC')))
    monkeypatch.setattr(langsmith_prompts, 'get_agentic_system_prompt_template', no_template)
    monkeypatch.setattr(llm_chat, 'get_user_name', lambda uid, *args, **kwargs: 'Bob')
    monkeypatch.setattr(llm_chat.goals_db, 'get_user_goals', lambda *args, **kwargs: [])

    # Chat history, quota and usage, which this file does not test.
    saved = []
    for module in (chat_turn, chat_generation):
        monkeypatch.setattr(module, 'enforce_chat_quota', lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_turn, '_record_chat_quota_question', lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_turn, 'resolve_chat_target', lambda uid, app_id, session: ResolvedChatTarget(None, app_id))
    monkeypatch.setattr(chat_turn, 'goals_background_llm_enabled', lambda: False)
    monkeypatch.setattr(chat_turn, 'record_app_usage', lambda *args, **kwargs: None)
    monkeypatch.setattr(chat_turn, '_persist_message', lambda uid, message: saved.append(message))
    monkeypatch.setattr(chat_turn.chat_db, 'get_cache_aligned_messages', lambda *args, **kwargs: saved[:1])
    monkeypatch.setattr(chat_utils, 'acquire_chat_session', lambda uid, app_id=None: {'id': 's'})
    monkeypatch.setattr(chat_utils.chat_db, 'get_messages', lambda *args, **kwargs: [])
    monkeypatch.setattr(chat_utils.chat_db, 'add_message', lambda *args: None)
    monkeypatch.setattr(chat_utils.chat_db, 'add_message_to_chat_session', lambda *args: None)

    api = FastAPI()
    for module in (apps, chat, chat_generation):
        api.include_router(module.router)
    for route in api.routes:
        for dependency in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if dependency.name == 'uid':
                api.dependency_overrides[dependency.call] = lambda: state.viewer
    state.client = TestClient(api)
    return state


@pytest.mark.parametrize(
    'path, body',
    [
        ('/v2/messages?app_id=p', {'text': 'hi'}),
        ('/v2/chat/generate-reply', {'text': 'hi', 'app_id': 'p'}),
        ('/v2/initial-message?app_id=p', None),
    ],
)
def test_the_server_chats_with_the_full_prompt_while_other_people_read_the_short_one(routes, path, body):
    shown = routes.client.get('/v1/apps/p').json()
    reply = routes.client.post(path, json=body)

    assert reply.status_code == 200, reply.text
    [system_prompt] = routes.told
    assert FULL_PROMPT in system_prompt
    assert shown['persona_prompt'] == short_persona_prompt('Ada')
    assert FACTS not in reply.text


def _greeting(routes, viewer):
    routes.viewer = viewer
    response = routes.client.get('/v1/personas/twitter/initial-message', params={'username': 'ada'})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize('viewer', ['owner', 'other'])
def test_a_public_persona_greets_everyone(routes, viewer):
    assert _greeting(routes, viewer) == {'message': 'ahoy'}
    assert routes.told == [FULL_PROMPT]


@pytest.mark.parametrize('fields', [{'private': True}, {'approved': False}], ids=['private', 'unapproved'])
def test_a_persona_that_is_not_published_greets_its_owner_alone(routes, persona, fields):
    persona.update(fields)
    assert _greeting(routes, 'other') == {'message': ''}
    assert routes.told == []
    assert _greeting(routes, 'owner') == {'message': 'ahoy'}


def test_a_persona_of_a_deleted_account_greets_nobody(routes, persona):
    persona['uid'] = 'deleted'
    assert _greeting(routes, 'other') == {'message': ''}
    assert routes.told == []
