"""Vectors for cache policy, the proactivity envelope and the reserved-capacity (Vertex PT) policy."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
from contextvars import ContextVar
from types import SimpleNamespace
from typing import Any

from config import proactivity_v2
from config import vertex_reservations as reservations
from config.vertex_reservations import State
from llm_gateway.gateway import accounting, cache_policy, proactivity_budget
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.provider_types import ProviderFailure
from llm_gateway.gateway.vertex_pt_policy import VertexPTPolicyMixin
from utils.llm import vertex_pt_routing as ptr
from utils.llm.vertex_reservation_state import effective_states

PROVIDERS = (None, 'openai', 'gemini', 'anthropic', 'openrouter')
LONG_TEXT = 'Stable instructions. ' * 220  # about 4.6k characters, above the 1024-token estimate
SHORT_SYSTEM = {'role': 'system', 'content': 'Be brief.'}
LONG_SYSTEM = {'role': 'system', 'content': LONG_TEXT}
USER = {'role': 'user', 'content': 'What changed?'}


def cache_policy_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Every configured lane and every lane named in the policy file x every provider."""
    policies = cache_policy.cache_policies()
    lanes = set(config.lanes) | set(policies['lanes'])
    lanes |= {
        'omi:auto:desktop-vertex-new-anchor',
        'omi:auto:unknown',
        'omi:auto:desktop-vertex-',
        'omi:auto:desktop-luna',
    }
    vectors = []
    for lane in sorted(lanes):
        for provider in PROVIDERS:
            vectors.append(
                {
                    'id': f'{lane}/{provider}',
                    'in': {'lane': lane, 'provider': provider or ''},
                    'out': {'mode': cache_policy.lane_cache_policy(lane, provider=provider)},
                }
            )
    return 'cache_policy', ['llm_gateway.gateway.cache_policy.lane_cache_policy'], vectors, {}


def _exact_boundary_system(target_chars: int) -> dict[str, Any]:
    """A system message whose serialized ``[prefix, tools]`` is exactly ``target_chars`` characters."""
    overhead = len(json.dumps([[{'role': 'system', 'content': ''}], None], ensure_ascii=False, separators=(',', ':')))
    return {'role': 'system', 'content': 'x' * (target_chars - overhead)}


