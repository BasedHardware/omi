from __future__ import annotations

import json
from dataclasses import replace
from functools import cache

import httpx
import pytest
from prometheus_client import REGISTRY

import llm_gateway.gateway.executor as executor
from llm_gateway.gateway import flex_admission
from llm_gateway.gateway.auth import ServiceCaller
from llm_gateway.gateway.config_loader import GatewayConfig, load_gateway_config
from llm_gateway.gateway.credentials import build_byok_credential_context, build_omi_managed_credential_context
from llm_gateway.gateway.errors import (
    GatewayCapabilityMismatchError,
    GatewayCredentialFailureError,
    GatewayError,
    GatewayInvalidRouteConfigError,
    GatewayProviderFailureError,
    GatewayProviderRequestRejectedError,
)
from llm_gateway.gateway.accounting import AttemptTrace, ProviderResponseMetadata, UsageStatus
from llm_gateway.gateway.executor import (
    ProviderRegistry,
    execute_chat_completion,
    execute_embedding,
    provider_429_backoff_seconds,
    provider_request_for,
    selected_serving_route_artifact_id,
)
from llm_gateway.gateway.providers import (
    FakeChatCompletionProvider,
    OpenAICompatibleChatCompletionProvider,
    ProviderFailure,
    ProviderResponse,
    fake_success_response,
)
from llm_gateway.gateway.resolver import (
    resolve_chat_completion_route,
    resolve_embedding_route,
    select_lkg_route_for_failure,
)
from utils.llm import flex_skip
from utils.llm.model_config import LUNA_MODEL
from utils.observability.reasons import FlexSkipReason
from llm_gateway.gateway.schemas import (
    CredentialMode,
    FailureClass,
    ProviderRef,
    RolloutPolicy,
    RolloutStage,
    RouteServingClass,
)

LANE_ID = 'omi:auto:chat-structured'
CHAT_AGENT_LANE_ID = 'omi:auto:chat-agent'
ACTIVE_ROUTE = 'route.chat_structured.2026_06_27.001'
LKG_ROUTE = 'route.chat_structured.2026_06_20.001'


@pytest.fixture(autouse=True)
def healthy_flex_gate(monkeypatch):
    # Exercise provider retry and reserve contracts with expansion admitted.
    now = flex_admission.time.monotonic()
    gate = flex_admission.Gate(updated=now, healthy_since=now - 61)
    monkeypatch.setattr(flex_admission, 'gate', gate)
    return gate


@pytest.mark.asyncio
async def test_gate_closes_during_429_backoff(monkeypatch, healthy_flex_gate):
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': 'omi:auto:conv-structure', 'messages': [{'role': 'user', 'content': 'Synthetic'}]}
    )
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=2, upstream_http_status=429),
            fake_success_response(resolved.active_route.primary),
        ]
    )

    async def trip(seconds):
        healthy_flex_gate.healthy_since = None

    monkeypatch.setattr(executor, 'sleep_for_provider_retry', trip)
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=80_000
    )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None]
    assert (healthy_flex_gate.attempts, healthy_flex_gate.fallbacks) == (1, 1)
    assert provider.calls[-1].timeout_ms >= 40_000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lane,tier', [('conv-structure', None), ('memory-l1', 'flex'), ('conversation-v3-summary', 'flex')]
)
async def test_cold_gate_preserves_only_baseline(monkeypatch, lane, tier):
    monkeypatch.setattr(flex_admission, 'gate', flex_admission.Gate())
    monkeypatch.setenv(executor.SUMMARY_FLEX_SWITCH, 'on')
    lane = f'omi:auto:{lane}'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=57_000
    )
    assert [call.request.get('service_tier') for call in provider.calls] == [tier]


@pytest.mark.asyncio
async def test_executor_success_uses_active_primary_and_exposes_lane_model():
    config = config_with_active_route(active_route_with_fallbacks([]))
    resolved = resolve_chat_completion_route(config, valid_request())
    active_primary = resolved.active_route.primary
    provider = FakeChatCompletionProvider([fake_success_response(active_primary, content='{"answer":"primary"}')])

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.response['model'] == LANE_ID
    assert result.response['choices'][0]['message']['content'] == '{"answer":"primary"}'
    assert result.selected_route_artifact_id == ACTIVE_ROUTE
    assert result.selected_provider == 'openai'
    assert result.selected_model == LUNA_MODEL
    assert not result.fallback_used
    assert result.fallback_reason is None
    assert result.fallback_from_route_artifact_id is None
    assert result.fallback_to_route_artifact_id is None
    assert not result.used_lkg
    assert result.route_serving_class == RouteServingClass.ACTIVE
    assert provider.calls[0].request['model'] == LUNA_MODEL
    assert provider.calls[0].request['stream'] is False


@pytest.mark.asyncio
async def test_executor_forwards_prompt_parser_request_without_response_format():
    config = config_with_active_route(active_route_with_fallbacks([]))
    request = valid_request()
    request.pop('response_format')
    resolved = resolve_chat_completion_route(config, request)
    active_primary = resolved.active_route.primary
    provider = FakeChatCompletionProvider([fake_success_response(active_primary, content='{"answer":"primary"}')])

    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert provider.calls[0].request['model'] == LUNA_MODEL
    assert 'response_format' not in provider.calls[0].request


def test_chat_agent_provider_request_includes_omi_luna_personality():
    config = gateway_config()
    request = {
        'model': CHAT_AGENT_LANE_ID,
        'messages': [
            {'role': 'system', 'content': 'Use the user context.'},
            {'role': 'user', 'content': 'Hello.'},
        ],
    }
    resolved = resolve_chat_completion_route(config, request)

    provider_request = provider_request_for(resolved, resolved.active_route.primary)

    system_message = provider_request['messages'][0]
    assert system_message['role'] == 'system'
    assert system_message['content'].startswith('You are Omi, a warm and perceptive personal assistant.')
    assert system_message['content'].endswith('Use the user context.')
    assert provider_request['messages'][1] == {'role': 'user', 'content': 'Hello.'}


def test_chat_agent_personality_preserves_array_system_text():
    config = gateway_config()
    request = {
        'model': CHAT_AGENT_LANE_ID,
        'messages': [
            {'role': 'system', 'content': [{'type': 'text', 'text': 'Use the user context.'}]},
            {'role': 'user', 'content': 'Hello.'},
        ],
    }
    resolved = resolve_chat_completion_route(config, request)

    provider_request = provider_request_for(resolved, resolved.active_route.primary)

    system_message = provider_request['messages'][0]
    assert system_message['role'] == 'system'
    assert system_message['content'][0]['type'] == 'text'
    assert system_message['content'][0]['text'].startswith('You are Omi, a warm and perceptive personal assistant.')
    assert system_message['content'][1:] == [{'type': 'text', 'text': 'Use the user context.'}]


def test_chat_agent_tools_force_reasoning_effort_none_for_luna_chat_completions():
    """Luna chat completions force reasoning_effort=none when function tools are present."""
    config = gateway_config()
    # Mutate the serving route the way a bad override would: medium effort + tools.
    route = config.route_artifacts['route.chat_agent.model_config.001']
    config.route_artifacts['route.chat_agent.model_config.001'] = route.model_copy(
        update={'provider_options': {**dict(route.provider_options), 'reasoning_effort': 'medium', 'temperature': 0.7}}
    )
    request = {
        'model': CHAT_AGENT_LANE_ID,
        'messages': [
            {'role': 'system', 'content': 'Use tools when needed.'},
            {'role': 'user', 'content': 'What did I say about coffee?'},
        ],
        'tools': [
            {
                'type': 'function',
                'function': {
                    'name': 'get_memories_tool',
                    'description': 'Get memories',
                    'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}}},
                },
            }
        ],
        'tool_choice': 'auto',
    }
    resolved = resolve_chat_completion_route(config, request)

    provider_request = provider_request_for(resolved, resolved.active_route.primary)

    assert provider_request['model'] == LUNA_MODEL
    assert provider_request['tools']
    assert provider_request.get('reasoning_effort') == 'none'
    assert 'temperature' not in provider_request


def test_chat_agent_default_route_reasoning_effort_is_none():
    config = gateway_config()
    request = {
        'model': CHAT_AGENT_LANE_ID,
        'messages': [{'role': 'user', 'content': 'Hello.'}],
        'tools': [
            {
                'type': 'function',
                'function': {
                    'name': 'get_memories_tool',
                    'description': 'Get memories',
                    'parameters': {'type': 'object', 'properties': {}},
                },
            }
        ],
    }
    resolved = resolve_chat_completion_route(config, request)
    provider_request = provider_request_for(resolved, resolved.active_route.primary)
    assert provider_request.get('reasoning_effort') == 'none'


def test_gpt56_tools_strip_bool_temperature():
    """True==1 must not bypass the temperature sanitize (OpenAI rejects non-default)."""
    config = gateway_config()
    route = config.route_artifacts['route.chat_agent.model_config.001']
    config.route_artifacts['route.chat_agent.model_config.001'] = route.model_copy(
        update={'provider_options': {**dict(route.provider_options), 'temperature': True}}
    )
    request = {
        'model': CHAT_AGENT_LANE_ID,
        'messages': [{'role': 'user', 'content': 'hi'}],
        'tools': [
            {
                'type': 'function',
                'function': {
                    'name': 'get_memories_tool',
                    'description': 'Get memories',
                    'parameters': {'type': 'object', 'properties': {}},
                },
            }
        ],
    }
    resolved = resolve_chat_completion_route(config, request)
    provider_request = provider_request_for(resolved, resolved.active_route.primary)
    assert 'temperature' not in provider_request


