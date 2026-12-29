"""Exercise the real gateway and HTTP provider with a hermetic upstream."""

import asyncio
import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import CollectorRegistry, Counter

from config.selfheal_pilot import PILOT_CONVERSATION_HEADER, PILOT_ID, PILOT_ID_HEADER
from llm_gateway.gateway import metrics
from llm_gateway.gateway.accounting import build_accounting_event
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.executor import ProviderRegistry
from llm_gateway.gateway.providers import OpenAICompatibleChatCompletionProvider
from llm_gateway.gateway.schemas import ProviderRef
from llm_gateway.main import app
from llm_gateway.routers import dependencies, openai_responses

LANE = 'omi:auto:chat-agent'
HEADERS = {
    'Authorization': 'Bearer service-token',
    'X-Omi-Service-Caller': 'backend',
    'X-Omi-User-Uid': 'owner',
    'X-Omi-LLM-Feature': 'chat_agent',
    'X-Omi-App-Platform': 'mobile',
}
REQUEST = {'model': LANE, 'input': 'private question'}
RESULT = {
    'id': 'resp_test',
    'object': 'response',
    'status': 'completed',
    'model': 'gpt-6-luna',
    'output': [{'type': 'function_call', 'name': 'lookup', 'arguments': '{}', 'call_id': 'call_test'}],
    'usage': {
        'input_tokens': 1000,
        'output_tokens': 100,
        'total_tokens': 1100,
        'input_tokens_details': {'cached_tokens': 400, 'cache_write_tokens': 200},
        'output_tokens_details': {'reasoning_tokens': 70},
    },
}
TOOL = {'type': 'function', 'name': 'lookup', 'parameters': {'type': 'object', 'properties': {}}}


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for value in self.chunks:
            if isinstance(value, Exception):
                raise value
            if isinstance(value, asyncio.Event):
                await value.wait()
            else:
                yield value

    async def aclose(self):
        self.closed = True


@pytest.fixture(scope='module')
def config():
    return load_gateway_config(prod_mode=True)


@pytest.fixture
async def gateway(monkeypatch, config, caplog):
    caplog.set_level(logging.INFO, logger=metrics.__name__)
    monkeypatch.setenv('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'service-token')
    monkeypatch.setenv('OPENAI_API_KEY', 'managed-key')
    monkeypatch.setenv('LLM_GATEWAY_ALLOWED_CALLERS', 'backend')
    state = SimpleNamespace(requests=[], replies=[], events=[], config=config.model_copy(deep=True))
    state.route = state.config.route_artifacts[state.config.lanes[LANE].active_route]

    async def upstream(request):
        state.requests.append(request)
        assert str(request.url) == 'https://provider.invalid/v1/responses'
        reply = state.replies.pop(0) if state.replies else httpx.Response(200, json=RESULT)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def account(context, trace):
        state.events.extend(build_accounting_event(context, attempt) for attempt in trace.attempts)

    monkeypatch.setattr(openai_responses, 'schedule_attempt_trace', account)
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http:
        provider = OpenAICompatibleChatCompletionProvider(base_url='https://provider.invalid/v1/', http_client=http)
        registry = ProviderRegistry({'openai': provider})
        monkeypatch.setitem(app.dependency_overrides, dependencies.get_provider_registry, lambda: registry)
        monkeypatch.setitem(app.dependency_overrides, dependencies.get_gateway_config, lambda: state.config)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://gateway.invalid'
        ) as client:

            async def post(body=REQUEST, headers=HEADERS):
                return await client.post('/v1/responses', json=body, headers=headers)

            state.post = post
            yield state


def assert_receipt(event):
    assert event.api_surface == 'openai_responses'
    assert (event.user_uid, event.caller, event.feature, event.app_platform) == (
        'owner',
        'backend',
        'chat_agent',
        'mobile',
    )
    assert (event.prompt_tokens, event.uncached_input_tokens, event.cached_input_tokens, event.cache_write_tokens) == (
        1000,
        400,
        400,
        200,
    )
    assert (event.output_tokens, event.reasoning_tokens, event.total_tokens) == (100, 70, 1100)
    assert event.usage_status == 'confirmed' and event.billable_usage_complete
    assert event.cache_status == 'partial_hit'
    assert event.cost_status == 'estimated'
    # 40 uncached + 4 cached + 25 write + 50 output, including reasoning once.
    assert event.estimated_cost_micro_usd == 119
    assert event.provider_response_id == RESULT['id']
    assert 'private' not in json.dumps(event.as_dict())


