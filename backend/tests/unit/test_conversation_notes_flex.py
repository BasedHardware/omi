"""Synthetic notes traffic through the real SDK serialization, gateway policy and executor."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from langchain_core.messages import HumanMessage
from openai import AsyncOpenAI
from prometheus_client import REGISTRY
import pytest
from starlette.requests import Request

from llm_gateway.gateway import executor, flex_admission
from llm_gateway.gateway.auth import ServiceCaller
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.credentials import build_omi_managed_credential_context
from llm_gateway.gateway.providers import FakeChatCompletionProvider, fake_success_response
from llm_gateway.gateway.resolver import resolve_chat_completion_route
from llm_gateway.routers import openai_compatible
from utils.conversations.processing_trigger import ProcessingTrigger as Trigger
from utils.conversations.v3 import models, pass_budget
from utils.llm import background_flex, structure_flex
from utils.llm.shaped_notes_transport import isolated_notes_model
from utils.llm.gateway_client import GatewayContextChatOpenAI
from utils.llm.notes_agent import langchain_complete
from utils.llm.notes_agent_policy import budget_for_words
from utils.other import request_deadline


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(t=0)
    for module in (background_flex, structure_flex, executor, models, pass_budget):
        monkeypatch.setattr(module, 'monotonic', lambda: now.t)
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_FLEX_RETRY', 'on')
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'on')
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_SUMMARY_FLEX', 'on')
    monkeypatch.setenv('LLM_GATEWAY_FLEX_FIRST_LANES', 'omi:auto:memory-l1,omi:auto:conv-structure')
    monkeypatch.setattr(structure_flex.demand_processing, 'enabled', lambda uid: False)
    return now


@pytest.mark.parametrize('trigger', list(Trigger))
def test_only_background_close_and_automatic_sync_notes_qualify(clock, trigger):
    now = datetime.now(timezone.utc)
    with structure_flex.notes_scope('u', now, trigger, outbox=False, waited=False):
        assert not structure_flex.budget_ms()
    with structure_flex.background_close(True):
        with structure_flex.notes_scope('u', now, trigger, outbox=True, waited=False):
            assert bool(structure_flex.budget_ms()) == (trigger in {Trigger.CAPTURE_END, Trigger.SYNC_UPDATE})
            assert not background_flex.budget_ms('memory_l1')
        with structure_flex.notes_scope('u', now, trigger, outbox=True, waited=True):
            assert not structure_flex.budget_ms()
    assert not structure_flex.budget_ms()


def test_promotion_waiter_and_publication_deadline(clock, monkeypatch):
    now = datetime.now(timezone.utc)

    def budget(closed_at):
        with structure_flex.notes_scope('u', closed_at, Trigger.SYNC_UPDATE, outbox=True, waited=False):
            return structure_flex.budget_ms()

    assert budget(now) == 110_000
    assert not budget(None)
    assert not budget(now - timedelta(hours=2) + timedelta(seconds=65))
    token = request_deadline.set_request_deadline(165)
    try:
        assert not budget(now)
    finally:
        request_deadline.reset_request_deadline(token)
    monkeypatch.setattr(structure_flex.demand_processing, 'enabled', lambda uid: True)
    assert not budget(now)


@pytest.mark.asyncio
@pytest.mark.parametrize('healthy', [False, True])
async def test_tool_turns_share_one_window_then_use_standard_with_identical_payload(clock, healthy, monkeypatch):
    gate = flex_admission.Gate()
    if healthy:
        now = flex_admission.time.monotonic()
        gate.updated, gate.healthy_since = now, now - 61
    monkeypatch.setattr(flex_admission, 'gate', gate)
    config = load_gateway_config(prod_mode=True)
    credentials = build_omi_managed_credential_context(ServiceCaller(name='backend'))
    provider = FakeChatCompletionProvider([])

    def counts():
        return [
            REGISTRY.get_sample_value(
                'omi_structure_flex_requests_total', dict(source=source, kind='tools', budget=budget)
            )
            or 0
            for source, budget in [('sync', 'sent'), ('sync', 'absent'), ('unscoped', 'absent')]
        ]

    before = counts()
    budgets = []
    timeouts = []

    async def gateway(request):
        timeouts.append(request.extensions['timeout']['read'])
        body = json.loads(request.content)
        assert 'timeout' not in body
        resolved = resolve_chat_completion_route(config, body)
        inbound = Request({'type': 'http', 'headers': [(k.lower(), v) for k, v in request.headers.raw]})
        budget = openai_compatible._background_flex_budget(inbound, 'backend', body['model'])
        budgets.append(budget)
        await executor.execute_chat_completion(
            resolved, credentials, executor.ProviderRegistry({'openai': provider}), background_flex_budget_ms=budget
        )
        return httpx.Response(200, json=fake_success_response(resolved.active_route.primary))

    async with httpx.AsyncClient(transport=httpx.MockTransport(gateway)) as transport:
        client = AsyncOpenAI(
            api_key='test', base_url='http://gateway.invalid/v1', http_client=transport, max_retries=0, timeout=60
        )
        model = GatewayContextChatOpenAI(
            api_key='test',
            model=executor.STRUCTURE_LANE,
            omi_gateway_feature='conv_structure',
            root_async_client=client,
            async_client=client.chat.completions,
        )
        complete = langchain_complete(model)
        now = datetime.now(timezone.utc)
        with structure_flex.notes_scope('u', now, Trigger.SYNC_UPDATE, outbox=True, waited=False):
            with structure_flex.agent_window(budget_for_words(2000).force_submit_after_seconds):
                for clock.t in [0, 10, 20, 75]:
                    await complete([HumanMessage(content='Synthetic prompt')], 'required')
            # A one-shot recovery cannot buy another Flex window.
            assert not structure_flex.budget_ms()
        await complete([HumanMessage(content='Synthetic prompt')], 'required')

    assert [after - start for after, start in zip(counts(), before)] == [2, 2, 1]
    assert budgets == [70_000, 60_000, None, None, None]
    assert timeouts == [75, 65, 60, 60, 60]
    expected = [30_000, 20_000] if healthy else [70_000, 60_000]
    assert [call.timeout_ms for call in provider.calls[:2]] == expected
    tier = 'flex' if healthy else None
    assert [call.request.get('service_tier') for call in provider.calls] == [tier, tier, None, None, None]
    baseline = provider.calls[-1].request
    assert baseline['tools'] and baseline['tool_choice'] == 'required'
    assert all({k: v for k, v in c.request.items() if k != 'service_tier'} == baseline for c in provider.calls)


@pytest.mark.asyncio
async def test_summary_extension_is_once_per_pass_and_retains_publication_fence(clock, monkeypatch):
    now = datetime.now(timezone.utc)
    marks = AsyncMock()
    monkeypatch.setattr(models, 'run_blocking', marks)
    monkeypatch.setattr(models, 'require_current_generated_compute', lambda *a, **kw: None)
    monkeypatch.setattr(
        models,
        'get_or_create_omi_gateway_llm',
        lambda *a, **kw: SimpleNamespace(callbacks=None, model_copy=lambda update: kw['options']),
    )

    async def attempt():
        async with models.summary_model_attempt():
            return background_flex.budget_ms('conversation_v3_summary')

    with pass_budget.limit(), models.notes_mode('u', background_lease=('c', 'token', now)):
        assert models.notes_client() == {'request_timeout': 152, 'max_retries': 0}
        assert await models.within_notes_admission(attempt) == 147_000
        clock.t = 50
        assert await models.within_notes_admission(attempt) == 107_000
        assert pass_budget.deadline() == 162
        clock.t = 162
        with pytest.raises(pass_budget.PassBudgetSpent):
            await models.within_notes_admission(attempt)
    assert [call.args[-1] for call in marks.await_args_list] == [True, False, True, False]
    with pass_budget.limit(), models.notes_mode('u', background_lease=('c', 'token', now - timedelta(seconds=7150))):
        assert not await models.within_notes_admission(attempt)
        assert pass_budget.deadline() == clock.t + pass_budget.PASS_SECONDS
    assert marks.await_count == 4


@pytest.mark.parametrize(
    'lane,header,accepted',
    [
        ('conversation-v3-summary', background_flex.SUMMARY_BUDGET_HEADER, True),
        ('conversation-v3-summary', background_flex.BUDGET_HEADER, False),
        ('conversation-v3-summary-open', background_flex.SUMMARY_BUDGET_HEADER, False),
        ('conv-structure', background_flex.BUDGET_HEADER, False),
        ('memory-l1', background_flex.BUDGET_HEADER, False),
    ],
)
def test_only_summary_accepts_the_long_budget(lane, header, accepted):
    request = Request({'type': 'http', 'headers': [(header.lower().encode(), b'147000')]})
    assert bool(openai_compatible._background_flex_budget(request, 'backend', 'omi:auto:' + lane)) == accepted


@pytest.mark.asyncio
async def test_summary_transport_reaches_gateway_with_the_full_budget(clock, monkeypatch):
    monkeypatch.setattr(models, 'run_blocking', AsyncMock())
    monkeypatch.setattr(models, 'require_current_generated_compute', lambda *a, **kw: None)
    config = load_gateway_config(prod_mode=True)
    requests = []

    async def send(_client, request, **kwargs):
        body = json.loads(request.content)
        assert body['model'] == executor.V3_SUMMARY_LANE
        assert background_flex.BUDGET_HEADER not in request.headers
        requests.append((request.headers[background_flex.SUMMARY_BUDGET_HEADER], request.extensions['timeout']['read']))
        resolved = resolve_chat_completion_route(config, body)
        return httpx.Response(200, request=request, json=fake_success_response(resolved.active_route.primary))

    monkeypatch.setattr(httpx.AsyncClient, 'send', send)

    async def invoke():
        async with isolated_notes_model(model) as isolated, models.summary_model_attempt():
            await isolated.ainvoke([HumanMessage(content='Synthetic prompt')])

    with pass_budget.limit(), models.notes_mode('u', background_lease=('c', 'token', datetime.now(timezone.utc))):
        model = models.notes_client()
        await models.within_notes_admission(invoke)
    assert requests == [('147000', 152)]
