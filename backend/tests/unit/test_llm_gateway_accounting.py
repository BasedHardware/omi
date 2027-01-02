from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from typing import Any

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore
import pytest

from database.llm_gateway_accounting import ATTEMPTS_COLLECTION, USER_DAYS_COLLECTION, record_llm_gateway_attempt
from llm_gateway.gateway import accounting, accounting_sink
from utils.llm.model_config import LUNA_MODEL
from llm_gateway.gateway.accounting import (
    AccountingContext,
    AttemptTrace,
    CacheStatus,
    CostStatus,
    ProviderResponseMetadata,
    ProviderUsage,
    anthropic_usage_from_response,
    build_accounting_event,
    cache_requested_for_openai_request,
    cache_write_ttl_for_anthropic_request,
    estimated_provider_cost_micro_usd,
    image_usage,
    openai_usage_from_response,
    rate_card_for,
    selfheal_pilot_fields,
    vertex_usage_from_response,
)


def test_openai_cache_request_detection_matches_explicit_contract() -> None:
    breakpoint_messages = [
        {
            'role': 'system',
            'content': [
                {
                    'type': 'text',
                    'text': 'static instructions',
                    'prompt_cache_breakpoint': {'mode': 'explicit'},
                }
            ],
        }
    ]

    assert cache_requested_for_openai_request(
        {
            'prompt_cache_key': 'omi-transcript-structure-v1',
            'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'},
            'messages': breakpoint_messages,
        }
    )
    assert not cache_requested_for_openai_request(
        {
            # Include the routing key so the check reaches the breakpoint-detection
            # branch instead of short-circuiting on the missing prompt_cache_key guard.
            'prompt_cache_key': 'omi-transcript-structure-v1',
            'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'},
            'messages': [{'role': 'system', 'content': 'unique transcript'}],
        }
    )
    assert cache_requested_for_openai_request({'prompt_cache_key': 'legacy-key', 'messages': []})


def test_openai_usage_distinguishes_cache_hit_miss_and_unobserved_cache() -> None:
    hit = openai_usage_from_response(
        {
            'id': 'chatcmpl-hit',
            'usage': {
                'prompt_tokens': 100,
                'completion_tokens': 10,
                'prompt_tokens_details': {'cached_tokens': 100},
            },
        }
    ).usage
    partial = openai_usage_from_response(
        {
            'id': 'chatcmpl-partial',
            'usage': {
                'prompt_tokens': 100,
                'completion_tokens': 10,
                'prompt_tokens_details': {'cached_tokens': 40},
            },
        }
    ).usage
    miss = openai_usage_from_response(
        {
            'id': 'chatcmpl-miss',
            'usage': {'prompt_tokens': 100, 'completion_tokens': 10, 'prompt_tokens_details': {'cached_tokens': 0}},
        },
        cache_requested=True,
    ).usage
    no_cache_read = openai_usage_from_response(
        {
            'id': 'chatcmpl-no-read',
            'usage': {'prompt_tokens': 100, 'completion_tokens': 10, 'prompt_tokens_details': {'cached_tokens': 0}},
        }
    ).usage

    assert hit is not None and hit.cache_status == CacheStatus.HIT
    assert partial is not None and partial.cache_status == CacheStatus.PARTIAL_HIT
    assert miss is not None and miss.cache_status == CacheStatus.MISS
    assert no_cache_read is not None and no_cache_read.cache_status == CacheStatus.NO_CACHE_READ_OBSERVED


def test_luna_output_reprice_preserves_historical_card() -> None:
    previous = rate_card_for('openai', LUNA_MODEL, at=date(2026, 12, 19))
    current = rate_card_for('openai', LUNA_MODEL, at=date(2026, 12, 20))
    assert previous is not None and previous.rate_card_id == f'openai.{LUNA_MODEL}.2026-09-22'
    assert current is not None and current.rate_card_id == f'openai.{LUNA_MODEL}.2026-12-20'
    assert rate_card_for('openai', LUNA_MODEL, at=date(2026, 12, 20), rate_card_id=previous.rate_card_id) == previous
    for tokens, old_output, new_output in [(272_000, 600_000, 500_000), (272_001, 900_000, 750_000)]:
        assert previous.effective_rates(tokens).output_micro_usd_per_million == old_output
        assert current.effective_rates(tokens).output_micro_usd_per_million == new_output


@pytest.mark.parametrize(
    'prompt_tokens,expected_micro_usd',
    [
        (272_000, 13_850),  # (272K at $0.10/M + 1K at $0.50/M) / 2
        (272_001, 27_575),  # (272,001 at $0.20/M + 1K at $0.75/M) / 2, rounded
    ],
)
def test_openai_flex_tier_is_recorded_and_priced_at_batch_rates(prompt_tokens: int, expected_micro_usd: int) -> None:
    metadata = openai_usage_from_response(
        {
            'id': 'chatcmpl-flex',
            'model': LUNA_MODEL,
            'service_tier': 'flex',
            'usage': {'prompt_tokens': prompt_tokens, 'completion_tokens': 1_000},
        }
    )
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model=LUNA_MODEL,
        route_artifact_id='route.x_memory_extraction_flex.model_config.001',
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=metadata,
    )
    context = AccountingContext.create(
        request_id='request-flex',
        caller='x-sync-job',
        user_uid=None,
        feature='x_memory_extraction',
        api_surface='openai.chat_completions',
        payer='omi',
    )

    event = build_accounting_event(context, attempt)

    assert event.traffic_type == 'flex'
    assert event.estimated_cost_micro_usd == expected_micro_usd
    assert event.rate_card_id == f'openai.{LUNA_MODEL}.2026-12-20'
    assert event.cost_basis == 'flex_batch_token_rates_excludes_cache_storage'


def test_openai_usage_parses_cache_writes_and_prices_luna_write_tokens() -> None:
    usage = openai_usage_from_response(
        {
            'id': 'chatcmpl-write',
            'usage': {
                'prompt_tokens': 1_000_000,
                'completion_tokens': 1_000_000,
                'prompt_tokens_details': {'cached_tokens': 200_000, 'cache_write_tokens': 400_000},
            },
        },
        cache_requested=True,
    ).usage
    assert usage is not None
    assert usage.cache_write_tokens == 400_000
    assert usage.cache_write_ttl == '30m'
    assert usage.uncached_input_tokens == 400_000

    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model=LUNA_MODEL,
        route_artifact_id='route.conv_action_items.model_config.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=usage),
    )
    event = build_accounting_event(_context(), attempt)

    assert event.cache_write_tokens == 400_000
    # Long-context tier: 400K * $0.20 + 200K * $0.02 + 1M * $0.75
    # + 400K * $0.25 = $0.934.
    assert event.estimated_cost_micro_usd == 934_000
    assert event.rate_card_id == f'openai.{LUNA_MODEL}.2026-12-20'


