from __future__ import annotations

import json

import httpx
import pytest

from llm_gateway.gateway.auth import ServiceCaller
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.credentials import build_byok_credential_context, build_omi_managed_credential_context
from llm_gateway.gateway.executor import provider_request_for
from llm_gateway.gateway.providers import (
    AnthropicMessagesProvider,
    MAX_RESPONSE_BYTES_ENV_VAR,
    OpenAICompatibleChatCompletionProvider,
    ProviderFailure,
)
from llm_gateway.gateway import providers as providers_mod
from llm_gateway.gateway.resolver import resolve_chat_completion_route
from llm_gateway.gateway.schemas import FailureClass, ProviderRef, ProviderRejection


@pytest.mark.asyncio
async def test_openai_compatible_provider_posts_chat_completion(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    seen_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            json={
                'id': 'chatcmpl_test',
                'object': 'chat.completion',
                'model': 'gpt-4.1-mini',
                'choices': [{'message': {'role': 'assistant', 'content': '{}'}}],
            },
        )

    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    response = await provider.create_chat_completion(
        {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
        provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        timeout_ms=8000,
    )

    assert response['id'] == 'chatcmpl_test'
    assert seen_requests[0].url == 'https://api.openai.com/v1/chat/completions'
    assert seen_requests[0].headers['authorization'] == 'Bearer test-key'


@pytest.mark.asyncio
async def test_openai_compatible_provider_streams_chat_completion_bytes(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    seen_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            content=b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n',
            headers={'content-type': 'text/event-stream'},
        )

    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    chunks = [
        chunk
        async for chunk in provider.stream_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': True},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )
    ]

    assert b''.join(chunks).startswith(b'data:')
    assert seen_requests[0].url == 'https://api.openai.com/v1/chat/completions'
    assert seen_requests[0].headers['authorization'] == 'Bearer test-key'


@pytest.mark.asyncio
async def test_anthropic_provider_flattens_system_text_parts_and_normalizes_finish_reason(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    seen_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            json={
                'id': 'msg_test',
                'content': [{'type': 'text', 'text': 'ok'}],
                'stop_reason': 'end_turn',
            },
        )

    provider = AnthropicMessagesProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    response = await provider.create_chat_completion(
        {
            'model': 'claude-sonnet-4-6',
            'messages': [
                {'role': 'system', 'content': [{'type': 'text', 'text': 'A'}, {'type': 'text', 'text': 'B'}]},
                {'role': 'user', 'content': 'hello'},
            ],
        },
        provider_ref=ProviderRef(provider='anthropic', model='claude-sonnet-4-6'),
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        timeout_ms=8000,
    )

    assert b'"system":"A\\nB"' in seen_requests[0].content
    assert response['choices'][0]['finish_reason'] == 'stop'


@pytest.mark.asyncio
async def test_open_loop_daily_fallback_sends_haiku_request_without_thinking(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    messages = [{'role': 'system', 'content': 'Return JSON.'}, {'role': 'user', 'content': 'Synthetic day.'}]
    route = resolve_chat_completion_route(
        load_gateway_config(prod_mode=True), {'model': 'omi:auto:open-loop-daily-fallback', 'messages': messages}
    )
    provider_ref = route.active_route.primary
    content = '{"loops": [], "surface": []}'

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == 'https://api.anthropic.com/v1/messages'
        payload = json.loads(request.content)
        assert payload['model'] == 'claude-haiku-5-5'
        assert payload['thinking'] == {'type': 'disabled'}
        assert payload['system'] == messages[0]['content']
        assert payload['messages'] == messages[1:]
        assert 'temperature' not in payload
        return httpx.Response(200, json={'content': [{'type': 'text', 'text': content}], 'stop_reason': 'end_turn'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        provider = AnthropicMessagesProvider(http_client=http_client)
        response = await provider.create_chat_completion(
            provider_request_for(route, provider_ref),
            provider_ref=provider_ref,
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=10000,
        )

    assert response['choices'][0]['message']['content'] == content


@pytest.mark.asyncio
async def test_openai_compatible_provider_closes_owned_http_client():
    provider = OpenAICompatibleChatCompletionProvider()

    await provider.aclose()

    assert provider._http_client.is_closed


@pytest.mark.asyncio
async def test_openai_compatible_provider_fails_closed_without_api_key(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={}))),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == FailureClass.INVALID_CONFIG


@pytest.mark.asyncio
async def test_openai_compatible_provider_maps_timeout(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout('test timeout')

    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == FailureClass.TIMEOUT_BEFORE_OUTPUT


@pytest.mark.asyncio
async def test_openai_compatible_provider_maps_transport_error(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError('test connect error')

    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == FailureClass.PROVIDER_5XX_OMI_PAID


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('status_code', 'failure_class'),
    [
        (400, FailureClass.PROVIDER_INVALID_REQUEST),
        (401, FailureClass.INVALID_CONFIG),
        (403, FailureClass.INVALID_CONFIG),
        (408, FailureClass.TIMEOUT_BEFORE_OUTPUT),
        (402, FailureClass.PROVIDER_402_OMI_PAID),
        (429, FailureClass.PROVIDER_429_OMI_PAID),
        (500, FailureClass.PROVIDER_5XX_OMI_PAID),
    ],
)
async def test_openai_compatible_provider_maps_status_without_leaking_body(monkeypatch, status_code, failure_class):
    raw_body = 'raw provider error with sensitive prompt'
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(status_code, text=raw_body))
        ),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [{'role': 'user', 'content': 'secret'}], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == failure_class
    assert raw_body not in str(exc_info.value)
    assert exc_info.value.retry_after_seconds is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('header', 'expected'),
    [
        ('12', 12.0),
        ('0', 0.0),
        ('Wed, 21 Oct 2015 07:28:00 GMT', None),
        (None, None),
    ],
)
async def test_openai_compatible_provider_keeps_seconds_form_retry_after(monkeypatch, header, expected):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    headers = {} if header is None else {'Retry-After': header}
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(429, headers=headers, text='slow down'))
        ),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [{'role': 'user', 'content': 'secret'}], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == FailureClass.PROVIDER_429_OMI_PAID
    assert exc_info.value.retry_after_seconds == expected
    assert 'slow down' not in str(exc_info.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('error', 'failure_class', 'provider_rejection'),
    [
        (
            {
                'code': 'unsupported_parameter',
                'param': 'reasoning_effort',
                'message': 'private provider detail',
            },
            FailureClass.CAPABILITY_MISMATCH,
            ProviderRejection.UNSUPPORTED_REASONING_EFFORT,
        ),
        (
            {
                'code': 'context_length_exceeded',
                'param': 'messages',
                'message': 'private provider detail',
            },
            FailureClass.PROVIDER_INVALID_REQUEST,
            ProviderRejection.CONTEXT_LENGTH_EXCEEDED,
        ),
        (
            {
                'code': 'invalid_value',
                'param': 'customer-secret-field',
                'message': 'private provider detail',
            },
            FailureClass.PROVIDER_INVALID_REQUEST,
            ProviderRejection.INVALID_OTHER,
        ),
        (
            {
                'code': 'invalid_value',
                'param': 'messages[0].content[1].file.file_id',
                'message': 'private provider detail',
            },
            FailureClass.PROVIDER_INVALID_REQUEST,
            ProviderRejection.INVALID_ATTACHMENT,
        ),
    ],
)
async def test_openai_provider_classifies_bounded_rejection_without_leaking_body(
    monkeypatch,
    error,
    failure_class,
    provider_rejection,
):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(400, json={'error': {**error, 'sensitive': 'must-not-leak'}})
            )
        ),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-5.4-nano', 'messages': [{'role': 'user', 'content': 'secret'}], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-5.4-nano'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == failure_class
    assert exc_info.value.provider_rejection == provider_rejection
    assert 'private provider detail' not in str(exc_info.value)
    assert 'customer-secret-field' not in exc_info.value.provider_rejection.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'response',
    [
        httpx.Response(200, text='not json'),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={'object': 'not.chat.completion', 'id': 'x', 'model': 'm', 'choices': []}),
        httpx.Response(200, json={'object': 'chat.completion', 'id': 'x', 'model': 'm', 'choices': []}),
        httpx.Response(200, json={'object': 'chat.completion', 'id': 'x', 'model': 'm', 'choices': [{}]}),
    ],
)
async def test_openai_compatible_provider_rejects_malformed_success_response(monkeypatch, response):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == FailureClass.PROVIDER_5XX_OMI_PAID