async def test_native_tools_cache_identity_and_spend(gateway, caplog, monkeypatch):
    params = {
        'input': [
            {
                'role': 'user',
                'content': [
                    {'type': 'input_text', 'text': 'private question', 'prompt_cache_breakpoint': {'mode': 'explicit'}}
                ],
            },
            {'type': 'function_call_output', 'call_id': 'call_test', 'output': 'private answer'},
        ],
        'instructions': 'private instructions',
        'previous_response_id': 'resp_previous',
        'reasoning': {'effort': 'medium', 'summary': 'auto'},
        'tools': [TOOL],
        'tool_choice': {'type': 'function', 'name': 'lookup'},
        'max_output_tokens': 512,
        'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'},
        'stream': False,
    }
    body = {**REQUEST, **params, 'prompt_cache_key': 'private-key', 'metadata': {'feature': 'ignored'}}
    response = await gateway.post(body)
    assert response.status_code == 200 and response.json() == RESULT
    (request,) = gateway.requests
    assert request.headers['authorization'] == 'Bearer managed-key'
    assert 'x-omi-user-uid' not in request.headers
    sent = json.loads(request.content)
    scoped = sent.pop('prompt_cache_key')
    assert len(scoped) == 64 and scoped != 'private-key'
    assert sent == {**params, 'model': 'gpt-6-luna', 'store': False}
    (event,) = gateway.events
    assert_receipt(event)
    assert 'surface=openai_responses' in caplog.text and 'outcome=success' in caplog.text
    assert 'private' not in caplog.text
    registry = CollectorRegistry()
    original = metrics.ACCOUNTED_TOKENS_TOTAL
    monkeypatch.setattr(
        metrics,
        'ACCOUNTED_TOKENS_TOTAL',
        Counter(original._name, original._documentation, original._labelnames, registry=registry),
    )
    metrics.observe_accounted_spend(event)
    tokens = {
        s.labels['token_type']: s.value
        for family in registry.collect()
        for s in family.samples
        if s.name.endswith('_total') and s.labels['api_surface'] == 'openai_responses'
    }
    assert tokens['cache_write'] == 200 and tokens['cached_input'] == 400 and tokens['reasoning'] == 70
    await gateway.post(body, {**HEADERS, 'X-Omi-User-Uid': 'second'})
    assert json.loads(gateway.requests[1].content)['prompt_cache_key'] != scoped


async def test_route_defaults_alias_and_legacy_retention(gateway):
    await gateway.post()
    assert json.loads(gateway.requests[0].content)['reasoning'] == {'effort': 'none'}
    gateway.route.provider_options = {'reasoning': {'effort': 'low', 'summary': 'auto'}}
    gateway.route.primary = ProviderRef(provider='openai', model='gpt-5')
    await gateway.post({**REQUEST, 'prompt_cache_retention': '24h', 'reasoning_effort': 'high', 'tools': [TOOL]})
    sent = json.loads(gateway.requests[1].content)
    assert sent['reasoning'] == {'effort': 'high', 'summary': 'auto'}
    assert 'reasoning_effort' not in sent and sent['prompt_cache_retention'] == '24h'
    assert 'prompt_cache_options' not in sent


async def test_byok_never_uses_managed_key(gateway):
    response = await gateway.post(headers={**HEADERS, 'X-Omi-Byok-Openai-Key': 'personal-key'})
    assert response.status_code == 200
    assert gateway.requests[0].headers['authorization'] == 'Bearer personal-key'
    assert gateway.events[0].payer == 'byok' and gateway.events[0].cost_status == 'not_omi_cost'
    response = await gateway.post(headers={**HEADERS, 'X-Omi-Byok-Anthropic-Key': 'wrong-key'})
    assert response.status_code == 401 and response.json()['error']['failure_class'] == 'missing_byok_key'
    assert len(gateway.requests) == 1


