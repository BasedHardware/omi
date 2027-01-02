"""Check the final route and LangChain request keep cache options without tight completion caps."""

import asyncio

import pytest
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from utils.llm import clients
from utils.llm.gateway_client import GatewayContextChatOpenAI
from utils.llm.shaped_notes_transport import isolated_notes_model
from utils.llm.model_config import LUNA_MODEL
from utils.llm.prompt_cache import EXPLICIT_CACHE_OPTIONS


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
    'feature',
    [
        'conv_structure',
        'conv_action_items',
        'conv_app_result',
        'memories',
        'memory_l1',
        'knowledge_graph',
        'external_structure',
        'chat_extraction',
    ],
)
def test_get_llm_keeps_resolved_identity_and_cache_options_without_completion_cap(model, feature):
    bound = clients.get_llm(feature, cache_key='stable', prompt_cache_options=EXPLICIT_CACHE_OPTIONS)
    payload = bound.bound._get_request_payload('test', **bound.kwargs)
    assert 'max_completion_tokens' not in payload
    assert 'max_tokens' not in payload
    assert payload['prompt_cache_key'] == 'stable'
    assert payload['extra_body'] == {'prompt_cache_options': EXPLICIT_CACHE_OPTIONS}
    assert bound.metadata == {'existing': True, 'omi_resolved_model': LUNA_MODEL}
    assert model.metadata == {'existing': True}
    assert 'max_completion_tokens' not in clients.get_llm('chat_agent')._default_params


@pytest.mark.parametrize('feature', ['chat_extraction', 'external_structure'])
def test_structured_call_reaches_provider_without_completion_cap(model, monkeypatch, feature):
    captured = {}

    class RequestCaptured(Exception):
        pass

    def capture(self, messages, **kwargs):
        captured.update(self._get_request_payload(messages, **kwargs))
        raise RequestCaptured

    monkeypatch.setattr(ChatOpenAI, '_generate', capture)
    llm = clients.get_llm(feature)
    with pytest.raises(RequestCaptured):
        llm.with_structured_output(_Answer).invoke('test')
    assert 'max_completion_tokens' not in captured
    assert 'max_tokens' not in captured
    assert captured['response_format']


def test_notes_keep_concrete_gateway_without_completion_cap_through_transport_copy(model, monkeypatch):
    gateway = GatewayContextChatOpenAI(model='omi:auto:conv_structure', api_key='fake')
    monkeypatch.setattr(clients, 'get_or_create_omi_gateway_llm', lambda *a, **kw: gateway)
    notes = clients.get_llm('conv_structure')
    assert isinstance(notes, GatewayContextChatOpenAI)
    assert gateway.max_tokens is None
    assert notes.max_tokens is None

    async def run():
        async with isolated_notes_model(notes) as isolated:
            assert isinstance(isolated, GatewayContextChatOpenAI)
            assert 'max_completion_tokens' not in isolated._get_request_payload('test')

    asyncio.run(run())