@pytest.mark.asyncio
async def test_executor_uses_lkg_route_provider_options_when_active_is_shadow():
    active_route = active_route_with_fallbacks([]).model_copy(
        update={
            'provider_options': {'temperature': 0.9},
            'rollout': RolloutPolicy(stage=RolloutStage.SHADOW, percent=0),
        }
    )
    # Use a non-gpt-5.6 LKG primary so temperature is a meaningful provider option
    # (gpt-5.6* only accepts the default temperature and strips other values).
    lkg_base = gateway_config().route_artifacts[LKG_ROUTE]
    lkg_route = lkg_base.model_copy(
        update={
            'primary': ProviderRef(provider='openai', model='gpt-4.1-mini'),
            'provider_options': {'temperature': 0.1},
        }
    )
    config = config_with_routes(active_route, lkg_route)
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider([fake_success_response(resolved.last_known_good_route.primary)])

    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert provider.calls[0].request['temperature'] == 0.1


@pytest.mark.asyncio
async def test_executor_maps_gemini_thinking_budget_before_provider_call():
    active_route = active_route_with_fallbacks([]).model_copy(update={'provider_options': {'thinking_budget': 0}})
    config = config_with_active_route(active_route)
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])

    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert provider.calls[0].request['reasoning_effort'] == 'none'
    assert 'thinking_budget' not in provider.calls[0].request


@pytest.mark.asyncio
async def test_executor_retries_provider_up_to_max_attempts_before_fallback():
    fallback_ref = ProviderRef(provider='openai', model='gpt-4o-mini')
    config = config_with_active_route(active_route_with_fallbacks([fallback_ref]))
    # Override retry to 3 attempts on the active route
    active_route = config.route_artifacts[ACTIVE_ROUTE].model_copy(
        update={'retry': type(config.route_artifacts[ACTIVE_ROUTE].retry)(max_attempts=3)}
    )
    config = config_with_active_route(active_route.model_copy(update={'fallbacks': [fallback_ref]}))
    resolved = resolve_chat_completion_route(config, valid_request())
    # 3 transient failures then fallback succeeds
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            fake_success_response(fallback_ref, content='{"answer":"fallback"}'),
        ]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    # Primary tried 3 times (max_attempts), then fallback once
    assert [call.model for call in provider.calls] == [LUNA_MODEL, LUNA_MODEL, LUNA_MODEL, 'gpt-4o-mini']
    assert result.response['choices'][0]['message']['content'] == '{"answer":"fallback"}'


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_executor_retries_with_only_the_remaining_request_deadline(monkeypatch):
    active_route = active_route_with_fallbacks([])
    active_route = active_route.model_copy(
        update={
            'retry': type(active_route.retry)(max_attempts=2),
            'timeouts': active_route.timeouts.model_copy(update={'request_ms': 100}),
        }
    )
    resolved = resolve_chat_completion_route(config_with_active_route(active_route), valid_request())
    clock = iter([0.0, 0.0, 0.075])
    monkeypatch.setattr(executor, 'monotonic', lambda: next(clock), raising=False)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            fake_success_response(active_route.primary),
        ]
    )

    await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))

    assert [call.timeout_ms for call in provider.calls] == [100, 25]


@pytest.mark.asyncio
async def test_executor_attempt_trace_retains_each_retry_and_fallback() -> None:
    fallback_ref = ProviderRef(provider='openai', model='gpt-4o-mini')
    route = active_route_with_fallbacks([fallback_ref])
    route = route.model_copy(update={'retry': type(route.retry)(max_attempts=2)})
    resolved = resolve_chat_completion_route(config_with_active_route(route), valid_request())
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            fake_success_response(fallback_ref),
        ]
    )
    trace = AttemptTrace()

    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), attempt_trace=trace
    )

    assert [attempt.outcome for attempt in trace.attempts] == ['error', 'error', 'success']
    assert [attempt.retry_ordinal for attempt in trace.attempts] == [1, 2, 1]
    assert trace.attempts[-1].configured_model == 'gpt-4o-mini'
    assert trace.attempts[-1].fallback_reason == FailureClass.TIMEOUT_BEFORE_OUTPUT.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'failure_class,error_type',
    [
        (FailureClass.INVALID_CONFIG, GatewayInvalidRouteConfigError),
        (FailureClass.CAPABILITY_MISMATCH, GatewayCapabilityMismatchError),
        (FailureClass.PROVIDER_INVALID_REQUEST, GatewayProviderRequestRejectedError),
        (FailureClass.PROVIDER_402_OMI_PAID, GatewayProviderFailureError),
        (FailureClass.BYOK_AUTH, GatewayCredentialFailureError),
        (FailureClass.BYOK_QUOTA, GatewayCredentialFailureError),
        (FailureClass.BYOK_RATE_LIMIT, GatewayCredentialFailureError),
    ],
)
async def test_executor_does_not_retry_terminal_provider_failures(failure_class, error_type):
    config = config_with_active_route(
        active_route_with_fallbacks([]).model_copy(
            update={'retry': type(gateway_config().route_artifacts[ACTIVE_ROUTE].retry)(max_attempts=3)}
        )
    )
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider([ProviderFailure(failure_class)])

    with pytest.raises(error_type):
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
        )

    assert len(provider.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'failure_class',
    [
        FailureClass.TIMEOUT_BEFORE_OUTPUT,
        FailureClass.PROVIDER_429_OMI_PAID,
        FailureClass.PROVIDER_5XX_OMI_PAID,
    ],
)
async def test_executor_uses_active_route_fallback_for_policy_allowed_failures(failure_class):
    fallback_ref = ProviderRef(provider='openai', model='gpt-4o-mini')
    config = config_with_active_route(active_route_with_fallbacks([fallback_ref]))
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(failure_class, safe_message='raw provider detail should not leak'),
            fake_success_response(fallback_ref, content='{"answer":"fallback"}'),
        ]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.response['model'] == LANE_ID
    assert result.response['choices'][0]['message']['content'] == '{"answer":"fallback"}'
    assert result.selected_route_artifact_id == ACTIVE_ROUTE
    assert result.selected_model == 'gpt-4o-mini'
    assert result.fallback_used
    assert result.fallback_reason == failure_class
    assert result.fallback_from_route_artifact_id == ACTIVE_ROUTE
    assert result.fallback_to_route_artifact_id == ACTIVE_ROUTE
    assert not result.used_lkg
    assert result.route_serving_class == RouteServingClass.ACTUAL_FALLBACK
    assert [call.model for call in provider.calls] == [LUNA_MODEL, 'gpt-4o-mini']


@pytest.mark.asyncio
async def test_executor_identical_provider_model_retry_is_not_actual_fallback():
    """A within-route fallback to the same provider+model is a retry, not a
    distinct provider/route failover, and must not be classified as
    ACTUAL_FALLBACK — per the PR behavioral contract that actual fallback
    requires a *subsequent provider/route* success."""
    identical_ref = ProviderRef(provider='openai', model=LUNA_MODEL)
    config = config_with_active_route(active_route_with_fallbacks([identical_ref]))
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            fake_success_response(identical_ref, content='{"answer":"retry"}'),
        ]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.selected_model == LUNA_MODEL
    assert not result.fallback_used
    assert result.fallback_reason is None
    assert result.fallback_from_route_artifact_id is None
    assert result.fallback_to_route_artifact_id is None
    assert result.route_serving_class == RouteServingClass.ACTIVE
    assert [call.model for call in provider.calls] == [LUNA_MODEL, LUNA_MODEL]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'failure_class,error_type',
    [
        (FailureClass.INVALID_CONFIG, GatewayInvalidRouteConfigError),
        (FailureClass.CAPABILITY_MISMATCH, GatewayCapabilityMismatchError),
        (FailureClass.PROVIDER_INVALID_REQUEST, GatewayProviderRequestRejectedError),
        (FailureClass.BYOK_AUTH, GatewayCredentialFailureError),
        (FailureClass.BYOK_QUOTA, GatewayCredentialFailureError),
        (FailureClass.BYOK_RATE_LIMIT, GatewayCredentialFailureError),
        (FailureClass.MISSING_BYOK_KEY, GatewayCredentialFailureError),
    ],
)
async def test_executor_does_not_fallback_for_non_eligible_failures(failure_class, error_type):
    fallback_ref = ProviderRef(provider='openai', model='gpt-4o-mini')
    config = config_with_active_route(active_route_with_fallbacks([fallback_ref]))
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider([ProviderFailure(failure_class)])

    with pytest.raises(error_type) as exc_info:
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
        )

    assert exc_info.value.failure_class == failure_class
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_executor_uses_lkg_only_when_active_route_policy_allows():
    config = config_with_active_route(active_route_with_fallbacks([]))
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            fake_success_response(resolved.last_known_good_route.primary, content='{"answer":"lkg"}'),
        ]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.response['model'] == LANE_ID
    assert result.selected_route_artifact_id == LKG_ROUTE
    assert result.selected_model == LUNA_MODEL
    assert result.fallback_used
    assert result.fallback_reason == FailureClass.TIMEOUT_BEFORE_OUTPUT
    assert result.fallback_from_route_artifact_id == ACTIVE_ROUTE
    assert result.fallback_to_route_artifact_id == LKG_ROUTE
    assert result.used_lkg
    assert result.route_serving_class == RouteServingClass.ACTUAL_FALLBACK
    assert [call.model for call in provider.calls] == [LUNA_MODEL, LUNA_MODEL]