@pytest.mark.parametrize('headers,status', [({}, 401), ({'Authorization': 'Bearer service-token'}, 403)])
async def test_auth_is_required(gateway, headers, status):
    assert (await gateway.post(headers=headers)).status_code == status
    assert not gateway.requests


@pytest.mark.parametrize(
    'bad',
    [
        {'model': 'gpt-6-luna'},
        {'model': 'omi:auto:openai-embeddings'},
        {'input': []},
        {'input': [1]},
        {'input': [{'role': 'user', 'content': [None]}]},
        {'messages': []},
        {'stream': 'true'},
        {'max_output_tokens': True},
        {'max_output_tokens': 0},
        {'reasoning': {'effort': 'invalid'}},
        {'reasoning_effort': 'low', 'reasoning': {'effort': 'medium'}},
        {'tools': [{'type': 'web_search'}]},
        {'tools': [{'type': 'function', 'function': {'name': 'nested'}}]},
        {'prompt_cache_options': {'ttl': '3d'}},
        {'_gateway_cache_policy': {}},
        {'service_tier': 'priority'},
        {'background': True},
    ],
)
async def test_reject_invalid_input_before_dispatch(gateway, bad, caplog):
    response = await gateway.post({**REQUEST, **bad})
    assert response.status_code == 400
    assert not gateway.requests and not gateway.events
    assert 'private question' not in caplog.text + response.text


async def test_no_cross_protocol_fallback_or_capability_bypass(gateway):
    gateway.route.primary = ProviderRef(provider='gemini', model='gemini-3.8-flash')
    gateway.route.fallbacks = [ProviderRef(provider='openai', model='gpt-6-luna')]
    assert (await gateway.post()).status_code == 400
    assert (await gateway.post({**REQUEST, 'model': 'omi:auto:chat-structured', 'tools': [TOOL]})).status_code == 400
    assert not gateway.requests


DELTA = b'event: response.output_text.delta\r\ndata: {"type":"response.output_text.delta","delta":"private"}\r\n\r\n'


@pytest.mark.parametrize('status', ['completed', 'failed', 'incomplete'])
async def test_passthrough_terminal_and_usage(gateway, caplog, status):
    event = 'response.' + status
    payload = json.dumps({'type': event, 'response': {**RESULT, 'status': status}})
    wire = DELTA + f'event: {event}\ndata: {payload}\n\n'.encode()
    chunks = Chunks(wire[:34], wire[34:100], wire[100:-1], wire[-1:])
    gateway.replies.append(httpx.Response(200, stream=chunks))
    response = await gateway.post({**REQUEST, 'stream': True, 'reasoning_effort': 'low', 'tools': [TOOL]})
    assert response.headers['content-type'].startswith('text/event-stream')
    assert response.content == wire and chunks.closed
    sent = json.loads(gateway.requests[0].content)
    assert sent['stream'] and 'stream_options' not in sent and sent['reasoning'] == {'effort': 'low'}
    (receipt,) = gateway.events
    assert_receipt(receipt)
    assert receipt.outcome == ('success' if status == 'completed' else 'error')
    assert caplog.text.count('llm_gateway_terminal ') == 1
    assert 'phase=terminal_marker' in caplog.text and 'private' not in caplog.text


@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize(
    'failure,status,code',
    [
        (400, 400, 'provider_invalid_request'),
        (503, 502, 'provider_5xx_omi_paid'),
        (408, 502, 'timeout_before_output'),
        (429, 429, 'byok_rate_limit'),
        (None, 502, 'timeout_before_output'),
    ],
)
async def test_http_and_transport_errors_before_output(gateway, caplog, stream, failure, status, code):
    headers = dict(HEADERS)
    if failure == 429:
        headers['X-Omi-Byok-Openai-Key'] = 'personal-key'
    gateway.replies.append(
        httpx.Response(failure, json={'error': {'message': 'private question'}})
        if failure
        else httpx.ReadTimeout('private question')
    )
    response = await gateway.post({**REQUEST, 'stream': stream}, headers)
    assert response.status_code == status and response.json()['error']['failure_class'] == code
    assert gateway.events[0].usage_status == 'indeterminate'
    assert 'private question' not in response.text + caplog.text and 'personal-key' not in caplog.text
    assert 'phase=before_output' in caplog.text
    if failure:
        assert f'upstream_http_status={failure}' in caplog.text


