"""Synthetic V3 caller through the OpenAI transport, including stream usage receipts."""

import copy
import json

import httpx
import pytest
from langchain_core.messages import convert_to_messages
from langchain_openai.chat_models.base import _convert_message_to_dict

from llm_gateway.gateway.accounting import AttemptTrace, openai_usage_from_sse_payload
from llm_gateway.gateway.auth import ServiceCaller
from llm_gateway.gateway.cache_metrics import CACHE_PROMPT_TOKENS, CACHE_READ_TOKENS
from llm_gateway.gateway.cache_policy import INTERNAL_POLICY, OUTLINE_LANE, apply_lane_cache_policy
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.executor import provider_request_for
from llm_gateway.gateway.resolver import resolve_chat_completion_route
from llm_gateway.gateway.credentials import build_byok_credential_context, build_omi_managed_credential_context
from llm_gateway.gateway.providers import OpenAICompatibleChatCompletionProvider, _chat_cache_request
from llm_gateway.gateway.schemas import ProviderRef
from utils.conversations.v3 import models, outline

REF = ProviderRef(provider='openai', model='gpt-6-luna')
SHARED = 'LLM_GATEWAY_OUTLINE_SHARED_PREFIX'
EXPLICIT = 'LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE'


def credentials(uid, byok=False):
    caller = ServiceCaller(name='backend', tenant_id='synthetic', user_uid=uid)
    if byok:
        return build_byok_credential_context(caller, {'openai': 'synthetic-key'})
    return build_omi_managed_credential_context(caller)


def marked(uid, *, long=True, stream=False):
    text = 'Transcript:\n' + f'1. Synthetic text for {uid}\n' * (300 if long else 1)
    messages, options = models._outline_cache_request(
        uid, [('system', outline.outline_cache_prefix()), ('system', 'boundary'), ('human', text)]
    )
    return {
        'model': REF.model,
        'messages': [_convert_message_to_dict(m) for m in convert_to_messages(messages)],
        'response_format': {'type': 'json_object'},
        'reasoning_effort': 'none',
        'stream': stream,
        **({'stream_options': {'include_usage': True}} if stream else {'service_tier': 'flex'}),
        **options['extra_body'],
    }


def apply(request, lane=OUTLINE_LANE, ref=REF):
    apply_lane_cache_policy(request, lane=lane, provider=ref.provider, model=ref.model)


