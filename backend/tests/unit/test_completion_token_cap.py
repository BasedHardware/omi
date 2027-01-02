"""Check the final route and LangChain request, including structured-output binding."""

import asyncio

import pytest
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from utils.llm import clients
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
        ('conv_structure', 1500),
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
            assert isolated._get_request_payload('test')['max_completion_tokens'] == 1500

    asyncio.run(run())
