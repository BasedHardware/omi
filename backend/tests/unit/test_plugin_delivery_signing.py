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

import utils.app_integrations as integrations
import utils.retrieval.tools.app_tools as app_tools
from models.app import ChatTool
from testing.plugin_transport_test_keys import config_for
from utils.plugin_transport import PluginTransport, canonical_payload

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


async def _call_tool(endpoint: str, app_id: str = APP, method: str = 'POST'):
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
        patch.object(app_tools, "get_cached_user_geolocation", return_value={"city": "Zürich"}),
        patch.object(app_tools, "get_webhook_circuit_breaker", return_value=_breaker()),
        patch.object(app_tools, "record_app_webhook_success"),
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
    assert claims['sha256'] == hashlib.sha256(canonical_payload(sent['json'])).hexdigest()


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


async def _voice_calls(turns: list, *, app_id: str = APP, method: str = 'POST', supplied=None) -> list:
    """Run one receipt-tool call per turn concurrently, each with its own turn config, as the agent does."""
    tool = ChatTool(name="post_text", description="d", endpoint=BASE + '/tools/post_text', method=method)
    response = MagicMock(status_code=200)
    response.json.return_value = {"result": "ok"}
    client = AsyncMock()
    client.request = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(app_tools, "is_app_webhook_disabled", return_value=False),
        patch.object(app_tools, "get_cached_user_geolocation", return_value=None),
        patch.object(app_tools, "get_webhook_circuit_breaker", return_value=_breaker()),
        patch.object(app_tools, "record_app_webhook_success"),
        patch("httpx.AsyncClient", return_value=client),
    ):
        await asyncio.gather(
            *(
                app_tools._call_tool_endpoint(
                    {"text": "send the deck to John", **(supplied or {})}, {"configurable": turn}, tool, app_id
                )
                for turn in turns
            )
        )
    return client.request.call_args_list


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
