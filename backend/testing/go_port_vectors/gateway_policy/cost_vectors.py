"""Vectors for rate-card selection, usage normalisation and the cost estimate."""

from __future__ import annotations

import dataclasses
import datetime as real_datetime
from typing import Any

from llm_gateway.gateway import accounting
from llm_gateway.gateway.accounting import ProviderResponseMetadata, ProviderUsage, UsageStatus
from llm_gateway.gateway.config_loader import GatewayConfig

DATES = ('2026-10-14', '2026-10-15', '2026-10-17', '2026-10-18', '2026-12-10', '2026-12-31', '2027-01-01')


class _FrozenDateTime(real_datetime.datetime):
    """``accounting`` reads today's UTC date from the clock; pin it for one call."""

    frozen: real_datetime.datetime = real_datetime.datetime(2026, 12, 10, tzinfo=real_datetime.timezone.utc)

    @classmethod
    def now(cls, tz: real_datetime.tzinfo | None = None) -> '_FrozenDateTime':  # type: ignore[override]
        return cls.frozen  # type: ignore[return-value]


def _at(day: str) -> None:
    year, month, date = (int(part) for part in day.split('-'))
    _FrozenDateTime.frozen = _FrozenDateTime(year, month, date, 12, 0, tzinfo=real_datetime.timezone.utc)
    accounting.datetime = _FrozenDateTime  # type: ignore[attr-defined]


def _restore() -> None:
    accounting.datetime = real_datetime.datetime  # type: ignore[attr-defined]


def _estimate(
    day: str, payer: str, provider: str, model: str, usage: dict[str, Any] | None, status: str, traffic: str | None
) -> dict[str, Any]:
    _at(day)
    try:
        cost_status, cost, savings, card, basis = accounting._estimate_cost(
            payer=payer,
            provider=provider,
            model=model,
            usage=ProviderUsage(**usage) if usage is not None else None,
            usage_status=UsageStatus(status),
            traffic_type=traffic,
        )
    finally:
        _restore()
    return {
        'cost_status': cost_status.value,
        'cost_micro_usd': cost,
        'cache_savings_micro_usd': savings,
        'rate_card_id': card or '',
        'cost_basis': basis,
    }


def _usage(uncached: int = 0, cached: int = 0, output: int = 0, **more: Any) -> dict[str, Any]:
    return {'uncached_input_tokens': uncached, 'cached_input_tokens': cached, 'output_tokens': output, **more}


