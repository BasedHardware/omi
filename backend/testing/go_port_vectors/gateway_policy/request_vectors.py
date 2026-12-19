"""Vectors for request validation, output budgets, backoff and Flex admission."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

from common import rejection

from llm_gateway.gateway import executor
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.errors import GatewayError
from llm_gateway.gateway.output_budget import apply_output_budget, completion_size_bucket, output_budget_bucket
from llm_gateway.gateway.resolver import ResolvedRoute
from llm_gateway.gateway.schemas import CredentialMode, OutputBudgetPolicy
from llm_gateway.gateway.validator import (
    validate_chat_completion_request,
    validate_embedding_request,
    validate_systemone_request,
)

USER = {'role': 'user', 'content': 'hello'}
STRUCTURED = 'omi:auto:chat-structured'  # json_schema, no tools, no streaming
PLAIN = 'omi:auto:public-shared-conversation-chat'  # no structured output, no tools, no streaming
AGENT = 'omi:auto:chat-agent'  # tools and streaming
FLEX = 'omi:auto:memory-l2-flex'
SCHEMA = {'type': 'json_schema', 'json_schema': {'name': 'answer', 'schema': {'type': 'object'}}}

CHAT_CASES: dict[str, tuple[str, dict[str, Any]]] = {
    'ok_minimal': (STRUCTURED, {'messages': [USER]}),
    'messages_missing': (STRUCTURED, {}),
    'messages_empty': (STRUCTURED, {'messages': []}),
    'messages_not_list': (STRUCTURED, {'messages': {'role': 'user'}}),
    'message_not_object': (STRUCTURED, {'messages': [USER, 'hi']}),
    'role_missing': (STRUCTURED, {'messages': [{'content': 'x'}]}),
    'role_empty': (STRUCTURED, {'messages': [{'role': '', 'content': 'x'}]}),
    'role_number': (STRUCTURED, {'messages': [{'role': 5, 'content': 'x'}]}),
    'content_missing_user': (STRUCTURED, {'messages': [{'role': 'user'}]}),
    'content_null_user': (STRUCTURED, {'messages': [{'role': 'user', 'content': None}]}),
    'content_missing_assistant_filled': (STRUCTURED, {'messages': [USER, {'role': 'assistant', 'tool_calls': []}]}),
    'content_null_assistant_filled': (STRUCTURED, {'messages': [USER, {'role': 'assistant', 'content': None}]}),
    'content_number': (STRUCTURED, {'messages': [{'role': 'user', 'content': 5}]}),
    'content_empty_list': (STRUCTURED, {'messages': [{'role': 'user', 'content': []}]}),
    'content_empty_string': (STRUCTURED, {'messages': [{'role': 'user', 'content': ''}]}),
    'content_text_part': (STRUCTURED, {'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'a'}]}]}),
    'content_text_part_not_string': (
        STRUCTURED,
        {'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 1}]}]},
    ),
    'content_image_part': (
        STRUCTURED,
        {
            'messages': [
                {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'https://example.test/a.png'}}]}
            ]
        },
    ),
    'content_image_part_no_url': (
        STRUCTURED,
        {'messages': [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {}}]}]},
    ),
    'content_file_part': (
        STRUCTURED,
        {'messages': [{'role': 'user', 'content': [{'type': 'file', 'file': {'file_id': 'file-1'}}]}]},
    ),
    'content_file_part_no_id': (
        STRUCTURED,
        {'messages': [{'role': 'user', 'content': [{'type': 'file', 'file': {}}]}]},
    ),
    'content_audio_part': (STRUCTURED, {'messages': [{'role': 'user', 'content': [{'type': 'input_audio'}]}]}),
    'content_part_not_object': (STRUCTURED, {'messages': [{'role': 'user', 'content': ['text']}]}),
    'breakpoint_ok': (
        STRUCTURED,
        {
            'messages': [
                {
                    'role': 'user',
                    'content': [{'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': {'mode': 'explicit'}}],
                }
            ]
        },
    ),
    'breakpoint_bad_mode': (
        STRUCTURED,
        {
            'messages': [
                {
                    'role': 'user',
                    'content': [{'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': {'mode': 'auto'}}],
                }
            ]
        },
    ),
    'breakpoint_extra_key': (
        STRUCTURED,
        {
            'messages': [
                {
                    'role': 'user',
                    'content': [
                        {'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': {'mode': 'explicit', 'ttl': '1h'}}
                    ],
                }
            ]
        },
    ),
    'breakpoint_not_object': (
        STRUCTURED,
        {'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': True}]}]},
    ),
    'bad_part_before_bad_breakpoint': (
        STRUCTURED,
        {
            'messages': [
                {
                    'role': 'user',
                    'content': [{'type': 'video'}, {'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': 1}],
                }
            ]
        },
    ),
    'bad_breakpoint_before_bad_part': (
        STRUCTURED,
        {
            'messages': [
                {
                    'role': 'user',
                    'content': [{'type': 'text', 'text': 'a', 'prompt_cache_breakpoint': 1}, {'type': 'video'}],
                }
            ]
        },
    ),
    'stream_on_non_streaming_lane': (STRUCTURED, {'messages': [USER], 'stream': True}),
    'stream_string_true': (STRUCTURED, {'messages': [USER], 'stream': 'true'}),
    'stream_one': (STRUCTURED, {'messages': [USER], 'stream': 1}),
    'stream_on_streaming_lane': (AGENT, {'messages': [USER], 'stream': True}),
    'tools_on_lane_without_tools': (STRUCTURED, {'messages': [USER], 'tools': []}),
    'tools_null_on_lane_without_tools': (STRUCTURED, {'messages': [USER], 'tools': None}),
    'tools_on_tools_lane': (AGENT, {'messages': [USER], 'tools': [{'type': 'function'}], 'tool_choice': 'auto'}),
    'tool_choice_null': (STRUCTURED, {'messages': [USER], 'tool_choice': None}),
    'tool_choice_none': (STRUCTURED, {'messages': [USER], 'tool_choice': 'none'}),
    'tool_choice_object': (STRUCTURED, {'messages': [USER], 'tool_choice': {'type': 'function'}}),
    'stream_wins_over_bad_messages': (STRUCTURED, {'stream': True}),
    'response_format_null': (STRUCTURED, {'messages': [USER], 'response_format': None}),
    'response_format_string': (STRUCTURED, {'messages': [USER], 'response_format': 'json'}),
    'response_format_json_schema': (STRUCTURED, {'messages': [USER], 'response_format': SCHEMA}),
    'response_format_json_object': (STRUCTURED, {'messages': [USER], 'response_format': {'type': 'json_object'}}),
    'response_format_json_object_plain_lane': (PLAIN, {'messages': [USER], 'response_format': {'type': 'json_object'}}),
    'response_format_json_schema_plain_lane': (PLAIN, {'messages': [USER], 'response_format': SCHEMA}),
    'response_format_text': (STRUCTURED, {'messages': [USER], 'response_format': {'type': 'text'}}),
    'response_format_no_type': (STRUCTURED, {'messages': [USER], 'response_format': {}}),
    'response_format_schema_missing': (STRUCTURED, {'messages': [USER], 'response_format': {'type': 'json_schema'}}),
    'response_format_name_missing': (
        STRUCTURED,
        {'messages': [USER], 'response_format': {'type': 'json_schema', 'json_schema': {'schema': {}}}},
    ),
    'response_format_name_blank': (
        STRUCTURED,
        {'messages': [USER], 'response_format': {'type': 'json_schema', 'json_schema': {'name': ' ', 'schema': {}}}},
    ),
    'response_format_schema_not_object': (
        STRUCTURED,
        {'messages': [USER], 'response_format': {'type': 'json_schema', 'json_schema': {'name': 'a', 'schema': []}}},
    ),
    'unknown_param': (STRUCTURED, {'messages': [USER], 'zeta': 1, 'alpha': 2}),
    'metadata_is_local': (STRUCTURED, {'messages': [USER], 'metadata': {'feature': 'x'}}),
    'forwarded_all': (
        STRUCTURED,
        {
            'messages': [USER],
            'temperature': 0.7,
            'top_p': 1,
            'seed': 3,
            'user': 'u',
            'stop': ['x'],
            'n': 1,
            'max_tokens': 64,
            'max_completion_tokens': 64,
            'reasoning_effort': 'low',
            'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'},
            'prompt_cache_key': 'k',
            'google': {'thinking_config': {'thinking_budget': 0}},
        },
    ),
    'max_tokens_zero': (STRUCTURED, {'messages': [USER], 'max_tokens': 0}),
    'max_tokens_negative': (STRUCTURED, {'messages': [USER], 'max_tokens': -5}),
    'max_tokens_bool': (STRUCTURED, {'messages': [USER], 'max_tokens': True}),
    'max_tokens_float': (STRUCTURED, {'messages': [USER], 'max_tokens': 64.0}),
    'max_tokens_string': (STRUCTURED, {'messages': [USER], 'max_tokens': '64'}),
    'max_tokens_null': (STRUCTURED, {'messages': [USER], 'max_tokens': None}),
    'max_completion_tokens_zero': (STRUCTURED, {'messages': [USER], 'max_completion_tokens': 0}),
    'max_tokens_mismatch': (STRUCTURED, {'messages': [USER], 'max_tokens': 64, 'max_completion_tokens': 65}),
    'max_tokens_bad_and_mismatch': (STRUCTURED, {'messages': [USER], 'max_tokens': 0, 'max_completion_tokens': 65}),
    'cache_options_wrong_ttl': (
        STRUCTURED,
        {'messages': [USER], 'prompt_cache_options': {'mode': 'explicit', 'ttl': '1h'}},
    ),
    'cache_options_extra_key': (
        STRUCTURED,
        {'messages': [USER], 'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m', 'x': 1}},
    ),
    'cache_options_null': (STRUCTURED, {'messages': [USER], 'prompt_cache_options': None}),
    'cache_options_string': (STRUCTURED, {'messages': [USER], 'prompt_cache_options': 'explicit'}),
    'effort_unknown': (STRUCTURED, {'messages': [USER], 'reasoning_effort': 'extreme'}),
    'effort_null': (STRUCTURED, {'messages': [USER], 'reasoning_effort': None}),
    'effort_number': (STRUCTURED, {'messages': [USER], 'reasoning_effort': 1}),
    'effort_max': (STRUCTURED, {'messages': [USER], 'reasoning_effort': 'max'}),
    'service_tier_flex_on_flex_lane': (FLEX, {'messages': [USER], 'service_tier': 'flex'}),
    'service_tier_flex_on_other_lane': (STRUCTURED, {'messages': [USER], 'service_tier': 'flex'}),
    'service_tier_priority': (FLEX, {'messages': [USER], 'service_tier': 'priority'}),
    'service_tier_null': (FLEX, {'messages': [USER], 'service_tier': None}),
    'limits_before_cache_options': (
        STRUCTURED,
        {'messages': [USER], 'max_tokens': 0, 'prompt_cache_options': 'x', 'reasoning_effort': 'zz'},
    ),
    'cache_options_before_effort': (
        STRUCTURED,
        {'messages': [USER], 'prompt_cache_options': 'x', 'reasoning_effort': 'zz'},
    ),
    'unknown_param_before_limits': (STRUCTURED, {'messages': [USER], 'max_tokens': 0, 'bogus': 1}),
    'response_format_before_unknown_param': (STRUCTURED, {'messages': [USER], 'response_format': 'x', 'bogus': 1}),
}


def chat_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    vectors = []
    for name, (lane_id, fields) in CHAT_CASES.items():
        body = {'model': lane_id, **fields}
        try:
            validated = validate_chat_completion_request(body, config.lanes[lane_id])
            out: dict[str, Any] = {
                'model': validated.model,
                'messages': list(validated.messages),
                'response_format': validated.response_format,
                'forwarded': dict(sorted(validated.forwarded_params.items())),
            }
        except GatewayError as error:
            out = {'rejection': rejection(error)}
        vectors.append({'id': name, 'in': {'lane': lane_id, 'body': body}, 'out': out})
    return 'validate_chat', ['llm_gateway.gateway.validator.validate_chat_completion_request'], vectors, {}


EMBEDDING_CASES: dict[str, dict[str, Any]] = {
    'string_input': {'input': 'alpha'},
    'empty_string_input': {'input': ''},
    'list_input': {'input': ['alpha', 'beta']},
    'empty_list': {'input': []},
    'list_with_empty_item': {'input': ['alpha', '']},
    'list_with_number': {'input': ['alpha', 3]},
    'input_missing': {},
    'input_number': {'input': 3},
    'input_at_limit': {'input': ['x'] * 2048},
    'input_over_limit': {'input': ['x'] * 2049},
    'unknown_params': {'input': 'a', 'zeta': 1, 'dimensions': 256},
    'metadata_allowed': {'input': 'a', 'metadata': {'k': 'v'}},
    'task_type': {'input': 'a', 'task_type': ' RETRIEVAL_QUERY ', 'title': ' A title '},
    'task_type_blank': {'input': 'a', 'task_type': '  '},
    'task_type_number': {'input': 'a', 'task_type': 4},
    'title_blank': {'input': 'a', 'title': ''},
    'model_blank': {'model': ' ', 'input': 'a'},
    'bad_input_before_unknown_param': {'input': 3, 'zeta': 1},
}

NOUL = {'type': 'noul', 'instructions': 'Is it relevant?'}
SYSTEMONE_CASES: dict[str, dict[str, Any]] = {
    'ok_noul': {'state': 's', 'questions': {'relevant': NOUL}},
    'ok_noul_criteria': {'state': 's', 'questions': {'q': {**NOUL, 'criteria': {'true': 'yes', 'false': 'no'}}}},
    'noul_criteria_bad_key': {'state': 's', 'questions': {'q': {**NOUL, 'criteria': {'maybe': 'x'}}}},
    'noul_criteria_blank_text': {'state': 's', 'questions': {'q': {**NOUL, 'criteria': {'true': ' '}}}},
    'noul_criteria_list': {'state': 's', 'questions': {'q': {**NOUL, 'criteria': ['a', 'b']}}},
    'ok_choice': {
        'state': 's',
        'questions': {'q': {'type': 'choice', 'instructions': 'i', 'criteria': {'a': 'A', 'b': 'B'}}},
    },
    'choice_one_option': {
        'state': 's',
        'questions': {'q': {'type': 'choice', 'instructions': 'i', 'criteria': {'a': 'A'}}},
    },
    'choice_missing_criteria': {'state': 's', 'questions': {'q': {'type': 'choice', 'instructions': 'i'}}},
    'choice_at_limit': {
        'state': 's',
        'questions': {'q': {'type': 'choice', 'instructions': 'i', 'criteria': {f'o{i}': 'x' for i in range(255)}}},
    },
    'choice_over_limit': {
        'state': 's',
        'questions': {'q': {'type': 'choice', 'instructions': 'i', 'criteria': {f'o{i}': 'x' for i in range(256)}}},
    },
    'ok_score': {'state': 's', 'questions': {'q': {'type': 'score', 'instructions': 'i', 'criteria': ['low', 'high']}}},
    'score_one_rung': {'state': 's', 'questions': {'q': {'type': 'score', 'instructions': 'i', 'criteria': ['low']}}},
    'score_eleven_rungs': {
        'state': 's',
        'questions': {'q': {'type': 'score', 'instructions': 'i', 'criteria': [str(i) for i in range(11)]}},
    },
    'score_ten_rungs': {
        'state': 's',
        'questions': {'q': {'type': 'score', 'instructions': 'i', 'criteria': [str(i) for i in range(10)]}},
    },
    'score_blank_rung': {
        'state': 's',
        'questions': {'q': {'type': 'score', 'instructions': 'i', 'criteria': ['a', ' ']}},
    },
    'score_map_criteria': {
        'state': 's',
        'questions': {'q': {'type': 'score', 'instructions': 'i', 'criteria': {'a': 'b'}}},
    },
    'type_unknown': {'state': 's', 'questions': {'q': {'type': 'rank', 'instructions': 'i'}}},
    'type_missing': {'state': 's', 'questions': {'q': {'instructions': 'i'}}},
    'instructions_blank': {'state': 's', 'questions': {'q': {'type': 'noul', 'instructions': ' '}}},
    'question_extra_field': {'state': 's', 'questions': {'q': {**NOUL, 'weight': 1, 'aaa': 2}}},
    'question_not_object': {'state': 's', 'questions': {'q': 'noul'}},
    'question_name_blank': {'state': 's', 'questions': {' ': NOUL}},
    'questions_empty': {'state': 's', 'questions': {}},
    'questions_list': {'state': 's', 'questions': [NOUL]},
    'questions_missing': {'state': 's'},
    'questions_at_limit': {'state': 's', 'questions': {f'q{i}': NOUL for i in range(16)}},
    'questions_over_limit': {'state': 's', 'questions': {f'q{i}': NOUL for i in range(17)}},
    'first_bad_question_wins_in_request_order': {
        'state': 's',
        'questions': {'zebra': {'type': 'rank', 'instructions': 'i'}, 'apple': 'bad'},
    },
    'state_missing': {'questions': {'q': NOUL}},
    'state_blank': {'state': '  ', 'questions': {'q': NOUL}},
    'state_number': {'state': 3, 'questions': {'q': NOUL}},
    'state_at_limit': {'state': 'x' * 96000, 'questions': {'q': NOUL}},
    'state_over_limit': {'state': 'x' * 96001, 'questions': {'q': NOUL}},
    'state_at_limit_multibyte': {'state': 'é' * 96000, 'questions': {'q': NOUL}},
    'unknown_params': {'state': 's', 'questions': {'q': NOUL}, 'zeta': 1, 'beta': 2},
    'metadata_allowed': {'state': 's', 'questions': {'q': NOUL}, 'metadata': {}},
    'model_missing': {'model': None, 'state': 's', 'questions': {'q': NOUL}},
    'unknown_param_before_state': {'state': '', 'zeta': 1},
}


def embedding_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    lane = config.lanes['omi:auto:openai-embeddings']
    vectors = []
    for name, fields in EMBEDDING_CASES.items():
        body = {'model': lane.lane_id, **fields}
        try:
            validated = validate_embedding_request(body, lane)
            out: dict[str, Any] = {
                'model': validated.model,
                'input_count': len(validated.inputs),
                'first_input': validated.inputs[0],
                'task_type': validated.task_type or '',
                'title': validated.title or '',
            }
        except GatewayError as error:
            out = {'rejection': rejection(error)}
        vectors.append({'id': name, 'in': {'body': body}, 'out': out})
    return 'validate_embedding', ['llm_gateway.gateway.validator.validate_embedding_request'], vectors, {}


def systemone_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    vectors = []
    for name, fields in SYSTEMONE_CASES.items():
        body = {'model': 'omi:auto:jev-decisions', **fields}
        questions = body.get('questions')
        try:
            validated = validate_systemone_request(body)
            out: dict[str, Any] = {
                'model': validated.model,
                'state_chars': len(validated.state),
                'questions': list(validated.questions),
            }
        except GatewayError as error:
            out = {'rejection': rejection(error)}
        vectors.append(
            {
                'id': name,
                # JSON object order is the order Python iterates; Go receives it explicitly.
                'in': {'body': body, 'question_order': list(questions) if isinstance(questions, dict) else []},
                'out': out,
            }
        )
    return 'validate_systemone', ['llm_gateway.gateway.validator.validate_systemone_request'], vectors, {}


def output_budget_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    vectors = []
    requests: dict[str, dict[str, Any]] = {
        'no_caller_limit': {},
        'max_completion_tokens': {'max_completion_tokens': 100},
        'max_tokens': {'max_tokens': 200},
        'both_prefers_completion': {'max_tokens': 200, 'max_completion_tokens': 100},
        'bool_is_not_a_limit': {'max_completion_tokens': True, 'max_tokens': False},
        'bool_completion_falls_to_max_tokens': {'max_completion_tokens': True, 'max_tokens': 300},
        'float_is_not_a_limit': {'max_completion_tokens': 100.0},
        'string_is_not_a_limit': {'max_tokens': '100'},
        'null_is_not_a_limit': {'max_tokens': None},
        'zero_is_a_limit': {'max_tokens': 0},
        'negative_is_a_limit': {'max_completion_tokens': -1},
    }
    for name, request in requests.items():
        for policy in (0, 1, 512, 8192):
            provider_request, decision = apply_output_budget(
                request, OutputBudgetPolicy(max_completion_tokens=policy) if policy else None
            )
            vectors.append(
                {
                    'id': f'apply/{name}/policy_{policy}',
                    'in': {'kind': 'apply', 'request': request, 'route_max_completion_tokens': policy},
                    'out': {
                        'source': decision.source,
                        'max_completion_tokens': decision.max_completion_tokens,
                        'request': provider_request,
                    },
                }
            )
    for value in (
        None,
        -1,
        0,
        1,
        63,
        64,
        65,
        128,
        129,
        256,
        257,
        512,
        513,
        1024,
        1025,
        2048,
        2049,
        4096,
        4097,
        8192,
        8193,
        16384,
        16385,
        10**9,
    ):
        vectors.append(
            {
                'id': f'bucket/{value}',
                'in': {'kind': 'bucket', 'value': value},
                'out': {'output_budget': output_budget_bucket(value), 'completion_size': completion_size_bucket(value)},
            }
        )
    return (
        'output_budget',
        [
            'llm_gateway.gateway.output_budget.apply_output_budget',
            'llm_gateway.gateway.output_budget.output_budget_bucket',
            'llm_gateway.gateway.output_budget.completion_size_bucket',
        ],
        vectors,
        {},
    )


def backoff_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    vectors = []
    for attempt in (-1, 0, 1, 2, 5, 6, 17, 40):
        for retry_after in (None, -1.0, 0.0, 0.5, 61.0):
            for remaining in (-1.0, 0.0, 0.25, 30.0, 120.0):
                for jitter in (0.0, 0.37, 1.0):
                    delay = executor.provider_429_backoff_seconds(
                        attempt=attempt,
                        retry_after_seconds=retry_after,
                        remaining_budget_seconds=remaining,
                        random_uniform=lambda low, high, drawn=jitter: drawn,
                    )
                    vectors.append(
                        {
                            'id': f'attempt_{attempt}/retry_after_{retry_after}/remaining_{remaining}/jitter_{jitter}',
                            'in': {
                                'attempt': attempt,
                                'retry_after_ms': None if retry_after is None else int(retry_after * 1000),
                                'remaining_ms': int(remaining * 1000),
                                'jitter_ms': int(jitter * 1000),
                            },
                            'out': {'delay_ms': round(delay * 1000)},
                        }
                    )
    return 'backoff', ['llm_gateway.gateway.executor.provider_429_backoff_seconds'], vectors, {}


def _resolved(config: GatewayConfig, lane_id: str, fields: dict[str, Any]) -> ResolvedRoute:
    lane = config.lanes[lane_id]
    route = config.route_artifacts[lane.active_route]
    forwarded = SimpleNamespace(forwarded_params=dict(fields))
    return ResolvedRoute(lane=lane, active_route=route, last_known_good_route=route, validated_request=forwarded)  # type: ignore[arg-type]


FLEX_ENVS: dict[str, dict[str, str]] = {
    'defaults': {},
    'flex_first_off': {'LLM_GATEWAY_FLEX_FIRST_LANES': 'off'},
    'flex_first_empty': {'LLM_GATEWAY_FLEX_FIRST_LANES': ''},
    'flex_first_named': {'LLM_GATEWAY_FLEX_FIRST_LANES': 'omi:auto:memories, omi:auto:conv-structure,'},
    'outline_on': {'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX': 'on'},
    'outline_off': {'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX': 'off'},
    'summary_on': {'LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX': 'on'},
    'outline_and_summary_on': {
        'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX': 'on',
        'LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX': 'yes',
    },
    'outline_on_flex_first_off': {
        'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX': 'true',
        'LLM_GATEWAY_FLEX_FIRST_LANES': 'none',
    },
}
FLEX_DETAIL_LANES = frozenset(
    {
        'omi:auto:conv-structure',
        'omi:auto:memory-l1',
        'omi:auto:conversation-v3-outline',
        'omi:auto:conversation-v3-summary',
        'omi:auto:conversation-v3-summary-open',
        'omi:auto:dream-reasoning',
        'omi:auto:memories',
        'omi:auto:desktop-vertex-flash',
        'omi:auto:open-loop-daily-fallback',
    }
)
FLEX_ENV_KEYS = (
    'LLM_GATEWAY_FLEX_FIRST_LANES',
    'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX',
    'LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX',
    'LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS',
)


def _with_env(values: dict[str, str]) -> None:
    for key in FLEX_ENV_KEYS:
        os.environ.pop(key, None)
    os.environ.update(values)


def flex_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Flex admission for every lane, and the Flex attempt timeout at its edges."""
    request_shapes: dict[str, dict[str, Any]] = {
        'plain': {},
        'caller_service_tier': {'service_tier': 'flex'},
        'tools': {'tools': [{'type': 'function'}]},
        'empty_tools': {'tools': []},
        'stream': {'stream': True},
    }
    vectors = []
    for env_name, env in FLEX_ENVS.items():
        _with_env(env)
        for lane_id in sorted(config.lanes):
            for shape, fields in request_shapes.items():
                for mode in CredentialMode:
                    for cap in (None, 1):
                        ordinary = shape == 'plain' and mode == CredentialMode.OMI_PAID and cap is None
                        if not ordinary and (env_name != 'defaults' or lane_id not in FLEX_DETAIL_LANES):
                            continue
                        resolved = _resolved(config, lane_id, fields)
                        route = resolved.active_route
                        credentials = SimpleNamespace(mode=mode)
                        vectors.append(
                            {
                                'id': f'applies/{env_name}/{lane_id}/{shape}/{mode.value}/cap_{cap}',
                                'in': {
                                    'kind': 'applies',
                                    'env': env,
                                    'lane': lane_id,
                                    'forwarded': fields,
                                    'mode': mode.value,
                                    'attempt_cap': cap is not None,
                                },
                                'out': {
                                    'flex_first': executor._flex_first_applies(
                                        resolved, route, route.primary, credentials, cap
                                    ),  # type: ignore[arg-type]
                                    'background_flex': executor._background_flex_applies(
                                        resolved, route, credentials, cap
                                    ),
                                },
                            }
                        )
    for env_name, env in {
        'default': {},
        'override_3000': {'LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS': '3000'},
        'override_blank': {'LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS': '  '},
    }.items():
        _with_env(env)
        for lane_id in ('omi:auto:conv-structure', 'omi:auto:memory-l1', 'omi:auto:memories'):
            for remaining in (-5, 0, 1, 2, 3, 19999, 20000, 20001, 29999, 30000, 30001, 120000):
                vectors.append(
                    {
                        'id': f'timeout/{env_name}/{lane_id}/{remaining}',
                        'in': {'kind': 'timeout', 'env': env, 'lane': lane_id, 'remaining_ms': remaining},
                        'out': {'timeout_ms': executor.flex_first_timeout_ms(lane_id, remaining)},
                    }
                )
    _with_env({})
    return (
        'flex',
        [
            'llm_gateway.gateway.executor._flex_first_applies',
            'llm_gateway.gateway.executor._background_flex_applies',
            'llm_gateway.gateway.executor.flex_first_timeout_ms',
        ],
        vectors,
        {},
    )


GENERATORS = (chat_vectors, embedding_vectors, systemone_vectors, output_budget_vectors, backoff_vectors, flex_vectors)