@pytest.fixture(scope='module')
def config():
    return load_gateway_config(prod_mode=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize('long', [True, False])
@pytest.mark.parametrize('enabled', [True, False])
async def test_outline_wire(monkeypatch, config, stream, long, enabled):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    monkeypatch.setenv(SHARED, 'on')
    monkeypatch.setenv(EXPLICIT, 'on' if enabled else 'off')
    monkeypatch.setenv('OMI_V3_OUTLINE_COMPACT_REUSE', 'on')
    request = marked('a', long=long, stream=stream)
    expected = copy.deepcopy(request)
    assert json.dumps(expected).count('prompt_cache_breakpoint') == 1 + int(long)
    for message in expected['messages'][int(enabled) :]:
        for part in message['content'] if isinstance(message['content'], list) else []:
            part.pop('prompt_cache_breakpoint', None)
    expected.pop('prompt_cache_key')
    if not enabled:
        expected.pop('prompt_cache_options')
    caller = {**request, 'model': OUTLINE_LANE}
    caller.pop('service_tier', None)
    resolved = resolve_chat_completion_route(config, caller)
    assert resolved.active_route.primary == REF
    request = provider_request_for(resolved, REF)
    if not stream:
        request['service_tier'] = 'flex'  # Added by the gateway after routing.
    for key in ('max_tokens', 'max_completion_tokens'):
        if key in request:
            expected[key] = request[key]
    usage = {'prompt_tokens': 2500, 'completion_tokens': 3, 'prompt_tokens_details': {'cached_tokens': 1200}}

    def handler(req):
        body = json.loads(req.content)
        if enabled:
            assert body.pop('prompt_cache_key') != request['prompt_cache_key']
        assert body == expected
        response = {
            'id': 'synthetic',
            'object': 'chat.completion',
            'model': REF.model,
            'choices': [{'message': {'role': 'assistant', 'content': '{}'}}],
            'usage': usage,
        }
        if stream:
            response.update(object='chat.completion.chunk', choices=[{'delta': {'content': '{}'}}])
            return httpx.Response(200, content=f'data: {json.dumps(response)}\n\ndata: [DONE]\n\n'.encode())
        return httpx.Response(200, json=response)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleChatCompletionProvider(http_client=client)
        kwargs = dict(provider_ref=REF, credentials=credentials('a'), timeout_ms=8000)
        if stream:
            chunks = [chunk async for chunk in provider.stream_chat_completion(request, **kwargs)]
            payload = json.loads(chunks[0].removeprefix(b'data: '))
            assert payload['choices'][0]['delta']['content'] == '{}'
            metadata = openai_usage_from_sse_payload(payload)
        else:
            result = await provider.create_chat_completion(request, **kwargs)
            assert result['choices'][0]['message']['content'] == '{}'
            metadata = result.accounting
    mode = 'shared_outline' if enabled else 'implicit'
    assert metadata.cache_mode == mode
    labels = (OUTLINE_LANE, REF.model, 'shared_outline', 'true')
    counters = [metric.labels(*labels) for metric in (CACHE_PROMPT_TOKENS, CACHE_READ_TOKENS)]
    before = [counter._value.get() for counter in counters]
    AttemptTrace().record(
        provider='openai',
        configured_model=REF.model,
        route_artifact_id=None,
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=metadata,
    )
    assert [counter._value.get() - old for counter, old in zip(counters, before)] == (
        [2500, 1200] if enabled else [0, 0]
    )


def test_cross_owner_and_rollback(monkeypatch):
    monkeypatch.delenv(EXPLICIT, raising=False)
    monkeypatch.delenv(SHARED, raising=False)
    keys = []
    for compact in ('on', 'off'):
        monkeypatch.setenv('OMI_V3_OUTLINE_COMPACT_REUSE', compact)
        a, b = marked('a'), marked('b')
        apply(a)
        apply(b)
        original = copy.deepcopy(a)
        private, mode = _chat_cache_request(a, REF, credentials('a'))
        assert mode == 'explicit'
        assert private['prompt_cache_key'] != _chat_cache_request(b, REF, credentials('b'))[0]['prompt_cache_key']
        monkeypatch.setenv(SHARED, 'on')
        shared, mode = _chat_cache_request(a, REF, credentials('a'))
        assert mode == 'shared_outline'
        assert shared['prompt_cache_key'] == _chat_cache_request(b, REF, credentials('b'))[0]['prompt_cache_key']
        keys.append(shared['prompt_cache_key'])
        assert a == original
        assert 'prompt_cache_key' not in _chat_cache_request(a, REF, credentials(None))[0]
        assert _chat_cache_request(a, REF, credentials('a', byok=True))[0] == private
        monkeypatch.setenv(SHARED, 'off')
        assert _chat_cache_request(a, REF, credentials('a'))[0] == private
    assert keys[0] != keys[1]


@pytest.mark.parametrize(
    'variant',
    [
        'byte',
        'role',
        'previous',
        'name',
        'part',
        'suffix',
        'tools',
        'schema',
        'unknown',
        'provider',
        'model',
        'conversation-v3-summary',
        'conv-structure',
    ],
)
def test_unverified_prefix_stays_private(monkeypatch, variant):
    monkeypatch.setenv(EXPLICIT, 'on')
    monkeypatch.setenv(SHARED, 'on')
    request = marked('a')
    request['prompt_cache_key'] = 'claimed-public'
    first = request['messages'][0]
    ref, lane = REF, OUTLINE_LANE
    if variant == 'byte':
        first['content'][0]['text'] += ' '
    elif variant == 'role':
        first['role'] = 'user'
    elif variant == 'previous':
        request['messages'].insert(0, {'role': 'system', 'content': 'private'})
    elif variant == 'name':
        first['name'] = 'private'
    elif variant == 'part':
        first['content'].insert(0, {'type': 'text', 'text': 'private'})
    elif variant == 'suffix':
        request['messages'][-1]['prompt_cache_breakpoint'] = {'mode': 'explicit'}
    elif variant == 'tools':
        request['tools'] = [{'type': 'function', 'function': {'name': 'private'}}]
    elif variant == 'schema':
        request['response_format'] = {'type': 'json_schema', 'json_schema': {'name': 'private'}}
    elif variant == 'unknown':
        request['instructions'] = 'private'
    elif variant == 'provider':
        ref = ProviderRef(provider='openrouter', model=REF.model)
    elif variant == 'model':
        request['model'] = 'gpt-5.6-terra'
        ref = ProviderRef(provider='openai', model=request['model'])
    else:
        lane = 'omi:auto:' + variant
    apply(request, lane, ref)
    first_body, mode = _chat_cache_request(request, ref, credentials('a'))
    assert mode == 'explicit'
    assert INTERNAL_POLICY not in first_body
    assert first_body['prompt_cache_key'] != _chat_cache_request(request, ref, credentials('b'))[0]['prompt_cache_key']
