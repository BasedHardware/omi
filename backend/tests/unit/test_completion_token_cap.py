"""Check the final route and LangChain request, including structured-output binding."""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.exceptions import OutputParserException
from langchain_openai import ChatOpenAI
from openai import LengthFinishReasonError
from pydantic import BaseModel

from utils.llm import clients, conversation_processing, gateway_error_contract
from utils.llm.conversation_prompt_context import ConversationPromptPrefix
from utils.llm.gateway_client import GatewayContextChatOpenAI
from utils.llm.shaped_notes_transport import isolated_notes_model
from utils.llm.model_config import LUNA_MODEL
from utils.llm.prompt_cache import EXPLICIT_CACHE_OPTIONS, structured_with_request_options


class _Answer(BaseModel):
    answer: str


@pytest.fixture
def model(monkeypatch):
    sdk = ChatOpenAI(model=LUNA_MODEL, api_key='fake', metadata={'existing': True})
    monkeypatch.setattr(clients, '_get_model_config', lambda feature: (LUNA_MODEL, 'openai'))
    monkeypatch.setattr(clients, 'get_byok_key', lambda provider: None)
    monkeypatch.setattr(clients, 'get_byok_profile', lambda: None)
    monkeypatch.setattr(clients, 'should_route_company_paid_features_through_gateway', lambda: True)
    monkeypatch.setattr(clients, 'get_or_create_omi_gateway_llm', lambda *a, **kw: sdk)
    return sdk


@pytest.mark.parametrize(
    'feature, cap',
    [
        ('conv_structure', 8192),
        ('conv_action_items', 2000),
        ('conv_app_result', 2000),
        ('memories', 1500),
        ('memory_l1', 1500),
        ('knowledge_graph', 1500),
        ('external_structure', 1500),
        ('chat_extraction', 800),
    ],
)
def test_cap_keeps_resolved_identity_and_cache_options(model, feature, cap):
    bound = clients.get_llm(feature, cache_key='stable', prompt_cache_options=EXPLICIT_CACHE_OPTIONS)
    payload = bound.bound._get_request_payload('test', **bound.kwargs)
    assert payload['max_completion_tokens'] == cap
    assert payload['prompt_cache_key'] == 'stable'
    assert payload['extra_body'] == {'prompt_cache_options': EXPLICIT_CACHE_OPTIONS}
    assert bound.metadata == {'existing': True, 'omi_resolved_model': LUNA_MODEL}
    assert model.metadata == {'existing': True}
    assert 'max_completion_tokens' not in clients.get_llm('chat_agent')._default_params


@pytest.mark.parametrize('provider', ['gemini', 'anthropic', 'openrouter'])
def test_key_switch_off_openai_drops_cap(monkeypatch, model, provider):
    monkeypatch.setattr(clients, 'get_byok_key', lambda candidate: 'user-key' if candidate == provider else None)
    monkeypatch.setattr(clients, '_create_byok_client', lambda *a, **kw: model)
    assert not getattr(clients.get_llm('chat_extraction'), 'kwargs', {}).get('max_completion_tokens')


@pytest.mark.parametrize('feature, cap', [('chat_extraction', 800), ('external_structure', 1500)])
def test_structured_call_reaches_provider_with_cap_and_cache_options(model, monkeypatch, feature, cap):
    captured = {}

    class RequestCaptured(Exception):
        pass

    def capture(self, messages, **kwargs):
        captured.update(self._get_request_payload(messages, **kwargs))
        raise RequestCaptured

    monkeypatch.setattr(ChatOpenAI, '_generate', capture)
    bound = clients.get_llm(feature, cache_key='stable', prompt_cache_options=EXPLICIT_CACHE_OPTIONS)
    with pytest.raises(RequestCaptured):
        structured_with_request_options(bound, _Answer).invoke('test')
    assert captured['max_completion_tokens'] == cap
    assert captured['prompt_cache_key'] == 'stable'
    assert captured['extra_body']['prompt_cache_options'] == EXPLICIT_CACHE_OPTIONS
    assert captured['response_format']


def test_notes_keep_concrete_gateway_and_cap_through_transport_copy(model, monkeypatch):
    gateway = GatewayContextChatOpenAI(model='omi:auto:conv_structure', api_key='fake')
    monkeypatch.setattr(clients, 'get_or_create_omi_gateway_llm', lambda *a, **kw: gateway)
    notes = clients.get_llm('conv_structure')
    assert isinstance(notes, GatewayContextChatOpenAI)
    assert gateway.max_tokens is None

    async def run():
        async with isolated_notes_model(notes) as isolated:
            assert isinstance(isolated, GatewayContextChatOpenAI)
            assert isolated._get_request_payload('test')['max_completion_tokens'] == 8192

    asyncio.run(run())


@pytest.fixture
def write_notes(model, monkeypatch):
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    monkeypatch.setenv('CONVERSATION_NOTES_AGENT_ENABLED', 'off')
    monkeypatch.delenv(gateway_error_contract.RETRYABLE_PROVIDER_FAILURE_SWITCH, raising=False)

    def write(content, finish='stop'):
        async def send(_client, request, **kwargs):
            # Each repeated ' discussion' is one token. Simulate a cutoff inside the overview.
            cap = json.loads(request.content)['max_completion_tokens']
            truncated = cap < content.count(' discussion')
            text = '{"overview":"' + ' discussion' * (cap - 4) if truncated else content
            message = {'role': 'assistant', 'content': text}
            choice = {'index': 0, 'message': message, 'finish_reason': 'length' if truncated else finish}
            return httpx.Response(200, request=request, json={'model': LUNA_MODEL, 'choices': [choice]})

        monkeypatch.setattr(httpx.AsyncClient, 'send', send)
        return conversation_processing.get_conversation_notes(
            ConversationPromptPrefix('test', 'FULL TRANSCRIPT\n' + 'discussion ' * 2000),
            started_at=datetime.now(timezone.utc),
            tz='UTC',
            task_intelligence_capture=False,
        )

    return write


def test_long_notes_retain_the_last_field(write_notes):
    payload = {'overview': ' discussion' * 1800, 'title': 'Final decision'}
    assert write_notes(json.dumps(payload)).title == payload['title']


def _assert_retryable(error, monkeypatch):
    answer = gateway_error_contract.conversation_processing_http_exception(error)
    assert answer.status_code == 503
    assert answer.detail['code'] == 'conversation_processing_retryable'
    assert answer.headers['Retry-After'] == '2'
    assert gateway_error_contract.retryable_processing_response_failure_class(answer) == 'notes_output'
    monkeypatch.setenv(gateway_error_contract.RETRYABLE_PROVIDER_FAILURE_SWITCH, 'off')
    assert gateway_error_contract.conversation_processing_http_exception(error).status_code == 500


@pytest.mark.parametrize('content, finish', [('{"title":"partial', 'length'), ('', 'stop')])
def test_incomplete_notes_are_retryable(write_notes, content, finish, monkeypatch):
    # LangChain auto-closes partial JSON and would silently publish the title.
    with pytest.raises(OutputParserException) as raised:
        write_notes(content, finish)
    _assert_retryable(raised.value, monkeypatch)


def test_sdk_length_stop_is_retryable_only_for_notes(monkeypatch):
    monkeypatch.delenv(gateway_error_contract.RETRYABLE_PROVIDER_FAILURE_SWITCH, raising=False)
    error = LengthFinishReasonError(completion=SimpleNamespace(usage=None))
    app = gateway_error_contract.conversation_processing_http_exception(
        error, route='conversation_processing/app_result'
    )
    assert app.status_code == 500
    _assert_retryable(error, monkeypatch)