CACHE_REQUESTS: dict[str, dict[str, Any]] = {
    'short_prefix': {'messages': [SHORT_SYSTEM, USER]},
    'long_prefix': {'messages': [LONG_SYSTEM, USER]},
    'long_prefix_parts': {'messages': [{'role': 'system', 'content': [{'type': 'text', 'text': LONG_TEXT}]}, USER]},
    'long_prefix_empty_parts': {'messages': [{'role': 'system', 'content': []}, LONG_SYSTEM, USER]},
    'two_system_messages': {'messages': [SHORT_SYSTEM, LONG_SYSTEM, USER]},
    'no_system': {'messages': [USER, {'role': 'assistant', 'content': 'ok'}, USER]},
    'only_system': {'messages': [LONG_SYSTEM]},
    'empty_messages': {'messages': []},
    'marked_part': {
        'messages': [
            SHORT_SYSTEM,
            {
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': LONG_TEXT, 'prompt_cache_breakpoint': {'mode': 'explicit'}},
                    {'type': 'text', 'text': 'volatile tail'},
                ],
            },
            {'role': 'assistant', 'content': 'ok'},
        ]
    },
    'marked_last_part': {
        'messages': [
            {
                'role': 'user',
                'content': [{'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': {'mode': 'explicit'}}],
            },
            USER,
        ]
    },
    'caller_options': {'messages': [LONG_SYSTEM, USER], 'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'}},
    'caller_key': {'messages': [LONG_SYSTEM, USER], 'prompt_cache_key': 'caller-key'},
    'with_tools': {'messages': [LONG_SYSTEM, USER], 'tools': [{'type': 'function', 'function': {'name': 'lookup'}}]},
    'unicode_prefix': {'messages': [{'role': 'system', 'content': 'é你\U0001f600 ' * 1500}, USER]},
    'estimate_1023': {'messages': [_exact_boundary_system(4095), USER]},
    'estimate_1024': {'messages': [_exact_boundary_system(4096), USER]},
    'seed_user_follows_system': {'messages': [LONG_SYSTEM, USER, {'role': 'assistant', 'content': 'ok'}, USER]},
    'seed_assistant_follows_system': {'messages': [LONG_SYSTEM, {'role': 'assistant', 'content': 'ok'}, USER]},
}
CACHE_FULL_GRID = 3  # the first three targets take every request shape
CACHE_CORE_REQUESTS = frozenset(
    {'short_prefix', 'long_prefix', 'caller_key', 'marked_part', 'seed_user_follows_system'}
)
CACHE_TARGETS = (
    ('omi:auto:chat-structured', 'openai', 'gpt-6-luna'),  # explicit
    ('omi:auto:chat-agent', 'openai', 'gpt-6-luna'),  # explicit, seed lane
    ('omi:auto:session-titles', 'openai', 'gpt-6-luna'),  # off, seed lane by name
    ('omi:auto:fair-use', 'openai', 'gpt-6-luna'),  # off
    ('omi:auto:conv-folder', 'openai', 'gpt-6-luna'),  # default implicit
    ('omi:auto:conversation-v3-outline', 'openai', 'gpt-6-luna'),  # explicit behind a kill switch
    ('omi:auto:chat-structured', 'openai', 'gpt-5.6-terra'),  # explicit-cache family by prefix
    ('omi:auto:chat-structured', 'openai', 'gpt-5-nano'),  # no explicit-cache fields
    ('omi:auto:desktop-vertex-flash', 'gemini', 'gemini-2.5-flash'),  # implicit for gemini
    ('omi:auto:desktop-vertex-flash', 'openai', 'gpt-6-luna'),  # explicit for the openai fallback
    ('omi:auto:dream-reasoning', 'gemini', 'gemini-3.8-flash'),  # implicit, seed lane
    ('omi:auto:open-loop-daily-fallback', 'anthropic', 'claude-haiku-5-5'),
)


def cache_plan_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """What the lane policy does to a provider request, at the prefix-size edge and for every mode."""
    vectors = []
    for position, (lane, provider, model) in enumerate(CACHE_TARGETS):
        for name, request in CACHE_REQUESTS.items():
            if position >= CACHE_FULL_GRID and name not in CACHE_CORE_REQUESTS:
                continue
            for switch in (('on', 'off') if lane == cache_policy.OUTLINE_LANE else ('on',)):
                os.environ['LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE'] = switch
                body = {'model': model, **copy.deepcopy(request)}
                before = copy.deepcopy(body)
                cache_policy.apply_lane_cache_policy(body, lane=lane, provider=provider, model=model)
                os.environ.pop('LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE', None)
                decision = body.pop(cache_policy.INTERNAL_POLICY)
                vectors.append(
                    {
                        'id': f'{lane}/{provider}/{model}/{name}/outline_{switch}',
                        'in': {
                            'lane': lane,
                            'provider': provider,
                            'model': model,
                            'request': before,
                            'outline_explicit_cache': switch == 'on',
                        },
                        'out': {'decision': decision, 'request': body},
                    }
                )
    return (
        'cache_plan',
        [
            'llm_gateway.gateway.cache_policy.apply_lane_cache_policy',
            'llm_gateway.gateway.cache_policy.split_prefix',
            'llm_gateway.gateway.cache_policy.estimated_prefix_tokens',
        ],
        vectors,
        {},
    )