def test_openai_receipt_normalizes_cached_and_cache_write_tokens_once() -> None:
    """OpenAI prompt_tokens already includes both cached and write units."""
    metadata = openai_usage_from_response(
        {
            'id': 'chatcmpl-jit-receipt',
            'model': 'gpt-5.4-nano',
            'usage': {
                'prompt_tokens': 100,
                'completion_tokens': 12,
                'prompt_tokens_details': {'cached_tokens': 40, 'cache_write_tokens': 10},
            },
        },
        cache_requested=True,
    )

    usage = metadata.usage
    assert usage is not None
    assert usage.prompt_tokens == 100
    assert usage.cached_input_tokens == 40
    assert usage.cache_write_tokens == 10
    assert usage.uncached_input_tokens == 50


def test_cache_write_only_miss_reports_negative_net_cache_savings() -> None:
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model=LUNA_MODEL,
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=ProviderUsage(
                prompt_tokens=1_000_000,
                cache_write_tokens=1_000_000,
                cache_write_ttl='30m',
            )
        ),
    )

    event = build_accounting_event(_context(), attempt)

    # 1M of write tokens is past the 272K boundary, so the long-context rates
    # apply: a write costs $0.25/M while the ordinary input counterfactual
    # costs $0.20/M, a $0.05/M net loss until this entry is reused.
    assert event.estimated_cost_micro_usd == 250_000
    assert event.estimated_cache_savings_micro_usd == -50_000


def test_cache_write_and_read_report_net_cache_savings() -> None:
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model=LUNA_MODEL,
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=ProviderUsage(
                prompt_tokens=2_000_000,
                cached_input_tokens=1_000_000,
                uncached_input_tokens=0,
                cache_write_tokens=1_000_000,
                cache_write_ttl='30m',
                output_tokens=1_000_000,
            )
        ),
    )

    event = build_accounting_event(_context(), attempt)

    # 2M of input context is past the 272K boundary, so this prices at the
    # long-context tier throughout. Counterfactual input bill: 2M * $0.20 =
    # $0.40. Actual input bill is 1M * $0.02 + 1M * $0.25 = $0.27, for $0.13
    # net savings. Output adds 1M * $0.75.
    assert event.estimated_cost_micro_usd == 1_020_000
    assert event.estimated_cache_savings_micro_usd == 130_000


def test_flex_halves_complete_net_cache_savings_and_total_cost() -> None:
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model=LUNA_MODEL,
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=ProviderUsage(
                prompt_tokens=2_000_000,
                cached_input_tokens=1_000_000,
                cache_write_tokens=1_000_000,
                cache_write_ttl='30m',
                output_tokens=1_000_000,
            ),
            traffic_type='flex',
        ),
    )

    event = build_accounting_event(_context(), attempt)

    # Exactly half of the long-context figures in the test above.
    assert event.estimated_cost_micro_usd == 510_000
    assert event.estimated_cache_savings_micro_usd == 65_000


def test_empty_usage_object_is_unreported_not_a_zero_cost_completion() -> None:
    metadata = openai_usage_from_response({'id': 'chatcmpl-empty', 'model': 'gpt-5.4-nano', 'usage': {}})
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=metadata,
    )

    event = build_accounting_event(_context(), attempt)

    assert event.usage_status.value == 'not_reported'
    assert event.cost_status == CostStatus.UNPRICED
    assert event.estimated_cost_micro_usd is None


def test_openai_reasoning_tokens_are_an_output_subset_not_double_charged() -> None:
    usage = openai_usage_from_response(
        {
            'id': 'chatcmpl-reasoning',
            'usage': {
                'prompt_tokens': 10,
                'completion_tokens': 100,
                'completion_tokens_details': {'reasoning_tokens': 40},
            },
        }
    ).usage

    assert usage is not None
    assert usage.reasoning_tokens == 40
    assert usage.output_tokens_include_reasoning is True
    assert usage.billable_output_tokens == 100
    assert usage.total_tokens == 110


def test_vertex_and_anthropic_usage_preserve_provider_cache_fields() -> None:
    vertex = vertex_usage_from_response(
        {
            'responseId': 'vertex-response',
            'modelVersion': 'gemini-2.5-flash-001',
            'trafficType': 'ON_DEMAND',
            'usageMetadata': {
                'promptTokenCount': 1_000,
                'cachedContentTokenCount': 250,
                'candidatesTokenCount': 100,
                'thoughtsTokenCount': 50,
                'toolUsePromptTokenCount': 20,
                'totalTokenCount': 1_150,
            },
        }
    )
    anthropic = anthropic_usage_from_response(
        {
            'id': 'msg_123',
            'model': 'claude-sonnet-5',
            'usage': {
                'input_tokens': 700,
                'cache_read_input_tokens': 300,
                'cache_creation_input_tokens': 50,
                'output_tokens': 125,
            },
        },
        cache_requested=True,
        cache_write_ttl='1h',
    )

    assert vertex.usage is not None
    assert vertex.usage.cached_input_tokens == 250
    assert vertex.usage.uncached_input_tokens == 750
    assert vertex.usage.reasoning_tokens == 50
    assert vertex.usage.cache_status == CacheStatus.PARTIAL_HIT
    assert vertex.actual_model_version == 'gemini-2.5-flash-001'
    assert vertex.traffic_type == 'ON_DEMAND'

    assert anthropic.usage is not None
    assert anthropic.usage.cached_input_tokens == 300
    assert anthropic.usage.cache_write_tokens == 50
    assert anthropic.usage.cache_write_ttl == '1h'
    assert anthropic.usage.cache_status == CacheStatus.PARTIAL_HIT


