"""Vectors for lane resolution, serving-route selection and fallback eligibility."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from typing import Any

from common import FAILURE_CLASSES, rejection, synthetic_route
from export_config import _lane, _route

from llm_gateway.gateway import executor
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.errors import GatewayError
from llm_gateway.gateway.provider_types import ProviderFailure
from llm_gateway.gateway.reserved_fallback import can_try_next_provider
from llm_gateway.gateway.resolver import (
    ResolvedRoute,
    is_lkg_eligible,
    resolve_chat_completion_route,
    resolve_embedding_route,
    resolve_systemone_route,
    select_lkg_route_for_failure,
)
from llm_gateway.gateway.schemas import CredentialMode, FailureClass, RouteArtifact
from llm_gateway.gateway.validator import validate_chat_completion_request
from llm_gateway.idempotency_request import CredentialSource

USER = {'role': 'user', 'content': 'hello'}
JSON_SCHEMA = {'type': 'json_schema', 'json_schema': {'name': 'answer', 'schema': {'type': 'object'}}}
ALL_BUT_INVALID_REQUEST = [item for item in FAILURE_CLASSES if item != 'provider_invalid_request']


def synthetic_routes(config: GatewayConfig) -> dict[str, RouteArtifact]:
    """Routes the real configuration does not contain, so each fallback rule has both outcomes."""
    plain = config.route_artifacts['route.chat_structured.2026_06_27.001']
    reserved = config.route_artifacts['route.desktop-vertex-flash.vertex_pt.001']
    dream = config.route_artifacts['route.dream_reasoning.001']
    return {
        route.route_artifact_id: route
        for route in (
            synthetic_route(
                plain,
                'syn.every_class_allowed',
                fallback_policy__fallback_on=FAILURE_CLASSES,
                fallback_policy__never_fallback_on=[],
                credential_policy__fallback_eligible_failure_classes=FAILURE_CLASSES,
                credential_policy__never_fallback_failure_classes=[],
            ),
            synthetic_route(plain, 'syn.nothing_allowed', fallback_policy__fallback_on=[]),
            synthetic_route(
                plain,
                'syn.timeout_denied_by_route',
                fallback_policy__fallback_on=['provider_429_omi_paid', 'provider_5xx_omi_paid'],
                fallback_policy__never_fallback_on=['timeout_before_output', 'invalid_config'],
            ),
            synthetic_route(
                plain,
                'syn.payment_required_allowed',
                fallback_policy__fallback_on=['provider_402_omi_paid', 'timeout_before_output'],
            ),
            synthetic_route(reserved, 'syn.reserved_not_reserved_only', provider_options__reserved_capacity_only=False),
            synthetic_route(
                reserved, 'syn.reserved_other_fallback', fallbacks=[{'provider': 'openai', 'model': 'gpt-5-nano'}]
            ),
            synthetic_route(
                reserved,
                'syn.reserved_two_fallbacks',
                fallbacks=[
                    {'provider': 'openai', 'model': 'gpt-6-luna'},
                    {'provider': 'openai', 'model': 'gpt-5-nano'},
                ],
            ),
            synthetic_route(
                reserved,
                'syn.reserved_route_denies_invalid_request',
                fallback_policy__fallback_on=['reserved_capacity_unavailable', 'timeout_before_output'],
            ),
            synthetic_route(
                reserved,
                'syn.reserved_credentials_deny_invalid_request',
                credential_policy__fallback_eligible_failure_classes=['reserved_capacity_unavailable'],
            ),
            synthetic_route(reserved, 'syn.reserved_byok', credential_policy__mode='byok'),
            synthetic_route(
                reserved, 'syn.reserved_openai_primary', primary={'provider': 'openai', 'model': 'gpt-5-nano'}
            ),
            synthetic_route(
                dream,
                'syn.dream_with_fallback_lists',
                fallback_policy__fallback_on=ALL_BUT_INVALID_REQUEST,
                fallback_policy__never_fallback_on=[],
            ),
            synthetic_route(
                dream,
                'syn.dream_on_demand',
                provider_options={
                    'reserved_capacity_only': False,
                    '_dream_capacity_mode': 'on_demand',
                    'location': 'us',
                },
            ),
            synthetic_route(
                dream,
                'syn.dream_mode_disagrees',
                provider_options={
                    'reserved_capacity_only': True,
                    '_dream_capacity_mode': 'on_demand',
                    'location': 'us',
                },
            ),
            synthetic_route(
                dream, 'syn.dream_wrong_model', primary={'provider': 'gemini', 'model': 'gemini-2.5-flash'}
            ),
            synthetic_route(dream, 'syn.dream_shadow', rollout={'stage': 'shadow', 'percent': 0}),
            synthetic_route(plain, 'syn.canary_0', rollout={'stage': 'canary', 'percent': 0}),
            synthetic_route(plain, 'syn.canary_25', rollout={'stage': 'canary', 'percent': 25}),
            synthetic_route(plain, 'syn.canary_33_33', rollout={'stage': 'canary', 'percent': 33.33}),
            synthetic_route(plain, 'syn.canary_100', rollout={'stage': 'canary', 'percent': 100}),
            synthetic_route(plain, 'syn.disabled', rollout={'stage': 'disabled', 'percent': 0}),
            synthetic_route(plain, 'syn.active', rollout={'stage': 'active', 'percent': 100}),
            synthetic_route(
                plain,
                'syn.byok_allows_omi_fallback',
                credential_policy__mode='byok',
                credential_policy__allow_byok_to_omi_paid_fallback=True,
            ),
            synthetic_route(plain, 'syn.byok', credential_policy__mode='byok'),
        )
    }


def all_routes(config: GatewayConfig) -> dict[str, RouteArtifact]:
    return {**config.route_artifacts, **synthetic_routes(config)}


def fallback_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Every route x every failure class x every provider position."""
    vectors = []
    for route_id, route in sorted(all_routes(config).items()):
        refs = [route.primary, *route.fallbacks]
        for name in FAILURE_CLASSES:
            failure = FailureClass(name)
            vectors.append(
                {
                    'id': f'{route_id}/{name}',
                    'in': {'route': route_id, 'failure_class': name},
                    'out': {
                        'lkg_eligible': is_lkg_eligible(route, failure),
                        'next_provider': [can_try_next_provider(route, ref, failure) for ref in refs],
                        'retryable': failure in executor.RETRYABLE_PROVIDER_FAILURE_CLASSES,
                    },
                }
            )
    extra = {'routes': {route_id: _route(route) for route_id, route in sorted(synthetic_routes(config).items())}}
    return (
        'fallback',
        [
            'llm_gateway.gateway.resolver.is_lkg_eligible',
            'llm_gateway.gateway.reserved_fallback.can_try_next_provider',
            'llm_gateway.gateway.executor.RETRYABLE_PROVIDER_FAILURE_CLASSES',
        ],
        vectors,
        extra,
    )