def cache_request_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Owner scoping of cache keys, and whether a request asked for a cache read at all."""
    explicit = {'mode': 'explicit', 'ttl': '30m'}
    marked = [
        {'role': 'user', 'content': [{'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': {'mode': 'explicit'}}]}
    ]
    requests: dict[str, dict[str, Any]] = {
        'no_key': {'messages': [USER]},
        'key_only': {'messages': [USER], 'prompt_cache_key': 'gateway-abc'},
        'blank_key': {'messages': [USER], 'prompt_cache_key': '  '},
        'key_not_string': {'messages': [USER], 'prompt_cache_key': 7},
        'explicit_without_marker': {'messages': [USER], 'prompt_cache_key': 'k', 'prompt_cache_options': explicit},
        'explicit_with_marker': {'messages': marked, 'prompt_cache_key': 'k', 'prompt_cache_options': explicit},
        'explicit_messages_not_list': {'messages': 'x', 'prompt_cache_key': 'k', 'prompt_cache_options': explicit},
        'other_options_with_key': {'messages': [USER], 'prompt_cache_key': 'k', 'prompt_cache_options': {'mode': 'x'}},
        'unicode_key': {'messages': [USER], 'prompt_cache_key': 'clé-你'},
    }
    vectors = []
    for name, request in requests.items():
        for owner in (None, '', '["tenant-test-1","uid-test-1"]'):
            body = {**request, cache_policy.INTERNAL_POLICY: {'lane': 'x'}}
            vectors.append(
                {
                    'id': f'provider_request/{name}/owner_{"set" if owner else repr(owner)}',
                    'in': {'kind': 'provider_request', 'request': request, 'owner': owner or ''},
                    'out': {
                        'request': cache_policy.provider_cache_request(body, owner=owner),
                        'cache_requested': accounting.cache_requested_for_openai_request(request),
                    },
                }
            )
    for tenant, uid in (
        (None, None),
        ('tenant-test-1', None),
        (None, 'uid-test-1'),
        ('tenant-test-1', 'uid-test-1'),
        ('t"quote', 'uid-é'),
    ):
        scope = cache_policy.cache_owner_scope(SimpleNamespace(tenant_id=tenant, user_uid=uid))
        vectors.append(
            {
                'id': f'owner_scope/{tenant}/{uid}',
                'in': {'kind': 'owner_scope', 'tenant_id': tenant, 'user_uid': uid or ''},
                'out': {'scope': scope or ''},
            }
        )
    anthropic: dict[str, dict[str, Any]] = {
        'none': {'messages': [USER]},
        'top_level': {'cache_control': {'type': 'ephemeral'}, 'messages': [USER]},
        'system_block_1h': {
            'system': [{'type': 'text', 'text': 's', 'cache_control': {'type': 'ephemeral', 'ttl': '1h'}}]
        },
        'tool_5m': {'tools': [{'name': 't', 'cache_control': {'type': 'ephemeral', 'ttl': '5m'}}]},
        'unknown_ttl_is_5m': {'tools': [{'name': 't', 'cache_control': {'ttl': '2h'}}]},
        'mixed': {
            'tools': [{'name': 't', 'cache_control': {'ttl': '1h'}}],
            'system': [{'type': 'text', 'text': 's', 'cache_control': {}}],
        },
        'cache_control_not_object': {'tools': [{'name': 't', 'cache_control': True}]},
    }
    for name, request in anthropic.items():
        vectors.append(
            {
                'id': f'anthropic/{name}',
                'in': {'kind': 'anthropic', 'request': request},
                'out': {
                    'cache_requested': accounting.cache_requested_for_anthropic_request(request),
                    'cache_write_ttl': accounting.cache_write_ttl_for_anthropic_request(request) or '',
                },
            }
        )
    return (
        'cache_request',
        [
            'llm_gateway.gateway.cache_policy.provider_cache_request',
            'llm_gateway.gateway.cache_policy.cache_owner_scope',
            'llm_gateway.gateway.accounting.cache_requested_for_openai_request',
            'llm_gateway.gateway.accounting.cache_requested_for_anthropic_request',
            'llm_gateway.gateway.accounting.cache_write_ttl_for_anthropic_request',
        ],
        vectors,
        {},
    )


def proactivity_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Worst-case reservation for one attempt. The producer registry is empty in the repo, so use a synthetic row."""
    row = SimpleNamespace(max_output_tokens=512, max_request_bytes=32768)
    original = proactivity_budget.producer_for
    proactivity_budget.producer_for = lambda name: row  # type: ignore[assignment]
    vectors = []
    try:
        for name, step, provider, model, request in (
            (
                'luna_small',
                'generate',
                'openai',
                'gpt-6-luna',
                {'messages': [{'role': 'user', 'content': 'hi'}], 'max_completion_tokens': 64},
            ),
            (
                'luna_max_output',
                'critic',
                'openai',
                'gpt-6-luna',
                {'messages': [{'role': 'user', 'content': 'hi'}], 'max_completion_tokens': 512},
            ),
            (
                'luna_unicode',
                'phrase',
                'openai',
                'gpt-6-luna',
                {'messages': [{'role': 'user', 'content': 'é你\U0001f600' * 50}], 'max_completion_tokens': 1},
            ),
            (
                'luna_large',
                'gate',
                'openai',
                'gpt-6-luna',
                {'messages': [{'role': 'user', 'content': 'x' * 30000}], 'max_completion_tokens': 256},
            ),
            (
                'jev_small',
                'prefilter',
                'openrouter',
                'typesafe/jev-1.13',
                {'state': 'state text', 'questions': {'q': {'type': 'noul', 'instructions': 'i'}}},
            ),
            (
                'jev_large',
                'usefulness',
                'openrouter',
                'typesafe/jev-1.13',
                {'state': 's' * 20000, 'questions': {'q': {'type': 'noul', 'instructions': 'i'}}},
            ),
        ):
            context = SimpleNamespace(producer='synthetic', step=step)
            payload = dict(request, model=model)
            serialized = len(json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode())
            accounting.datetime = _frozen_datetime()  # type: ignore[attr-defined]
            try:
                envelope = proactivity_budget.envelope_for(context, provider, model, dict(request))  # type: ignore[arg-type]
                out: dict[str, Any] = {
                    'worst_case_micro_usd': envelope.worst_case_micro_usd,
                    'rate_card_id': envelope.rate_card_id,
                }
            except proactivity_v2.ProactivityDenied as denied:
                out = {'denied': denied.reason}
            finally:
                import datetime as real

                accounting.datetime = real.datetime  # type: ignore[attr-defined]
            vectors.append(
                {
                    'id': name,
                    'in': {
                        'at': '2026-12-10',
                        'provider': provider,
                        'model': model,
                        'serialized_bytes': serialized,
                        'output_tokens': request.get('max_completion_tokens', 0),
                    },
                    'out': out,
                }
            )
    finally:
        proactivity_budget.producer_for = original  # type: ignore[assignment]
    return 'proactivity_envelope', ['llm_gateway.gateway.proactivity_budget.envelope_for'], vectors, {}