def test_anthropic_tool_cache_control_marks_an_explicit_cache_attempt() -> None:
    from llm_gateway.gateway.accounting import cache_requested_for_anthropic_request

    request = {'tools': [{'name': 'search', 'cache_control': {'type': 'ephemeral', 'ttl': '1h'}}]}
    assert cache_requested_for_anthropic_request(request)
    assert cache_write_ttl_for_anthropic_request(request) == '1h'


def test_anthropic_automatic_cache_control_is_accounted() -> None:
    from llm_gateway.gateway.accounting import cache_requested_for_anthropic_request

    request = {'cache_control': {'type': 'ephemeral', 'ttl': '1h'}, 'messages': []}
    assert cache_requested_for_anthropic_request(request)
    assert cache_write_ttl_for_anthropic_request(request) == '1h'


def test_rate_card_estimate_uses_cached_input_price_and_never_priceless_unknowns() -> None:
    context = _context()
    trace = AttemptTrace()
    priced_attempt = trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=ProviderUsage(
                prompt_tokens=1_000_000,
                cached_input_tokens=200_000,
                uncached_input_tokens=800_000,
                output_tokens=1_000_000,
                total_tokens=2_000_000,
                cache_status=CacheStatus.PARTIAL_HIT,
            )
        ),
    )
    unknown_attempt = trace.record(
        provider='anthropic',
        configured_model='unknown-model',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=ProviderUsage(prompt_tokens=10, uncached_input_tokens=10)),
    )
    byok_context = AccountingContext(
        invocation_id='invocation-byok',
        request_id='request-byok',
        caller='backend',
        user_uid='user-123',
        feature='chat',
        api_surface='openai_chat_completions',
        payer='byok',
    )

    priced = build_accounting_event(context, priced_attempt)
    unknown = build_accounting_event(context, unknown_attempt)
    byok = build_accounting_event(byok_context, priced_attempt)

    assert priced.cost_status == CostStatus.ESTIMATED
    assert priced.estimated_cost_micro_usd == 1_414_000
    assert priced.estimated_cache_savings_micro_usd == 36_000
    assert priced.rate_card_id == 'openai.gpt-5.4-nano.2026-07-17'
    assert unknown.cost_status == CostStatus.UNPRICED
    assert unknown.estimated_cost_micro_usd is None
    assert byok.cost_status == CostStatus.NOT_OMI_COST
    assert byok.estimated_cost_micro_usd == 0


def test_anthropic_cache_write_uses_the_requested_ttl_rate() -> None:
    trace = AttemptTrace()
    attempt = trace.record(
        provider='anthropic',
        configured_model='claude-sonnet-5',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=ProviderUsage(
                prompt_tokens=2_000_000,
                cached_input_tokens=1_000_000,
                uncached_input_tokens=1_000_000,
                output_tokens=1_000_000,
                cache_write_tokens=1_000_000,
                cache_write_ttl='1h',
            )
        ),
    )

    event = build_accounting_event(_context(), attempt)

    assert event.cost_status == CostStatus.ESTIMATED
    assert event.estimated_cost_micro_usd == 16_200_000
    assert event.rate_card_id == 'anthropic.claude-sonnet-5.intro.2026-07-17'


def test_image_generation_uses_a_size_and_quality_rate_card() -> None:
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model='gpt-image-1',
        route_artifact_id=None,
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=image_usage(count=2, size='1024x1024', quality='high')),
    )

    event = build_accounting_event(_context(), attempt)

    assert event.cost_status == CostStatus.ESTIMATED
    assert event.estimated_cost_micro_usd == 334_000
    assert event.cost_basis == 'per_image_generation_rate_excludes_prompt_input_tokens'


@pytest.mark.asyncio
async def test_the_app_icon_request_has_a_rate_card(monkeypatch) -> None:
    from utils.llm import app_generator

    sent = {}
    monkeypatch.setattr(
        app_generator,
        'generate_image_via_gateway',
        lambda **kwargs: sent.update(kwargs) or {'data': [{'b64_json': ''}]},
    )
    await app_generator.generate_app_icon('Name', 'Description', 'other')
    attempt = AttemptTrace().record(
        provider='openai',
        configured_model=sent['model'],
        route_artifact_id=None,
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=image_usage(count=sent['n'], size=sent['size'], quality=sent['quality'])
        ),
    )

    event = build_accounting_event(_context(), attempt)

    assert event.rate_card_id == 'openai.gpt-image-2.5-flare.medium.1024x1024.2027-01-02'
    assert event.estimated_cost_micro_usd == 13_170


def test_firestore_ledger_write_is_immutable_idempotent_and_snapshots_subscription_tier() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {'attempt_id': 'invocation-1:1', 'provider': 'openai', 'user_uid': 'user-123'}

    assert record_llm_gateway_attempt(event, firestore_client=client)
    assert not record_llm_gateway_attempt(event, firestore_client=client)
    stored = client.collections[ATTEMPTS_COLLECTION]['invocation-1:1']
    assert stored['subscription_tier'] == 'pro'
    assert stored['plan_id'] == 'architect'
    assert stored['plan_attribution_status'] == 'complete'
    assert stored['cost_attribution_status'] == 'missing'


def test_firestore_ledger_marks_priced_omi_cost_complete_for_the_canonical_plan() -> None:
    client = _FakeFirestoreClient(subscription_plan='operator')
    event = {
        'attempt_id': 'invocation-1:2',
        'provider': 'openai',
        'user_uid': 'user-123',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': 2500,
    }

    assert record_llm_gateway_attempt(event, firestore_client=client)
    stored = client.collections[ATTEMPTS_COLLECTION]['invocation-1:2']
    assert stored['plan_id'] == 'operator'
    assert stored['cost_attribution_status'] == 'complete'


def test_new_attempts_carry_a_thirty_day_ttl_that_the_rollup_never_copies(monkeypatch) -> None:
    monkeypatch.delenv('LLM_GATEWAY_ATTEMPTS_TTL', raising=False)
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {'attempt_id': 'invocation-ttl:1', 'date': '2026-12-15', 'provider': 'openai', 'user_uid': 'user-123'}

    before = datetime.now(timezone.utc)
    assert record_llm_gateway_attempt(event, firestore_client=client)
    after = datetime.now(timezone.utc)

    stored = client.collections[ATTEMPTS_COLLECTION]['invocation-ttl:1']
    expires_at = stored['ledger_expires_at']
    # notes v2 claim documents own expires_at in this collection; the ledger stamp must not use it.
    assert 'expires_at' not in stored
    assert before + timedelta(days=30) <= expires_at <= after + timedelta(days=30)
    assert expires_at.tzinfo is not None
    rollup = next(iter(client.collections[USER_DAYS_COLLECTION].values()))
    assert 'ledger_expires_at' not in rollup and 'expires_at' not in rollup