@pytest.mark.asyncio
async def test_executor_does_not_use_lkg_when_active_route_policy_rejects_failure():
    active_route = active_route_with_fallbacks([])
    config = config_with_active_route(
        active_route.model_copy(
            update={
                'fallback_policy': active_route.fallback_policy.model_copy(
                    update={'fallback_on': [FailureClass.PROVIDER_429_OMI_PAID]}
                )
            }
        )
    )
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider([ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT)])

    with pytest.raises(GatewayProviderFailureError) as exc_info:
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
        )

    assert exc_info.value.failure_class == FailureClass.TIMEOUT_BEFORE_OUTPUT
    assert len(provider.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('suffix,limit', [('live-title', 32), ('early-name', 80)])
async def test_live_title_lane_does_not_retry_after_provider_timeout(monkeypatch, suffix, limit):
    request = {
        'model': 'omi:auto:conversation-v3-' + suffix,
        'messages': [{'role': 'user', 'content': 'Discuss the release schedule.'}],
        'max_completion_tokens': limit,
    }
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, request['model'])
    resolved = resolve_chat_completion_route(gateway_config(), request)
    provider = FakeChatCompletionProvider([ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT)])

    with pytest.raises(GatewayProviderFailureError) as exc_info:
        await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))

    assert exc_info.value.failure_class == FailureClass.TIMEOUT_BEFORE_OUTPUT
    assert len(provider.calls) == 1
    assert provider.calls[0].request['max_completion_tokens'] == limit


@pytest.mark.asyncio
async def test_executor_remains_error_when_active_and_lkg_routes_both_fail():
    config = config_with_active_route(active_route_with_fallbacks([]))
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT),
            ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID),
        ]
    )

    with pytest.raises(GatewayProviderFailureError) as exc_info:
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
        )

    assert exc_info.value.failure_class == FailureClass.PROVIDER_5XX_OMI_PAID
    assert [call.model for call in provider.calls] == [LUNA_MODEL, LUNA_MODEL]


@pytest.mark.asyncio
async def test_unsupported_omi_paid_provider_is_visible_and_does_not_fallback():
    active_route = active_route_with_fallbacks([ProviderRef(provider='openai', model='gpt-4o-mini')]).model_copy(
        update={'primary': ProviderRef(provider='missing-provider', model='missing-model')}
    )
    config = config_with_active_route(active_route)
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider()

    with pytest.raises(GatewayInvalidRouteConfigError) as exc_info:
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
        )

    assert exc_info.value.failure_class == FailureClass.INVALID_CONFIG
    assert provider.calls == []


@pytest.mark.asyncio
async def test_byok_missing_key_and_unsupported_provider_fail_without_fallback_or_lkg():
    active_route = active_route_with_fallbacks([ProviderRef(provider='openai', model='gpt-4o-mini')]).model_copy(
        update={
            'credential_policy': byok_policy(),
            'primary': ProviderRef(provider='anthropic', model='claude-test'),
        }
    )
    lkg_route = gateway_config().route_artifacts[LKG_ROUTE].model_copy(update={'credential_policy': byok_policy()})
    config = config_with_routes(active_route, lkg_route)
    resolved = resolve_chat_completion_route(config, valid_request())

    with pytest.raises(GatewayCredentialFailureError) as exc_info:
        await execute_chat_completion(
            resolved,
            build_byok_credential_context(ServiceCaller(name='backend'), {'openai': ''}),
            ProviderRegistry({'openai': FakeChatCompletionProvider()}),
        )

    assert exc_info.value.failure_class == FailureClass.BYOK_UNSUPPORTED_PROVIDER

    supported_active = active_route.model_copy(update={'primary': ProviderRef(provider='openai', model='gpt-4.1-mini')})
    resolved = resolve_chat_completion_route(config_with_routes(supported_active, lkg_route), valid_request())
    with pytest.raises(GatewayCredentialFailureError) as missing_key_info:
        await execute_chat_completion(
            resolved,
            build_byok_credential_context(ServiceCaller(name='backend'), {'openai': ''}),
            ProviderRegistry({'openai': FakeChatCompletionProvider()}),
        )

    assert missing_key_info.value.failure_class == FailureClass.MISSING_BYOK_KEY


@pytest.mark.asyncio
async def test_raw_byok_key_is_not_in_provider_error_repr_or_dump():
    raw_key = 'sk-test-secret-should-not-appear'
    active_route = active_route_with_fallbacks([]).model_copy(update={'credential_policy': byok_policy()})
    lkg_route = gateway_config().route_artifacts[LKG_ROUTE].model_copy(update={'credential_policy': byok_policy()})
    config = config_with_routes(active_route, lkg_route)
    resolved = resolve_chat_completion_route(config, valid_request())
    provider = FakeChatCompletionProvider(
        [ProviderFailure(FailureClass.BYOK_AUTH, safe_message=f'provider rejected {raw_key}')]
    )

    with pytest.raises(GatewayCredentialFailureError) as exc_info:
        await execute_chat_completion(
            resolved,
            build_byok_credential_context(ServiceCaller(name='backend'), {'openai': raw_key}),
            ProviderRegistry({'openai': provider}),
        )

    assert raw_key not in repr(exc_info.value)
    assert raw_key not in str(exc_info.value.to_error_dict())
    assert raw_key not in str(provider.calls[0].request)


@pytest.mark.asyncio
async def test_shadow_active_route_serves_lkg_not_active():
    """When the active route is in shadow rollout (percent 0), traffic should
    be served by the last-known-good route, not the shadow candidate."""
    # Keep the checked-in shadow rollout on the active route
    shadow_route = active_route_with_fallbacks([]).model_copy(
        update={'rollout': RolloutPolicy(stage=RolloutStage.SHADOW, percent=0)}
    )
    config = config_with_active_route(shadow_route)
    resolved = resolve_chat_completion_route(config, valid_request())

    # Provider should be called with the gateway LKG model (gpt-x-luna).
    # The gateway route is intentionally independent from legacy chat extraction.
    provider = FakeChatCompletionProvider(
        [fake_success_response(resolved.last_known_good_route.primary, content='{"answer":"lkg"}')]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.selected_route_artifact_id == LKG_ROUTE
    assert result.selected_model == LUNA_MODEL
    assert result.used_lkg
    assert not result.fallback_used
    assert result.fallback_reason is None
    assert result.fallback_from_route_artifact_id is None
    assert result.fallback_to_route_artifact_id is None
    assert result.route_serving_class == RouteServingClass.LKG
    assert provider.calls[0].request['model'] == LUNA_MODEL
    assert selected_serving_route_artifact_id(resolved) == LKG_ROUTE


@pytest.mark.asyncio
async def test_disabled_active_route_serves_lkg_not_active():
    """When the active route is disabled rollout, traffic should fall back to
    the last-known-good route."""
    disabled_route = active_route_with_fallbacks([]).model_copy(
        update={'rollout': RolloutPolicy(stage=RolloutStage.DISABLED, percent=0)}
    )
    config = config_with_active_route(disabled_route)
    resolved = resolve_chat_completion_route(config, valid_request())

    provider = FakeChatCompletionProvider(
        [fake_success_response(resolved.last_known_good_route.primary, content='{"answer":"lkg"}')]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.selected_route_artifact_id == LKG_ROUTE
    assert result.selected_model == LUNA_MODEL
    assert result.used_lkg


@pytest.mark.asyncio
async def test_canary_active_route_with_percent_zero_serves_lkg():
    """A canary route with percent 0 should not serve live traffic."""
    canary_route = active_route_with_fallbacks([]).model_copy(
        update={'rollout': RolloutPolicy(stage=RolloutStage.CANARY, percent=0)}
    )
    config = config_with_active_route(canary_route)
    resolved = resolve_chat_completion_route(config, valid_request())

    provider = FakeChatCompletionProvider(
        [fake_success_response(resolved.last_known_good_route.primary, content='{"answer":"lkg"}')]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.selected_route_artifact_id == LKG_ROUTE
    assert result.used_lkg


@pytest.mark.asyncio
async def test_canary_route_enforces_partial_rollout_percentage():
    """A canary route at <100% should send stable in-bucket requests active and the rest to LKG."""
    from llm_gateway.gateway.executor import _is_route_eligible_to_serve

    canary_route = active_route_with_fallbacks([]).model_copy(
        update={'rollout': RolloutPolicy(stage=RolloutStage.CANARY, percent=30)}
    )
    config = config_with_active_route(canary_route)

    active_messages = ('msg 1', 'msg 3', 'msg 5')
    lkg_messages = ('msg 0', 'msg 2', 'msg 4')

    for content in active_messages:
        resolved = resolve_chat_completion_route(config, valid_request(messages=[{'role': 'user', 'content': content}]))
        assert _is_route_eligible_to_serve(resolved.active_route, resolved.validated_request)

    for content in lkg_messages:
        resolved = resolve_chat_completion_route(config, valid_request(messages=[{'role': 'user', 'content': content}]))
        if _is_route_eligible_to_serve(resolved.active_route, resolved.validated_request):
            pytest.fail(f'{content!r} unexpectedly entered the 30% canary bucket')


@pytest.mark.asyncio
async def test_canary_sampling_is_deterministic_for_same_request():
    """The same request should consistently get the same canary decision."""
    from llm_gateway.gateway.executor import _is_route_eligible_to_serve

    canary_route = active_route_with_fallbacks([]).model_copy(
        update={'rollout': RolloutPolicy(stage=RolloutStage.CANARY, percent=50)}
    )
    config = config_with_active_route(canary_route)

    resolved = resolve_chat_completion_route(config, valid_request())
    decision1 = _is_route_eligible_to_serve(resolved.active_route, resolved.validated_request)
    decision2 = _is_route_eligible_to_serve(resolved.active_route, resolved.validated_request)

    assert decision1 == decision2


@pytest.mark.asyncio
async def test_canary_route_at_100_percent_serves_active():
    """A canary route at 100% should serve all traffic from the active route."""
    canary_route = active_route_with_fallbacks([]).model_copy(
        update={'rollout': RolloutPolicy(stage=RolloutStage.CANARY, percent=100)}
    )
    config = config_with_active_route(canary_route)
    resolved = resolve_chat_completion_route(config, valid_request())

    provider = FakeChatCompletionProvider(
        [fake_success_response(resolved.active_route.primary, content='{"answer":"active"}')]
    )

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
    )

    assert result.selected_route_artifact_id == ACTIVE_ROUTE
    assert not result.used_lkg
    assert not result.fallback_used
    assert result.route_serving_class == RouteServingClass.CANARY


def test_provider_429_backoff_grows_exponentially_and_caps():
    delays = [
        provider_429_backoff_seconds(
            attempt=attempt,
            retry_after_seconds=None,
            remaining_budget_seconds=1_000,
            random_uniform=lambda _low, _high: 0.0,
        )
        for attempt in range(1, 8)
    ]

    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]


def test_provider_429_backoff_jitter_stays_inside_half_base():
    base = executor.PROVIDER_429_BACKOFF_BASE_SECONDS
    high = provider_429_backoff_seconds(
        attempt=2,
        retry_after_seconds=None,
        remaining_budget_seconds=1_000,
        random_uniform=lambda _low, high: high,
    )
    low = provider_429_backoff_seconds(
        attempt=2,
        retry_after_seconds=None,
        remaining_budget_seconds=1_000,
        random_uniform=lambda low, _high: low,
    )

    assert low == base * 2
    assert high == base * 2 + base / 2
    for _ in range(40):
        delay = provider_429_backoff_seconds(
            attempt=1,
            retry_after_seconds=None,
            remaining_budget_seconds=1_000,
        )
        assert base <= delay <= base + base / 2


def test_provider_429_backoff_honors_retry_after_and_deadline():
    assert provider_429_backoff_seconds(attempt=1, retry_after_seconds=15, remaining_budget_seconds=100) == 15
    assert provider_429_backoff_seconds(attempt=1, retry_after_seconds=120, remaining_budget_seconds=100) == 60
    assert provider_429_backoff_seconds(attempt=1, retry_after_seconds=30, remaining_budget_seconds=3) == 3
    assert provider_429_backoff_seconds(attempt=1, retry_after_seconds=15, remaining_budget_seconds=0) == 0


class _FrozenClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _install_retry_clock(monkeypatch):
    clock = _FrozenClock()
    slept: list[float] = []

    async def sleeper(seconds: float) -> None:
        slept.append(seconds)
        clock.t += seconds

    monkeypatch.setattr(executor, 'monotonic', clock)
    monkeypatch.setattr(executor, 'sleep_for_provider_retry', sleeper)
    return slept


def _route_with_attempts(max_attempts: int, request_ms: int = 120_000):
    route = active_route_with_fallbacks([]).model_copy(
        update={
            'retry': type(active_route_with_fallbacks([]).retry)(max_attempts=max_attempts),
            'timeouts': active_route_with_fallbacks([]).timeouts.model_copy(update={'request_ms': request_ms}),
        }
    )
    return resolve_chat_completion_route(config_with_active_route(route), valid_request())


@pytest.mark.asyncio
async def test_executor_429_retry_honors_retry_after_and_stays_accounted(monkeypatch):
    resolved = _route_with_attempts(2)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=7),
            fake_success_response(resolved.active_route.primary, content='{"answer":"retried"}'),
        ]
    )
    trace = AttemptTrace()
    slept = _install_retry_clock(monkeypatch)

    result = await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        attempt_trace=trace,
    )

    assert slept == [7]
    assert [attempt.outcome for attempt in trace.attempts] == ['error', 'success']
    assert [attempt.retry_ordinal for attempt in trace.attempts] == [1, 2]
    assert [attempt.configured_model for attempt in trace.attempts] == [LUNA_MODEL, LUNA_MODEL]
    assert trace.attempts[0].error_class == FailureClass.PROVIDER_429_OMI_PAID.value
    assert not result.fallback_used
    assert result.fallback_reason is None
    assert result.response['choices'][0]['message']['content'] == '{"answer":"retried"}'