def _frozen_datetime() -> Any:
    import datetime as real

    class Frozen(real.datetime):
        @classmethod
        def now(cls, tz: real.tzinfo | None = None) -> 'Frozen':  # type: ignore[override]
            return cls(2026, 12, 10, 12, 0, tzinfo=real.timezone.utc)

    return Frozen


STATES = (State.ACTIVE, State.INACTIVE, State.UNKNOWN)
ANCHORS = (*ptr.DESKTOP_TEXT_LANES, ptr.DESKTOP_EMBEDDING_MODEL, 'gpt-6-luna')
POLICY_LANES = ('desktop_other', 'macos_legacy_tasks', 'macos_tasks', 'not_a_declared_lane')
PT_ENVS: dict[str, dict[str, Any]] = {
    'none': {'pin': '', 'overrides': {}},
    'prod_old_inactive': {'pin': '', 'overrides': {ptr.PT_MODEL_CURRENT: 'inactive'}},
    'target_auto': {'pin': '', 'overrides': {ptr.PT_MODEL_TARGET: 'auto'}},
    'both_overridden': {'pin': '', 'overrides': {ptr.PT_MODEL_CURRENT: 'active', ptr.PT_MODEL_TARGET: 'unknown'}},
    'target_forced_inactive': {'pin': '', 'overrides': {ptr.PT_MODEL_TARGET: 'inactive'}},
    'pin_current': {'pin': ptr.PT_MODEL_CURRENT, 'overrides': {}},
    'pin_target': {'pin': ptr.PT_MODEL_TARGET, 'overrides': {}},
    'pin_current_target_auto': {'pin': ptr.PT_MODEL_CURRENT, 'overrides': {ptr.PT_MODEL_TARGET: 'auto'}},
    'pin_non_reservation': {'pin': 'gemini-3.1-flash-lite', 'overrides': {}},
}