@pytest.mark.parametrize('value', ['off', 'false', '0', 'no', 'disabled', ' OFF '])
def test_attempts_ttl_kill_switch_stops_stamping_new_rows(monkeypatch, value: str) -> None:
    monkeypatch.setenv('LLM_GATEWAY_ATTEMPTS_TTL', value)
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {'attempt_id': 'invocation-ttl:2', 'provider': 'openai', 'user_uid': 'user-123'}

    assert record_llm_gateway_attempt(event, firestore_client=client)
    assert 'ledger_expires_at' not in client.collections[ATTEMPTS_COLLECTION]['invocation-ttl:2']


def test_user_day_rollup_hashes_uid_and_accumulates_one_document_per_user_day() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    first = {
        'attempt_id': 'invocation-1:1',
        'date': '2026-09-14',
        'provider': 'openai',
        'user_uid': 'user-123',
        'feature': 'desktop_chat',
        'app_platform': 'desktop',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': 2500,
    }
    second = {
        'attempt_id': 'invocation-1:2',
        'date': '2026-09-14',
        'provider': 'gemini',
        'user_uid': 'user-123',
        'feature': 'chat',
        'payer': 'omi',
        'cost_status': 'unpriced',
    }

    assert record_llm_gateway_attempt(first, firestore_client=client)
    assert record_llm_gateway_attempt(second, firestore_client=client)

    uid_hash = hashlib.sha256(b'user-123').hexdigest()[:16]
    rollup = client.collections[USER_DAYS_COLLECTION][f'2026-09-14_{uid_hash}']
    assert rollup['date'] == '2026-09-14'
    assert rollup['uid_hash'] == uid_hash
    assert rollup['attempts'] == 2
    assert rollup['cost_micro_usd_sum'] == 2500
    assert rollup['cost_openai'] == 2500
    assert rollup.get('cost_gemini', 0) == 0
    assert rollup.get('cost_other_provider', 0) == 0
    assert rollup['attempts_unpriced'] == 1
    assert rollup['fc_desktop'] == 2500
    assert rollup.get('fc_chat', 0) == 0
    # Last-seen attribution: the second attempt had no platform and no price.
    assert rollup['app_platform'] == 'unattributed'
    assert rollup['subscription_tier'] == 'pro'
    assert rollup['plan_id'] == 'architect'
    # The rollup never carries the raw Firebase uid, in values or field names.
    assert 'user_uid' not in rollup
    assert 'user-123' not in json.dumps(rollup)
    assert len(client.collections[USER_DAYS_COLLECTION]) == 1


def test_user_day_rollup_buckets_other_providers_and_separates_days_and_users() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {
        'attempt_id': 'invocation-1:1',
        'date': '2026-09-15',
        'provider': 'anthropic',
        'user_uid': 'user-456',
        'feature': 'proactive_notification',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': 700,
    }

    assert record_llm_gateway_attempt(event, firestore_client=client)

    uid_hash = hashlib.sha256(b'user-456').hexdigest()[:16]
    rollup = client.collections[USER_DAYS_COLLECTION][f'2026-09-15_{uid_hash}']
    assert rollup['cost_other_provider'] == 700
    assert rollup['cost_micro_usd_sum'] == 700
    assert rollup['fc_proactive_notification'] == 700
    assert 'attempts_unpriced' not in rollup
    # A different user-day must land in its own document.
    assert len(client.collections[USER_DAYS_COLLECTION]) == 1
    other = dict(event, attempt_id='invocation-1:2', user_uid='user-789')
    assert record_llm_gateway_attempt(other, firestore_client=client)
    assert len(client.collections[USER_DAYS_COLLECTION]) == 2


def test_user_day_rollup_does_not_double_count_duplicate_attempts() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {
        'attempt_id': 'invocation-1:1',
        'date': '2026-09-14',
        'provider': 'openai',
        'user_uid': 'user-123',
        'feature': 'chat',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': 100,
    }

    assert record_llm_gateway_attempt(event, firestore_client=client)
    assert not record_llm_gateway_attempt(event, firestore_client=client)

    uid_hash = hashlib.sha256(b'user-123').hexdigest()[:16]
    rollup = client.collections[USER_DAYS_COLLECTION][f'2026-09-14_{uid_hash}']
    assert rollup['attempts'] == 1
    assert rollup['cost_micro_usd_sum'] == 100


def test_user_day_rollup_failure_never_fails_the_attempt_write() -> None:
    class _BrokenRollupClient(_FakeFirestoreClient):
        def collection(self, name: str) -> _FakeCollection:
            if name == USER_DAYS_COLLECTION:
                raise RuntimeError('user-day datastore unavailable')
            return super().collection(name)

    client = _BrokenRollupClient(subscription_plan='pro')
    event = {
        'attempt_id': 'invocation-1:1',
        'date': '2026-09-14',
        'provider': 'openai',
        'user_uid': 'user-123',
        'feature': 'chat',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': 100,
    }

    assert record_llm_gateway_attempt(event, firestore_client=client)
    assert client.collections[ATTEMPTS_COLLECTION]['invocation-1:1']['estimated_cost_micro_usd'] == 100


def test_user_day_rollup_skips_events_without_a_date() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {'attempt_id': 'invocation-1:1', 'provider': 'openai', 'user_uid': 'user-123'}

    assert record_llm_gateway_attempt(event, firestore_client=client)
    assert USER_DAYS_COLLECTION not in client.collections


def test_user_day_rollup_survives_an_unencodable_uid() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {
        'attempt_id': 'invocation-1:1',
        'date': '2026-09-14',
        'provider': 'openai',
        'user_uid': '\ud800',  # lone surrogate: sha256(uid.encode()) raises
        'feature': 'chat',
        'payer': 'omi',
        'cost_status': 'estimated',
        'estimated_cost_micro_usd': 100,
    }

    assert record_llm_gateway_attempt(event, firestore_client=client)
    assert ATTEMPTS_COLLECTION in client.collections
    assert USER_DAYS_COLLECTION not in client.collections


