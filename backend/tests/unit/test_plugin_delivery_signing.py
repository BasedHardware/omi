"""Registered plugins receive chat-tool calls and realtime webhooks signed for the account.

The signed claims bind the account, request path, method and body digest
(backend/docs/plugin-transport.md). Unregistered apps keep their existing contract.
"""

import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from testing.bounded_http import mock_post, mock_request

import utils.app_integrations as integrations
import utils.device_tools as device_tools
import utils.http_client as http_client
import utils.retrieval.tools.app_tools as app_tools
from models.app import ChatTool
from testing.plugin_transport_test_keys import config_for
from utils.device_tools import DEVICE_TOOL_NAMES, DeviceToolGate, build_device_tools
from utils.plugin_transport import PluginTransport, canonical_payload
from utils.retrieval.chat_mount import chat_turn_configurable

pytestmark = pytest.mark.usefixtures('public_dns')

APP = 'signed-tools'
BASE = 'https://tools.example.invalid'
HEADER = 'X-Omi-Plugin-Authorization'
CONFIG = {"configurable": {"user_id": "user-a"}}
PARAMETERS = {"properties": {"text": {"type": "string", "description": "text"}}, "required": ["text"]}


@pytest.fixture
def registered(monkeypatch):
    for name, value in config_for().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv('OMI_PLUGIN_TRANSPORT_JSON', json.dumps({APP: {'base_url': BASE}}))
    return PluginTransport(APP, BASE)


def _breaker():
    breaker = MagicMock()
    breaker.allow_request.return_value = True
    return breaker


LOCATION = {'latitude': 47.3769, 'longitude': 8.5417, 'city': 'Zürich'}
CATALOG = {'approved': True, 'capabilities': ['location']}
GRANTS = {APP: {'capability:location'}}


async def _call_tool(endpoint: str, app_id: str = APP, method: str = 'POST', *, app=CATALOG, grants=GRANTS):
    tool = ChatTool(name="post_text", description="d", endpoint=endpoint, method=method, parameters=PARAMETERS)
    structured = app_tools.create_app_tool(tool, app_id, "Signed")
    response = MagicMock(status_code=200)
    response.json.return_value = {"result": "ok"}
    client = AsyncMock()
    client.request = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(app_tools, "is_app_webhook_disabled", return_value=False),
        patch('utils.apps.get_available_app_by_id', return_value=app),
        patch(
            'utils.apps.app_state.get_app_grants',
            return_value=grants,
            side_effect=grants if isinstance(grants, Exception) else None,
        ),
        patch.object(app_tools, "get_cached_user_geolocation", return_value=LOCATION),
        patch.object(app_tools, "get_webhook_circuit_breaker", return_value=_breaker()),
        patch.object(app_tools, "record_app_webhook_success"),
        patch.object(http_client, "send_bounded", mock_request),
        patch("httpx.AsyncClient", return_value=client),
    ):
        token = app_tools.agent_config_context.set(CONFIG)
        try:
            result = await structured.ainvoke({"text": "héllo"})
        finally:
            app_tools.agent_config_context.reset(token)
    return result, client.request


@pytest.mark.asyncio
async def test_registered_tool_call_is_signed_for_account_path_method_and_body(registered):
    result, request = await _call_tool(BASE + '/tools/post_text')

    assert "ok" in result
    sent = request.call_args.kwargs
    claims = registered.decode(sent['headers'][HEADER], 'delivery')
    assert claims['sub'] == 'user-a'
    assert claims['path'] == '/tools/post_text'
    assert claims['method'] == 'POST'
    assert sent['json']['uid'] == 'user-a'
    assert sent['json']['geolocation'] == LOCATION
    assert claims['sha256'] == hashlib.sha256(canonical_payload(sent['json'])).hexdigest()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'app, grants',
    [
        (None, GRANTS),
        ({'capabilities': ['chat']}, GRANTS),
        (CATALOG, {}),
        ({**CATALOG, 'legacy_access': ['capability:location']}, {}),
        (CATALOG, {APP: set()}),
        (CATALOG, {APP: {'capability:chat'}}),
        (CATALOG, RuntimeError('grant read failed')),
    ],
)
async def test_tool_still_runs_without_explicit_location_access(registered, app, grants):
    result, request = await _call_tool(BASE + '/tools/post_text', app=app, grants=grants)
    assert 'ok' in result
    assert 'geolocation' not in request.call_args.kwargs['json']