def _token_cases(card: accounting.RateCard) -> dict[str, tuple[dict[str, Any], str | None]]:
    """Boundary token counts for one card: rounding, the long-context threshold, cache writes, storage."""
    threshold = card.long_context_threshold_tokens
    cases: dict[str, tuple[dict[str, Any], str | None]] = {
        'zero': (_usage(), None),
        'one_input_token': (_usage(1), None),
        'one_output_token': (_usage(0, 0, 1), None),
        'one_cached_token': (_usage(0, 1), None),
        'rounds_at_half': (_usage(5, 0, 0), None),
        'million_each': (_usage(1_000_000, 1_000_000, 1_000_000), None),
        'odd_mix': (_usage(12_345, 6_789, 1_011), None),
        'reasoning_separate': (_usage(1000, 0, 100, reasoning_tokens=250), None),
        'reasoning_included': (_usage(1000, 0, 100, reasoning_tokens=250, output_tokens_include_reasoning=True), None),
        'flex': (_usage(12_345, 6_789, 1_011), 'flex'),
        'flex_odd_numerator': (_usage(1, 1, 1), 'flex'),
        'provisioned': (_usage(12_345, 6_789, 1_011), 'PROVISIONED_THROUGHPUT'),
        'cache_write_default_ttl': (_usage(1000, 500, 10, cache_write_tokens=2000), None),
        'cache_write_30m': (_usage(1000, 500, 10, cache_write_tokens=2000, cache_write_ttl='30m'), None),
        'cache_write_5m': (_usage(1000, 500, 10, cache_write_tokens=2000, cache_write_ttl='5m'), None),
        'cache_write_1h': (_usage(1000, 500, 10, cache_write_tokens=2000, cache_write_ttl='1h'), None),
        'cache_write_mixed': (_usage(1000, 500, 10, cache_write_tokens=2000, cache_write_ttl='mixed'), None),
        'cache_write_only_miss': (_usage(0, 0, 0, cache_write_tokens=50_000), None),
        'cache_write_flex': (_usage(1001, 501, 11, cache_write_tokens=2001), 'flex'),
        'mixed_ttl_without_write_tokens': (_usage(1000, 0, 10, cache_write_ttl='mixed'), None),
        'storage_one_second': (_usage(10, 0, 0, cache_storage_token_seconds=1), None),
        'storage_3599': (_usage(10, 0, 0, cache_storage_token_seconds=3599), None),
        'storage_3600': (_usage(10, 0, 0, cache_storage_token_seconds=3600), None),
        'storage_3601': (_usage(10, 0, 0, cache_storage_token_seconds=3601), None),
        'storage_large': (_usage(10, 0, 0, cache_storage_token_seconds=1_800 * 2_000_000), None),
        'cache_usage_incomplete': (_usage(10, 0, 0, cache_operation_usage_complete=False), None),
        'non_token_unit': (_usage(10, 0, 0, unit_type='seconds'), None),
    }
    if threshold is not None:
        cases.update(
            {
                'long_context_at_threshold': (_usage(threshold, 0, 1000), None),
                'long_context_above_threshold': (_usage(threshold + 1, 0, 1000), None),
                'long_context_below_threshold': (_usage(threshold - 1, 0, 1000), None),
                'long_context_by_cached': (_usage(1, threshold, 1000), None),
                'long_context_by_cache_write': (_usage(1, 0, 1000, cache_write_tokens=threshold), None),
                'long_context_by_cache_write_1h': (
                    _usage(1, 0, 1000, cache_write_tokens=threshold, cache_write_ttl='1h'),
                    None,
                ),
                'output_does_not_cross_threshold': (_usage(threshold, 0, 5_000_000), None),
                'long_context_flex': (_usage(threshold + 1, 7, 1001), 'flex'),
            }
        )
    return cases