@pytest.mark.asyncio
async def test_executor_429_backoff_uses_exponential_delay_inside_deadline(monkeypatch):
    resolved = _route_with_attempts(3, request_ms=3_000)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID),
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID),
            fake_success_response(resolved.active_route.primary),
        ]
    )
    monkeypatch.setattr(executor.random, 'uniform', lambda _low, _high: 0.0)
    slept = _install_retry_clock(monkeypatch)

    with pytest.raises(GatewayProviderFailureError, match='deadline exhausted'):
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
            attempt_trace=AttemptTrace(),
        )

    # First sleep is base*2**0 = 2s. The 3s route budget then caps the next pause,
    # and the following attempt finds the deadline already spent.
    assert slept == [2.0, 1.0]
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_executor_non_429_retries_do_not_sleep(monkeypatch):
    resolved = _route_with_attempts(2)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID),
            fake_success_response(resolved.active_route.primary),
        ]
    )
    slept = _install_retry_clock(monkeypatch)

    await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))

    assert slept == []
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_embedding_429_retry_sleeps_and_stays_on_the_same_provider(monkeypatch):
    config = gateway_config()
    resolved = resolve_embedding_route(config, {'model': 'omi:auto:openai-embeddings', 'input': 'hello'})
    route = resolved.route.model_copy(update={'retry': type(resolved.route.retry)(max_attempts=2)})
    resolved = replace(resolved, route=route)
    calls: list[str] = []

    class _EmbeddingProvider:
        async def create_embedding(self, request, *, provider_ref, credentials, timeout_ms):
            del request, credentials, timeout_ms
            calls.append(provider_ref.model)
            if len(calls) == 1:
                raise ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=4)
            return ProviderResponse(
                response={
                    'object': 'list',
                    'data': [{'object': 'embedding', 'embedding': [0.25], 'index': 0}],
                    'model': provider_ref.model,
                    'usage': {'prompt_tokens': 1, 'total_tokens': 1},
                },
                accounting=ProviderResponseMetadata(),
            )

    trace = AttemptTrace()
    slept = _install_retry_clock(monkeypatch)
    result = await execute_embedding(
        resolved,
        omi_credentials(),
        ProviderRegistry({resolved.route.primary.provider: _EmbeddingProvider()}),
        attempt_trace=trace,
    )

    assert slept == [4]
    assert calls == [resolved.route.primary.model, resolved.route.primary.model]
    assert [attempt.retry_ordinal for attempt in trace.attempts] == [1, 2]
    assert [attempt.outcome for attempt in trace.attempts] == ['error', 'success']
    assert result['data'][0]['embedding'] == [0.25]


def test_flex_first_default_lanes_and_kill_switch(monkeypatch):
    monkeypatch.delenv(executor.FLEX_FIRST_LANES_ENV_VAR, raising=False)
    # The v3 summary lanes are Standard-only: Flex served about 5% of conversation-v3-summary in prod.
    assert executor.flex_first_lanes() == {
        'omi:auto:conv-structure',
        'omi:auto:memory-l1',
        'omi:auto:conversation-v3-outline',
        'omi:auto:conv-action-items',
        'omi:auto:conv-app-result',
    }
    for off in ('off', '', 'none', 'false', '0'):
        monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, off)
        assert executor.flex_first_lanes() == frozenset()
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, f' {LANE_ID} , omi:auto:goals ')
    assert executor.flex_first_lanes() == {LANE_ID, 'omi:auto:goals'}


def test_flex_first_timeout_leaves_standard_above_its_p99_inside_the_60s_caller(monkeypatch):
    monkeypatch.delenv(executor.FLEX_FIRST_TIMEOUT_MS_ENV_VAR, raising=False)
    # 7d Standard p99 (2026-11-01): conv-structure 35.9s, memory-l1 18.8s; callers time out at 60s.
    caller_ms = 60_000
    for lane_id, standard_p99_ms in (('omi:auto:conv-structure', 35_900), ('omi:auto:memory-l1', 18_800)):
        assert caller_ms - executor.flex_first_timeout_ms(lane_id, 120_000) > standard_p99_ms + 5_000
    assert executor.flex_first_timeout_ms('omi:auto:conv-structure', 120_000) == 15_000
    assert executor.flex_first_timeout_ms('omi:auto:memory-l1', 120_000) == 18_000
    assert executor.flex_first_timeout_ms(LANE_ID, 120_000) == executor.DEFAULT_FLEX_FIRST_TIMEOUT_MS
    assert executor.flex_first_timeout_ms('omi:auto:conv-structure', 20_000) == 10_000
    monkeypatch.setenv(executor.FLEX_FIRST_TIMEOUT_MS_ENV_VAR, '5000')
    assert executor.flex_first_timeout_ms('omi:auto:conv-structure', 120_000) == 5_000
    monkeypatch.setenv(executor.FLEX_FIRST_TIMEOUT_MS_ENV_VAR, 'junk')
    assert executor.flex_first_timeout_ms('omi:auto:conv-structure', 120_000) == 15_000


@pytest.mark.asyncio
async def test_flex_first_success_sends_flex_once(monkeypatch):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(1)
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    trace = AttemptTrace()
    _install_retry_clock(monkeypatch)

    result = await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), attempt_trace=trace
    )

    assert len(provider.calls) == 1
    assert provider.calls[0].request['service_tier'] == 'flex'
    assert provider.calls[0].timeout_ms == executor.DEFAULT_FLEX_FIRST_TIMEOUT_MS
    assert [attempt.retry_ordinal for attempt in trace.attempts] == [1]
    assert not result.fallback_used