def _environment(env: dict[str, Any]) -> dict[str, str]:
    values: dict[str, str] = {}
    if env['pin']:
        values[ptr.PT_MODEL_OVERRIDE_ENV] = env['pin']
    if env['overrides']:
        values[reservations.STATE_OVERRIDE_ENV] = json.dumps(env['overrides'])
    return values


def _states(old: State, target: State) -> dict[str, State]:
    return {ptr.PT_MODEL_CURRENT: old, ptr.PT_MODEL_TARGET: target}


def _wire_states(states: dict[str, State]) -> dict[str, str]:
    return {model: state.value for model, state in sorted(states.items())}


class _Policy(VertexPTPolicyMixin):
    """The mixin with only the state its decisions read."""

    _pt_model_override_env = ptr.PT_MODEL_OVERRIDE_ENV
    _overflow_model_override_env = ptr.OVERFLOW_MODEL_OVERRIDE_ENV
    _overflow_enabled_env = ptr.OVERFLOW_ENABLED_ENV
    _multi_region_location_env = ptr.MULTI_REGION_LOCATION_ENV
    _project_env = 'GOOGLE_CLOUD_PROJECT'
    _location_env = ptr.REGIONAL_LOCATION_ENV

    def __init__(self, states: dict[str, State], *, lane: str = 'desktop_other', dream: str = '') -> None:
        self._reservation_state_context = ContextVar('vector_states', default=dict(states))
        self._model_unavailable_at = {}
        request: dict[str, Any] = {'_vertex_policy_lane': lane}
        if dream:
            request = {
                '_gateway_cache_policy': {'lane': 'omi:auto:dream-reasoning'},
                '_dream_capacity_mode': dream,
                'google': {'dream_owner_allowlisted': True},
            }
        self._cache_context = ContextVar('vector_cache', default=(request, 'uid-test-1', SimpleNamespace()))


@contextlib.contextmanager
def _env(values: dict[str, str]):
    keys = (ptr.PT_MODEL_OVERRIDE_ENV, reservations.STATE_OVERRIDE_ENV, 'DREAM_ON_DEMAND_ENABLED')
    saved = {key: os.environ.pop(key, None) for key in keys}
    os.environ.update(values)
    try:
        yield
    finally:
        for key in keys:
            os.environ.pop(key, None)
            if saved[key] is not None:
                os.environ[key] = saved[key]  # type: ignore[assignment]


def pt_states_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Operator pins and overrides over observed states, then the cutover rule."""
    vectors = []
    for env_name, env in PT_ENVS.items():
        environment = _environment(env)
        for old in STATES:
            for target in STATES:
                observed = _states(old, target)
                effective = effective_states(observed, environment)
                cutover = ptr.cutover_states(observed, effective, env=environment)
                vectors.append(
                    {
                        'id': f'{env_name}/old_{old.value}/target_{target.value}',
                        'in': {'observed': _wire_states(observed), 'pin': env['pin'], 'overrides': env['overrides']},
                        'out': {'effective': _wire_states(effective), 'cutover': _wire_states(cutover)},
                    }
                )
    return (
        'pt_states',
        [
            'utils.llm.vertex_reservation_state.effective_states',
            'utils.llm.vertex_pt_routing.cutover_states',
        ],
        vectors,
        {},
    )


def pt_action_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Every anchor x both orders' states x product lanes x operator pin."""
    vectors = []
    for anchor in ANCHORS:
        for old in STATES:
            for target in STATES:
                for lane in POLICY_LANES:
                    for override in ('', ptr.PT_MODEL_TARGET, 'gemini-3.1-flash-lite'):
                        try:
                            action = ptr.managed_generation_action(
                                anchor, _states(old, target), override=override, lane=lane
                            )
                            out: dict[str, Any] = {'kind': action.kind, 'model': action.model}
                        except ValueError:
                            out = {'invalid_pin': True}
                        vectors.append(
                            {
                                'id': f'{anchor}/old_{old.value}/target_{target.value}/{lane}/pin_{override or "none"}',
                                'in': {
                                    'anchor': anchor,
                                    'states': _wire_states(_states(old, target)),
                                    'lane': lane,
                                    'pin': override,
                                },
                                'out': out,
                            }
                        )
    return 'pt_action', ['utils.llm.vertex_pt_routing.managed_generation_action'], vectors, {}