def test_anonymous_attempts_keep_the_ledger_row_but_skip_the_single_hot_rollup(monkeypatch) -> None:
    monkeypatch.delenv('LLM_GATEWAY_ANONYMOUS_ROLLUP_SKIP', raising=False)
    client = _FakeFirestoreClient(subscription_plan='pro')
    for ordinal, uid in enumerate([None, '', '   '], start=1):
        event = {
            'attempt_id': f'invocation-1:{ordinal}',
            'date': '2026-09-14',
            'provider': 'openrouter',
            'user_uid': uid,
            'feature': 'jev_conversation_relevance',
            'payer': 'omi',
            'cost_status': 'estimated',
            'estimated_cost_micro_usd': 10,
        }
        assert record_llm_gateway_attempt(event, firestore_client=client)

    # The attempts collection still carries the canonical anonymous record.
    assert len(client.collections[ATTEMPTS_COLLECTION]) == 3
    assert USER_DAYS_COLLECTION not in client.collections

    attributed = {
        'attempt_id': 'invocation-2:1',
        'date': '2026-09-14',
        'provider': 'openai',
        'user_uid': 'user-123',
        'feature': 'chat',
    }
    assert record_llm_gateway_attempt(attributed, firestore_client=client)
    uid_hash = hashlib.sha256(b'user-123').hexdigest()[:16]
    assert list(client.collections[USER_DAYS_COLLECTION]) == [f'2026-09-14_{uid_hash}']


@pytest.mark.parametrize('value', ['off', 'false', '0', 'no', 'disabled', ' OFF '])
def test_anonymous_rollup_kill_switch_restores_the_legacy_document(monkeypatch, value: str) -> None:
    monkeypatch.setenv('LLM_GATEWAY_ANONYMOUS_ROLLUP_SKIP', value)
    client = _FakeFirestoreClient(subscription_plan='pro')
    event = {'attempt_id': 'invocation-1:1', 'date': '2026-09-14', 'provider': 'openai', 'user_uid': None}

    assert record_llm_gateway_attempt(event, firestore_client=client)
    rollup = client.collections[USER_DAYS_COLLECTION]['2026-09-14_anonymous']
    assert rollup['attempts'] == 1
    assert rollup['uid_hash'] == 'anonymous'


def test_user_day_rollup_pins_every_feature_bucket_the_ledger_puller_uses() -> None:
    client = _FakeFirestoreClient(subscription_plan='pro')
    features = ['chat', 'persona_gen', 'translation', 'memory_embeddings', 'screen_summary', '']

    for ordinal, feature in enumerate(features, start=1):
        event = {
            'attempt_id': f'invocation-1:{ordinal}',
            'date': '2026-09-14',
            'provider': 'openai',
            'user_uid': 'user-123',
            'feature': feature,
            'payer': 'omi',
            'cost_status': 'estimated',
            'estimated_cost_micro_usd': 10,
        }
        assert record_llm_gateway_attempt(event, firestore_client=client)

    uid_hash = hashlib.sha256(b'user-123').hexdigest()[:16]
    rollup = client.collections[USER_DAYS_COLLECTION][f'2026-09-14_{uid_hash}']
    assert rollup['attempts'] == 6
    assert rollup['fc_chat'] == 20  # chat + persona_gen
    assert rollup['fc_translation'] == 10
    assert rollup['fc_embeddings'] == 10
    assert rollup['fc_extraction'] == 20  # screen_summary + featureless default
    assert 'fc_desktop' not in rollup
    assert 'fc_proactive_notification' not in rollup


@pytest.mark.asyncio
async def test_accounting_sink_records_delivery_failure_without_failing_the_request(monkeypatch) -> None:
    monkeypatch.setenv(accounting_sink.ACCOUNTING_ENABLED_ENV_VAR, 'true')
    deliveries: list[str] = []
    trace = AttemptTrace()
    trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=ProviderUsage(prompt_tokens=10, uncached_input_tokens=10)),
    )

    async def unavailable_writer(*_args: Any, **_kwargs: Any) -> bool:
        raise RuntimeError('firestore unavailable')

    monkeypatch.setattr(accounting_sink, 'run_blocking', unavailable_writer)
    monkeypatch.setattr(
        accounting_sink, 'observe_accounting_event', lambda _event, *, delivery: deliveries.append(delivery)
    )

    await accounting_sink.persist_attempt_trace(_context(), trace)

    assert deliveries == ['failed']


@pytest.mark.asyncio
async def test_pilot_accounting_write_failure_halts_the_spend_meter(monkeypatch) -> None:
    from config.selfheal_pilot import PILOT_ID

    monkeypatch.setenv(accounting_sink.ACCOUNTING_ENABLED_ENV_VAR, 'true')
    context = AccountingContext(
        invocation_id='pilot-invocation',
        request_id='pilot-request',
        caller='backend',
        user_uid='user-123',
        feature='conversation_notes_agent',
        api_surface='openai_chat_completions',
        payer='omi',
        selfheal_pilot_id=PILOT_ID,
        selfheal_pilot_conversation_id='conversation-123',
    )
    trace = AttemptTrace()
    trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=ProviderUsage(prompt_tokens=10, uncached_input_tokens=10)),
    )
    deliveries: list[str] = []
    halts: list[dict[str, Any]] = []

    async def run_blocking(_executor, function, *args, **kwargs):
        if function is record_llm_gateway_attempt:
            raise RuntimeError('firestore unavailable')
        halts.append(args[0])

    monkeypatch.setattr(accounting_sink, 'run_blocking', run_blocking)
    monkeypatch.setattr(
        accounting_sink, 'observe_accounting_event', lambda _event, *, delivery: deliveries.append(delivery)
    )

    await accounting_sink.persist_attempt_trace(context, trace)

    assert deliveries == ['failed']
    assert halts[0]['selfheal_pilot_id'] == PILOT_ID


@pytest.mark.asyncio
async def test_accounting_sink_schedules_writes_without_waiting_for_firestore(monkeypatch) -> None:
    monkeypatch.setenv(accounting_sink.ACCOUNTING_ENABLED_ENV_VAR, 'true')
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_persist(*_args: Any, **_kwargs: Any) -> None:
        started.set()
        await release.wait()

    monkeypatch.setattr(accounting_sink, 'persist_attempt_trace', blocked_persist)
    trace = AttemptTrace()
    trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
    )

    accounting_sink.schedule_attempt_trace(_context(), trace)

    assert not started.is_set()
    await started.wait()
    release.set()
    await accounting_sink.drain_accounting_persistence_tasks()