@pytest.mark.asyncio
async def test_openai_compatible_provider_rejects_oversized_response(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    monkeypatch.setenv(MAX_RESPONSE_BYTES_ENV_VAR, '8')
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'{"too":"large"}'))
        ),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == FailureClass.PROVIDER_5XX_OMI_PAID


@pytest.mark.asyncio
async def test_openai_compatible_provider_uses_byok_key_and_succeeds(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'omi-paid-key')
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            json={
                'id': 'chatcmpl_byok',
                'object': 'chat.completion',
                'model': 'gpt-4.1-mini',
                'choices': [{'message': {'role': 'assistant', 'content': '{}'}}],
            },
        )

    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    response = await provider.create_chat_completion(
        {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
        provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
        credentials=build_byok_credential_context(ServiceCaller(name='backend'), {'openai': 'sk-test'}),
        timeout_ms=8000,
    )

    assert response['id'] == 'chatcmpl_byok'
    assert seen_requests[0].headers['authorization'] == 'Bearer sk-test'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('status_code', 'failure_class'),
    [
        (401, FailureClass.BYOK_AUTH),
        (403, FailureClass.BYOK_AUTH),
        (402, FailureClass.BYOK_QUOTA),
        (429, FailureClass.BYOK_RATE_LIMIT),
    ],
)
async def test_openai_compatible_provider_maps_byok_credential_failures(monkeypatch, status_code, failure_class):
    monkeypatch.setenv('OPENAI_API_KEY', 'omi-paid-key')
    provider = OpenAICompatibleChatCompletionProvider(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(status_code, text='denied'))
        ),
    )

    with pytest.raises(ProviderFailure) as exc_info:
        await provider.create_chat_completion(
            {'model': 'gpt-4.1-mini', 'messages': [], 'stream': False},
            provider_ref=ProviderRef(provider='openai', model='gpt-4.1-mini'),
            credentials=build_byok_credential_context(ServiceCaller(name='backend'), {'openai': 'sk-test'}),
            timeout_ms=8000,
        )

    assert exc_info.value.failure_class == failure_class


