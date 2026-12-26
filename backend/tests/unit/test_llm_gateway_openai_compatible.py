from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient
import httpx
import openai
import pytest
from starlette.requests import Request

from llm_gateway.gateway.auth import ServiceCaller
from llm_gateway.gateway.accounting import UsageStatus
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.credentials import build_omi_managed_credential_context
from llm_gateway.gateway.errors import GatewayInvalidRequestError
from llm_gateway.gateway.metrics import invalid_request_reason
from llm_gateway.gateway import conversation_cap, executor as gateway_executor
from utils.llm import margin_attribution
from llm_gateway.gateway.executor import ProviderRegistry, provider_request_for
from llm_gateway.gateway.providers import FakeChatCompletionProvider, ProviderFailure
from llm_gateway.gateway.resolver import resolve_chat_completion_route
from llm_gateway.gateway.schemas import FailureClass, ProviderRef, ProviderRejection
from llm_gateway.main import app
from llm_gateway.routers import dependencies, openai_compatible
from models.structured_extraction import ActionItemsExtraction, ConversationStructureExtraction
from utils.llm.gateway_client import GatewayContextChatOpenAI, _chat_structured_payload
from utils.llm.gateway_error_contract import is_byok_rate_limit_gateway_error
from utils.llm.model_config import LUNA_MODEL

LANE_ID = 'omi:auto:chat-structured'


@pytest.fixture
def gateway_client():
    # TestClient startup belongs to fixture setup, not the fast-unit call budget.
    with TestClient(app) as client:
        yield client


@pytest.mark.asyncio
@pytest.mark.parametrize('stream', [False, True])
async def test_outline_cap_denies_before_dispatch_in_both_transports(monkeypatch, stream):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.delenv('LLM_CONVERSATION_CAP_ENABLED', raising=False)
    keys = []
    monkeypatch.setattr(conversation_cap, '_reserve', lambda key: keys.append(key) or 7)
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', lambda *_: None)
    provider = TerminalStreamProvider([])
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as transport:
            model = GatewayContextChatOpenAI(
                api_key='shared-secret',
                base_url='http://gateway.invalid/v1',
                default_headers=auth_headers(),
                model='omi:auto:conversation-v3-outline',
                http_async_client=transport,
                max_retries=0,
            )
            messages = [('human', 'Stretch 11:15 to 12:00.\n\nTranscript:\n[L1 11:15] A: hi')]
            if stream:
                replies = [chunk async for chunk in model.astream(messages)]
                assert ''.join(chunk.content for chunk in replies) == ''
                assert any(chunk.response_metadata.get('finish_reason') == 'conversation_cap' for chunk in replies)
            else:
                reply = await model.ainvoke(messages)
                assert reply.content == '' and reply.response_metadata['finish_reason'] == 'conversation_cap'
    finally:
        app.dependency_overrides.clear()
    assert not provider.stream_requests
    assert len(keys) == 1 and 'user-123' not in keys[0]
    assert not provider.calls