def lkg_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Every lane's real route pair, plus synthetic pairs, x every failure class."""
    synthetic = synthetic_routes(config)
    lkg = config.route_artifacts['route.chat_structured.2026_06_20.001']
    pairs = [(lane.active_route, lane.last_known_good) for _, lane in sorted(config.lanes.items())]
    pairs += [(route_id, lkg.route_artifact_id) for route_id in sorted(synthetic)]
    pairs += [('syn.every_class_allowed', 'syn.every_class_allowed')]
    routes = all_routes(config)
    vectors = []
    for active_id, lkg_id in pairs:
        active, fallback = routes[active_id], routes[lkg_id]
        resolved = ResolvedRoute(
            lane=config.lanes[active.lane_id],
            active_route=active,
            last_known_good_route=fallback,
            validated_request=None,  # type: ignore[arg-type]
        )
        for name in FAILURE_CLASSES:
            selected = select_lkg_route_for_failure(resolved, FailureClass(name))
            vectors.append(
                {
                    'id': f'{active_id}->{lkg_id}/{name}',
                    'in': {'active': active_id, 'last_known_good': lkg_id, 'failure_class': name},
                    'out': {'route': selected.route_artifact_id if selected is not None else ''},
                }
            )
    extra = {'routes': {route_id: _route(route) for route_id, route in sorted(synthetic.items())}}
    return 'lkg', ['llm_gateway.gateway.resolver.select_lkg_route_for_failure'], vectors, extra