# A 429 without a confirmed upstream status, or a 5xx, may have been billed. A scoped timeout spends the
# Standard reserve instead (test_keyed_notes_flex_falls_back_to_one_standard_attempt).
@pytest.mark.parametrize(
    ('failure_class', 'background_budget'),
    [
        (None, None),
        (None, 80_000),
        (FailureClass.TIMEOUT_BEFORE_OUTPUT, None),
        (FailureClass.PROVIDER_429_OMI_PAID, None),
        (FailureClass.PROVIDER_429_OMI_PAID, 80_000),
        (FailureClass.PROVIDER_5XX_OMI_PAID, None),
        (FailureClass.PROVIDER_5XX_OMI_PAID, 80_000),
    ],
)
@pytest.mark.asyncio
async def test_keyed_notes_dispatch_once_unless_flex_is_rejected_or_times_out(
    monkeypatch, failure_class, background_budget
):
    lane = 'omi:auto:conv-structure'
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, lane)
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on' if background_budget else 'off')
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    outcome = ProviderFailure(failure_class) if failure_class else fake_success_response(resolved.active_route.primary)
    provider = FakeChatCompletionProvider([outcome])
    trace = AttemptTrace(keyed=True)

    async def execute():
        return await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
            attempt_trace=trace,
            single_dispatch_flex=True,
            background_flex_budget_ms=background_budget,
        )

    if failure_class:
        with pytest.raises(GatewayError):
            await execute()
    else:
        await execute()

    assert len(provider.calls) == len(trace.attempts) == 1
    assert provider.calls[0].request.get('service_tier') == ('flex' if background_budget else None)


@pytest.mark.parametrize(
    'failure_class',
    [
        FailureClass.PROVIDER_429_OMI_PAID,
        FailureClass.PROVIDER_5XX_OMI_PAID,
        FailureClass.PROVIDER_INVALID_REQUEST,
    ],
)
@pytest.mark.asyncio
async def test_flex_first_failure_falls_back_to_standard_without_backoff(monkeypatch, failure_class):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(1)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(failure_class, retry_after_seconds=30),
            fake_success_response(resolved.active_route.primary, content='{"answer":"standard"}'),
        ]
    )
    trace = AttemptTrace()
    slept = _install_retry_clock(monkeypatch)

    result = await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), attempt_trace=trace
    )

    assert slept == []
    assert len(provider.calls) == 2
    assert provider.calls[0].request['service_tier'] == 'flex'
    assert 'service_tier' not in provider.calls[1].request
    # Standard keeps the whole remaining route budget, not the Flex cap.
    assert provider.calls[1].timeout_ms == 120_000
    assert [attempt.retry_ordinal for attempt in trace.attempts] == [1, 2]
    assert [attempt.outcome for attempt in trace.attempts] == ['error', 'success']
    assert result.response['choices'][0]['message']['content'] == '{"answer":"standard"}'


@pytest.mark.parametrize(
    ('lane_id', 'failure_class', 'reason'),
    [
        ('omi:auto:conv-structure', FailureClass.PROVIDER_429_OMI_PAID, 'http_429'),
        ('omi:auto:conv-structure', FailureClass.TIMEOUT_BEFORE_OUTPUT, 'timeout'),
        (LANE_ID, FailureClass.PROVIDER_429_OMI_PAID, None),
    ],
)
@pytest.mark.asyncio
async def test_flex_fallback_reason_counts_reconcile_for_conv_structure(monkeypatch, lane_id, failure_class, reason):
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, lane_id)
    if lane_id == LANE_ID:
        resolved = _route_with_attempts(1)
    else:
        request = valid_request(model=lane_id)
        request.pop('response_format')
        resolved = resolve_chat_completion_route(gateway_config(), request)
    fallback_labels = {'lane_id': lane_id, 'outcome': 'fallback_standard'}
    previous_total = REGISTRY.get_sample_value('llm_gateway_flex_first_total', fallback_labels) or 0
    reason_metric = 'llm_gateway_conv_structure_flex_fallback_reason_total'
    previous_reason_family_total = REGISTRY.get_sample_value('omi_reason_total', {'family': 'fallback'})
    previous_counts = {
        bucket: REGISTRY.get_sample_value(reason_metric, {'reason': bucket})
        for bucket in ('timeout', 'http_429', 'other')
    }
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(
                failure_class, upstream_http_status=429 if reason == 'http_429' else None, retry_after_seconds=90
            ),
            fake_success_response(resolved.active_route.primary),
        ]
    )
    _install_retry_clock(monkeypatch)

    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        background_flex_budget_ms=57_000 if reason else None,
    )

    assert REGISTRY.get_sample_value('llm_gateway_flex_first_total', fallback_labels) == previous_total + 1
    for bucket, previous in previous_counts.items():
        assert REGISTRY.get_sample_value(reason_metric, {'reason': bucket}) == previous + (bucket == reason)
    assert REGISTRY.get_sample_value(reason_metric, {'reason': 'unknown'}) is None
    assert REGISTRY.get_sample_value('omi_reason_total', {'family': 'fallback'}) == previous_reason_family_total


@pytest.mark.asyncio
async def test_flex_first_keeps_every_configured_standard_attempt(monkeypatch):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(2)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID),
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=3),
            fake_success_response(resolved.active_route.primary),
        ]
    )
    slept = _install_retry_clock(monkeypatch)

    await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))

    # Flex 429: no pause. Standard attempt 1 of 2 429s: the normal Retry-After pause.
    assert slept == [3]
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None, None]


@pytest.mark.asyncio
async def test_flex_first_standard_failure_still_surfaces(monkeypatch):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(1)
    provider = FakeChatCompletionProvider(
        [ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID), ProviderFailure(FailureClass.PROVIDER_INVALID_REQUEST)]
    )
    _install_retry_clock(monkeypatch)

    # The Standard error is what the caller sees (not the Flex 429), with no LKG fallback.
    with pytest.raises(GatewayProviderRequestRejectedError):
        await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_flex_first_not_repeated_on_lkg_fallback(monkeypatch):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(1)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID),
            ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID),
            fake_success_response(resolved.active_route.primary, content='{"answer":"lkg"}'),
        ]
    )
    _install_retry_clock(monkeypatch)

    result = await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))

    assert result.used_lkg
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None, None]


@pytest.mark.asyncio
async def test_flex_first_skipped_when_off_or_lane_not_listed(monkeypatch):
    resolved = _route_with_attempts(1)
    for value in ('off', 'omi:auto:conv-structure'):
        monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, value)
        provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
        await execute_chat_completion(resolved, omi_credentials(), ProviderRegistry({'openai': provider}))
        assert len(provider.calls) == 1
        assert 'service_tier' not in provider.calls[0].request


@pytest.mark.asyncio
async def test_flex_first_skipped_for_byok_and_attempt_budgets(monkeypatch):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(1)
    route = resolved.active_route
    credentials = omi_credentials()
    assert executor._flex_first_applies(resolved, route, route.primary, credentials, None)
    assert not executor._flex_first_applies(resolved, route, route.primary, credentials, 1)
    byok = credentials.model_copy(update={'mode': CredentialMode.BYOK})
    assert not executor._flex_first_applies(resolved, route, route.primary, byok, None)
    other_provider = route.primary.model_copy(update={'provider': 'gemini'})
    assert not executor._flex_first_applies(resolved, route, other_provider, credentials, None)


@pytest.mark.parametrize(
    'extra',
    [
        {'tools': [{'type': 'function', 'function': {'name': 'lookup', 'parameters': {'type': 'object'}}}]},
        {'service_tier': 'flex'},
    ],
)
@pytest.mark.asyncio
async def test_flex_first_skipped_for_tool_turns_and_caller_service_tier(monkeypatch, extra):
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, LANE_ID)
    resolved = _route_with_attempts(1)
    request = resolved.validated_request
    resolved = replace(
        resolved, validated_request=replace(request, forwarded_params={**request.forwarded_params, **extra})
    )
    route = resolved.active_route
    assert not executor._flex_first_applies(resolved, route, route.primary, omi_credentials(), None)


def valid_request(**overrides):
    request = {
        'model': LANE_ID,
        'messages': [{'role': 'user', 'content': 'Return JSON.'}],
        'response_format': {
            'type': 'json_schema',
            'json_schema': {
                'name': 'test_schema',
                'schema': {
                    'type': 'object',
                    'properties': {'answer': {'type': 'string'}},
                    'required': ['answer'],
                    'additionalProperties': False,
                },
            },
        },
    }
    request.update(overrides)
    return request


def omi_credentials():
    return build_omi_managed_credential_context(ServiceCaller(name='backend'))


@cache
def gateway_config() -> GatewayConfig:
    """Load the immutable checked-in gateway config once per test module."""
    return load_gateway_config(prod_mode=True)


def active_route_with_fallbacks(fallbacks: list[ProviderRef]):
    active_route = gateway_config().route_artifacts[ACTIVE_ROUTE]
    return active_route.model_copy(update={'fallbacks': fallbacks, **_active_rollout_kwargs(active_route)})


def _active_rollout_kwargs(active_route):
    """Return model_copy update dict to promote a route to serving rollout."""
    return {'rollout': RolloutPolicy(stage=RolloutStage.ACTIVE, percent=100)}


def config_with_active_route(active_route):
    base = gateway_config()
    return config_with_routes(active_route, base.route_artifacts[LKG_ROUTE])


def config_with_routes(active_route, lkg_route):
    base = gateway_config()
    route_artifacts = dict(base.route_artifacts)
    route_artifacts[ACTIVE_ROUTE] = active_route
    route_artifacts[LKG_ROUTE] = lkg_route
    lanes = dict(base.lanes)
    lanes[LANE_ID] = lanes[LANE_ID].model_copy(update={'credential_policy': active_route.credential_policy})
    return GatewayConfig(
        lanes=lanes,
        route_artifacts=route_artifacts,
        feature_bundles=base.feature_bundles,
    )