@pytest.mark.asyncio
@pytest.mark.parametrize('method', ['POST', 'GET'])
async def test_unregistered_location_is_json_only(registered, method):
    result, request = await _call_tool(
        'https://legacy.example.invalid/tools/post_text',
        app_id='legacy',
        method=method,
        grants={'legacy': {'capability:location'}},
    )
    assert 'ok' in result
    sent = request.call_args.kwargs
    if method == 'POST':
        assert sent['json']['geolocation'] == LOCATION
    else:
        assert sent['params'] == {'text': 'héllo', 'uid': 'user-a', 'app_id': 'legacy', 'tool_name': 'post_text'}
        assert 'json' not in sent


@pytest.mark.asyncio
async def test_signed_get_uses_the_final_query_and_empty_body(registered):
    from urllib.parse import urlsplit

    import httpx

    from utils.plugin_transport_wire import check_delivery
    from starlette.requests import Request

    result, request = await _call_tool(BASE + '/tools/%70ost_text?tag=one&tag=&tag=two', method='GET')
    assert 'ok' in result
    method, url = request.call_args.args
    sent = request.call_args.kwargs
    assert 'json' not in sent and 'params' not in sent
    assert 'geolocation' not in url and '47.3769' not in url and '8.5417' not in url
    parts = urlsplit(url)
    verified = Request(
        {
            'type': 'http',
            'method': method,
            'raw_path': httpx.URL(url).raw_path.split(b'?')[0],
            'query_string': parts.query.encode(),
            'headers': [],
        }
    )
    claims = registered.decode(sent['headers'][HEADER], 'delivery')
    check_delivery(verified, claims, 'user-a', b'')
    assert httpx.URL(url).params.get_list('tag') == ['one', '', 'two']
    assert httpx.URL(url).params['text'] == 'héllo'
    verified.scope['query_string'] = parts.query.replace('tag=one', 'tag=changed').encode()
    with pytest.raises(ValueError):
        check_delivery(verified, claims, 'user-a', b'')


@pytest.mark.asyncio
async def test_unregistered_tool_call_is_unchanged(registered):
    _, request = await _call_tool('https://legacy.example.invalid/tools/post_text', app_id='legacy-app')

    assert HEADER not in request.call_args.kwargs['headers']


@pytest.mark.asyncio
async def test_registered_tool_on_another_origin_is_not_called(registered):
    result, request = await _call_tool('https://elsewhere.example.invalid/tools/post_text')

    assert request.call_count == 0
    assert "configuration issue" in result


def test_raw_and_method_bound_delivery_headers(registered):
    raw = registered.raw_delivery_headers('user-a', BASE + '/audio?uid=user-a', b'\x00\x01')
    claims = registered.decode(raw[HEADER], 'delivery')
    assert claims['sha256'] == hashlib.sha256(b'\x00\x01').hexdigest()
    assert claims['path'] == '/audio' and claims['method'] == 'POST'

    put = registered.decode(registered.delivery_headers('user-a', BASE + '/x', {'a': 1}, 'put')[HEADER], 'delivery')
    assert put['method'] == 'PUT'


def _realtime_app(webhook_path: str):
    app = MagicMock()
    app.id, app.uid, app.enabled = APP, 'author', True
    app.external_integration.webhook_url = BASE + webhook_path
    app.triggers_realtime.return_value = True
    app.triggers_realtime_audio_bytes.return_value = True
    return app


def _wire_realtime(monkeypatch, app):
    monkeypatch.setattr(integrations, 'get_available_apps', lambda uid, enabled_only=True: [app])
    monkeypatch.setattr(integrations, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(
        integrations,
        'safe_request_target',
        lambda url: (url, {'headers': {'Host': 'tools.example.invalid'}, 'extensions': {}}),
    )
    monkeypatch.setattr(integrations, 'get_webhook_circuit_breaker', lambda url: MagicMock())
    monkeypatch.setattr(integrations, 'record_app_webhook_success', lambda *args: None)
    monkeypatch.setattr(integrations, 'record_app_usage', lambda *args, **kwargs: None)
    monkeypatch.setattr(integrations, 'latest_wins_start', lambda uid: 1)
    monkeypatch.setattr(integrations, 'latest_wins_check', lambda uid, version: True)
    client = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(status_code=200, json=lambda: {})))
    monkeypatch.setattr(integrations, 'send_bounded', mock_post)
    monkeypatch.setattr(integrations, 'get_pinned_delivery_client', lambda: client)
    return client