@pytest.mark.asyncio
async def test_accounting_sink_bounds_pending_traces_and_reports_overflow(monkeypatch) -> None:
    monkeypatch.setenv(accounting_sink.ACCOUNTING_ENABLED_ENV_VAR, 'true')
    monkeypatch.setenv(accounting_sink.ACCOUNTING_MAX_PENDING_TRACES_ENV_VAR, '1')
    started = asyncio.Event()
    release = asyncio.Event()
    deliveries: list[str] = []

    async def blocked_persist(*_args: Any, **_kwargs: Any) -> None:
        started.set()
        await release.wait()

    monkeypatch.setattr(accounting_sink, 'persist_attempt_trace', blocked_persist)
    monkeypatch.setattr(
        accounting_sink, 'observe_accounting_event', lambda _event, *, delivery: deliveries.append(delivery)
    )
    trace = AttemptTrace()
    trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
    )

    accounting_sink.schedule_attempt_trace(_context(), trace)
    await started.wait()
    accounting_sink.schedule_attempt_trace(_context(), trace)

    assert deliveries == ['dropped']
    release.set()
    await accounting_sink.drain_accounting_persistence_tasks()


def _context() -> AccountingContext:
    return AccountingContext(
        invocation_id='invocation-1',
        request_id='request-1',
        caller='backend',
        user_uid='user-123',
        feature='chat',
        api_surface='openai_chat_completions',
        payer='omi',
    )


class _FakeSnapshot:
    def __init__(self, data: dict[str, Any] | None) -> None:
        self.exists = data is not None
        self._data = data

    def to_dict(self) -> dict[str, Any] | None:
        return self._data


class _FakeDocument:
    def __init__(self, collection: '_FakeCollection', document_id: str) -> None:
        self._collection = collection
        self._document_id = document_id

    def create(self, data: dict[str, Any]) -> None:
        if self._document_id in self._collection.documents:
            raise AlreadyExists('attempt already exists')
        self._collection.documents[self._document_id] = dict(data)

    def set(self, data: dict[str, Any], merge: bool = False) -> None:
        current = self._collection.documents.get(self._document_id, {})
        stored = dict(current) if merge else {}
        from tests.unit.fixtures.shadow_usage_firestore import merge as merge_fields

        merge_fields(stored, data)
        self._collection.documents[self._document_id] = stored

    def get(self, _fields: list[str]) -> _FakeSnapshot:
        return _FakeSnapshot(self._collection.documents.get(self._document_id))


class _FakeCollection:
    def __init__(self, documents: dict[str, dict[str, Any]]) -> None:
        self.documents = documents

    def document(self, document_id: str) -> _FakeDocument:
        return _FakeDocument(self, document_id)


class _FakeFirestoreClient:
    def __init__(self, *, subscription_plan: str) -> None:
        self.collections: dict[str, dict[str, dict[str, Any]]] = {
            ATTEMPTS_COLLECTION: {},
            'users': {'user-123': {'subscription': {'plan': subscription_plan}}},
        }

    def collection(self, name: str) -> _FakeCollection:
        return _FakeCollection(self.collections.setdefault(name, {}))


def test_long_context_threshold_is_pinned_and_exclusive() -> None:
    # The boundary is "more than 272K input tokens": exactly at 272,000 must
    # still use the short-context rate, and 272,001 must switch to long.
    trace = AttemptTrace()

    def _priced_cost(prompt_tokens: int) -> int | None:
        attempt = trace.record(
            provider='openai',
            configured_model=LUNA_MODEL,
            route_artifact_id='route.test.001',
            fallback_reason=None,
            retry_ordinal=1,
            outcome='success',
            error_class='none',
            metadata=ProviderResponseMetadata(
                usage=ProviderUsage(
                    prompt_tokens=prompt_tokens,
                    uncached_input_tokens=prompt_tokens,
                    output_tokens=0,
                    output_tokens_include_reasoning=True,
                )
            ),
        )
        return build_accounting_event(_context(), attempt).estimated_cost_micro_usd

    at_boundary = _priced_cost(272_000)
    past_boundary = _priced_cost(272_001)

    # 272,000 * $0.10/M short rate = $27,200 micro-USD.
    assert at_boundary == 27_200
    # 272,001 * $0.20/M long rate, rounded = $54,400 micro-USD (rounds from
    # 54400.2).
    assert past_boundary == 54_400


def test_model_with_no_long_context_tier_ignores_token_count() -> None:
    # gpt-5.4-nano has no long_context_* fields in cost_rate_cards.yaml, so
    # even a huge prompt must keep pricing at its single (short) rate.
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model='gpt-5.4-nano',
        route_artifact_id='route.test.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            usage=ProviderUsage(
                prompt_tokens=5_000_000,
                uncached_input_tokens=5_000_000,
                output_tokens=0,
                output_tokens_include_reasoning=True,
            )
        ),
    )
    event = build_accounting_event(_context(), attempt)

    # 5,000,000 * $0.20/M (the only rate this card has) = $1,000,000.
    assert event.estimated_cost_micro_usd == 1_000_000
    assert event.rate_card_id == 'openai.gpt-5.4-nano.2026-07-17'


def test_openai_embedding_attempt_is_priced_from_input_tokens() -> None:
    # The embeddings adapter reports prompt tokens as uncached input and nothing else.
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model='text-embedding-3-large',
        route_artifact_id='route.openai-embeddings.embeddings.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(
            token_usage_complete=True,
            usage=ProviderUsage(prompt_tokens=2_000_000, uncached_input_tokens=2_000_000, total_tokens=2_000_000),
        ),
    )
    event = build_accounting_event(_context(), attempt)

    # 2,000,000 * $0.13/M = $0.26.
    assert event.cost_status == CostStatus.ESTIMATED
    assert event.estimated_cost_micro_usd == 260_000
    assert event.rate_card_id == 'openai.text-embedding-3-large.2026-12-10'