@pytest.mark.parametrize('stream', [True, False])
async def test_eligible_pre_output_fallback(gateway, stream, caplog):
    gateway.route.fallbacks = [ProviderRef(provider='openai', model='gpt-5')]
    gateway.replies.append(httpx.Response(503))
    if stream:
        gateway.replies.append(httpx.Response(200, content=b'data: {"type":"response.completed","response":{}}\n\n'))
    response = await gateway.post({**REQUEST, 'stream': stream})
    assert response.status_code == 200
    assert [json.loads(r.content)['model'] for r in gateway.requests] == ['gpt-6-luna', 'gpt-5']
    assert [e.outcome for e in gateway.events] == ['error', 'success']
    assert 'route_serving_class=actual_fallback' in caplog.text


@pytest.mark.parametrize(
    'tail,reason',
    [
        (b'', 'eof_before_terminal_marker'),
        (httpx.ReadTimeout('private'), 'timeout_midstream'),
        (b'data: {"type":"error","message":"private"}\n\n', 'provider_stream_error'),
        (b'data: [DONE]\n\n', 'invalid_sse_frame'),
    ],
)
async def test_no_replay_or_false_success_after_output(gateway, caplog, tail, reason):
    gateway.route.fallbacks = [ProviderRef(provider='openai', model='gpt-5')]
    chunks = Chunks(DELTA, tail)
    gateway.replies.append(httpx.Response(200, stream=chunks))
    response = await gateway.post({**REQUEST, 'stream': True})
    assert response.content.startswith(DELTA) and chunks.closed
    assert len(gateway.requests) == len(gateway.events) == 1
    assert gateway.events[0].outcome == 'error' and gateway.events[0].error_class == reason
    assert 'private' not in caplog.text


async def test_disconnect_closes_upstream_and_records_once(gateway):
    chunks = Chunks(DELTA, asyncio.Event())
    gateway.replies.append(httpx.Response(200, stream=chunks))
    body = json.dumps({**REQUEST, 'stream': True}).encode()
    disconnected = asyncio.Event()
    scope = {
        'type': 'http',
        'method': 'POST',
        'path': '/v1/responses',
        'query_string': b'',
        'headers': [(k.lower().encode(), v.encode()) for k, v in HEADERS.items()],
    }

    async def receive():
        nonlocal body
        if body:
            data, body = body, b''
            return {'type': 'http.request', 'body': data}
        await disconnected.wait()
        return {'type': 'http.disconnect'}

    async def send(message):
        if message.get('body') == DELTA:
            disconnected.set()

    await asyncio.wait_for(app(scope, receive, send), timeout=2)
    assert chunks.closed and len(gateway.events) == 1
    assert gateway.events[0].outcome == 'cancelled'


async def test_long_string_gets_native_cache_breakpoint_and_owner_scoped_key(gateway):
    text = 'question ' * 800
    await gateway.post({**REQUEST, 'input': text})
    sent = json.loads(gateway.requests[0].content)
    assert sent['input'] == [
        {
            'role': 'user',
            'content': [{'type': 'input_text', 'text': text, 'prompt_cache_breakpoint': {'mode': 'explicit'}}],
        }
    ]
    assert 'messages' not in sent and len(sent['prompt_cache_key']) == 64
    assert sent['prompt_cache_options'] == {'mode': 'explicit', 'ttl': '30m'}


@pytest.mark.parametrize('status', ['failed', 'incomplete'])
async def test_nonstream_terminal_error_keeps_confirmed_usage(gateway, status):
    result = {**RESULT, 'status': status}
    gateway.replies.append(httpx.Response(200, json=result))
    assert (await gateway.post()).json() == result
    (event,) = gateway.events
    assert event.outcome == 'error' and event.error_class == 'response_' + status
    assert_receipt(event)


