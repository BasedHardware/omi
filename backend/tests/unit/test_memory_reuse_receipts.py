"""Synthetic memory operations: request correlation, provider retries and incomplete accounting."""

import json
import logging
from typing import Any
from uuid import UUID

import httpx
import pytest
from langchain_core.messages import HumanMessage

from evals.memory_accuracy.reuse_accounting import aggregate
from llm_gateway.gateway import accounting, accounting_sink
from llm_gateway.gateway.request_context import resolve_request_id
from utils import memory_receipts
from utils.llm import ai_user_profile, gateway_client
from utils.llm.usage_tracker import Features, track_usage
from utils.observability import memory_call_reuse


def _receipts(caplog):
    marker = 'event=memory_reuse_unit '
    return [json.loads(msg[len(marker) :]) for msg in caplog.messages if msg.startswith(marker)]


def test_real_gateway_payload_joins_only_the_nested_voice_call(caplog):
    caplog.set_level(logging.INFO, logger=memory_receipts.__name__)

    class Probe(gateway_client.GatewayContextChatOpenAI):
        def __init__(self):
            super().__init__(api_key='fake', model='omi:auto:memory-l1', omi_gateway_feature='memory_l1')

        def headers(self):
            return self._get_request_payload([HumanMessage(content='secret prompt')]).get('extra_headers', {})

    headers = Probe().headers

    field = 'X-Omi-Request-Id'
    with track_usage('secret-owner', Features.MEMORIES):
        assert field not in headers()
        memory_call_reuse.record('memory-l1', 'input_changed')
        with track_usage('another-owner', Features.MEMORIES):
            assert field not in headers()
        with track_usage('secret-owner', Features.MEMORIES):
            request = headers()[field]
            assert resolve_request_id(request) == request
        memory_receipts.quality('memory-l1', 'checkpoint_written')
    assert field not in headers()
    with track_usage('secret-owner', Features.MEMORIES):
        memory_call_reuse.record('memory-l1', 'compatible_reuse')
    paid, hit = _receipts(caplog)
    assert paid['requests'] == [request] and hit['requests'] == []
    assert paid['quality'] == 'checkpoint_written'
    assert 'secret' not in json.dumps([paid, hit])
    assert aggregate([hit], [])['groups'].popitem()[1]['incomplete_units'] == 0
    assert aggregate([paid], [])['groups'].popitem()[1]['missing_requests'] == 1