def cost_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Every rate card x boundary token counts, on the dates where a card for its model starts."""
    cards = accounting._load_rate_cards()
    vectors = []
    for (provider, model), choices in sorted(cards.items()):
        days = sorted({card.effective_from.isoformat() for card in choices if card.effective_from is not None})
        days = [DATES[0], '2026-12-10', *days] if len(choices) > 1 or days else ['2026-12-10']
        for day in sorted(set(days)):
            for name, (usage, traffic) in _token_cases(choices[0]).items():
                vectors.append(
                    {
                        'id': f'{provider}/{model}/{day}/{name}',
                        'in': {
                            'at': day,
                            'payer': 'omi',
                            'provider': provider,
                            'model': model,
                            'usage': usage,
                            'usage_status': 'confirmed',
                            'traffic_type': traffic or '',
                        },
                        'out': _estimate(day, 'omi', provider, model, usage, 'confirmed', traffic),
                    }
                )
    sample = _usage(12_345, 6_789, 1_011)
    for name, payer, provider, model, usage, status in (
        ('byok', 'byok', 'openai', 'gpt-6-luna', sample, 'confirmed'),
        ('byok_without_usage', 'byok', 'openai', 'gpt-6-luna', None, 'not_reported'),
        ('indeterminate', 'omi', 'openai', 'gpt-6-luna', sample, 'indeterminate'),
        ('usage_missing', 'omi', 'openai', 'gpt-6-luna', None, 'not_reported'),
        ('unknown_model', 'omi', 'openai', 'gpt-unknown', sample, 'confirmed'),
        ('unknown_provider', 'omi', 'acme', 'gpt-6-luna', sample, 'confirmed'),
        ('provider_case_and_space', 'omi', ' OpenAI ', ' gpt-6-luna ', sample, 'confirmed'),
        ('model_case_matters', 'omi', 'openai', 'GPT-6-LUNA', sample, 'confirmed'),
        ('other_payer_is_omi_cost', 'omi_trial', 'openai', 'gpt-6-luna', sample, 'confirmed'),
        ('flex_only_for_openai', 'omi', 'anthropic', 'claude-haiku-5-5', sample, 'confirmed'),
    ):
        traffic = 'flex' if name == 'flex_only_for_openai' else None
        vectors.append(
            {
                'id': f'status/{name}',
                'in': {
                    'at': '2026-12-10',
                    'payer': payer,
                    'provider': provider,
                    'model': model,
                    'usage': usage,
                    'usage_status': status,
                    'traffic_type': traffic or '',
                },
                'out': _estimate('2026-12-10', payer, provider, model, usage, status, traffic),
            }
        )
    for size, quality in (
        ('auto', 'auto'),
        ('1024x1024', 'low'),
        ('1024x1536', 'high'),
        ('1536x1024', 'medium'),
        ('512x512', 'low'),
        ('1024x1024', 'auto'),
        (None, 'low'),
        ('1024x1024', None),
    ):
        for count in (0, 1, 3):
            usage = dataclasses.asdict(accounting.image_usage(count=count, size=size, quality=quality))
            usage['cache_status'] = usage['cache_status'].value
            vectors.append(
                {
                    'id': f'image/{size}/{quality}/{count}',
                    'in': {
                        'at': '2026-12-10',
                        'payer': 'omi',
                        'provider': 'openai',
                        'model': 'gpt-image-1',
                        'usage': usage,
                        'usage_status': 'confirmed',
                        'traffic_type': '',
                    },
                    'out': _estimate('2026-12-10', 'omi', 'openai', 'gpt-image-1', usage, 'confirmed', None),
                }
            )
    return (
        'cost',
        [
            'llm_gateway.gateway.accounting._estimate_cost',
            'llm_gateway.gateway.accounting.rate_card_for',
            'llm_gateway.gateway.accounting.RateCard.effective_rates',
            'llm_gateway.gateway.accounting.rounded_micro_usd',
        ],
        vectors,
        {},
    )


def rate_card_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Which card is in effect on a date, by id lookup, and which tier a context size selects."""
    cards = accounting._load_rate_cards()
    vectors = []
    for (provider, model), choices in sorted(cards.items()):
        for day in DATES:
            card = accounting.rate_card_for(provider, model, at=real_datetime.date.fromisoformat(day))
            vectors.append(
                {
                    'id': f'on_date/{provider}/{model}/{day}',
                    'in': {'kind': 'on_date', 'provider': provider, 'model': model, 'at': day},
                    'out': {'rate_card_id': card.rate_card_id if card is not None else ''},
                }
            )
        for lookup in [card.rate_card_id for card in choices] + ['no.such.card', 'openai.gpt-5-nano.2026-07-17']:
            card = accounting.rate_card_for(provider, model, rate_card_id=lookup)
            vectors.append(
                {
                    'id': f'by_id/{provider}/{model}/{lookup}',
                    'in': {'kind': 'by_id', 'provider': provider, 'model': model, 'rate_card_id': lookup},
                    'out': {'rate_card_id': card.rate_card_id if card is not None else ''},
                }
            )
        for card in choices:
            threshold = card.long_context_threshold_tokens or 100_000
            for total in (0, threshold - 1, threshold, threshold + 1, 10**9):
                vectors.append(
                    {
                        'id': f'tier/{card.rate_card_id}/{total}',
                        'in': {
                            'kind': 'tier',
                            'provider': provider,
                            'model': model,
                            'rate_card_id': card.rate_card_id,
                            'total_context_tokens': total,
                        },
                        'out': dataclasses.asdict(card.effective_rates(total)),
                    }
                )
    for numerator in (
        0,
        1,
        499_999,
        500_000,
        500_001,
        999_999,
        1_000_000,
        1_499_999,
        1_500_000,
        -1,
        -499_999,
        -500_000,
        -500_001,
        -1_500_000,
        2**62,
    ):
        vectors.append(
            {
                'id': f'round/{numerator}',
                'in': {'kind': 'round', 'numerator': numerator},
                'out': {
                    'micro_usd': accounting.rounded_micro_usd(numerator),
                    'half_toward_zero': accounting._half_toward_zero(numerator),
                },
            }
        )
    return (
        'rate_card',
        [
            'llm_gateway.gateway.accounting.rate_card_for',
            'llm_gateway.gateway.accounting.RateCard.effective_rates',
            'llm_gateway.gateway.accounting.rounded_micro_usd',
            'llm_gateway.gateway.accounting._half_toward_zero',
        ],
        vectors,
        {},
    )