def _anthropic_payload():
    return {
        'id': 'msg_test',
        'content': [{'type': 'text', 'text': 'ok'}],
        'stop_reason': 'end_turn',
    }


async def _normalize_anthropic(monkeypatch, payload=None):
    """Run a real Anthropic response through the provider's OpenAI normalizer."""
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload or _anthropic_payload())

    provider = AnthropicMessagesProvider(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return await provider.create_chat_completion(
        {'model': 'claude-sonnet-4-6', 'messages': [{'role': 'user', 'content': 'hello'}]},
        provider_ref=ProviderRef(provider='anthropic', model='claude-sonnet-4-6'),
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        timeout_ms=8000,
    )


@pytest.mark.asyncio
async def test_anthropic_response_is_wrapped_in_an_openai_envelope(monkeypatch):
    response = await _normalize_anthropic(monkeypatch)

    assert response['object'] == 'chat.completion'
    assert response['id'] == 'msg_test'
    assert response['model'] == 'claude-sonnet-4-6'
    assert response['choices'][0]['message']['content'] == 'ok'


@pytest.mark.asyncio
async def test_anthropic_response_created_tracks_the_clock(monkeypatch):
    """`created` must be the time the completion was produced, not a fixed constant.

    The Anthropic normalizer returned a hardcoded 1782522000 — the same literal used by
    the in-module test double fake_success_response — so every completion served by
    AnthropicMessagesProvider carried an identical, permanently stale timestamp. The
    sibling Vertex normalizer already used int(time.time()).
    """
    monkeypatch.setattr(providers_mod.time, 'time', lambda: 1_800_000_123.9)

    response = await _normalize_anthropic(monkeypatch)

    assert response['created'] == 1_800_000_123


@pytest.mark.asyncio
async def test_anthropic_created_advances_between_calls(monkeypatch):
    now = {'value': 1_800_000_000.0}
    monkeypatch.setattr(providers_mod.time, 'time', lambda: now['value'])

    first = await _normalize_anthropic(monkeypatch)
    now['value'] = 1_800_000_600.0
    second = await _normalize_anthropic(monkeypatch)

    assert first['created'] == 1_800_000_000
    assert second['created'] == 1_800_000_600
    assert second['created'] > first['created']


def test_no_provider_normalizer_hardcodes_created():
    """Only the test double may return a fixed `created` timestamp.

    The Anthropic normalizer shipped with 1782522000 copied from
    fake_success_response, which is invisible in review because the field is
    well-formed. Require every other `created` in the providers module to be computed.
    """
    import re
    from pathlib import Path

    source = Path(providers_mod.__file__).read_text(encoding='utf-8')
    fake_start = source.index('def fake_success_response')

    offenders = [
        source[: match.start()].count('\n') + 1
        for match in re.finditer(r"'created':\s*(\d+)", source)
        if match.start() < fake_start
    ]
    assert offenders == [], f'hardcoded chat.completion `created` outside the test double at line(s): {offenders}'