CHAT_FEATURES: dict[str, dict[str, Any]] = {
    'plain': {},
    'stream': {'stream': True},
    'stream_false': {'stream': False},
    'tools': {'tools': [{'type': 'function', 'function': {'name': 'lookup'}}]},
    'tool_choice_auto': {'tool_choice': 'auto'},
    'tool_choice_none': {'tool_choice': 'none'},
    'json_schema': {'response_format': JSON_SCHEMA},
    'json_object': {'response_format': {'type': 'json_object'}},
    'service_tier_flex': {'service_tier': 'flex'},
    'dream_reserved': {'google': {'dream_capacity_mode': 'reserved'}},
    'dream_on_demand_allowlisted': {'google': {'dream_capacity_mode': 'on_demand', 'dream_owner_allowlisted': True}},
    'dream_on_demand_not_allowlisted': {'google': {'dream_capacity_mode': 'on_demand'}},
    'dream_bad_mode': {'google': {'dream_capacity_mode': 'shared'}},
    'google_not_object': {'google': 'reserved'},
}


def _resolved_chat(config: GatewayConfig, body: dict[str, Any], dream_on_demand: bool) -> dict[str, Any]:
    os.environ['DREAM_ON_DEMAND_ENABLED'] = 'true' if dream_on_demand else 'false'
    try:
        resolved = resolve_chat_completion_route(config, body)
    except GatewayError as error:
        return {'rejection': rejection(error)}
    finally:
        os.environ.pop('DREAM_ON_DEMAND_ENABLED', None)
    return {
        'lane': resolved.lane.lane_id,
        'active': resolved.active_route.route_artifact_id,
        'last_known_good': resolved.last_known_good_route.route_artifact_id,
        'active_dream_mode': resolved.active_route.provider_options.get('_dream_capacity_mode', 'none'),
        'active_reserved_only': resolved.active_route.provider_options.get('reserved_capacity_only', False) is True,
        'model': resolved.validated_request.model,
        'message_count': len(resolved.validated_request.messages),
        'has_response_format': resolved.validated_request.response_format is not None,
        'forwarded_keys': sorted(resolved.validated_request.forwarded_params),
    }


