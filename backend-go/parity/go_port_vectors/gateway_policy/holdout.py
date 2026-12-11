"""The held-out vector file: inputs drawn by a fixed-seed sampler, not chosen case by case.

The sampler and its seed were committed before any Go rule existed, and the Go
rules were written against the other vector files. ``holdout.json`` is run by
its own Go test and is not consulted while writing a rule. The resolver body
had been read before this file was written (the lane brief lists it as required
reading), so what is held out is the choice of inputs, not knowledge of the code.
"""

from __future__ import annotations

import random
from typing import Any

from common import FAILURE_CLASSES, rejection
from cost_vectors import DATES, _estimate
from export_config import _route
from routing_vectors import _validated

from llm_gateway.gateway import accounting, executor
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.errors import GatewayError
from llm_gateway.gateway.reserved_fallback import can_try_next_provider
from llm_gateway.gateway.resolver import ResolvedRoute, is_lkg_eligible, select_lkg_route_for_failure
from llm_gateway.gateway.schemas import FailureClass, RouteArtifact

SEED = 20261210
REFS = (
    {'provider': 'openai', 'model': 'gpt-6-luna'},
    {'provider': 'openai', 'model': 'gpt-5-nano'},
    {'provider': 'anthropic', 'model': 'claude-haiku-5-5'},
    {'provider': 'gemini', 'model': 'gemini-2.5-flash'},
    {'provider': 'gemini', 'model': 'gemini-3.8-flash'},
)
WORDS = ('alpha', 'beta', 'café', '你好', 'line\nbreak', '"quoted"', '\U0001f600', 'tab\there', '<tag>')


def _disjoint(rng: random.Random) -> tuple[list[str], list[str]]:
    shuffled = rng.sample(FAILURE_CLASSES, len(FAILURE_CLASSES))
    first = rng.randint(0, len(shuffled))
    second = rng.randint(first, len(shuffled))
    return shuffled[:first], shuffled[first:second]


def _random_route(rng: random.Random, bases: list[RouteArtifact], index: int) -> RouteArtifact:
    base = rng.choice(bases)
    payload = base.model_dump(mode='json', exclude={'content_digest', 'artifact_digest'})
    payload['route_artifact_id'] = f'holdout.route.{index:03d}'
    payload['fallback_policy']['fallback_on'], payload['fallback_policy']['never_fallback_on'] = _disjoint(rng)
    credentials = payload['credential_policy']
    credentials['fallback_eligible_failure_classes'], credentials['never_fallback_failure_classes'] = _disjoint(rng)
    credentials['mode'] = rng.choice(['omi_paid', 'omi_paid', 'byok'])
    payload['primary'] = rng.choice(REFS)
    payload['fallbacks'] = rng.sample(REFS, rng.randint(0, 2))
    options = dict(payload.get('provider_options') or {})
    if rng.random() < 0.5:
        options['reserved_capacity_only'] = rng.random() < 0.7
    payload['provider_options'] = options
    stage = rng.choice(['active', 'active', 'shadow', 'disabled', 'canary', 'canary'])
    percent = {'active': 100, 'shadow': 0, 'disabled': 0}.get(stage, rng.choice([0, 1, 12.5, 50, 99.99, 100]))
    payload['rollout'] = {'stage': stage, 'percent': percent}
    return RouteArtifact.model_validate(payload)


def _random_messages(rng: random.Random) -> list[dict[str, Any]]:
    messages = []
    for _ in range(rng.randint(1, 4)):
        text = ' '.join(rng.choice(WORDS) for _ in range(rng.randint(1, 6)))
        content: Any = text if rng.random() < 0.7 else [{'type': 'text', 'text': text}]
        messages.append({'role': rng.choice(['system', 'user', 'assistant']), 'content': content})
    return messages