def byok_policy():
    return gateway_config().lanes[LANE_ID].credential_policy.model_copy(update={'mode': CredentialMode.BYOK})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lane,budget,flex_ms',
    [
        ('conv-structure', 57_000, 17_000),
        ('memory-l1', 57_000, 33_000),
        ('conversation-v3-outline', 110_000, 65_000),
    ],
)
async def test_background_flex_retries_within_shared_budget(monkeypatch, lane, budget, flex_ms):
    monkeypatch.setenv(executor.OUTLINE_FLEX_SWITCH, 'on')
    lane = f'omi:auto:{lane}'
    request = {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    resolved = resolve_chat_completion_route(gateway_config(), request)
    reply = fake_success_response(resolved.active_route.primary)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=2, upstream_http_status=429),
            {**reply, 'service_tier': 'flex'},
        ]
    )
    slept = _install_retry_clock(monkeypatch)
    outcome = {'lane_id': lane, 'outcome': 'flex'}
    previous = REGISTRY.get_sample_value('llm_gateway_flex_first_total', outcome) or 0

    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
    )

    # Every confirmed Flex HTTP 429 counts against the <5% admission gate even when the Flex retry succeeds.
    assert (flex_admission.gate.attempts, flex_admission.gate.fallbacks) == (2, 1)
    assert slept == [2]
    assert [call.request['service_tier'] for call in provider.calls] == ['flex', 'flex']
    assert [call.timeout_ms for call in provider.calls] == pytest.approx([flex_ms, flex_ms - 2_000], abs=1)
    assert REGISTRY.get_sample_value('llm_gateway_flex_first_total', outcome) == previous + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('retry_after,expected_flex_calls', [(90, 1), (2, 2)])
async def test_background_flex_preserves_standard_reserve_after_rejections(
    monkeypatch, retry_after, expected_flex_calls
):
    monkeypatch.setenv(executor.OUTLINE_FLEX_SWITCH, 'on')
    lane = 'omi:auto:conversation-v3-outline'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    rejected = ProviderFailure(
        FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=retry_after, upstream_http_status=429
    )
    provider = FakeChatCompletionProvider(
        [rejected] * expected_flex_calls + [fake_success_response(resolved.active_route.primary)]
    )
    slept = _install_retry_clock(monkeypatch)
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=80_000
    )
    assert (flex_admission.gate.attempts, flex_admission.gate.fallbacks) == (expected_flex_calls, expected_flex_calls)
    assert slept == ([2] if expected_flex_calls == 2 else [])
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex'] * expected_flex_calls + [None]
    assert provider.calls[-1].timeout_ms >= 45_000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'preceding_429s,expected_tiers', [(0, ['flex']), (1, ['flex', 'flex']), (2, ['flex', 'flex'] + [None] * 7)]
)
async def test_outline_flex_timeout_is_terminal_but_standard_retains_failover(
    monkeypatch, preceding_429s, expected_tiers
):
    monkeypatch.setenv(executor.OUTLINE_FLEX_SWITCH, 'on')
    lane = 'omi:auto:conversation-v3-outline'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    active = resolved.active_route.model_copy(
        update={
            **_active_rollout_kwargs(resolved.active_route),
            'fallbacks': [ProviderRef(provider='openai', model='gpt-4o-mini')],
            'fallback_policy': resolved.active_route.fallback_policy.model_copy(
                update={'fallback_on': [FailureClass.TIMEOUT_BEFORE_OUTPUT], 'never_fallback_on': []}
            ),
            'retry': resolved.active_route.retry.model_copy(update={'max_attempts': 3}),
        }
    )
    lkg = resolved.last_known_good_route.model_copy(update={'route_artifact_id': 'route.synthetic.lkg'})
    resolved = replace(resolved, active_route=active, last_known_good_route=lkg)
    assert select_lkg_route_for_failure(resolved, FailureClass.TIMEOUT_BEFORE_OUTPUT) is lkg
    tiers = []

    async def openai(request):
        tiers.append(json.loads(request.content).get('service_tier'))
        if len(tiers) <= preceding_429s:
            return httpx.Response(429, headers={'Retry-After': '2'})
        raise httpx.ReadTimeout('synthetic read timeout', request=request)

    slept = _install_retry_clock(monkeypatch)
    trace = AttemptTrace()
    async with httpx.AsyncClient(transport=httpx.MockTransport(openai)) as client:
        provider = OpenAICompatibleChatCompletionProvider(http_client=client)
        with pytest.raises(GatewayProviderFailureError) as error:
            await execute_chat_completion(
                resolved,
                omi_credentials(),
                ProviderRegistry({'openai': provider}),
                attempt_trace=trace,
                background_flex_budget_ms=80_000,
            )

    assert error.value.failure_class == FailureClass.TIMEOUT_BEFORE_OUTPUT
    assert slept == ([2] if preceding_429s else [])
    assert tiers == expected_tiers
    assert trace.attempts[-1].usage_status == UsageStatus.INDETERMINATE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'budget,standard_ms',
    [(None, 120_000), (0, 120_000), (45_000, 45_000), (40_000, 40_000), (50, 50), (110_001, 120_000)],
)
async def test_scoped_flex_needs_background_intent_and_standard_reserve(monkeypatch, budget, standard_ms):
    lane = 'omi:auto:conv-structure'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    _install_retry_clock(monkeypatch)
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
    )
    assert [call.request.get('service_tier') for call in provider.calls] == [None]
    assert provider.calls[0].timeout_ms == pytest.approx(standard_ms, abs=1)


@pytest.mark.parametrize(
    'lane, caller, header, expected',
    [
        ('conversation-v3-summary', 'backend', 'x-omi-background-flex-budget-ms', None),
        ('conversation-v3-summary', 'backend', 'x-omi-background-summary-flex-budget-ms', 57_000),
        ('conversation-v3-summary', 'desktop', 'x-omi-background-summary-flex-budget-ms', None),
        ('conversation-v3-outline', 'backend', 'x-omi-background-flex-budget-ms', 57_000),
    ],
)
def test_gateway_summary_budget_requires_new_backend_header(lane, caller, header, expected):
    from starlette.requests import Request

    from llm_gateway.routers import openai_compatible

    request = Request({'type': 'http', 'headers': [(header.encode(), b'57000')]})
    assert openai_compatible._background_flex_budget(request, caller, f'omi:auto:{lane}') == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lane, switch, retry_switch, budget, expected_tier',
    [
        ('conversation-v3-summary', 'on', 'on', 57_000, 'flex'),
        ('conversation-v3-summary', 'on', 'on', None, None),
        ('conversation-v3-summary', 'on', 'on', 53_000, None),
        ('conversation-v3-summary', 'off', 'on', 57_000, None),
        ('conversation-v3-summary', 'on', 'off', 57_000, None),
        ('conversation-v3-summary-open', 'on', 'on', 57_000, None),
    ],
)
async def test_v3_summary_flex_requires_scoped_background_intent(
    monkeypatch, lane, switch, retry_switch, budget, expected_tier
):
    lane = f'omi:auto:{lane}'
    monkeypatch.delenv(executor.OUTLINE_FLEX_SWITCH, raising=False)
    monkeypatch.setenv(executor.SUMMARY_FLEX_SWITCH, switch)
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, retry_switch)
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, lane)
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    _install_retry_clock(monkeypatch)
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
    )
    assert [call.request.get('service_tier') for call in provider.calls] == [expected_tier]


@pytest.mark.asyncio
async def test_sub_reserve_background_deadline_bounds_standard_provider_call(monkeypatch):
    import asyncio

    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    clock = _FrozenClock()
    monkeypatch.setattr(executor, 'monotonic', clock)
    lane = 'omi:auto:conv-structure'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    dispatched = []

    async def stall(request, **kwargs):
        dispatched.append(request.get('service_tier'))
        try:
            await asyncio.Future()
        finally:
            clock.t += kwargs['timeout_ms'] / 1000

    provider = FakeChatCompletionProvider([])
    monkeypatch.setattr(provider, 'create_chat_completion', stall)
    with pytest.raises(GatewayProviderFailureError) as error:
        await asyncio.wait_for(
            execute_chat_completion(
                resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=100
            ),
            timeout=2,
        )

    assert error.value.failure_class == FailureClass.TIMEOUT_BEFORE_OUTPUT
    assert dispatched == [None]


@pytest.mark.asyncio
async def test_structure_never_uses_legacy_flex_for_zero_budget(monkeypatch):
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'off')
    resolved = resolve_chat_completion_route(
        gateway_config(),
        {'model': 'omi:auto:conv-structure', 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]},
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=0
    )
    assert 'service_tier' not in provider.calls[0].request


@pytest.mark.asyncio
@pytest.mark.parametrize('lane', ['conv-structure', 'memory-l1', 'memories', 'memory-l2'])
async def test_background_flex_429_uses_standard_reserve_and_retries_standard(monkeypatch, lane):
    lane = f'omi:auto:{lane}'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    active = resolved.active_route.model_copy(
        update={
            **_active_rollout_kwargs(resolved.active_route),
            'retry': resolved.active_route.retry.model_copy(update={'max_attempts': 2}),
        }
    )
    resolved = replace(resolved, active_route=active)
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=90, upstream_http_status=429),
            ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, retry_after_seconds=2, upstream_http_status=429),
            fake_success_response(active.primary),
        ]
    )
    slept = _install_retry_clock(monkeypatch)
    trace = AttemptTrace()
    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        attempt_trace=trace,
        background_flex_budget_ms=57_000,
    )
    assert slept == [2]
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None, None]
    assert trace.attempts[0].usage_status == UsageStatus.INDETERMINATE