def test_short_context_luna_request_uses_short_context_rates() -> None:
    # Same shape as the long-context test above, scaled down so total input
    # context (150K) stays under the 272K-token boundary.
    usage = openai_usage_from_response(
        {
            'id': 'chatcmpl-short',
            'usage': {
                'prompt_tokens': 150_000,
                'completion_tokens': 100_000,
                'prompt_tokens_details': {'cached_tokens': 30_000, 'cache_write_tokens': 60_000},
            },
        },
        cache_requested=True,
    ).usage
    assert usage is not None
    assert usage.uncached_input_tokens == 60_000

    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model=LUNA_MODEL,
        route_artifact_id='route.conv_action_items.model_config.001',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=usage),
    )
    event = build_accounting_event(_context(), attempt)

    # Short-context rates: 60K uncached @ $0.10/M + 30K cached @ $0.01/M +
    # 100K output @ $0.50/M + 60K cache-write @ $0.125/M = 63,800 micro-USD.
    assert event.estimated_cost_micro_usd == 63_800
    assert event.rate_card_id == f'openai.{LUNA_MODEL}.2026-12-20'


def _platform_attempt() -> Any:
    trace = AttemptTrace()
    return trace.record(
        provider='anthropic',
        configured_model='claude-sonnet-4-5',
        route_artifact_id='route.chat_agent.model_config.001',
        fallback_reason=None,
        retry_ordinal=0,
        outcome='success',
        error_class='none',
        metadata=ProviderResponseMetadata(usage=ProviderUsage(prompt_tokens=10, uncached_input_tokens=10)),
    )


def test_app_platform_is_recorded_on_the_accounting_event() -> None:
    """chat_agent spend must be splittable desktop vs mobile in the ledger."""
    context = AccountingContext.create(
        request_id='request-platform',
        caller='backend',
        user_uid='user-123',
        feature='chat_agent',
        api_surface='openai_chat_completions',
        payer='omi',
        app_platform='desktop',
    )

    event = build_accounting_event(context, _platform_attempt())

    assert event.app_platform == 'desktop'
    assert event.as_dict()['app_platform'] == 'desktop'


def test_selfheal_pilot_attribution_is_backend_only_and_survives_accounting():
    from types import SimpleNamespace

    from config.selfheal_pilot import PILOT_CONVERSATION_HEADER, PILOT_ID, PILOT_ID_HEADER

    request = SimpleNamespace(
        headers={
            PILOT_ID_HEADER: PILOT_ID,
            PILOT_CONVERSATION_HEADER: 'conversation-123',
        }
    )
    backend = SimpleNamespace(name='backend', user_uid='user-123')
    assert selfheal_pilot_fields(request, backend) == {
        'selfheal_pilot_id': PILOT_ID,
        'selfheal_pilot_conversation_id': 'conversation-123',
    }
    assert selfheal_pilot_fields(request, SimpleNamespace(name='mobile', user_uid='user-123')) == {}
    request.headers[PILOT_CONVERSATION_HEADER] = 'invalid/conversation'
    assert selfheal_pilot_fields(request, backend) == {}

    context = AccountingContext.create(
        request_id='request-pilot',
        caller='backend',
        user_uid='user-123',
        feature='conversation_notes_agent',
        api_surface='openai_chat_completions',
        payer='omi',
        selfheal_pilot_id=PILOT_ID,
        selfheal_pilot_conversation_id='conversation-123',
    )
    event = build_accounting_event(context, _platform_attempt())
    assert event.as_dict()['selfheal_pilot_id'] == PILOT_ID
    assert event.as_dict()['selfheal_pilot_conversation_id'] == 'conversation-123'


def test_unknown_app_platform_is_persisted_as_unattributed() -> None:
    event = build_accounting_event(_context(), _platform_attempt())

    assert event.app_platform is None
    assert event.as_dict()['app_platform'] is None


def test_vertex_2_5_flash_card_is_the_standard_tier() -> None:
    # Google Cloud Vertex AI pricing: https://cloud.google.com/vertex-ai/generative-ai/pricing
    # Gemini 2.5 section, Standard tab (verified 2026-10-18), not Priority.
    card = rate_card_for('gemini', 'gemini-2.5-flash', at=date(2026, 10, 18))
    assert card is not None
    assert card.rate_card_id == 'vertex.gemini-2.5-flash.2026-10-18'
    assert card.effective_from == date(2026, 10, 18)
    assert (
        card.input_micro_usd_per_million,
        card.cached_input_micro_usd_per_million,
        card.output_micro_usd_per_million,
        card.cache_write_micro_usd_per_million,
        card.cache_storage_micro_usd_per_million_token_hours,
    ) == (300000, 30000, 2500000, 300000, 1000000)


@pytest.mark.parametrize(
    'at, expected_card_id, expected_input_micro',
    [
        (date(2026, 10, 17), 'vertex.gemini-2.5-flash.2026-10-15', 540000),
        (date(2026, 10, 18), 'vertex.gemini-2.5-flash.2026-10-18', 300000),
    ],
)
def test_vertex_2_5_flash_card_boundary(at: date, expected_card_id: str, expected_input_micro: int) -> None:
    card = rate_card_for('gemini', 'gemini-2.5-flash', at=at)
    assert card is not None
    assert card.rate_card_id == expected_card_id
    assert card.input_micro_usd_per_million == expected_input_micro