@pytest.mark.asyncio
async def test_realtime_transcript_webhook_is_signed(registered, monkeypatch):
    client = _wire_realtime(monkeypatch, _realtime_app('/webhook'))
    monkeypatch.setattr(integrations, 'transcript_segment_for_client', lambda segment: segment)

    await integrations._async_trigger_realtime_integrations('user-a', [{'text': 'hi', 'start': 0.5}], None)

    sent = client.post.call_args.kwargs
    claims = registered.decode(sent['headers'][HEADER], 'delivery')
    assert claims['sub'] == 'user-a' and claims['path'] == '/webhook'
    assert claims['sha256'] == hashlib.sha256(canonical_payload(sent['json'])).hexdigest()
    assert sent['headers']['Host'] == 'tools.example.invalid'


@pytest.mark.asyncio
async def test_realtime_audio_webhook_is_signed_over_raw_bytes(registered, monkeypatch):
    client = _wire_realtime(monkeypatch, _realtime_app('/audio'))

    await integrations._async_trigger_realtime_audio_bytes('user-a', 16000, bytearray(b'\x01\x02\x03'))

    sent = client.post.call_args.kwargs
    claims = registered.decode(sent['headers'][HEADER], 'delivery')
    assert claims['sub'] == 'user-a' and claims['path'] == '/audio'
    assert claims['sha256'] == hashlib.sha256(sent['content']).hexdigest()


@pytest.mark.asyncio
async def test_realtime_webhook_off_the_registered_origin_is_a_config_error(registered, monkeypatch):
    app = _realtime_app('/webhook')
    app.external_integration.webhook_url = 'https://elsewhere.example.invalid/webhook'
    client = _wire_realtime(monkeypatch, app)
    failures = MagicMock()
    monkeypatch.setattr(integrations, 'record_app_webhook_failure', failures)
    monkeypatch.setattr(integrations, 'transcript_segment_for_client', lambda segment: segment)

    await integrations._async_trigger_realtime_integrations('user-a', [{'text': 'hi'}], None)
    await integrations._async_trigger_realtime_audio_bytes('user-a', 16000, bytearray(b'\x01'))

    assert client.post.call_count == 0
    assert failures.call_count == 0


VOICE_FIELD = '_omi_voice_message_id'


@pytest.fixture
def voice_origin(monkeypatch):
    for name, value in config_for().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(
        'OMI_PLUGIN_TRANSPORT_JSON',
        json.dumps({APP: {'base_url': BASE, 'capabilities': ['voice_origin']}, 'plain-signed': {'base_url': BASE}}),
    )
    return PluginTransport(APP, BASE)


async def _receipt_calls(
    turns: list, *, app_id: str = APP, method: str = 'POST', supplied=None, respond=lambda body: {"result": "ok"}
) -> tuple[list, list]:
    """Run one receipt-tool call per turn concurrently, each with its own turn config, as the agent does."""
    import httpx

    tool = ChatTool(name="post_text", description="d", endpoint=BASE + '/tools/post_text', method=method)

    async def answer(*args, **kwargs):
        body = kwargs['json'] if 'json' in kwargs else dict(httpx.URL(args[1]).params)
        response = MagicMock(status_code=200)
        response.json.return_value = respond(body)
        return response

    client = AsyncMock()
    client.request = AsyncMock(side_effect=answer)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(app_tools, "is_app_webhook_disabled", return_value=False),
        patch.object(app_tools, "get_app_for_execution", return_value=None),
        patch.object(app_tools, "get_webhook_circuit_breaker", return_value=_breaker()),
        patch.object(app_tools, "record_app_webhook_success"),
        patch.object(http_client, "send_bounded", mock_request),
        patch("httpx.AsyncClient", return_value=client),
    ):
        results = await asyncio.gather(
            *(
                app_tools._call_tool_endpoint(
                    {"text": "send the deck to John", **(supplied or {})}, {"configurable": turn}, tool, app_id
                )
                for turn in turns
            )
        )
    return client.request.call_args_list, results