def _random_usage(rng: random.Random) -> dict[str, Any]:
    magnitude = rng.choice([1, 10, 1_000, 100_000, 300_000, 5_000_000])
    usage: dict[str, Any] = {
        'uncached_input_tokens': rng.randint(0, magnitude),
        'cached_input_tokens': rng.randint(0, magnitude) if rng.random() < 0.6 else 0,
        'output_tokens': rng.randint(0, magnitude // 4 + 1),
        'reasoning_tokens': rng.randint(0, 2_000) if rng.random() < 0.4 else 0,
        'output_tokens_include_reasoning': rng.random() < 0.5,
    }
    if rng.random() < 0.35:
        usage['cache_write_tokens'] = rng.randint(1, magnitude)
        usage['cache_write_ttl'] = rng.choice([None, '30m', '5m', '1h', 'mixed'])
    if rng.random() < 0.2:
        usage['cache_storage_token_seconds'] = rng.randint(1, 10**10)
    if rng.random() < 0.05:
        usage['cache_operation_usage_complete'] = False
    return usage


def holdout_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    rng = random.Random(SEED)
    bases = [
        config.route_artifacts[route_id]
        for route_id in sorted(config.route_artifacts)
        if config.route_artifacts[route_id].lane_id not in ('omi:auto:dream-reasoning', 'omi:auto:dream-verify')
    ]
    bases += [config.route_artifacts['route.dream_reasoning.001']]
    routes = [_random_route(rng, bases, index) for index in range(60)]
    vectors: list[dict[str, Any]] = []
    for index in range(260):
        route = rng.choice(routes)
        name = rng.choice(FAILURE_CLASSES)
        failure = FailureClass(name)
        refs = [route.primary, *route.fallbacks]
        other = rng.choice(routes)
        resolved = ResolvedRoute(
            lane=config.lanes[route.lane_id],
            active_route=route,
            last_known_good_route=other,
            validated_request=None,  # type: ignore[arg-type]
        )
        selected = select_lkg_route_for_failure(resolved, failure)
        vectors.append(
            {
                'id': f'fallback/{index:03d}',
                'in': {
                    'kind': 'fallback',
                    'route': route.route_artifact_id,
                    'last_known_good': other.route_artifact_id,
                    'failure_class': name,
                },
                'out': {
                    'lkg_eligible': is_lkg_eligible(route, failure),
                    'next_provider': [can_try_next_provider(route, ref, failure) for ref in refs],
                    'lkg_route': selected.route_artifact_id if selected is not None else '',
                },
            }
        )
    for index in range(120):
        active, fallback = rng.choice(routes), rng.choice(routes)
        messages = _random_messages(rng)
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
                'id': f'serving/{index:03d}',
                'in': {
                    'kind': 'serving',
                    'active': active.route_artifact_id,
                    'last_known_good': fallback.route_artifact_id,
                    'messages': messages,
                },
                'out': out,
            }
        )
    pairs = sorted(accounting._load_rate_cards()) + [('openai', 'gpt-unknown')]
    for index in range(220):
        provider, model = rng.choice(pairs)
        day = rng.choice(DATES)
        usage = _random_usage(rng)
        traffic = rng.choice([None, None, 'flex', 'ON_DEMAND'])
        payer = rng.choice(['omi', 'omi', 'omi', 'byok'])
        status = rng.choice(['confirmed', 'confirmed', 'confirmed', 'indeterminate'])
        vectors.append(
            {
                'id': f'cost/{index:03d}',
                'in': {
                    'kind': 'cost',
                    'at': day,
                    'payer': payer,
                    'provider': provider,
                    'model': model,
                    'usage': usage,
                    'usage_status': status,
                    'traffic_type': traffic or '',
                },
                'out': _estimate(day, payer, provider, model, usage, status, traffic),
            }
        )
    extra = {'seed': SEED, 'routes': {route.route_artifact_id: _route(route) for route in routes}}
    return (
        'holdout',
        [
            'llm_gateway.gateway.resolver.is_lkg_eligible',
            'llm_gateway.gateway.resolver.select_lkg_route_for_failure',
            'llm_gateway.gateway.reserved_fallback.can_try_next_provider',
            'llm_gateway.gateway.executor._select_serving_route',
            'llm_gateway.gateway.accounting._estimate_cost',
        ],
        vectors,
        extra,
    )


GENERATORS = (holdout_vectors,)