@pytest.mark.parametrize('enabled', [True, False])
def test_profile_pair_through_http_transport(monkeypatch, caplog, enabled):
    caplog.set_level(logging.INFO, logger=memory_receipts.__name__)
    monkeypatch.setenv('MEMORY_MODEL_CALL_REUSE_ENABLED', str(enabled))
    sent = []

    def reply(request):
        sent.append(request.headers['X-Omi-Request-Id'])
        assert 'service_tier' not in json.loads(request.content)
        return httpx.Response(
            200,
            json={
                'model': 'gpt-6-luna',
                'choices': [{'message': {'role': 'assistant', 'content': '- Synthetic'}, 'index': 0}],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        model = gateway_client.GatewayContextChatOpenAI(
            api_key='fake',
            model='omi:auto:memories',
            omi_gateway_feature='memories',
            http_client=client,
            base_url='https://synthetic.invalid/v1',
            max_retries=0,
        )
        monkeypatch.setattr(ai_user_profile, 'get_llm', lambda *args, **kwargs: model)
        result = ai_user_profile.synthesize_ai_user_profile(
            'secret-owner', ai_user_profile.ProfileSources(memories=['Synthetic']), past_profiles=['- Synthetic']
        )
    assert result and result.profile_text == '- Synthetic'
    (unit,) = _receipts(caplog)
    assert unit['requests'] == sent
    assert 'Synthetic' not in json.dumps(unit)
    assert len({UUID(value) for value in sent}) == (1 if enabled else 2)
    assert unit['quality'] == 'synthesized' and unit['enabled'] is enabled


@pytest.mark.asyncio
async def test_join_through_accounting_sink_keeps_failures_price_and_cache_buckets(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=memory_receipts.__name__)
    rows = []

    async def write(_pool, _fn, row, **kwargs):
        rows.append(row)
        return True

    monkeypatch.setattr(accounting_sink, 'run_blocking', write)
    monkeypatch.setenv(accounting_sink.ACCOUNTING_ENABLED_ENV_VAR, 'true')
    with memory_receipts.observe('memory-l2', intake_size=3) as unit:
        memory_receipts.plan_no_call_reviews(1)
        memory_call_reuse.record('memory-l2', 'schema')
        memory_receipts.dispatch_intake()
        headers = {}
        memory_receipts.attach_request('memory_l2', headers)
        unit.quality = 'settled'
    (receipt,) = _receipts(caplog)
    context = accounting.AccountingContext.create(
        request_id=headers['X-Omi-Request-Id'],
        caller='backend',
        user_uid=None,
        feature='memory_l2',
        api_surface='openai_chat_completions',
        payer='omi',
    )
    trace = accounting.AttemptTrace()
    common: dict[str, Any] = dict(
        provider='openai', configured_model='gpt-6-luna', lane_id='omi:auto:memory-l2', route_artifact_id=None
    )
    trace.record(
        **common,
        retry_ordinal=1,
        outcome='error',
        error_class='timeout',
        fallback_reason=None,
        usage_status=accounting.UsageStatus.INDETERMINATE
    )
    trace.record(
        **common,
        retry_ordinal=2,
        outcome='success',
        error_class='none',
        fallback_reason=None,
        flex_fallback=True,
        metadata=accounting.openai_usage_from_response(
            {
                'service_tier': 'default',
                'usage': {
                    'prompt_tokens': 1000,
                    'completion_tokens': 50,
                    'prompt_tokens_details': {'cached_tokens': 300, 'cache_write_tokens': 100},
                    'completion_tokens_details': {'reasoning_tokens': 20},
                },
            }
        )
    )
    await accounting_sink.persist_attempt_trace(context, trace)
    assert len(rows) == 2
    rows.sort(key=lambda r: r['retry_ordinal'])

    def totals(events):
        return aggregate([receipt], events)['groups'].popitem()[1]

    both = totals(rows)
    assert (both['attempts'], both['retries'], both['fallback_attempts'], both['errors']) == (2, 1, 1, 1)
    assert (both['unknown_usage'], both['unknown_price'], both['incomplete_units']) == (1, 1, 1)
    assert (both['uncached_input_tokens'], both['cached_input_tokens'], both['cache_write_tokens']) == (600, 300, 100)
    assert both['output_tokens'] == 50 and both['estimated_micro_usd'] == rows[1]['estimated_cost_micro_usd'] > 0
    assert totals(rows[1:])['ordinal_gaps'] == totals(rows[:1])['ordinal_gaps'] == 1
    success = dict(rows[1], attempt_id=context.invocation_id + ':1', invocation_attempts=1)
    assert totals([success])['incomplete_units'] == 0
    lost_link = aggregate([dict(receipt, dispatches=2)], [success])['groups'].popitem()[1]
    assert lost_link['missing_requests'] == lost_link['incomplete_units'] == 1
    assert totals([rows[0], dict(rows[1], payer='byok')])['excluded_attempts'] == 1
    assert totals([dict(success, cost_status='unpriced')])['unknown_price'] == 1
    with pytest.raises(ValueError, match='duplicate attempt'):
        totals(rows + rows)
    with pytest.raises(ValueError, match='duplicate unit'):
        aggregate([receipt, receipt], rows)
    with pytest.raises(ValueError, match='attribution'):
        totals([dict(rows[0], lane_id='omi:auto:memories')])


def test_review_without_explicit_no_call_plan_is_incomplete(caplog):
    caplog.set_level(logging.INFO, logger=memory_receipts.__name__)
    with memory_receipts.observe('memory-l2', intake_size=1) as unit:
        memory_receipts.settled(review=True)
        unit.quality = 'settled'
    totals = aggregate(_receipts(caplog), [])['groups'].popitem()[1]
    assert totals['reviews'] == totals['completed'] == 1
    assert totals['missing_requests'] == totals['incomplete_units'] == 1


def test_preserve_existing_request_header_and_exception(caplog):
    caplog.set_level(logging.INFO, logger=memory_receipts.__name__)
    headers = {'x-omi-request-id': 'caller'}
    with pytest.raises(RuntimeError, match='original'), memory_receipts.observe('memories'):
        memory_receipts.attach_request('memories', headers)
        raise RuntimeError('original')
    assert headers == {'x-omi-request-id': 'caller'}
    (unit,) = _receipts(caplog)
    assert unit['quality'] == 'failed' and unit['unlinked'] == 1 and not unit['requests']
