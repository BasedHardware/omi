"""Async desktop work (extraction, maintenance) declares a gateway Flex budget; interactive work never does."""

import json

import httpx
import pytest

from utils.llm import background_flex, desktop_gemini_gateway as dgg

BODY = json.dumps({'contents': [{'role': 'user', 'parts': [{'text': 'Synthetic prompt'}]}]}).encode()


def _reply():
    return {
        'object': 'chat.completion',
        'id': 'synthetic',
        'model': 'gpt-6-luna',
        'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'ok'}, 'finish_reason': 'stop'}],
        'usage': {'prompt_tokens': 2, 'completion_tokens': 1, 'total_tokens': 3},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'workload,switch,expected',
    [
        ('extraction', None, '55000'),
        ('maintenance', None, '55000'),
        ('interactive', None, None),
        ('unknown', None, None),
        ('extraction', 'off', None),
    ],
)
async def test_desktop_chat_budget_header_follows_workload(monkeypatch, workload, switch, expected):
    if switch is not None:
        monkeypatch.setenv(background_flex.ASYNC_JOB_FLEX_SWITCH, switch)
    sent = {}

    async def post(url, *, headers, payload):
        sent.update(headers)
        return httpx.Response(200, json=_reply())

    monkeypatch.setattr(dgg, '_gateway_post', post)
    monkeypatch.setattr(dgg, 'get_llm_gateway_base_url', lambda: 'http://gateway.test')
    await dgg.gateway_desktop_chat(
        BODY,
        model='gemini-2.5-flash-lite',
        action='generateContent',
        uid='synthetic-owner',
        request_id='request-1',
        product_lane='live_notes',
        client_platform='macos',
        workload=workload,
    )
    assert sent.get(background_flex.BUDGET_HEADER) == expected
    # The budget stays under the macOS client's 60s idle timeout for a non-streaming reply.
    assert dgg.DESKTOP_ASYNC_FLEX_BUDGET_MS < 60_000


async def _sent_headers(monkeypatch, *, model, body):
    sent = {}

    async def post(url, *, headers, payload):
        sent.update(headers)
        return httpx.Response(200, json=_reply())

    monkeypatch.setattr(dgg, '_gateway_post', post)
    monkeypatch.setattr(dgg, 'get_llm_gateway_base_url', lambda: 'http://gateway.test')
    await dgg.gateway_desktop_chat(
        body,
        model=model,
        action='generateContent',
        uid='synthetic-owner',
        request_id='request-1',
        product_lane='task_extraction',
        client_platform='macos',
        workload='extraction',
    )
    return sent


@pytest.mark.asyncio
async def test_tool_requests_and_standard_lanes_keep_their_full_deadline(monkeypatch):
    tools = json.dumps(
        {
            'contents': [{'role': 'user', 'parts': [{'text': 'Synthetic prompt'}]}],
            'tools': [{'functionDeclarations': [{'name': 'synthetic_tool', 'parameters': {'type': 'OBJECT'}}]}],
        }
    ).encode()
    assert background_flex.BUDGET_HEADER not in await _sent_headers(monkeypatch, model='gemini-2.5-flash', body=tools)
    assert background_flex.BUDGET_HEADER not in await _sent_headers(monkeypatch, model='gemini-2.5-pro', body=BODY)


def test_desktop_flex_lanes_match_the_gateway_service_tiers():
    from llm_gateway.gateway.cache_policy import lane_service_tier

    flex = {lane for lane in dgg.DESKTOP_FLEX_LANES if lane_service_tier(lane) == 'flex'}
    assert flex == set(dgg.DESKTOP_FLEX_LANES)
    assert lane_service_tier('omi:auto:desktop-vertex-pro') == 'standard'