def resolve_chat_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Every lane x every request feature, plus the model-field rows of the decision table."""
    vectors = []
    for lane_id in sorted(config.lanes):
        for feature, fields in CHAT_FEATURES.items():
            body = {'model': lane_id, 'messages': [USER], **fields}
            for dream_on_demand in ((True, False) if feature.startswith('dream_on_demand') else (True,)):
                vectors.append(
                    {
                        'id': f'{lane_id}/{feature}/on_demand_{str(dream_on_demand).lower()}',
                        'in': {'body': body, 'dream_on_demand_enabled': dream_on_demand},
                        'out': _resolved_chat(config, body, dream_on_demand),
                    }
                )
    for name, body in {
        'model_missing': {'messages': [USER]},
        'model_null': {'model': None, 'messages': [USER]},
        'model_number': {'model': 7, 'messages': [USER]},
        'model_blank': {'model': '   ', 'messages': [USER]},
        'model_provider_name': {'model': 'gpt-6-luna', 'messages': [USER]},
        'model_unknown_lane': {'model': 'omi:auto:does-not-exist', 'messages': [USER]},
        'model_padded': {'model': '  omi:auto:chat-structured\n', 'messages': [USER]},
        'model_padded_unknown': {'model': '\tomi:auto:nope ', 'messages': [USER]},
        'model_prefix_only': {'model': 'omi:auto:', 'messages': [USER]},
        'model_upper': {'model': 'OMI:AUTO:chat-structured', 'messages': [USER]},
    }.items():
        vectors.append(
            {
                'id': f'model/{name}',
                'in': {'body': body, 'dream_on_demand_enabled': True},
                'out': _resolved_chat(config, body, True),
            }
        )
    return (
        'resolve_chat',
        [
            'llm_gateway.gateway.resolver.resolve_chat_completion_route',
            'llm_gateway.gateway.dream_lanes.resolve_dream_route',
        ],
        vectors,
        {},
    )


def resolve_other_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Embedding and systemone resolution for every lane, so the surface row is covered both ways."""
    question = {'type': 'noul', 'instructions': 'Is this relevant?'}
    vectors = []
    for lane_id in sorted(config.lanes) + ['omi:auto:does-not-exist', 'text-embedding-3-large', '']:
        for surface, body, resolver in (
            ('embeddings', {'model': lane_id, 'input': ['alpha', 'beta']}, resolve_embedding_route),
            (
                'systemone',
                {'model': lane_id, 'state': 'state text', 'questions': {'q': question}},
                resolve_systemone_route,
            ),
        ):
            try:
                resolved = resolver(config, body)
                out: dict[str, Any] = {'lane': resolved.lane.lane_id, 'route': resolved.route.route_artifact_id}
            except GatewayError as error:
                out = {'rejection': rejection(error)}
            vectors.append(
                {'id': f'{surface}/{lane_id or "blank"}', 'in': {'surface': surface, 'body': body}, 'out': out}
            )
    # The systemone validator runs before the lane lookup; the embedding validator after it.
    for name, surface, body, resolver in (
        (
            'systemone_bad_body_unknown_lane',
            'systemone',
            {'model': 'omi:auto:nope', 'state': ''},
            resolve_systemone_route,
        ),
        (
            'embedding_bad_body_unknown_lane',
            'embeddings',
            {'model': 'omi:auto:nope', 'input': 3},
            resolve_embedding_route,
        ),
        (
            'embedding_bad_body_known_lane',
            'embeddings',
            {'model': 'omi:auto:openai-embeddings', 'input': 3},
            resolve_embedding_route,
        ),
    ):
        try:
            resolver(config, body)
            out = {}
        except GatewayError as error:
            out = {'rejection': rejection(error)}
        vectors.append({'id': f'order/{name}', 'in': {'surface': surface, 'body': body}, 'out': out})
    return (
        'resolve_other',
        [
            'llm_gateway.gateway.resolver.resolve_embedding_route',
            'llm_gateway.gateway.resolver.resolve_systemone_route',
        ],
        vectors,
        {},
    )


MESSAGE_SETS: dict[str, list[dict[str, Any]]] = {
    'hello': [USER],
    'system_and_user': [{'role': 'system', 'content': 'Be brief.'}, {'role': 'user', 'content': 'What is 2+2?'}],
    'unicode': [{'role': 'user', 'content': 'café 你好 \U0001f600 <b>&amp;</b> "quoted" \\ back'}],
    'control_chars': [{'role': 'user', 'content': 'line1\nline2\ttab\r\x00\x1f\x7f '}],
    'parts': [{'role': 'user', 'content': [{'type': 'text', 'text': 'part one'}, {'type': 'text', 'text': 'two'}]}],
    'numbers': [{'role': 'user', 'content': 'n', 'weights': [1, 1.0, 1.5, -0.0, 1e22, 1e-7, 123456789012345678, 0.1]}],
    'nested': [{'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c1', 'b': None, 'a': True, 'z': False}]}],
    'key_order': [{'z': 1, 'role': 'user', 'a': 2, 'content': 'ordered', 'é': 3, 'B': 4}],
}