def pt_plan_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """The attempt plan the Vertex adapter gets: observed states and switches in, model and capacity out."""
    vectors = []
    cases = [(anchor, '', 'desktop_other', env_name) for anchor in ANCHORS for env_name in PT_ENVS]
    cases += [
        (anchor, '', 'macos_legacy_tasks', env_name)
        for anchor in ANCHORS
        for env_name in ('none', 'prod_old_inactive', 'pin_target')
    ]
    cases += [
        (anchor, dream, 'desktop_other', 'none')
        for anchor in (ptr.PT_MODEL_TARGET, ptr.PT_MODEL_CURRENT)
        for dream in ('reserved', 'on_demand')
    ]
    for anchor, dream, lane, env_name in cases:
        env = PT_ENVS[env_name]
        for old in STATES:
            for target in STATES:
                observed = _states(old, target)
                with _env({**_environment(env), 'DREAM_ON_DEMAND_ENABLED': 'true'}):
                    try:
                        plan = _Policy(observed, lane=lane, dream=dream)._attempt_plan(anchor)
                        out: dict[str, Any] = {
                            'plan': [{'model': model, 'capacity': capacity} for model, capacity in plan]
                        }
                    except ProviderFailure as failure:
                        out = {'failure_class': failure.failure_class.value}
                vectors.append(
                    {
                        'id': f'{anchor}/dream_{dream or "no"}/{lane}/{env_name}/old_{old.value}/target_{target.value}',
                        'in': {
                            'anchor': anchor,
                            'dream_mode': dream,
                            'lane': lane,
                            'observed': _wire_states(observed),
                            'pin': env['pin'],
                            'overrides': env['overrides'],
                        },
                        'out': out,
                    }
                )
    return 'pt_plan', ['llm_gateway.gateway.vertex_pt_policy.VertexPTPolicyMixin._attempt_plan'], vectors, {}


def pt_guard_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """The dispatch guard and the retiring-stream hold, for every model and state pair."""
    models = (*ptr.DESKTOP_TEXT_LANES, ptr.DESKTOP_EMBEDDING_MODEL, 'gpt-6-luna', 'gemini-flashlight', 'x-gemini-flash')
    state_choices: tuple[State | None, ...] = (*STATES, None)
    vectors = []
    for model in models:
        for dream in ('', 'reserved'):
            for old in state_choices:
                for target in state_choices:
                    states = {
                        key: value
                        for key, value in ((ptr.PT_MODEL_CURRENT, old), (ptr.PT_MODEL_TARGET, target))
                        if value is not None
                    }
                    with _env({'DREAM_ON_DEMAND_ENABLED': 'true'}):
                        policy = _Policy(states, dream=dream)
                        try:
                            policy._guard_managed_cutover(model, ptr.REQUEST_TYPE_DEDICATED)
                            blocked = False
                        except ProviderFailure:
                            blocked = True
                        hold = policy._hold_retiring_stream(model)
                    vectors.append(
                        {
                            'id': f'{model}/dream_{dream or "no"}/old_{old.value if old else "absent"}'
                            f'/target_{target.value if target else "absent"}',
                            'in': {'model': model, 'dream': bool(dream), 'states': _wire_states(states)},
                            'out': {'blocked': blocked, 'hold_retiring_stream': hold},
                        }
                    )
    return (
        'pt_guard',
        [
            'llm_gateway.gateway.vertex_pt_policy.VertexPTPolicyMixin._guard_managed_cutover',
            'llm_gateway.gateway.vertex_pt_policy.VertexPTPolicyMixin._hold_retiring_stream',
        ],
        vectors,
        {},
    )