def test_vertex_2_5_flash_ledger_keeps_recorded_card_identity_across_reprice(monkeypatch) -> None:
    """A ledger attempt prices under the card in effect at write time, and the
    stored event keeps that card's identity forever."""

    class FrozenDateTime(datetime):
        _now = datetime(2026, 10, 17, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls._now.astimezone(tz) if tz else cls._now.replace(tzinfo=None)

    monkeypatch.setattr(accounting, 'datetime', FrozenDateTime)
    client = _FakeFirestoreClient(subscription_plan='pro')
    trace = AttemptTrace()

    def _record_one() -> Any:
        attempt = trace.record(
            provider='gemini',
            configured_model='gemini-2.5-flash',
            route_artifact_id='route.test.001',
            fallback_reason=None,
            retry_ordinal=1,
            outcome='success',
            error_class='none',
            metadata=ProviderResponseMetadata(
                traffic_type='ON_DEMAND',
                usage=ProviderUsage(
                    prompt_tokens=1_000_000,
                    uncached_input_tokens=1_000_000,
                    output_tokens=1_000_000,
                    total_tokens=2_000_000,
                ),
            ),
        )
        event = build_accounting_event(_context(), attempt)
        assert record_llm_gateway_attempt(event.as_dict(), firestore_client=client)
        return event

    # Google Cloud Vertex AI pricing: https://cloud.google.com/vertex-ai/generative-ai/pricing
    # Gemini 2.5 section, Standard tab (verified 2026-10-18), not Priority.
    old_event = _record_one()
    assert old_event.rate_card_id == 'vertex.gemini-2.5-flash.2026-10-15'
    # 1M uncached input at $0.54 + 1M output at $4.50 (Priority tier).
    assert old_event.estimated_cost_micro_usd == 5_040_000
    stored_old = dict(client.collections[ATTEMPTS_COLLECTION]['invocation-1:1'])

    FrozenDateTime._now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    new_event = _record_one()
    assert new_event.rate_card_id == 'vertex.gemini-2.5-flash.2026-10-18'
    # 1M uncached input at $0.30 + 1M output at $2.50 (Standard tier).
    assert new_event.estimated_cost_micro_usd == 2_800_000
    current = rate_card_for('gemini', 'gemini-2.5-flash')
    assert current is not None
    assert current.rate_card_id == 'vertex.gemini-2.5-flash.2026-10-18'

    historical = rate_card_for(
        stored_old['provider'],
        stored_old['configured_model'],
        at=date(2026, 10, 18),
        rate_card_id=stored_old['rate_card_id'],
    )
    assert historical is not None
    assert historical.rate_card_id == 'vertex.gemini-2.5-flash.2026-10-15'
    assert (
        historical.input_micro_usd_per_million,
        historical.cached_input_micro_usd_per_million,
        historical.output_micro_usd_per_million,
        historical.cache_write_micro_usd_per_million,
        historical.cache_storage_micro_usd_per_million_token_hours,
    ) == (540000, 54000, 4500000, 540000, 1000000)

    stored_after_new_write = client.collections[ATTEMPTS_COLLECTION]['invocation-1:1']
    assert stored_after_new_write == stored_old
    assert stored_after_new_write['rate_card_id'] == 'vertex.gemini-2.5-flash.2026-10-15'


def test_vertex_2_5_flash_unknown_or_foreign_card_id_never_falls_through() -> None:
    """A recorded card ID is authoritative: unknown IDs, or an ID that belongs
    to a different model, return None rather than repricing at the current
    Standard card."""
    assert rate_card_for('gemini', 'gemini-2.5-flash', rate_card_id='vertex.gemini-2.5-flash.2099-01-01') is None
    assert rate_card_for('gemini', 'gemini-3.8-flash', rate_card_id='vertex.gemini-2.5-flash.2026-10-15') is None
    pinned = rate_card_for(
        'gemini', 'gemini-2.5-flash', at=date(2030, 1, 1), rate_card_id='vertex.gemini-2.5-flash.2026-10-15'
    )
    assert pinned is not None
    assert pinned.rate_card_id == 'vertex.gemini-2.5-flash.2026-10-15'
    assert pinned.input_micro_usd_per_million == 540000


@pytest.mark.parametrize(
    'usage, expected_micro_usd',
    [
        # Google Cloud Vertex AI pricing: https://cloud.google.com/vertex-ai/generative-ai/pricing
        # Gemini 2.5 section, Standard tab (verified 2026-10-18), not Priority.
        (ProviderUsage(prompt_tokens=1_000_000, uncached_input_tokens=1_000_000), 300000),
        (ProviderUsage(prompt_tokens=1_000_000, cached_input_tokens=1_000_000), 30000),
        (ProviderUsage(output_tokens=1_000_000), 2500000),
        (ProviderUsage(prompt_tokens=1_000_000, cache_write_tokens=1_000_000), 300000),
    ],
    ids=['uncached-input', 'cached-input', 'output', 'cache-write'],
)
def test_vertex_2_5_flash_one_million_token_estimates(usage: ProviderUsage, expected_micro_usd: int) -> None:
    status, cost = estimated_provider_cost_micro_usd(
        payer='omi',
        provider='gemini',
        model='gemini-2.5-flash',
        metadata=ProviderResponseMetadata(usage=usage),
    )
    assert status == CostStatus.ESTIMATED
    assert cost == expected_micro_usd


def test_pilot_dispatch_bound_requires_priced_bounded_text():
    from llm_gateway.gateway.errors import GatewayInvalidRequestError
    from llm_gateway.gateway.pilot_budget import dispatch_bound

    body = {'messages': [{'role': 'user', 'content': 'hello'}], 'max_completion_tokens': 10}
    bound = dispatch_bound('openai', LUNA_MODEL, body)
    assert bound > 0
    assert dispatch_bound('openai', LUNA_MODEL, dict(body, max_completion_tokens=1000)) > bound
    for unbounded in ({'messages': body['messages']}, dict(body, tools=[{'type': 'web_search'}])):
        with pytest.raises(GatewayInvalidRequestError):
            dispatch_bound('openai', LUNA_MODEL, unbounded)
    with pytest.raises(GatewayInvalidRequestError):
        dispatch_bound('unknown', 'unpriced', body)


def test_keyed_notes_settle_original_pilot_attempt_not_receipt_id(monkeypatch):
    from unittest.mock import MagicMock

    from config.selfheal_pilot import PILOT_ID
    from llm_gateway.gateway import notes_operation_store as notes

    store = MagicMock()
    store.deadline = datetime.now(timezone.utc) + timedelta(minutes=5)
    store.claim.id = 'receipt-id'
    receipt = MagicMock()
    receipt.as_dict.return_value = {'attempt_id': 'invocation:1', 'selfheal_pilot_id': PILOT_ID}
    settle = MagicMock()
    monkeypatch.setattr(notes.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(notes, 'record_selfheal_pilot_cost', settle)
    monkeypatch.setattr(notes, 'gateway_shadow', lambda data: ({'rate_card_version': 'test'}, {}))
    monkeypatch.setattr(notes, 'user_day_update', lambda *_: None)
    notes.NotesOperationStore.finish(store, None, receipt)
    assert store.client.transaction.return_value.update.call_args.args[1]['attempt_id'] == 'receipt-id'
    settle.assert_called_once_with(store.client, {'attempt_id': 'invocation:1', 'selfheal_pilot_id': PILOT_ID})