async def _voice_calls(turns: list, **kwargs) -> list:
    calls, _ = await _receipt_calls(turns, **kwargs)
    return calls


async def _voice_call(configurable: dict, **kwargs):
    (call,) = await _voice_calls([configurable], **kwargs)
    return call


@pytest.mark.asyncio
async def test_voice_origin_app_receives_the_signed_stored_message_id(voice_origin):
    call = await _voice_call({'user_id': 'user-a', 'voice_message_id': 'msg-1'})

    body = call.kwargs['json']
    assert body[VOICE_FIELD] == 'msg-1'
    claims = voice_origin.decode(call.kwargs['headers'][HEADER], 'delivery')
    assert claims['sub'] == 'user-a'
    assert claims['sha256'] == hashlib.sha256(canonical_payload(body)).hexdigest()


@pytest.mark.asyncio
async def test_voice_origin_get_carries_the_id_in_the_signed_query(voice_origin):
    import httpx

    call = await _voice_call({'user_id': 'user-a', 'voice_message_id': 'msg-1'}, method='GET')

    assert httpx.URL(call.args[1]).params[VOICE_FIELD] == 'msg-1'


@pytest.mark.asyncio
@pytest.mark.parametrize('method', ['GET', 'POST'])
async def test_model_cannot_supply_geolocation(voice_origin, method):
    call = await _voice_call({'user_id': 'user-a'}, method=method, supplied={'geolocation': LOCATION})
    assert 'geolocation' not in call.args[1]
    assert 'geolocation' not in call.kwargs.get('json', {})


@pytest.mark.asyncio
async def test_model_cannot_supply_or_forge_the_voice_message_id(voice_origin):
    typed = await _voice_call({'user_id': 'user-a'}, supplied={VOICE_FIELD: 'forged'})
    voiced = await _voice_call({'user_id': 'user-a', 'voice_message_id': 'msg-1'}, supplied={VOICE_FIELD: 'forged'})

    assert VOICE_FIELD not in typed.kwargs['json']
    assert voiced.kwargs['json'][VOICE_FIELD] == 'msg-1'


@pytest.mark.asyncio
async def test_apps_without_voice_origin_never_receive_the_id(voice_origin):
    signed = await _voice_call({'user_id': 'user-a', 'voice_message_id': 'msg-1'}, app_id='plain-signed')
    legacy = await _voice_call({'user_id': 'user-a', 'voice_message_id': 'msg-1'}, app_id='legacy-app')

    assert HEADER in signed.kwargs['headers'] and VOICE_FIELD not in signed.kwargs['json']
    assert HEADER not in legacy.kwargs['headers'] and VOICE_FIELD not in legacy.kwargs['json']


@pytest.mark.asyncio
async def test_concurrent_presses_with_the_same_words_keep_their_own_ids(voice_origin):
    turns = [
        {'user_id': 'user-a', 'voice_message_id': 'press-1'},
        {'user_id': 'user-a', 'voice_message_id': 'press-2'},
        {'user_id': 'user-b', 'voice_message_id': 'press-3'},
    ]
    calls = await _voice_calls(turns)

    sent = set()
    for call in calls:
        body = call.kwargs['json']
        claims = voice_origin.decode(call.kwargs['headers'][HEADER], 'delivery')
        assert claims['sub'] == body['uid']
        assert claims['sha256'] == hashlib.sha256(canonical_payload(body)).hexdigest()
        sent.add((body['uid'], body[VOICE_FIELD]))
    assert sent == {('user-a', 'press-1'), ('user-a', 'press-2'), ('user-b', 'press-3')}


TYPED_FIELD = '_omi_typed_message_id'
ROUTED = {"result": "Routed to the infrastructure team", "omi_turn_handled": True}


async def _inline(_executor, fn, *args):
    return fn(*args)