@pytest.mark.asyncio
# A scoped memory-lane timeout spends the Standard reserve instead (test_memory_flex_timeout_spends_...).
@pytest.mark.parametrize(('lane', 'scoped'), [('conv-structure', False), ('memory-l1', False)])
async def test_flex_timeout_without_receipt_stops_dispatch(monkeypatch, lane, scoped):
    lane = f'omi:auto:{lane}'
    if not scoped:
        monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'off')
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider([ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT)])
    _install_retry_clock(monkeypatch)
    trace = AttemptTrace()
    with pytest.raises(GatewayProviderFailureError):
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
            attempt_trace=trace,
            single_dispatch_flex=lane == executor.STRUCTURE_LANE,
            background_flex_budget_ms=57_000,
        )
    expected = None if lane == executor.STRUCTURE_LANE and not scoped else 'flex'
    assert [call.request.get('service_tier') for call in provider.calls] == [expected]
    assert trace.attempts[0].usage_status == UsageStatus.INDETERMINATE


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', ['on', 'off'])
@pytest.mark.parametrize('budget', [None, 57_000])
async def test_v3_summary_keeps_standard_default(monkeypatch, switch, budget):
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, switch)
    monkeypatch.delenv('LLM_GATEWAY_FLEX_FIRST_LANES', raising=False)
    resolved = resolve_chat_completion_route(
        gateway_config(),
        {'model': 'omi:auto:conversation-v3-summary', 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]},
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
    )
    assert [call.request.get('service_tier') for call in provider.calls] == [None]


@pytest.mark.asyncio
async def test_background_flex_timeout_with_receipt_stops_dispatch(monkeypatch):
    lane = 'omi:auto:conversation-v3-outline'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    from llm_gateway.gateway.accounting import ProviderResponseMetadata

    provider = FakeChatCompletionProvider(
        [ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT, accounting=ProviderResponseMetadata())]
    )
    _install_retry_clock(monkeypatch)
    with pytest.raises(GatewayProviderFailureError):
        await execute_chat_completion(
            resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=57_000
        )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex']


@pytest.mark.asyncio
@pytest.mark.parametrize('receipt', [False, True])
@pytest.mark.parametrize(
    'lane,budget,flex_ms',
    [
        (executor.V3_SUMMARY_LANE, 147_000, 105_000),
        (executor.STRUCTURE_LANE, 110_000, 70_000),
    ],
)
async def test_notes_flex_timeout_spends_the_standard_reserve(monkeypatch, receipt, lane, budget, flex_ms):
    """Exhaust the full Flex window before the Standard completion."""
    monkeypatch.setenv(executor.SUMMARY_FLEX_SWITCH, 'on')
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    accounting = ProviderResponseMetadata() if receipt else None
    provider = FakeChatCompletionProvider(
        [
            ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT, accounting=accounting),
            fake_success_response(resolved.active_route.primary),
        ]
    )
    clock = _FrozenClock()
    monkeypatch.setattr(executor, 'monotonic', clock)
    dispatch = provider.create_chat_completion

    async def complete(request, **kwargs):
        if request.get('service_tier') == 'flex':
            clock.t += kwargs['timeout_ms'] / 1000
        return await dispatch(request, **kwargs)

    monkeypatch.setattr(provider, 'create_chat_completion', complete)
    trace = AttemptTrace()
    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        attempt_trace=trace,
        background_flex_budget_ms=budget,
    )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None]
    assert [call.timeout_ms for call in provider.calls] == [flex_ms, budget - flex_ms]
    assert trace.attempts[0].usage_status == UsageStatus.INDETERMINATE


@pytest.mark.asyncio
@pytest.mark.parametrize('lane', ['memory-l1', 'memories', 'memory-l2'])
async def test_memory_lanes_send_flex_on_the_wire_only_with_a_background_budget(monkeypatch, lane):
    lane = f'omi:auto:{lane}'
    monkeypatch.delenv(executor.BACKGROUND_FLEX_SWITCH, raising=False)
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, 'omi:auto:memory-l1')  # the prod pin
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    reply = fake_success_response(resolved.active_route.primary)
    provider = FakeChatCompletionProvider([{**reply, 'service_tier': 'flex'}, reply])
    registry = ProviderRegistry({'openai': provider})
    await execute_chat_completion(resolved, omi_credentials(), registry, background_flex_budget_ms=57_000)
    # A caller without a background budget (foreground) stays on Standard.
    await execute_chat_completion(resolved, omi_credentials(), registry)
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None]
    reserve = executor.BACKGROUND_FLEX_STANDARD_RESERVE_MS[lane]
    assert provider.calls[0].timeout_ms == pytest.approx(57_000 - reserve, abs=100)


@pytest.mark.asyncio
@pytest.mark.parametrize('lane', ['memories', 'memory-l2'])
async def test_new_memory_flex_lanes_are_standard_only_with_the_background_switch_off(monkeypatch, lane):
    """Rollback: LLM_GATEWAY_BACKGROUND_FLEX_RETRY=off leaves these lanes on Standard, with no legacy Flex-first."""
    lane = f'omi:auto:{lane}'
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'off')
    monkeypatch.delenv(executor.FLEX_FIRST_LANES_ENV_VAR, raising=False)
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)] * 2)
    registry = ProviderRegistry({'openai': provider})
    await execute_chat_completion(resolved, omi_credentials(), registry, background_flex_budget_ms=57_000)
    await execute_chat_completion(resolved, omi_credentials(), registry)
    assert [call.request.get('service_tier') for call in provider.calls] == [None, None]


@pytest.mark.asyncio
@pytest.mark.parametrize('lane', ['memory-l1', 'memories', 'memory-l2'])
async def test_memory_flex_timeout_spends_the_standard_reserve(monkeypatch, lane):
    lane = f'omi:auto:{lane}'
    monkeypatch.delenv(executor.BACKGROUND_FLEX_SWITCH, raising=False)
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, 'omi:auto:memory-l1')
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider(
        [ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT), fake_success_response(resolved.active_route.primary)]
    )
    _install_retry_clock(monkeypatch)
    trace = AttemptTrace()
    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        attempt_trace=trace,
        background_flex_budget_ms=57_000,
    )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None]
    reserve = executor.BACKGROUND_FLEX_STANDARD_RESERVE_MS[lane]
    assert reserve <= provider.calls[1].timeout_ms <= 57_000
    assert trace.attempts[0].usage_status == UsageStatus.INDETERMINATE
    assert [a.flex_fallback for a in trace.attempts] == [False, True]


def test_conv_structure_never_takes_the_memory_timeout_fallback():
    assert 'omi:auto:conv-structure' not in executor.FLEX_TIMEOUT_STANDARD_LANES
    assert executor.lane_service_tier('omi:auto:conv-structure') == 'flex_first'


@pytest.mark.asyncio
async def test_keyed_v3_summary_flex_timeout_still_stops(monkeypatch):
    monkeypatch.setenv(executor.SUMMARY_FLEX_SWITCH, 'on')
    resolved = resolve_chat_completion_route(
        gateway_config(),
        {'model': executor.V3_SUMMARY_LANE, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]},
    )
    provider = FakeChatCompletionProvider([ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT)])
    _install_retry_clock(monkeypatch)
    with pytest.raises(GatewayProviderFailureError):
        await execute_chat_completion(
            resolved,
            omi_credentials(),
            ProviderRegistry({'openai': provider}),
            attempt_trace=AttemptTrace(),
            background_flex_budget_ms=57_000,
            single_dispatch_flex=True,
        )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex']


@pytest.mark.asyncio
@pytest.mark.parametrize('switch, expected_tier', [(None, 'flex'), ('off', None), ('false', None)])
async def test_background_outline_flex_defaults_on_and_off_rolls_back(monkeypatch, switch, expected_tier):
    if switch is None:
        monkeypatch.delenv(executor.OUTLINE_FLEX_SWITCH, raising=False)
    else:
        monkeypatch.setenv(executor.OUTLINE_FLEX_SWITCH, switch)
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    _install_retry_clock(monkeypatch)
    lane = 'omi:auto:conversation-v3-outline'
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=110_000
    )
    assert [call.request.get('service_tier') for call in provider.calls] == [expected_tier]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'outline_switch, summary_switch, expected',
    [
        ('on', None, {'conversation-v3-outline': 'flex', 'conversation-v3-summary': None}),
        ('off', 'on', {'conversation-v3-outline': None, 'conversation-v3-summary': 'flex'}),
        ('on', 'on', {'conversation-v3-outline': 'flex', 'conversation-v3-summary': 'flex'}),
        ('on', 'off', {'conversation-v3-outline': 'flex', 'conversation-v3-summary': None}),
    ],
)
async def test_outline_and_summary_flex_switch_independently(monkeypatch, outline_switch, summary_switch, expected):
    """SCA-6906: outline Flex can ramp while summary stays Standard, and the reverse."""
    for name, value in ((executor.OUTLINE_FLEX_SWITCH, outline_switch), (executor.SUMMARY_FLEX_SWITCH, summary_switch)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    _install_retry_clock(monkeypatch)
    tiers = {}
    for name, budget in (('conversation-v3-outline', 110_000), ('conversation-v3-summary', 57_000)):
        lane = f'omi:auto:{name}'
        resolved = resolve_chat_completion_route(
            gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
        )
        provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
        await execute_chat_completion(
            resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
        )
        tiers[name] = provider.calls[0].request.get('service_tier')
    assert tiers == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'budget,expected_tiers',
    [(55_000, ['flex']), (0, [None])],
)
async def test_async_desktop_flex_rides_the_reserved_routes_luna_fallback(monkeypatch, budget, expected_tiers):
    lane = 'omi:auto:desktop-vertex-flash-lite'
    request = {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    resolved = resolve_chat_completion_route(gateway_config(), request)
    route = resolved.active_route
    assert route.primary.provider == 'gemini' and route.fallbacks[0].model == LUNA_MODEL
    vertex = FakeChatCompletionProvider([ProviderFailure(FailureClass.RESERVED_CAPACITY_UNAVAILABLE)])
    luna = FakeChatCompletionProvider([{**fake_success_response(route.fallbacks[0]), 'service_tier': 'flex'}])
    _install_retry_clock(monkeypatch)

    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'gemini': vertex, 'openai': luna}),
        background_flex_budget_ms=budget,
    )

    assert 'service_tier' not in vertex.calls[0].request
    assert [call.request.get('service_tier') for call in luna.calls] == expected_tiers
    if budget:
        # The Standard reserve keeps 20s of the 55s budget under the desktop client's 60s timeout.
        assert luna.calls[0].timeout_ms == pytest.approx(35_000, abs=1)