MESSAGES: dict[str, str] = {
    'empty': '',
    'pt_exhausted': 'Resource exhausted: Provisioned Throughput quota exceeded',
    'dedicated_upper': 'DEDICATED capacity is saturated',
    'generic_rate_limit': 'Quota exceeded for requests per minute',
    'pt_not_found': 'No provisioned throughput order was found; resource not found',
    'pt_not_configured': 'dedicated endpoint is not configured for this project',
    'pt_does_not_exist': 'Provisioned throughput does not exist',
    'no_provisioned': 'There is no provisioned capacity for dedicated requests',
    'publisher_model': 'Publisher Model `projects/p/locations/us-central1/publishers/google/models/m` was not found',
    'model_not_found_other': 'Model was not found',
    'invalid_argument': 'Invalid JSON payload received. Unknown name "foo"',
    'json_error_body': json.dumps(
        {'error': {'code': 429, 'message': 'provisioned throughput is exhausted', 'status': 'RESOURCE_EXHAUSTED'}}
    ),
}
STATUSES = (200, 400, 401, 403, 404, 408, 409, 429, 499, 500, 503)


def pt_failure_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """How a Vertex response is classified: capacity signatures, recovery and the 4xx failure class."""
    vectors = []
    for name, message in MESSAGES.items():
        preview = message.encode()
        for status in STATUSES:
            for capacity in (ptr.REQUEST_TYPE_DEDICATED, ptr.REQUEST_TYPE_SHARED):
                for dream in ('', 'reserved'):
                    with _env({'DREAM_ON_DEMAND_ENABLED': 'true'}):
                        policy = _Policy(_states(State.ACTIVE, State.UNKNOWN), dream=dream)
                        try:
                            policy._recovery_attempts(ptr.PT_MODEL_CURRENT, status, preview, capacity=capacity)
                            unavailable = False
                        except ProviderFailure:
                            unavailable = True
                        printed = io.StringIO()
                        with contextlib.redirect_stdout(printed):
                            policy._observe_attempt(ptr.PT_MODEL_CURRENT, capacity, status, preview)
                    logged = json.loads(printed.getvalue()) if printed.getvalue().strip() else {}
                    vectors.append(
                        {
                            'id': f'{name}/{status}/{capacity}/dream_{dream or "no"}',
                            'in': {'status': status, 'message': message, 'capacity': capacity, 'dream': bool(dream)},
                            'out': {
                                'exhausted': ptr.is_provisioned_capacity_exhausted(status, message),
                                'absent': ptr.is_provisioned_capacity_absent(status, message),
                                'model_unavailable': ptr.is_model_unavailable(status, message),
                                'reserved_capacity_unavailable': unavailable,
                                'failure_class_4xx': logged.get('failure_class', ''),
                            },
                        }
                    )
    return (
        'pt_failure',
        [
            'utils.llm.vertex_pt_routing.is_provisioned_capacity_exhausted',
            'utils.llm.vertex_pt_routing.is_provisioned_capacity_absent',
            'utils.llm.vertex_pt_routing.is_model_unavailable',
            'llm_gateway.gateway.vertex_pt_policy.VertexPTPolicyMixin._recovery_attempts',
            'llm_gateway.gateway.vertex_pt_policy.VertexPTPolicyMixin._observe_attempt',
        ],
        vectors,
        {},
    )


GENERATORS = (
    cache_policy_vectors,
    cache_plan_vectors,
    cache_request_vectors,
    proactivity_vectors,
    pt_states_vectors,
    pt_action_vectors,
    pt_plan_vectors,
    pt_guard_vectors,
    pt_failure_vectors,
)