def _metadata(metadata: ProviderResponseMetadata | None) -> dict[str, Any]:
    if metadata is None:
        return {'absent': True}
    usage = None
    if metadata.usage is not None:
        usage = dataclasses.asdict(metadata.usage)
        usage['cache_status'] = usage['cache_status'].value
    return {
        'usage': usage,
        'provider_response_id': metadata.provider_response_id or '',
        'actual_model_version': metadata.actual_model_version or '',
        'traffic_type': metadata.traffic_type or '',
        'billable_usage_complete': metadata.billable_usage_complete,
        'token_usage_complete': metadata.token_usage_complete,
    }


OPENAI_RESPONSES: dict[str, dict[str, Any]] = {
    'no_usage': {'id': 'r1', 'model': 'gpt-6-luna'},
    'usage_not_object': {'id': 'r1', 'usage': 5, 'service_tier': 'flex'},
    'empty_usage': {'id': 'r1', 'model': 'gpt-6-luna', 'usage': {}},
    'plain': {
        'id': ' r1 ',
        'model': 'gpt-6-luna-2026',
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120},
    },
    'input_output_aliases': {'usage': {'input_tokens': 100, 'output_tokens': 20}},
    'cached_partial': {
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 40}}
    },
    'cached_full': {
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 100}}
    },
    'cached_over_prompt': {
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 500}}
    },
    'cached_zero_reported': {
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 0}}
    },
    'cache_write': {
        'usage': {
            'prompt_tokens': 100,
            'completion_tokens': 20,
            'prompt_tokens_details': {'cached_tokens': 10, 'cache_write_tokens': 60},
        }
    },
    'cache_write_over_prompt': {
        'usage': {
            'prompt_tokens': 100,
            'completion_tokens': 20,
            'prompt_tokens_details': {'cached_tokens': 80, 'cache_write_tokens': 60},
        }
    },
    'reasoning': {
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'completion_tokens_details': {'reasoning_tokens': 15}}
    },
    'reasoning_over_output': {
        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'completion_tokens_details': {'reasoning_tokens': 25}}
    },
    'total_disagrees': {'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 999}},
    'total_zero': {'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 0}},
    'aliases_disagree': {'usage': {'prompt_tokens': 100, 'input_tokens': 90, 'completion_tokens': 20}},
    'float_counts': {'usage': {'prompt_tokens': 100.9, 'completion_tokens': 20.2}},
    'negative_counts': {'usage': {'prompt_tokens': -5, 'completion_tokens': 20}},
    'bool_counts': {'usage': {'prompt_tokens': True, 'completion_tokens': 20}},
    'string_counts': {'usage': {'prompt_tokens': '100', 'completion_tokens': 20}},
    'only_total': {'usage': {'total_tokens': 50}},
    'details_not_object': {'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': 3}},
    'details_null': {'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': None}},
    'service_tier': {'service_tier': 'flex', 'usage': {'prompt_tokens': 1, 'completion_tokens': 1}},
}