@pytest.mark.asyncio
@pytest.mark.parametrize('lane', sorted(executor.ASYNC_JOB_FLEX_LANES))
async def test_async_job_flex_timeout_spends_the_standard_reserve(monkeypatch, lane):
    request = {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    resolved = resolve_chat_completion_route(gateway_config(), request)
    route = resolved.active_route
    luna_ref = route.primary if route.primary.provider == 'openai' else route.fallbacks[0]
    vertex = FakeChatCompletionProvider([ProviderFailure(FailureClass.RESERVED_CAPACITY_UNAVAILABLE)])
    luna = FakeChatCompletionProvider(
        [ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT), fake_success_response(luna_ref)]
    )
    _install_retry_clock(monkeypatch)

    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'gemini': vertex, 'openai': luna}),
        background_flex_budget_ms=55_000,
    )

    assert [call.request.get('service_tier') for call in luna.calls] == ['flex', None]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lane,budget', [('conversation-v3-outline', 58_000), ('conv-app-result', 57_000), ('conv-action-items', 27_000)]
)
@pytest.mark.parametrize('mode', ['enabled', 'cold', 'unlisted', 'foreground', 'rollback', 'legacy'])
async def test_background_only_first_requires_all_gates(monkeypatch, healthy_flex_gate, lane, budget, mode):
    lane = f'omi:auto:{lane}'
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, 'off' if mode == 'unlisted' else lane)
    monkeypatch.setenv(executor.OUTLINE_FLEX_SWITCH, 'off' if mode == 'rollback' else 'on')
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'off' if mode == 'legacy' else 'on')
    if mode == 'cold':
        healthy_flex_gate.healthy_since = None
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic'}]}
    )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        background_flex_budget_ms=None if mode == 'foreground' else budget,
    )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex' if mode == 'enabled' else None]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lane,budget,reserve', [('conv-app-result', 57_000, 40_000), ('conv-action-items', 27_000, 14_000)]
)
async def test_background_effect_timeout_keeps_standard_reserve(monkeypatch, lane, budget, reserve):
    lane = f'omi:auto:{lane}'
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, lane)
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic'}]}
    )
    provider = FakeChatCompletionProvider(
        [ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT), fake_success_response(resolved.active_route.primary)]
    )
    _install_retry_clock(monkeypatch)
    await execute_chat_completion(
        resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
    )
    assert [call.request.get('service_tier') for call in provider.calls] == ['flex', None]
    assert provider.calls[0].timeout_ms == pytest.approx(budget - reserve, abs=1)
    assert reserve <= provider.calls[1].timeout_ms <= budget


@pytest.mark.asyncio
@pytest.mark.parametrize('lane', [executor.OUTLINE_LANE, executor.V3_SUMMARY_LANE, 'omi:auto:memory-l1'])
async def test_flex_429_diagnostics_before_standard_fallback(monkeypatch, caplog, healthy_flex_gate, lane):
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    for switch in (executor.OUTLINE_FLEX_SWITCH, executor.SUMMARY_FLEX_SWITCH, executor.BACKGROUND_FLEX_SWITCH):
        monkeypatch.setenv(switch, 'on')
    monkeypatch.setenv(executor.FLEX_FIRST_LANES_ENV_VAR, lane)
    caplog.set_level('INFO', logger=executor.__name__)
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    tiers = []

    async def openai(request):
        tiers.append(json.loads(request.content).get('service_tier'))
        if len(tiers) == 4:
            return httpx.Response(200, json=fake_success_response(resolved.active_route.primary))
        code = 'flex_unavailable' if len(tiers) == 1 else 'rate_limit_exceeded'
        return httpx.Response(
            429,
            json={'error': {'code': code, 'message': 'private-text'}},
            headers={
                'Retry-After': '2',
                'retry-after-ms': '2000',
                'x-should-retry': 'true',
                'x-ratelimit-limit-requests': '500',
                'x-ratelimit-remaining-requests': '499',
                'x-ratelimit-reset-requests': '1m2.5s',
                'x-ratelimit-limit-tokens': '80000',
                'x-ratelimit-remaining-tokens': '0',
                'x-ratelimit-reset-tokens': '500ms',
                'x-request-id': 'private-id',
            },
        )

    active = resolved.active_route
    resolved = replace(
        resolved, active_route=active.model_copy(update={'retry': active.retry.model_copy(update={'max_attempts': 2})})
    )
    slept = _install_retry_clock(monkeypatch)
    async with httpx.AsyncClient(transport=httpx.MockTransport(openai)) as client:
        provider = OpenAICompatibleChatCompletionProvider(http_client=client)
        await execute_chat_completion(
            resolved, omi_credentials(), ProviderRegistry({'openai': provider}), background_flex_budget_ms=80_000
        )
    assert tiers == ['flex', 'flex', None, None]
    assert slept == [2, 2]
    assert healthy_flex_gate.fallbacks == 2
    events = [message for message in caplog.messages if message.startswith('llm_gateway_flex_429 ')]
    suffix = (
        'limit_requests=500 remaining_requests=499 reset_requests=1m2.5s '
        'limit_tokens=80000 remaining_tokens=0 reset_tokens=500ms retry_after=2 retry_after_ms=2000 should_retry=true'
    )
    expected = [
        f'llm_gateway_flex_429 lane={lane} attempt=1 code=flex_unavailable {suffix}',
        f'llm_gateway_flex_429 lane={lane} attempt=2 code=rate_limit_exceeded {suffix}',
    ]
    assert events == ([] if lane == 'omi:auto:memory-l1' else expected)


def _skips(lane, reason):
    return flex_skip.SKIPS.labels(lane_id=lane, reason=reason)._value.get()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('failure', 'reason'),
    [
        (ProviderFailure(FailureClass.PROVIDER_429_OMI_PAID, upstream_http_status=429), 'flex_429'),
        (ProviderFailure(FailureClass.TIMEOUT_BEFORE_OUTPUT), 'flex_timeout'),
    ],
)
@pytest.mark.parametrize('standard_fails', [False, True])
async def test_keyed_notes_flex_falls_back_to_one_standard_attempt(monkeypatch, failure, reason, standard_fails):
    lane = executor.STRUCTURE_LANE
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    standard = (
        ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID)
        if standard_fails
        else fake_success_response(resolved.active_route.primary)
    )
    # Spare replies would be consumed by any attempt past the one Flex and one Standard.
    provider = FakeChatCompletionProvider([failure, standard, fake_success_response(resolved.active_route.primary)])
    clock = _FrozenClock()
    monkeypatch.setattr(executor, 'monotonic', clock)
    dispatch = provider.create_chat_completion

    async def complete(request, **kwargs):
        if request.get('service_tier') == 'flex' and reason == 'flex_timeout':
            clock.t += kwargs['timeout_ms'] / 1000
        return await dispatch(request, **kwargs)

    monkeypatch.setattr(provider, 'create_chat_completion', complete)
    trace = AttemptTrace(keyed=True)
    before = _skips(lane, reason)
    call = execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        attempt_trace=trace,
        single_dispatch_flex=True,
        background_flex_budget_ms=110_000,
    )
    if standard_fails:
        with pytest.raises(GatewayError):
            await call
    else:
        await call
    assert [c.request.get('service_tier') for c in provider.calls] == ['flex', None]
    assert provider.calls[0].timeout_ms == 70_000
    assert provider.calls[1].timeout_ms == (40_000 if reason == 'flex_timeout' else 110_000)
    assert [a.flex_fallback for a in trace.attempts] == [False, True]
    assert _skips(lane, reason) == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('lane', 'budget', 'reason', 'options', 'params'),
    [
        ('conv-structure', 110_000, 'admission_gate', {}, {}),
        ('conversation-v3-outline', 59_000, 'admission_gate', {}, {}),
        ('memory-l1', 24_000, 'pass_budget_low', {}, {}),
        ('memory-l1', 30_000, 'pass_budget_low', {}, {}),
        ('memory-l1', 57_000, 'single_dispatch', {'max_provider_attempts': 1}, {}),
        (
            'memory-l1',
            57_000,
            'tool_turn',
            {},
            {'tools': [{'type': 'function', 'function': {'name': 'f', 'parameters': {'type': 'object'}}}]},
        ),
        # The backend already counted a call it sent without a budget.
        ('memory-l1', None, None, {}, {}),
    ],
)
async def test_each_budgeted_standard_dispatch_counts_one_skip_reason(
    monkeypatch, lane, budget, reason, options, params
):
    lane = f'omi:auto:{lane}'
    monkeypatch.setenv(executor.BACKGROUND_FLEX_SWITCH, 'on')
    monkeypatch.setattr(flex_admission, 'gate', flex_admission.Gate())
    resolved = resolve_chat_completion_route(
        gateway_config(), {'model': lane, 'messages': [{'role': 'user', 'content': 'Synthetic prompt'}]}
    )
    if params:
        request = resolved.validated_request
        resolved = replace(
            resolved, validated_request=replace(request, forwarded_params={**request.forwarded_params, **params})
        )
    provider = FakeChatCompletionProvider([fake_success_response(resolved.active_route.primary)])
    _install_retry_clock(monkeypatch)
    before = {r: _skips(lane, r) for r in FlexSkipReason}
    await execute_chat_completion(
        resolved,
        omi_credentials(),
        ProviderRegistry({'openai': provider}),
        background_flex_budget_ms=budget,
        **options,
    )
    assert [c.request.get('service_tier') for c in provider.calls] == [None]
    counted = {r.value: _skips(lane, r) - before[r] for r in FlexSkipReason if _skips(lane, r) != before[r]}
    assert counted == ({reason: 1} if reason else {})