async def test_missing_or_invalid_units_never_price_as_zero(gateway):
    gateway.replies.extend(
        [
            httpx.Response(200, json={**RESULT, 'usage': None}),
            httpx.Response(200, json={**RESULT, 'usage': {'input_tokens': 0, 'output_tokens': -1}}),
        ]
    )
    await gateway.post()
    await gateway.post()
    missing, invalid = gateway.events
    assert missing.usage_status == 'not_reported' and missing.cost_status == 'unpriced'
    assert invalid.usage_status == 'indeterminate' and invalid.cost_status == 'indeterminate'
    assert missing.estimated_cost_micro_usd is invalid.estimated_cost_micro_usd is None


@pytest.mark.parametrize('stream', [True, False])
async def test_empty_upstream_is_not_success(gateway, stream):
    gateway.replies.append(httpx.Response(200, content=b''))
    response = await gateway.post({**REQUEST, 'stream': stream})
    assert response.status_code == 502
    assert gateway.events[0].outcome == 'error'


@pytest.mark.parametrize('shadow', [True, False])
async def test_lkg_selection_and_actual_failover_are_distinct(gateway, caplog, shadow):
    route = gateway.route.model_copy(deep=True)
    route.route_artifact_id = 'route.lkg'
    route.primary = ProviderRef(provider='openai', model='gpt-5')
    gateway.config.route_artifacts[route.route_artifact_id] = route
    gateway.config.lanes[LANE].last_known_good = route.route_artifact_id
    if shadow:
        gateway.route.rollout = gateway.route.rollout.model_copy(update={'stage': 'shadow', 'percent': 0})
    else:
        gateway.replies.append(httpx.Response(503))
    assert (await gateway.post()).status_code == 200
    assert len(gateway.requests) == (1 if shadow else 2)
    assert gateway.events[-1].route_artifact_id == 'route.lkg'
    assert json.loads(gateway.requests[-1].content)['model'] == 'gpt-5'
    assert ('route_serving_class=lkg' if shadow else 'route_serving_class=actual_fallback') in caplog.text


async def test_pilot_middleware_rejects_before_dispatch(gateway):
    response = await gateway.post(
        headers={**HEADERS, PILOT_ID_HEADER: PILOT_ID, PILOT_CONVERSATION_HEADER: 'conversation'}
    )
    assert response.status_code == 400 and response.json()['detail'] == 'unmetered pilot route'
    assert not gateway.requests and not gateway.events


async def test_replay_assistant_refusal_without_storing(gateway):
    refusal = {'type': 'refusal', 'refusal': 'declined'}
    items = [{'type': 'message', 'role': 'assistant', 'content': [refusal]}, {'role': 'user', 'content': 'next'}]
    assert (await gateway.post({**REQUEST, 'input': items})).status_code == 200
    assert json.loads(gateway.requests[0].content)['input'] == items
    items[0]['role'] = 'user'
    assert (await gateway.post({**REQUEST, 'input': items})).status_code == 400
    assert len(gateway.requests) == 1


async def test_native_instructions_contribute_to_explicit_prefix(gateway):
    keys = []
    for instructions in ('a' * 6000, 'b' * 6000):
        await gateway.post({**REQUEST, 'instructions': instructions})
        sent = json.loads(gateway.requests[-1].content)
        assert sent['instructions'] == instructions
        assert sent['input'][0]['content'][0]['prompt_cache_breakpoint'] == {'mode': 'explicit'}
        keys.append(sent['prompt_cache_key'])
    assert keys[0] != keys[1]


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('elapsed', [0.75, 1.25])
async def test_attempts_share_route_deadline(gateway, monkeypatch, elapsed, stream):
    gateway.route.timeouts.request_ms = 1000
    gateway.route.fallbacks = [ProviderRef(provider='openai', model='gpt-5')]
    gateway.replies.append(httpx.Response(503))
    if stream:
        gateway.replies.append(httpx.Response(200, content=b'data: {"type":"response.completed","response":{}}\n\n'))
    monkeypatch.setattr(openai_responses, 'time_request', lambda: elapsed if gateway.requests else 0)
    response = await gateway.post({**REQUEST, 'stream': stream})
    if elapsed >= 1:
        assert response.status_code == 502 and len(gateway.requests) == 1
    else:
        assert response.status_code == 200
        assert [req.extensions['timeout']['read'] for req in gateway.requests] == [1.0, 0.25]