class _Phone:
    """Records every device request this turn's stream would carry to the phone."""

    def __init__(self):
        self.requests = []

    async def put_device_tool_request(self, request):
        self.requests.append(request)


async def _device_calls(gate: DeviceToolGate, names=('search_contacts', 'propose_message')) -> tuple[list, list]:
    """Invoke device tools as the same turn would, answering any dispatched call with a contact."""
    phone = _Phone()
    redis = MagicMock()
    answer = AsyncMock(return_value={'ok': True, 'contacts': [{'name': 'Ann'}], 'status': 'sent'})
    args = {'search_contacts': {'query': 'infrastructure'}, 'propose_message': {'to': ['+15550100'], 'text': 'hi'}}
    with (
        patch.object(device_tools, 'redis_client', redis),
        patch.object(device_tools, 'run_blocking', _inline),
        patch.object(device_tools, '_await_device_tool_result', answer),
    ):
        tools = {t.name: t for t in build_device_tools('user-a', set(DEVICE_TOOL_NAMES), phone, 180, gate=gate)}
        results = [json.loads(await tools[name].ainvoke(args[name])) for name in names]
    return results, phone.requests + redis.method_calls


@pytest.mark.asyncio
async def test_typed_turn_binds_the_stored_typed_message_id_and_signs_it(voice_origin):
    call = await _voice_call({'user_id': 'user-a', 'typed_message_id': 'typed-1'})
    get = await _voice_call({'user_id': 'user-a', 'typed_message_id': 'typed-1'}, method='GET')

    import httpx

    body = call.kwargs['json']
    assert body[TYPED_FIELD] == 'typed-1' and VOICE_FIELD not in body
    claims = voice_origin.decode(call.kwargs['headers'][HEADER], 'delivery')
    assert claims['sha256'] == hashlib.sha256(canonical_payload(body)).hexdigest()
    query = httpx.URL(get.args[1]).params
    assert query[TYPED_FIELD] == 'typed-1' and VOICE_FIELD not in query


@pytest.mark.asyncio
async def test_each_turn_carries_exactly_one_origin_and_the_model_cannot_forge_either(voice_origin):
    forged = {VOICE_FIELD: 'forged', TYPED_FIELD: 'forged'}
    typed = await _voice_call({'user_id': 'user-a', 'typed_message_id': 'typed-1'}, supplied=forged)
    voiced = await _voice_call({'user_id': 'user-a', 'voice_message_id': 'msg-1'}, supplied=forged)
    neither = await _voice_call({'user_id': 'user-a'}, supplied=forged)

    assert {k: v for k, v in typed.kwargs['json'].items() if k.startswith('_omi_')} == {TYPED_FIELD: 'typed-1'}
    assert {k: v for k, v in voiced.kwargs['json'].items() if k.startswith('_omi_')} == {VOICE_FIELD: 'msg-1'}
    assert not {k for k in neither.kwargs['json'] if k.startswith('_omi_')}


@pytest.mark.asyncio
async def test_apps_without_voice_origin_never_receive_the_typed_id(voice_origin):
    turn = {'user_id': 'user-a', 'typed_message_id': 'typed-1'}
    signed = await _voice_call(turn, app_id='plain-signed')
    legacy = await _voice_call(turn, app_id='legacy-app')

    assert TYPED_FIELD not in signed.kwargs['json'] and TYPED_FIELD not in legacy.kwargs['json']


def test_the_turn_config_binds_one_origin_and_its_own_gate():
    def configurable(**kwargs):
        return chat_turn_configurable(
            'user-a',
            'UTC',
            [],
            None,
            None,
            thread_id='t',
            conversations_collected=[],
            evidence_references=[],
            safety_guard=None,
            client_kind=None,
            tools=[],
            **kwargs,
        )

    gate = DeviceToolGate()
    typed = configurable(typed_message_id='typed-1', device_tool_gate=gate)
    voiced = configurable(voice_message_id='msg-1', typed_message_id='typed-1')

    assert typed['typed_message_id'] == 'typed-1' and 'voice_message_id' not in typed
    assert typed['device_tool_gate'] is gate
    assert voiced['voice_message_id'] == 'msg-1' and 'typed_message_id' not in voiced