VERTEX_RESPONSES: dict[str, dict[str, Any]] = {
    'no_usage': {'responseId': 'v1', 'modelVersion': 'gemini-3.8-flash-001', 'trafficType': 'ON_DEMAND'},
    'empty_usage': {'usageMetadata': {}},
    'plain': {
        'responseId': 'v1',
        'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'totalTokenCount': 120},
    },
    'thoughts_and_tools': {
        'usageMetadata': {
            'promptTokenCount': 100,
            'candidatesTokenCount': 20,
            'thoughtsTokenCount': 30,
            'toolUsePromptTokenCount': 7,
        }
    },
    'cached': {'usageMetadata': {'promptTokenCount': 100, 'cachedContentTokenCount': 60, 'candidatesTokenCount': 20}},
    'cached_over_prompt': {
        'usageMetadata': {'promptTokenCount': 100, 'cachedContentTokenCount': 160, 'candidatesTokenCount': 20}
    },
    'cached_zero': {
        'usageMetadata': {'promptTokenCount': 100, 'cachedContentTokenCount': 0, 'candidatesTokenCount': 20}
    },
    'candidates_missing': {'usageMetadata': {'promptTokenCount': 100}},
    'float_prompt': {'usageMetadata': {'promptTokenCount': 100.0, 'candidatesTokenCount': 20}},
    'negative_thoughts': {
        'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'thoughtsTokenCount': -1}
    },
    'bool_tool_use': {
        'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'toolUsePromptTokenCount': True}
    },
    'nested_traffic_only': {
        'usageMetadata': {'promptTokenCount': 1, 'candidatesTokenCount': 1, 'trafficType': 'PROVISIONED_THROUGHPUT'}
    },
}

ANTHROPIC_RESPONSES: dict[str, dict[str, Any]] = {
    'no_usage': {'id': 'a1', 'model': 'claude-haiku-5-5'},
    'empty_usage': {'id': 'a1', 'usage': {}},
    'plain': {'id': 'a1', 'model': 'claude-haiku-5-5', 'usage': {'input_tokens': 100, 'output_tokens': 20}},
    'cache_read': {'usage': {'input_tokens': 100, 'cache_read_input_tokens': 300, 'output_tokens': 20}},
    'cache_read_zero': {'usage': {'input_tokens': 100, 'cache_read_input_tokens': 0, 'output_tokens': 20}},
    'cache_read_only': {'usage': {'input_tokens': 0, 'cache_read_input_tokens': 300, 'output_tokens': 20}},
    'cache_creation': {'usage': {'input_tokens': 100, 'cache_creation_input_tokens': 400, 'output_tokens': 20}},
    'float_tokens': {'usage': {'input_tokens': 100.5, 'output_tokens': 20}},
    'negative_cache': {'usage': {'input_tokens': 100, 'cache_read_input_tokens': -3, 'output_tokens': 20}},
    'output_missing': {'usage': {'input_tokens': 100}},
}


def usage_vectors(config: GatewayConfig) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any]]:
    vectors = []
    for name, response in OPENAI_RESPONSES.items():
        for requested in (False, True):
            vectors.append(
                {
                    'id': f'openai/{name}/cache_requested_{str(requested).lower()}',
                    'in': {
                        'family': 'openai',
                        'response': response,
                        'cache_requested': requested,
                        'cache_write_ttl': '',
                    },
                    'out': _metadata(accounting.openai_usage_from_response(response, cache_requested=requested)),
                }
            )
    for name, response in VERTEX_RESPONSES.items():
        vectors.append(
            {
                'id': f'vertex/{name}',
                'in': {'family': 'vertex', 'response': response, 'cache_requested': False, 'cache_write_ttl': ''},
                'out': _metadata(accounting.vertex_usage_from_response(response)),
            }
        )
    for name, response in ANTHROPIC_RESPONSES.items():
        for requested in (False, True):
            for ttl in (None, '5m', '1h', 'mixed'):
                vectors.append(
                    {
                        'id': f'anthropic/{name}/cache_requested_{str(requested).lower()}/ttl_{ttl}',
                        'in': {
                            'family': 'anthropic',
                            'response': response,
                            'cache_requested': requested,
                            'cache_write_ttl': ttl or '',
                        },
                        'out': _metadata(
                            accounting.anthropic_usage_from_response(
                                response, cache_requested=requested, cache_write_ttl=ttl
                            )
                        ),
                    }
                )
    return (
        'usage',
        [
            'llm_gateway.gateway.accounting.openai_usage_from_response',
            'llm_gateway.gateway.accounting.vertex_usage_from_response',
            'llm_gateway.gateway.accounting.anthropic_usage_from_response',
            'llm_gateway.gateway.accounting.complete_openai_billable_usage',
        ],
        vectors,
        {},
    )


GENERATORS = (cost_vectors, rate_card_vectors, usage_vectors)