def _validated(messages: list[dict[str, Any]]) -> SimpleNamespace:
    return SimpleNamespace(messages=tuple(messages))


def _bucket_hundredths(route: RouteArtifact, messages: list[dict[str, Any]]) -> int:
    """Recover the canary bucket from the real sampler by bisection on the percentage."""
    low, high = 0, 10000  # sample(k/100) is true exactly when bucket < k
    while low < high:
        middle = (low + high) // 2
        candidate = route.model_copy(update={'rollout': route.rollout.model_copy(update={'percent': middle / 100.0})})
        if executor._canary_sample(candidate, _validated(messages)):  # type: ignore[arg-type]
            high = middle
        else:
            low = middle + 1
    return low - 1


def canary_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    routes = synthetic_routes(config)
    vectors = []
    for route_id in ('syn.canary_25', 'syn.canary_33_33', 'syn.canary_0'):
        for name, messages in MESSAGE_SETS.items():
            vectors.append(
                {
                    'id': f'{route_id}/{name}',
                    'in': {'route_artifact_id': route_id, 'messages': messages},
                    'out': {'bucket_hundredths': _bucket_hundredths(routes[route_id], messages)},
                }
            )
    return 'canary_bucket', ['llm_gateway.gateway.executor._canary_sample'], vectors, {}