@pytest.mark.asyncio
async def test_summary_cap_denies_with_typed_sdk_error_before_dispatch(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.delenv('LLM_CONVERSATION_CAP_ENABLED', raising=False)
    monkeypatch.setattr(conversation_cap, '_reserve', lambda key: 25)
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', lambda *_: None)
    provider = TerminalStreamProvider([])
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as transport:
            model = GatewayContextChatOpenAI(
                api_key='shared-secret',
                base_url='http://gateway.invalid/v1',
                default_headers=auth_headers(),
                model='omi:auto:conversation-v3-summary',
                omi_gateway_feature='conversation_v3_summary',
                http_async_client=transport,
                max_retries=0,
            )
            with margin_attribution.conversation_scope('c'), pytest.raises(openai.BadRequestError) as exc:
                await model.ainvoke([('human', 'Summarize')])
            assert exc.value.param == 'conversation_cap'
    finally:
        app.dependency_overrides.clear()
    assert not provider.calls and not provider.stream_requests


def test_cap_scope_survives_outline_edits_and_notes_route_changes(monkeypatch):
    monkeypatch.delenv('LLM_CONVERSATION_CAP_ENABLED', raising=False)
    budget = conversation_cap.budget_for
    lane = 'omi:auto:conversation-v3-outline'
    messages = [{'role': 'user', 'content': 'Transcript:\n[L1 11:15] A: hello'}]
    first = budget('a', lane, None, messages)
    assert first and first[1] == 6
    assert budget('b', lane, None, messages) != first
    messages[0]['content'] += '\n[L2 11:16] A: world'
    assert budget('a', lane, None, messages) == first
    messages[0]['content'] = 'Transcript:\n[L1 11:15] A: another recording'
    assert budget('a', lane, None, messages) != first
    messages[0]['content'] = 'Transcript:\n[L1 11:16] A: hello'
    assert budget('a', lane, None, messages) != first
    summary = 'omi:auto:conversation-v3-summary'
    with margin_attribution.conversation_scope('conversation-a'):
        digest = margin_attribution.conversation_for('conversation_v3_summary_open')
        assert digest and 'conversation-a' not in digest
        assert budget('a', summary, digest, []) == budget('a', summary + '-open', digest, [])
        assert budget('a', summary, digest, []) != budget('a', summary, 'b' * 64, [])
    assert margin_attribution.conversation_for('conversation_v3_summary') is None
    assert budget('a', summary, None, []) is None
    monkeypatch.setenv('LLM_CONVERSATION_CAP_ENABLED', 'false')
    assert budget('a', lane, None, messages) is None


@pytest.mark.asyncio
async def test_cap_allows_last_slot_and_redis_outage(monkeypatch):
    monkeypatch.setattr(conversation_cap, '_reserve', lambda key: 6)
    await conversation_cap.admit(('digest', 6))

    def unavailable(key):
        raise TimeoutError

    monkeypatch.setattr(conversation_cap, '_reserve', unavailable)
    await conversation_cap.admit(('digest', 6))


@pytest.mark.asyncio
async def test_cap_denial_reports_bounded_cap_reason_not_unknown(monkeypatch):
    # Denials are the gateway's own paid-attempt guard; telemetry must not count them as unknown invalid requests.
    monkeypatch.setattr(conversation_cap, '_reserve', lambda key: 7)
    with pytest.raises(GatewayInvalidRequestError) as exc:
        await conversation_cap.admit(('digest', 6))
    assert exc.value.param == 'conversation_cap'
    assert invalid_request_reason(exc.value) == 'conversation_cap'


def test_chat_completions_requires_service_auth(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')

    response = TestClient(app).post('/v1/chat/completions', json=valid_request())

    assert response.status_code == 401
    assert response.json()['detail'] == 'invalid service authentication'


def test_chat_completions_invalid_json_records_pre_route_rejection(monkeypatch, gateway_client):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    recorded: list[dict] = []
    monkeypatch.setattr(
        openai_compatible,
        'observe_request_rejection',
        lambda **kwargs: recorded.append(kwargs),
    )

    response = gateway_client.post(
        '/v1/chat/completions',
        content='{',
        headers={**auth_headers(), 'content-type': 'application/json'},
    )

    assert response.status_code == 400
    assert len(recorded) == 1
    assert recorded[0]['api_surface'] == 'openai_chat_completions'
    assert recorded[0]['error_class'] == 'invalid_request'
    assert recorded[0]['request_id']


def test_chat_completions_success_uses_lane_model_and_hides_route_metadata(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    provider = FakeChatCompletionProvider()
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(temperature=0, max_completion_tokens=64, metadata={'omi_feature': 'smoke'}),
            headers=auth_headers(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body['object'] == 'chat.completion'
    assert body['model'] == LANE_ID
    assert 'selected_provider' not in body
    assert 'selected_route_artifact_id' not in body
    # The checked-in active route is in shadow rollout (percent 0), so live
    # traffic is served by the last-known-good route. The LKG primary uses the
    # gateway-only chat_extraction policy (gpt-x-luna), aligned with the
    # direct product route while shadow-only.
    assert provider.calls[0].model == LUNA_MODEL
    assert provider.calls[0].request['model'] == LUNA_MODEL
    # Live OpenAI (gpt-5.6-luna, 2026-08): non-default temperature is rejected with
    # invalid_request_error param=temperature ("Only the default (1) value is supported").
    # Gateway strips non-default temperatures so callers cannot trip that 400.
    assert 'temperature' not in provider.calls[0].request
    assert provider.calls[0].request['max_completion_tokens'] == 64
    assert 'metadata' not in provider.calls[0].request


@pytest.mark.parametrize(
    ('failure_class', 'provider_rejection', 'expected_code'),
    [
        (
            FailureClass.CAPABILITY_MISMATCH,
            ProviderRejection.UNSUPPORTED_REASONING_EFFORT,
            'capability_not_supported',
        ),
        (
            FailureClass.PROVIDER_INVALID_REQUEST,
            ProviderRejection.CONTEXT_LENGTH_EXCEEDED,
            'provider_request_rejected',
        ),
    ],
)
def test_provider_rejection_preserves_exact_terminal_class_and_bounded_member(
    monkeypatch,
    failure_class,
    provider_rejection,
    expected_code,
):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    recorded: list[dict] = []
    provider = FakeChatCompletionProvider([ProviderFailure(failure_class, provider_rejection=provider_rejection)])
    monkeypatch.setattr(openai_compatible, 'observe_error', lambda *_args, **kwargs: recorded.append(kwargs))
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(),
            headers=auth_headers(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400
    assert response.json()['error']['code'] == expected_code
    # The bounded classifier must survive the wire so backend composition
    # boundaries can tell request-shape 400s from unreadable attachments.
    assert response.json()['error']['provider_rejection'] == provider_rejection.value
    assert len(recorded) == 1
    error = recorded[0]['error']
    assert error.failure_class == failure_class
    assert error.provider == 'openai'
    assert error.model == LUNA_MODEL
    assert error.provider_rejection == provider_rejection


@pytest.mark.parametrize(
    'failure_class',
    [FailureClass.BYOK_RATE_LIMIT, FailureClass.BYOK_QUOTA],
)
def test_byok_throttling_is_not_reported_as_a_credential_rejection(monkeypatch, failure_class):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    provider = FakeChatCompletionProvider([ProviderFailure(failure_class)])
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(),
            headers={
                **auth_headers(),
                'X-Omi-Byok-OpenAI-Key': 'sk-user-byok',
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 429
    error = response.json()['error']
    assert error['type'] == 'rate_limit_error'
    assert error['message'] == f'provider request failed: {failure_class.value}'
    assert error['failure_class'] == failure_class.value
    # BYOK throttling is terminal: the gateway must not use an Omi-paid or LKG fallback.
    assert len(provider.calls) == 1

    for body in (error, {'error': error}):
        sdk_error = openai.RateLimitError(
            'safe gateway error',
            response=httpx.Response(429, request=httpx.Request('POST', 'http://gateway.test/v1/chat/completions')),
            body=body,
        )
        assert is_byok_rate_limit_gateway_error(sdk_error) is (failure_class == FailureClass.BYOK_RATE_LIMIT)


def test_byok_auth_failure_still_reports_a_credential_rejection(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    provider = FakeChatCompletionProvider([ProviderFailure(FailureClass.BYOK_AUTH)])
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(),
            headers={
                **auth_headers(),
                'X-Omi-Byok-OpenAI-Key': 'sk-user-byok',
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert response.json()['error']['type'] == 'authentication_error'
    assert response.json()['error']['code'] == 'credential_failure'


def test_chat_completions_persists_cache_aware_attempt_with_authenticated_attribution(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    persisted = []

    def capture_persist(context, trace):
        persisted.append((context, trace))

    provider = FakeChatCompletionProvider(
        [
            {
                'id': 'chatcmpl-accounted',
                'object': 'chat.completion',
                'created': 1,
                'model': LUNA_MODEL,
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': '{}'}, 'finish_reason': 'stop'}],
                'usage': {
                    'prompt_tokens': 100,
                    'completion_tokens': 20,
                    'prompt_tokens_details': {'cached_tokens': 40},
                },
            }
        ]
    )
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', capture_persist)
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(prompt_cache_key='conversation-123'),
            headers={**auth_headers(), 'x-omi-llm-feature': 'conversation_processing'},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert len(persisted) == 1
    context, trace = persisted[0]
    assert context.user_uid == 'user-123'
    assert context.feature == 'conversation_processing'
    assert trace.attempts[0].usage is not None
    assert trace.attempts[0].usage.cached_input_tokens == 40
    assert trace.attempts[0].usage.cache_status.value == 'partial_hit'


def test_gateway_provider_body_forwards_validated_gpt56_cache_fields_unchanged():
    request = valid_request(
        prompt_cache_key='omi-extract-actions-v1-b0',
        prompt_cache_options={'mode': 'explicit', 'ttl': '30m'},
        messages=[
            {
                'role': 'system',
                'content': [
                    {
                        'type': 'text',
                        'text': 'Stable instructions.',
                        'prompt_cache_breakpoint': {'mode': 'explicit'},
                    }
                ],
            },
            {'role': 'user', 'content': 'Dynamic content.'},
        ],
    )
    resolved = resolve_chat_completion_route(load_gateway_config(prod_mode=True), request)
    forwarded = provider_request_for(resolved, ProviderRef(provider='openai', model=LUNA_MODEL))

    assert forwarded['prompt_cache_key'] == 'omi-extract-actions-v1-b0'
    assert forwarded['prompt_cache_options'] == {'mode': 'explicit', 'ttl': '30m'}
    assert forwarded['messages'] == request['messages']


def test_gateway_provider_body_strips_gpt56_cache_fields_for_legacy_route():
    request = valid_request(
        prompt_cache_key='omi-extract-actions-v1-b0',
        prompt_cache_options={'mode': 'explicit', 'ttl': '30m'},
        messages=[
            {
                'role': 'system',
                'content': [
                    {
                        'type': 'text',
                        'text': 'Stable instructions.',
                        'prompt_cache_breakpoint': {'mode': 'explicit'},
                    }
                ],
            },
            {'role': 'user', 'content': 'Dynamic content.'},
        ],
    )
    resolved = resolve_chat_completion_route(load_gateway_config(prod_mode=True), request)
    forwarded = provider_request_for(resolved, ProviderRef(provider='openai', model='gpt-4.1-mini'))

    assert forwarded['prompt_cache_key'] == 'omi-extract-actions-v1-b0'
    assert 'prompt_cache_options' not in forwarded
    assert forwarded['messages'][0]['content'] == [{'type': 'text', 'text': 'Stable instructions.'}]


def test_metadata_feature_never_enters_the_accounting_context(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    persisted = []

    def capture_persist(context, trace):
        persisted.append((context, trace))

    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', capture_persist)
    provider = FakeChatCompletionProvider()
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(metadata={'omi_feature': 'private user supplied metadata'}),
            headers=auth_headers(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert persisted[0][0].feature == LANE_ID


def test_chat_completions_uses_forwarded_byok_credentials(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    provider = FakeChatCompletionProvider()
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(),
            headers={
                **auth_headers(),
                'X-Omi-Byok-OpenAI-Key': 'sk-user-byok',
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert provider.calls[0].credential_mode == 'byok'


def test_image_generation_records_gateway_attempt(monkeypatch, caplog):
    caplog.set_level("INFO", logger="llm_gateway.gateway.metrics")

    class FakeImageClient:
        async def post(self, *_args, **_kwargs):
            return httpx.Response(200, json={'created': 1, 'data': [{'url': 'https://example.invalid/image'}]})

    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.setenv('OPENAI_API_KEY', 'omi-openai-key')
    persisted = []

    def capture_persist(context, trace):
        persisted.append((context, trace))

    monkeypatch.setattr(openai_compatible, '_get_image_generation_client', lambda: FakeImageClient())
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', capture_persist)
    response = TestClient(app).post(
        '/v1/images/generations',
        json={'model': 'gpt-image-1', 'prompt': 'private prompt', 'size': '1024x1024', 'quality': 'high', 'n': 2},
        headers={**auth_headers(), 'x-omi-llm-feature': 'app_generator'},
    )

    assert response.status_code == 200
    assert len(persisted) == 1
    context, trace = persisted[0]
    assert context.api_surface == 'openai_images_generations'
    assert context.feature == 'app_generator'
    assert trace.attempts[0].usage is not None
    assert trace.attempts[0].usage.unit_type == 'images'
    assert trace.attempts[0].usage.image_count == 2

    terminal = [r.message for r in caplog.records if 'llm_gateway_terminal' in r.message]
    assert len(terminal) == 1
    assert 'surface=openai_images_generations' in terminal[0]
    assert 'outcome=success error_class=none' in terminal[0]
    assert 'rejection_reason=none upstream_http_status=200' in terminal[0]
    assert 'upstream_error=' not in terminal[0]


@pytest.mark.parametrize(
    'provider_response,gateway_status,error_class,reason,error_fields',
    [
        (
            httpx.Response(
                400,
                json={
                    'error': {
                        'type': 'invalid_request_error',
                        'code': 'unknown_parameter',
                        'param': 'size',
                        'message': 'private app description',
                        'user': 'private user identifier',
                    }
                },
            ),
            400,
            'provider_http_400',
            'unknown_parameter',
            {'type': 'invalid_request_error', 'code': 'unknown_parameter', 'param': 'size'},
        ),
        (
            httpx.Response(
                400,
                json={
                    'error': {
                        'type': 'invalid_request_error',
                        'message': 'Your organization must be verified: private user identifier',
                    }
                },
            ),
            400,
            'provider_http_400',
            'organization_verification_required',
            {'type': 'invalid_request_error', 'message': 'organization_verification_required'},
        ),
        (
            httpx.Response(
                500,
                json={
                    'error': {
                        'type': 'server_error',
                        'code': ['private user identifier'],
                        'param': 'private app description',
                    }
                },
            ),
            502,
            'provider_http_500',
            'server_error',
            {'type': 'server_error'},
        ),
        (
            httpx.Response(
                429,
                headers={'Retry-After': '17'},
                json={'error': {'type': 'rate_limit_error', 'code': 'rate_limit_exceeded'}},
            ),
            429,
            'provider_http_429',
            'rate_limit_exceeded',
            {'type': 'rate_limit_error', 'code': 'rate_limit_exceeded'},
        ),
        (
            httpx.Response(
                429, headers={'Retry-After': 'Wed, 02 Dec 2026 00:00:00 GMT'}, text='private app description'
            ),
            429,
            'transport_or_invalid_response',
            'unknown',
            {},
        ),
        (
            httpx.Response(400, text='private app description'),
            502,
            'transport_or_invalid_response',
            'unknown',
            {},
        ),
    ],
)
def test_image_generation_records_safe_rejections(
    monkeypatch,
    caplog,
    provider_response,
    gateway_status,
    error_class,
    reason,
    error_fields,
):
    class FakeImageClient:
        async def post(self, url, *, headers, json):
            assert url == 'https://api.openai.com/v1/images/generations'
            assert headers['Authorization'] == 'Bearer synthetic-provider-key'
            assert json['prompt'] == 'private prompt'
            return provider_response

    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.setenv('OPENAI_API_KEY', 'synthetic-provider-key')
    traces = []
    monkeypatch.setattr(openai_compatible, '_get_image_generation_client', FakeImageClient)
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', lambda _context, trace: traces.append(trace))
    caplog.set_level('INFO', logger='llm_gateway.main')

    response = TestClient(app).post(
        '/v1/images/generations',
        headers={**auth_headers(), 'X-Omi-User-Uid': 'private user identifier'},
        json={'model': 'gpt-image-1', 'prompt': 'private prompt'},
    )

    assert response.status_code == gateway_status
    assert response.headers.get('Retry-After') == provider_response.headers.get('Retry-After')
    assert len(traces) == 1
    [attempt] = traces[0].attempts
    assert attempt.error_class == error_class
    assert attempt.usage_status == UsageStatus.INDETERMINATE
    [terminal] = [r.message for r in caplog.records if 'llm_gateway_terminal' in r.message]
    [access] = [r.message for r in caplog.records if 'llm_gateway_access' in r.message]
    request_id = response.headers['x-omi-request-id']
    assert f'request_id={request_id} surface=openai_images_generations' in terminal
    assert f'outcome=error error_class={error_class}' in terminal
    assert f'rejection_reason={reason} upstream_http_status={provider_response.status_code}' in terminal
    assert json.loads(terminal.split('upstream_error=', 1)[1]) == error_fields
    assert f'request_id={request_id} method=POST path=/v1/images/generations status={gateway_status}' in access
    assert 'private prompt' not in caplog.text
    assert 'private app description' not in caplog.text
    assert 'private user identifier' not in caplog.text


def test_image_generation_reports_unconfigured_provider(monkeypatch, caplog):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    traces = []
    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', lambda _context, trace: traces.append(trace))

    def unexpected_provider():
        pytest.fail('missing credentials must stop before dispatch')

    monkeypatch.setattr(openai_compatible, '_get_image_generation_client', unexpected_provider)
    response = TestClient(app).post(
        '/v1/images/generations',
        headers=auth_headers(),
        json={'model': 'gpt-image-1', 'prompt': 'private prompt'},
    )

    assert response.status_code == 503
    assert response.json()['error']['code'] == 'invalid_config'
    assert 'Retry-After' not in response.headers
    [trace] = traces
    [attempt] = trace.attempts
    assert attempt.error_class == 'invalid_config'
    assert 'outcome=error error_class=invalid_config' in caplog.text
    assert 'upstream_http_status=none' in caplog.text


def test_image_generation_normalizes_auto_defaults_for_estimated_accounting(monkeypatch):
    class FakeImageClient:
        def __init__(self):
            self.calls = []

        async def post(self, *_args, **kwargs):
            self.calls.append(kwargs)
            return httpx.Response(200, json={'created': 1, 'data': [{'url': 'https://example.invalid/image'}]})

    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.setenv('OPENAI_API_KEY', 'omi-openai-key')
    persisted = []
    client = FakeImageClient()
    monkeypatch.setattr(openai_compatible, '_get_image_generation_client', lambda: client)
    monkeypatch.setattr(
        openai_compatible, 'schedule_attempt_trace', lambda context, trace: persisted.append((context, trace))
    )

    response = TestClient(app).post(
        '/v1/images/generations',
        json={'model': 'gpt-image-1', 'prompt': 'private prompt'},
        headers=auth_headers(),
    )

    usage = persisted[0][1].attempts[0].usage
    assert response.status_code == 200
    assert client.calls[0]['json']['size'] == 'auto'
    assert client.calls[0]['json']['quality'] == 'auto'
    assert usage is not None
    assert usage.image_size == 'auto'
    assert usage.image_quality == 'auto'


def test_chat_completions_forwards_action_item_extraction_strict_schema(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    provider = FakeChatCompletionProvider()
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        request = _chat_structured_payload(
            'Extract action items.',
            ActionItemsExtraction,
            feature='conversation_action_items.extract.shadow',
        )
        response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    forwarded_schema = provider.calls[0].request['response_format']['json_schema']['schema']
    assert forwarded_schema['required'] == ['action_items']
    action_item_schema = forwarded_schema['$defs']['ExtractedActionItem']
    assert action_item_schema['additionalProperties'] is False
    assert action_item_schema['required'] == [
        'reminder_intent',
        'description',
        'due_at',
        'capture_kind',
        'capture_confidence',
        'ownership_confidence',
        'capture_owner',
        'owner_name',
        'context',
        'due_certainty',
        'concrete_deliverable',
        'candidate_action',
        'target_task_id',
        'source_segment_ids',
    ]
    assert {'type': 'null'} in action_item_schema['properties']['reminder_intent']['anyOf']
    assert 'default' not in action_item_schema['properties']['due_at']


def test_chat_completions_forwards_conversation_structure_extraction_strict_schema(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    provider = FakeChatCompletionProvider()
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        request = _chat_structured_payload(
            'Extract conversation structure.',
            ConversationStructureExtraction,
            feature='conversation_structure.extract.shadow',
        )
        response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    forwarded_schema = provider.calls[0].request['response_format']['json_schema']['schema']
    assert forwarded_schema['required'] == ['title', 'overview', 'emoji', 'category']
    category_schema = forwarded_schema['properties']['category']
    assert category_schema['type'] == 'string'
    assert 'enum' in category_schema
    assert '$ref' not in category_schema
    assert category_schema['description'] == 'A category for this conversation'


def test_chat_completions_rejects_unknown_auto_lane(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    request = valid_request(model='omi:auto:unknown')

    response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())

    assert response.status_code == 404
    assert response.json()['error']['code'] == 'model_not_found'


def test_chat_completions_rejects_bare_provider_model(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    request = valid_request(model='gpt-4o-mini')

    response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())

    assert response.status_code == 400
    assert response.json()['error']['code'] == 'unsupported_model'


def test_chat_completions_rejects_unsupported_capability(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    request = valid_request(stream=True)

    response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())

    assert response.status_code == 400
    assert response.json()['error']['code'] == 'capability_not_supported'
    assert response.json()['error']['type'] == 'invalid_request_error'
    assert response.json()['error']['param'] == 'stream'


def test_chat_completions_error_type_is_openai_category_not_code_duplicate(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    request = valid_request(unexpected_parameter=True)

    response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())

    assert response.status_code == 400
    error = response.json()['error']
    assert error['type'] == 'invalid_request_error'
    assert error['code'] != error['type']


def test_chat_completions_rejects_unknown_request_parameter(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    request = valid_request(unexpected_parameter=True)

    response = TestClient(app).post('/v1/chat/completions', json=request, headers=auth_headers())

    assert response.status_code == 400
    assert response.json()['error']['code'] == 'invalid_request'
    assert response.json()['error']['param'] == 'unexpected_parameter'


def test_chat_completions_fails_closed_when_openai_key_is_not_configured(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)

    response = TestClient(app).post('/v1/chat/completions', json=valid_request(), headers=auth_headers())

    assert response.status_code == 503
    assert response.json()['error']['code'] == 'invalid_route_config'


def test_streaming_provider_setup_failure_returns_json_error_before_streaming(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    recorded: list[dict] = []
    monkeypatch.setattr(openai_compatible, 'observe_error', lambda *_args, **kwargs: recorded.append(kwargs))
    app.dependency_overrides[dependencies.get_gateway_config] = _streaming_enabled_gateway_config
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry(
        {'openai': FailingStreamProvider()}
    )
    try:
        response = TestClient(app).post('/v1/chat/completions', json=valid_request(stream=True), headers=auth_headers())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.headers['content-type'].startswith('application/json')
    assert response.json()['error']['code'] == 'invalid_route_config'
    assert len(recorded) == 1
    assert recorded[0]['streaming'] is True
    assert recorded[0]['request_id']


class FailingStreamProvider(FakeChatCompletionProvider):
    async def stream_chat_completion(self, *_args, **_kwargs):
        raise ProviderFailure(FailureClass.INVALID_CONFIG)
        yield b''


class CancellingStreamProvider(FakeChatCompletionProvider):
    async def stream_chat_completion(self, *_args, **_kwargs):
        raise asyncio.CancelledError
        yield b''


@pytest.mark.asyncio
async def test_streaming_cancellation_before_output_records_cancelled(monkeypatch):
    recorded: list[dict] = []
    request_id = '2a055692-a190-407c-bb17-bf35ed955cca'
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))
    body = json.dumps(valid_request(stream=True)).encode()
    consumed = False

    async def receive():
        nonlocal consumed
        if consumed:
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        consumed = True
        return {'type': 'http.request', 'body': body, 'more_body': False}

    request = Request(
        {
            'type': 'http',
            'method': 'POST',
            'path': '/v1/chat/completions',
            'headers': [],
        },
        receive,
    )
    request.state.request_id = request_id

    with pytest.raises(asyncio.CancelledError):
        await openai_compatible.create_chat_completion(
            request,
            ServiceCaller(name='backend'),
            _streaming_enabled_gateway_config(),
            ProviderRegistry({'openai': CancellingStreamProvider()}),
        )

    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'cancelled'
    assert recorded[0]['error_class'] == 'client_cancelled'
    assert recorded[0]['phase'] == 'before_output'
    assert recorded[0]['streaming'] is True
    assert recorded[0]['request_id'] == request_id


class TerminalStreamProvider(FakeChatCompletionProvider):
    def __init__(self, chunks: list[bytes]):
        super().__init__()
        self.chunks = chunks
        self.stream_requests: list[dict] = []

    async def stream_chat_completion(self, request, *_args, **_kwargs):
        self.stream_requests.append(request)
        for chunk in self.chunks:
            yield chunk


def test_streaming_success_requires_done_marker_and_records_byok_source(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    recorded: list[dict] = []
    persisted = []
    request_id = 'f6720df5-245e-4fd7-b10b-ec869888e1de'
    provider = TerminalStreamProvider(
        [
            b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n',
            b'data: {"usage":{"prompt_tokens":10,"completion_tokens":4,"prompt_tokens_details":{"cached_tokens":0}}}\n\n',
            b'data: [DONE]\n\n',
        ]
    )
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))

    def capture_persist(context, trace):
        persisted.append((context, trace))

    monkeypatch.setattr(openai_compatible, 'schedule_attempt_trace', capture_persist)
    app.dependency_overrides[dependencies.get_gateway_config] = _streaming_enabled_gateway_config
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(stream=True),
            headers={
                **auth_headers(),
                'x-omi-request-id': request_id,
                'x-omi-byok-openai-key': 'sk-test-byok',
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.headers['x-omi-request-id'] == request_id
    assert response.content.endswith(b'data: [DONE]\n\n')
    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'success'
    assert recorded[0]['phase'] == 'terminal_marker'
    assert recorded[0]['credential_source'] == 'service_forwarded_byok'
    assert recorded[0]['streaming'] is True
    assert recorded[0]['used_lkg'] is True
    assert recorded[0]['fallback_used'] is False
    assert recorded[0]['fallback_reason'] is None
    assert recorded[0]['route_serving_class'].value == 'lkg'
    assert recorded[0]['ttfb_seconds'] is not None
    assert recorded[0]['budget_source'] == 'none'
    assert recorded[0]['output_budget'] == 'none'
    assert recorded[0]['completion_size'] == 'le_64'
    assert recorded[0]['finish_reason'] == 'unknown'
    assert len(persisted) == 1
    context, trace = persisted[0]
    assert context.payer == 'byok'
    assert trace.attempts[-1].usage is not None
    assert trace.attempts[-1].usage.cache_status.value == 'no_cache_read_observed'
    assert provider.stream_requests[0]['stream_options']['include_usage'] is True


def test_streaming_payload_text_cannot_fake_done_marker(monkeypatch):
    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    recorded: list[dict] = []
    provider = TerminalStreamProvider([b'data: {"choices":[{"delta":{"content":"data: [DONE]"}}]}\n\n'])
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))
    app.dependency_overrides[dependencies.get_gateway_config] = _streaming_enabled_gateway_config
    app.dependency_overrides[dependencies.get_provider_registry] = lambda: ProviderRegistry({'openai': provider})
    try:
        response = TestClient(app).post(
            '/v1/chat/completions',
            json=valid_request(stream=True),
            headers=auth_headers(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'error'
    assert recorded[0]['error_class'] == 'eof_before_terminal_marker'


@pytest.mark.asyncio
async def test_streaming_midstream_provider_failure_records_error_exactly_once(monkeypatch):
    recorded: list[dict] = []
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))
    config = _streaming_enabled_gateway_config()
    resolved = resolve_chat_completion_route(config, valid_request(stream=True))
    route = openai_compatible.selected_serving_route(resolved)

    async def failing_stream():
        raise ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID)
        yield b''

    prepared = openai_compatible._PreparedStream(
        first_chunk=b'data: {"choices":[]}\n\n',
        stream=failing_stream(),
        provider='openai',
        model=LUNA_MODEL,
        fallback_used=False,
        fallback_reason=None,
    )
    stream = openai_compatible._stream_with_terminal_metrics(
        prepared,
        resolved_route=resolved,
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        route=route,
        started_at=openai_compatible.time_request(),
        request_id='2cb4c714-f0f1-4d37-a1d4-fb28cb22c359',
    )

    assert await anext(stream) == b'data: {"choices":[]}\n\n'
    with pytest.raises(ProviderFailure):
        await anext(stream)

    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'error'
    assert recorded[0]['error_class'] == 'provider_5xx_omi_paid_midstream'


@pytest.mark.asyncio
async def test_streaming_consumer_abandonment_records_cancelled_exactly_once(monkeypatch):
    recorded: list[dict] = []
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))
    config = _streaming_enabled_gateway_config()
    resolved = resolve_chat_completion_route(config, valid_request(stream=True))
    route = openai_compatible.selected_serving_route(resolved)

    async def remaining_stream():
        yield b'data: {"choices":[]}\n\n'

    stream = openai_compatible._stream_with_terminal_metrics(
        openai_compatible._PreparedStream(
            first_chunk=b'data: {"choices":[]}\n\n',
            stream=remaining_stream(),
            provider='openai',
            model=LUNA_MODEL,
            fallback_used=False,
            fallback_reason=None,
        ),
        resolved_route=resolved,
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        route=route,
        started_at=openai_compatible.time_request(),
        request_id='69fec0ac-5e33-44a3-a881-407989aa02ac',
    )

    _ = await anext(stream)
    await stream.aclose()

    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'cancelled'
    assert recorded[0]['error_class'] == 'consumer_abandoned_stream'


@pytest.mark.asyncio
async def test_streaming_fallback_that_fails_midstream_is_not_actual_fallback(monkeypatch):
    """When a fallback stream is opened (prepared.fallback_used=True) but that
    stream later fails before [DONE], the terminal metric must not classify the
    request as ACTUAL_FALLBACK — the PR contract requires a *subsequent
    successful* provider/route."""
    recorded: list[dict] = []
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))
    config = _streaming_enabled_gateway_config()
    resolved = resolve_chat_completion_route(config, valid_request(stream=True))
    route = openai_compatible.selected_serving_route(resolved)

    async def failing_stream():
        raise ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID)
        yield b''

    prepared = openai_compatible._PreparedStream(
        first_chunk=b'data: {"choices":[]}\n\n',
        stream=failing_stream(),
        provider='openai',
        model='gpt-4o-mini',
        fallback_used=True,
        fallback_reason='timeout_before_output',
    )
    stream = openai_compatible._stream_with_terminal_metrics(
        prepared,
        resolved_route=resolved,
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        route=route,
        started_at=openai_compatible.time_request(),
        request_id='a1b2c3d4-fallback-fail-test-000000000001',
    )

    assert await anext(stream) == b'data: {"choices":[]}\n\n'
    with pytest.raises(ProviderFailure):
        await anext(stream)

    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'error'
    assert recorded[0]['error_class'] == 'provider_5xx_omi_paid_midstream'
    assert recorded[0]['fallback_used'] is False
    assert recorded[0]['fallback_reason'] is None
    assert recorded[0]['route_serving_class'] != openai_compatible.RouteServingClass.ACTUAL_FALLBACK


@pytest.mark.asyncio
async def test_streaming_successful_fallback_is_classified_as_actual_fallback(monkeypatch):
    """When a fallback stream opens and completes successfully ([DONE]), the
    terminal metric SHOULD classify it as ACTUAL_FALLBACK."""
    recorded: list[dict] = []
    monkeypatch.setattr(openai_compatible, 'observe_route_result', lambda *_args, **kwargs: recorded.append(kwargs))
    config = _streaming_enabled_gateway_config()
    resolved = resolve_chat_completion_route(config, valid_request(stream=True))
    route = openai_compatible.selected_serving_route(resolved)

    async def done_stream():
        yield b'data: [DONE]\n\n'

    prepared = openai_compatible._PreparedStream(
        first_chunk=b'data: {"choices":[]}\n\n',
        stream=done_stream(),
        provider='openai',
        model='gpt-4o-mini',
        fallback_used=True,
        fallback_reason='timeout_before_output',
    )
    stream = openai_compatible._stream_with_terminal_metrics(
        prepared,
        resolved_route=resolved,
        credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
        route=route,
        started_at=openai_compatible.time_request(),
        request_id='b2c3d4e5-fallback-ok-test-0000000000002',
    )

    collected = [chunk async for chunk in stream]
    assert b'data: [DONE]\n\n' in collected

    assert len(recorded) == 1
    assert recorded[0]['outcome'] == 'success'
    assert recorded[0]['fallback_used'] is True
    assert recorded[0]['fallback_reason'] == 'timeout_before_output'
    assert recorded[0]['route_serving_class'] == openai_compatible.RouteServingClass.ACTUAL_FALLBACK


@pytest.mark.asyncio
async def test_normal_stream_returns_provider_chunks_byte_for_byte():
    raw_chunks = [b'data: hello\r', b'\n\r\ndata: [DONE]\r\n\r\n']

    async def remaining_stream():
        yield raw_chunks[1]

    config = _streaming_enabled_gateway_config()
    resolved = resolve_chat_completion_route(config, valid_request(stream=True))
    route = openai_compatible.selected_serving_route(resolved)
    output = b''.join(
        [
            chunk
            async for chunk in openai_compatible._stream_with_terminal_metrics(
                openai_compatible._PreparedStream(
                    first_chunk=raw_chunks[0],
                    stream=remaining_stream(),
                    provider='openai',
                    model=LUNA_MODEL,
                    fallback_used=False,
                    fallback_reason=None,
                ),
                resolved_route=resolved,
                credentials=build_omi_managed_credential_context(ServiceCaller(name='backend')),
                route=route,
                started_at=openai_compatible.time_request(),
                request_id='non-jit-passthrough',
            )
        ]
    )

    assert output == b''.join(raw_chunks)


def _streaming_enabled_gateway_config():
    config = load_gateway_config(prod_mode=True)
    lane = config.lanes[LANE_ID]
    capabilities = lane.capabilities.model_copy(update={'streaming': True})
    lane = lane.model_copy(update={'capabilities': capabilities})
    route_artifacts = dict(config.route_artifacts)
    for route_id in (lane.active_route, lane.last_known_good):
        route_artifacts[route_id] = route_artifacts[route_id].model_copy(update={'capabilities': capabilities})
    lanes = dict(config.lanes)
    lanes[LANE_ID] = lane
    return config.model_copy(update={'lanes': lanes, 'route_artifacts': route_artifacts})


def _tools_enabled_gateway_config():
    config = load_gateway_config(prod_mode=True)
    lane = config.lanes[LANE_ID]
    capabilities = lane.capabilities.model_copy(update={'tools': True})
    lane = lane.model_copy(update={'capabilities': capabilities})
    route_artifacts = dict(config.route_artifacts)
    for route_id in (lane.active_route, lane.last_known_good):
        route_artifacts[route_id] = route_artifacts[route_id].model_copy(update={'capabilities': capabilities})
    lanes = dict(config.lanes)
    lanes[LANE_ID] = lane
    return config.model_copy(update={'lanes': lanes, 'route_artifacts': route_artifacts})


def auth_headers() -> dict[str, str]:
    return {
        'authorization': 'Bearer shared-secret',
        'x-omi-service-caller': 'backend',
        'x-omi-user-uid': 'user-123',
    }


def valid_request(**overrides):
    request = {
        'model': LANE_ID,
        'messages': [
            {'role': 'system', 'content': 'Return structured JSON.'},
            {'role': 'user', 'content': 'Extract the memory.'},
        ],
        'response_format': {
            'type': 'json_schema',
            'json_schema': {
                'name': 'memory_extraction',
                'strict': True,
                'schema': {
                    'type': 'object',
                    'properties': {'memory': {'type': 'string'}},
                    'required': ['memory'],
                    'additionalProperties': False,
                },
            },
        },
    }
    request.update(overrides)
    return request


@pytest.mark.asyncio
@pytest.mark.parametrize('end', ['timeout', 'disconnect', 'expired'])
async def test_personal_upload_stops_the_provider_with_the_caller(monkeypatch, end):
    import time
    from utils.other.request_deadline import UPLOAD_DEADLINE_HEADER, own_key_upload_budget

    monkeypatch.setenv('LLM_GATEWAY_SERVICE_TOKEN', 'shared-secret')
    client = GatewayContextChatOpenAI(model=LANE_ID, api_key='synthetic', base_url='http://localhost/v1')
    with own_key_upload_budget(20):
        payload = client._get_request_payload('test')
    deadline = payload['extra_headers'][UPLOAD_DEADLINE_HEADER]
    assert 0 < int(deadline) - time.time_ns() // 1_000_000 <= 19000
    assert UPLOAD_DEADLINE_HEADER not in client._get_request_payload('test').get('extra_headers', {})

    started = asyncio.Event()
    cancelled = asyncio.Event()
    budgets = []

    class SlowProvider:
        async def create_chat_completion(self, request, *, timeout_ms, **kwargs):
            budgets.append(timeout_ms)
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

    async def receive():
        await started.wait()
        if end == 'disconnect':
            return {'type': 'http.disconnect'}
        await asyncio.Future()

    if end == 'timeout':
        deadline = str(time.time_ns() // 1_000_000 + 1000)
    elif end == 'expired':
        deadline = '1'
    headers = {**auth_headers(), 'X-Omi-Byok-OpenAI-Key': 'synthetic', UPLOAD_DEADLINE_HEADER: deadline}
    request = Request(
        {'type': 'http', 'headers': [(k.lower().encode(), v.encode()) for k, v in headers.items()]},
        receive=receive,
    )
    response = await asyncio.wait_for(
        openai_compatible._create_chat_completion(
            request,
            ServiceCaller(name='backend'),
            load_gateway_config(),
            ProviderRegistry({'openai': SlowProvider()}),
            request_body=valid_request(),
        ),
        timeout=4,
    )
    assert response.status_code >= 400
    if end == 'expired':
        assert budgets == []
    else:
        assert len(budgets) == 1 and 0 < budgets[0] <= (1000 if end == 'timeout' else 19000)
        assert cancelled.is_set()