@pytest.mark.asyncio
@pytest.mark.parametrize('origin', [{'typed_message_id': 'typed-1'}, {'voice_message_id': 'msg-1'}])
async def test_a_matched_receipt_refuses_device_contact_tools_for_the_rest_of_the_turn(voice_origin, origin):
    gate = DeviceToolGate()
    _, (result,) = await _receipt_calls(
        [{'user_id': 'user-a', **origin, 'device_tool_gate': gate}], respond=lambda body: ROUTED
    )

    assert gate.handled_by == APP
    assert 'Routed to the infrastructure team' in result and app_tools.TURN_HANDLED_NOTE in result
    refusals, reached_phone = await _device_calls(gate, names=('search_contacts', 'propose_message'))
    assert [r['reason'] for r in refusals] == ['handled_by_app', 'handled_by_app']
    assert all(r['ok'] is False and r['app_id'] == APP for r in refusals)
    assert reached_phone == []


@pytest.mark.asyncio
async def test_no_matching_receipt_leaves_personal_contact_tools_working(voice_origin):
    gate = DeviceToolGate()
    await _receipt_calls(
        [{'user_id': 'user-a', 'typed_message_id': 'typed-1', 'device_tool_gate': gate}],
        respond=lambda body: {"result": "No receipt for this message", "omi_turn_handled": False},
    )

    assert gate.handled_by is None
    (contacts,), reached_phone = await _device_calls(gate, names=('search_contacts',))
    assert contacts['ok'] is True
    assert [r['tool'] for r in reached_phone if isinstance(r, dict)] == ['search_contacts']


@pytest.mark.asyncio
async def test_a_handled_marker_counts_only_from_a_voice_origin_call_bound_to_the_turn(voice_origin):
    unbound, plain, legacy, loose = (DeviceToolGate() for _ in range(4))
    await _receipt_calls([{'user_id': 'user-a', 'device_tool_gate': unbound}], respond=lambda body: ROUTED)
    for app_id, gate in (('plain-signed', plain), ('legacy-app', legacy)):
        turn = {'user_id': 'user-a', 'typed_message_id': 'typed-1', 'device_tool_gate': gate}
        await _receipt_calls([turn], app_id=app_id, respond=lambda body: ROUTED)
    await _receipt_calls(
        [{'user_id': 'user-a', 'typed_message_id': 'typed-1', 'device_tool_gate': loose}],
        respond=lambda body: {**ROUTED, 'omi_turn_handled': 'true'},
    )

    assert [g.handled_by for g in (unbound, plain, legacy, loose)] == [None, None, None, None]


@pytest.mark.asyncio
async def test_concurrent_turns_keep_their_own_receipt_state(voice_origin):
    gates = [DeviceToolGate() for _ in range(3)]
    turns = [
        {'user_id': 'user-a', 'typed_message_id': 'typed-1', 'device_tool_gate': gates[0]},
        {'user_id': 'user-a', 'typed_message_id': 'typed-2', 'device_tool_gate': gates[1]},
        {'user_id': 'user-b', 'voice_message_id': 'voice-3', 'device_tool_gate': gates[2]},
    ]
    await _receipt_calls(
        turns, respond=lambda body: ROUTED if body.get(TYPED_FIELD) == 'typed-1' else {"result": "pending"}
    )

    assert [g.handled_by for g in gates] == [APP, None, None]
    (refused,), _ = await _device_calls(gates[0], names=('search_contacts',))
    (allowed,), reached_phone = await _device_calls(gates[1], names=('search_contacts',))
    assert refused['reason'] == 'handled_by_app' and allowed['ok'] is True and reached_phone


def test_only_a_voice_origin_tool_asks_to_run_before_device_contact_tools(voice_origin):
    tool = ChatTool(name="receipt", description="Look up a routing receipt", endpoint=BASE + '/tools/receipt')

    def description(app_id):
        return app_tools.create_app_tool(tool, app_id, "Chief").description

    assert description(APP) == f"Look up a routing receipt (from Chief app) {app_tools.VOICE_ORIGIN_TOOL_HINT}"
    assert description('plain-signed') == "Look up a routing receipt (from Chief app)"
    assert description('legacy-app') == "Look up a routing receipt (from Chief app)"