def serving_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Which route receives the request, and its serving class, for every rollout stage."""
    routes = all_routes(config)
    lkg_id = 'route.chat_structured.2026_06_20.001'
    pairs = [(lane.active_route, lane.last_known_good) for _, lane in sorted(config.lanes.items())]
    pairs += [
        (route_id, lkg_id) for route_id in sorted(synthetic_routes(config)) if not route_id.startswith('syn.dream')
    ]
    pairs += [
        (route_id, 'route.dream_reasoning.001')
        for route_id in sorted(synthetic_routes(config))
        if route_id.startswith('syn.dream')
    ]
    vectors = []
    for active_id, fallback_id in pairs:
        active, fallback = routes[active_id], routes[fallback_id]
        canary = active.rollout.stage.value == 'canary'
        for name, messages in (MESSAGE_SETS.items() if canary else [('hello', MESSAGE_SETS['hello'])]):
            resolved = ResolvedRoute(
                lane=config.lanes[active.lane_id],
                active_route=active,
                last_known_good_route=fallback,
                validated_request=_validated(messages),  # type: ignore[arg-type]
            )
            try:
                out: dict[str, Any] = {
                    'route': executor.selected_serving_route_artifact_id(resolved),
                    'serving_class': executor.selected_route_serving_class(resolved).value,
                    'is_lkg': executor.selected_route_is_lkg(resolved),
                }
            except GatewayError as error:
                out = {'rejection': rejection(error)}
            vectors.append(
                {
                    'id': f'{active_id}->{fallback_id}/{name}',
                    'in': {'active': active_id, 'last_known_good': fallback_id, 'messages': messages},
                    'out': out,
                }
            )
    extra = {'routes': {route_id: _route(route) for route_id, route in sorted(synthetic_routes(config).items())}}
    return (
        'serving',
        [
            'llm_gateway.gateway.executor._select_serving_route',
            'llm_gateway.gateway.executor.selected_route_serving_class',
            'llm_gateway.gateway.executor.selected_route_is_lkg',
        ],
        vectors,
        extra,
    )


def _dream_gate(config: GatewayConfig, route: RouteArtifact) -> dict[str, Any]:
    """Run the real executor with no providers: the Dream capacity gate fires before any provider lookup."""
    lane = config.lanes[route.lane_id]
    validated = validate_chat_completion_request({'model': lane.lane_id, 'messages': [USER]}, lane)
    resolved = ResolvedRoute(lane=lane, active_route=route, last_known_good_route=route, validated_request=validated)
    credentials = SimpleNamespace(mode=CredentialMode.OMI_PAID, source=CredentialSource.OMI_MANAGED)
    try:
        asyncio.run(executor.execute_chat_completion(resolved, credentials, executor.ProviderRegistry({})))  # type: ignore[arg-type]
    except GatewayError as error:
        # With an empty registry a request that passes the gate ends at "provider is not supported".
        if error.failure_class == FailureClass.INVALID_CONFIG and 'provider is not supported' in error.message:
            return {'passes': True}
        return {'passes': False, 'rejection': rejection(error)}
    raise AssertionError('an empty provider registry cannot serve a request')


def dream_gate_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    routes = all_routes(config)
    ids = ['route.dream_reasoning.001', 'route.dream_verify.001'] + sorted(
        route_id for route_id in synthetic_routes(config) if route_id.startswith('syn.dream')
    )
    vectors = [
        {'id': route_id, 'in': {'route': route_id}, 'out': _dream_gate(config, routes[route_id])} for route_id in ids
    ]
    extra = {'routes': {route_id: _route(route) for route_id, route in sorted(synthetic_routes(config).items())}}
    return 'dream_gate', ['llm_gateway.gateway.executor.execute_chat_completion'], vectors, extra


def credential_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Credential-mode admission for a route, and the error a provider failure becomes."""
    routes = all_routes(config)
    ids = [
        'route.chat_structured.2026_06_27.001',
        'route.dream_reasoning.001',
        'syn.byok',
        'syn.byok_allows_omi_fallback',
    ]
    vectors = []
    for route_id in ids:
        for mode in CredentialMode:
            for source in CredentialSource:
                context = SimpleNamespace(mode=mode, source=source)
                try:
                    executor._validate_credential_mode(routes[route_id], context)  # type: ignore[arg-type]
                    out: dict[str, Any] = {}
                except GatewayError as error:
                    out = {'rejection': rejection(error)}
                vectors.append(
                    {
                        'id': f'admit/{route_id}/{mode.value}/{source.value}',
                        'in': {'kind': 'admit', 'route': route_id, 'mode': mode.value, 'source': source.value},
                        'out': out,
                    }
                )
    ref = config.route_artifacts['route.chat_structured.2026_06_27.001'].primary
    for mode in CredentialMode:
        context = SimpleNamespace(mode=mode)
        for name in FAILURE_CLASSES:
            mapped = executor._map_provider_failure(ProviderFailure(FailureClass(name)), context, ref)  # type: ignore[arg-type]
            vectors.append(
                {
                    'id': f'map/{mode.value}/{name}',
                    'in': {'kind': 'map', 'mode': mode.value, 'failure_class': name},
                    'out': {'rejection': rejection(mapped)},
                }
            )
        unsupported = executor._unsupported_provider_error(ref, context)  # type: ignore[arg-type]
        vectors.append(
            {
                'id': f'unsupported/{mode.value}',
                'in': {'kind': 'unsupported', 'mode': mode.value, 'provider': ref.provider},
                'out': {'rejection': rejection(unsupported)},
            }
        )
    extra = {'routes': {route_id: _route(route) for route_id, route in sorted(synthetic_routes(config).items())}}
    return (
        'credentials',
        [
            'llm_gateway.gateway.executor._validate_credential_mode',
            'llm_gateway.gateway.executor._map_provider_failure',
            'llm_gateway.gateway.executor._unsupported_provider_error',
        ],
        vectors,
        extra,
    )


GENERATORS = (
    fallback_vectors,
    lkg_vectors,
    resolve_chat_vectors,
    resolve_other_vectors,
    canary_vectors,
    serving_vectors,
    dream_gate_vectors,
    credential_vectors,
)

__all__ = ['GENERATORS', 'all_routes', 'synthetic_routes', '_lane']
