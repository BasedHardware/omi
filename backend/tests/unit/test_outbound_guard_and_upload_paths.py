"""Developer-controlled URLs and client upload filenames must not reach internal targets or paths.

- Chat-tool endpoints, chat-tool manifests, the re-enable probe and every MCP/OAuth request go through
  the public-address guard and connect to the address that was checked.
- 6to4 / Teredo addresses that embed a private IPv4 are rejected.
- Logo and speech-profile staging paths are chosen by the server, never by ``UploadFile.filename``.

DNS is mocked; no test makes a network call.
"""

from contextlib import asynccontextmanager, contextmanager
import asyncio
import ipaddress
import socket

import httpx
import pytest
from fastapi import HTTPException

import utils.apps as apps_utils
import utils.mcp_client as mcp_client
import utils.retrieval.tools.app_tools as app_tools
from models.app import ChatTool
from routers import apps as apps_router
from utils.http_client import UnsafeWebhookURLError, _is_unsafe_ip, safe_request_target


def _resolve_to(monkeypatch, ip: str) -> None:
    family = socket.AF_INET6 if ':' in ip else socket.AF_INET
    monkeypatch.setattr(
        'utils.http_client.socket.getaddrinfo',
        lambda host, port: [(family, socket.SOCK_STREAM, 6, '', (ip, 0))],
    )


class _NoNetwork:
    """Stands in for an httpx client; any request is a test failure."""

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __getattr__(self, name):
        raise AssertionError(f'unexpected outbound request via {name}')


class _SyncNoNetwork:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __getattr__(self, name):
        raise AssertionError(f'unexpected outbound request via {name}')


# --- address classification ---------------------------------------------------


@pytest.mark.parametrize(
    'address',
    [
        '2002:c0a8:0101::1',  # 6to4 wrapping 192.168.1.1
        '2002:7f00:0001::1',  # 6to4 wrapping 127.0.0.1
        '2002:a9fe:a9fe::1',  # 6to4 wrapping 169.254.169.254 (metadata)
        '2001:0:4136:e378:8000:63bf:3fff:fdd2',  # Teredo; client 192.0.2.45 (documentation range)
    ],
)
def test_embedded_private_ipv4_is_unsafe(address):
    assert _is_unsafe_ip(ipaddress.ip_address(address))


def test_pinned_target_rejects_6to4_private(monkeypatch):
    _resolve_to(monkeypatch, '2002:c0a8:0101::1')
    with pytest.raises(UnsafeWebhookURLError):
        safe_request_target('https://tool.example/run')


# --- chat tools ----------------------------------------------------------------


def test_chat_tool_endpoint_on_private_address_is_not_called(monkeypatch):
    _resolve_to(monkeypatch, '10.1.2.3')
    monkeypatch.setattr(app_tools, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_tools.httpx, 'AsyncClient', _NoNetwork)

    tool = ChatTool(name='probe', description='d', endpoint='http://internal.example/admin')
    result = asyncio.run(app_tools._call_tool_endpoint({}, {'configurable': {'user_id': 'uid-1'}}, tool, 'app-ssrf-1'))

    assert 'not a public address' in result


def test_chat_tool_request_targets_the_checked_address(monkeypatch):
    _resolve_to(monkeypatch, '93.184.216.34')
    monkeypatch.setattr(app_tools, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_success', lambda *a, **k: None)
    seen = {}

    class _Client(_NoNetwork):
        @asynccontextmanager
        async def stream(self, method, url, **kwargs):
            seen.update(method=method, url=url, **kwargs)
            yield httpx.Response(200, request=httpx.Request(method, url), json={'result': 'ok'})

    monkeypatch.setattr(app_tools.httpx, 'AsyncClient', _Client)

    tool = ChatTool(name='probe', description='d', endpoint='https://tool.example/run')
    result = asyncio.run(app_tools._call_tool_endpoint({}, {'configurable': {'user_id': 'u'}}, tool, 'app-pin-1'))

    assert 'ok' in result
    assert seen['url'] == 'https://93.184.216.34/run'
    assert seen['headers']['Host'] == 'tool.example'
    assert seen['extensions'] == {'sni_hostname': 'tool.example'}
    assert seen['follow_redirects'] is False


def test_chat_tool_falls_back_to_the_next_checked_address(monkeypatch):
    monkeypatch.setattr(
        'utils.http_client.socket.getaddrinfo',
        lambda host, port: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.35', 0)),
        ],
    )
    monkeypatch.setattr(app_tools, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_success', lambda *a, **k: None)
    tried = []

    class _Client(_NoNetwork):
        @asynccontextmanager
        async def stream(self, method, url, **kwargs):
            tried.append(url)
            if '93.184.216.34' in url:
                raise httpx.ConnectError('unreachable')
            yield httpx.Response(200, request=httpx.Request(method, url), json={'result': 'ok'})

    monkeypatch.setattr(app_tools.httpx, 'AsyncClient', _Client)

    tool = ChatTool(name='probe', description='d', endpoint='https://tool.example/run')
    result = asyncio.run(app_tools._call_tool_endpoint({}, {'configurable': {'user_id': 'u'}}, tool, 'app-fb-1'))

    assert 'ok' in result
    assert tried == ['https://93.184.216.34/run', 'https://93.184.216.35/run']


def test_rejected_chat_tool_endpoint_releases_the_breaker_probe(monkeypatch):
    _resolve_to(monkeypatch, '10.1.2.3')
    monkeypatch.setattr(app_tools, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_failure', lambda *a, **k: None)
    monkeypatch.setattr(app_tools, '_handle_app_webhook_disable', lambda *a, **k: None)
    monkeypatch.setattr(app_tools.httpx, 'AsyncClient', _NoNetwork)
    calls = []

    class _Breaker:
        def allow_request(self):
            return True

        def record_failure(self):
            calls.append('failure')

        def record_success(self):
            calls.append('success')

    monkeypatch.setattr(app_tools, 'get_webhook_circuit_breaker', lambda url: _Breaker())

    tool = ChatTool(name='probe', description='d', endpoint='http://internal.example/admin')
    asyncio.run(app_tools._call_tool_endpoint({}, {'configurable': {'user_id': 'u'}}, tool, 'app-cb-1'))

    assert calls == ['failure']


# --- manifest + re-enable probe --------------------------------------------------


def test_manifest_on_private_address_is_not_fetched(monkeypatch):
    _resolve_to(monkeypatch, '169.254.169.254')
    monkeypatch.setattr(apps_utils.httpx, 'Client', _SyncNoNetwork)

    assert apps_utils.fetch_app_chat_tools_from_manifest('http://manifest.example/m.json', force_refresh=True) is None


def test_reenable_probe_refuses_private_endpoint(monkeypatch):
    _resolve_to(monkeypatch, '127.0.0.1')
    monkeypatch.setattr(apps_utils.httpx, 'Client', _SyncNoNetwork)

    app = {'external_integration': {'mcp_server_url': 'http://mcp.example/'}}
    with pytest.raises(HTTPException) as exc_info:
        apps_utils.validate_app_endpoints_for_reenable(app, {}, 'app-1')

    assert exc_info.value.status_code == 400
    assert 'public address' in exc_info.value.detail


def test_sync_pinned_request_targets_the_checked_address(monkeypatch):
    _resolve_to(monkeypatch, '93.184.216.34')
    seen = {}

    class _Client(_SyncNoNetwork):
        def __init__(self, *args, **kwargs):
            seen['client'] = kwargs

        @contextmanager
        def stream(self, method, url, **kwargs):
            seen.update(method=method, url=url, **kwargs)
            yield httpx.Response(200, request=httpx.Request(method, url))

    monkeypatch.setattr(apps_utils.httpx, 'Client', _Client)

    apps_utils._pinned_request('GET', 'https://manifest.example/m.json', headers={'Accept': 'application/json'})

    assert seen['url'] == 'https://93.184.216.34/m.json'
    assert seen['headers'] == {
        'Accept': 'application/json',
        'Accept-Encoding': 'gzip, deflate',
        'Host': 'manifest.example',
    }
    assert seen['extensions'] == {'sni_hostname': 'manifest.example'}
    assert seen['client']['follow_redirects'] is False


# --- MCP client ------------------------------------------------------------------


def test_mcp_post_to_private_address_is_refused(monkeypatch):
    _resolve_to(monkeypatch, '10.0.0.8')
    monkeypatch.setattr(mcp_client.httpx, 'AsyncClient', _NoNetwork)

    with pytest.raises(UnsafeWebhookURLError):
        asyncio.run(mcp_client._mcp_post('http://mcp.example/', {'jsonrpc': '2.0', 'method': 'x'}, uid='owner'))


def test_mcp_token_endpoint_from_metadata_is_guarded(monkeypatch):
    _resolve_to(monkeypatch, '192.168.0.10')
    monkeypatch.setattr(mcp_client.httpx, 'AsyncClient', _NoNetwork)

    with pytest.raises(UnsafeWebhookURLError):
        asyncio.run(
            mcp_client.exchange_oauth_code('http://idp.example/token', 'code', 'https://cb', 'client', uid='owner')
        )


def test_oauth_metadata_redirect_to_private_address_is_not_followed(monkeypatch):
    answers = {'mcp.example': '93.184.216.34', 'internal.example': '10.0.0.9'}
    resolved_hosts = []

    def resolve(host, port):
        resolved_hosts.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (answers[host], 0))]

    monkeypatch.setattr(
        'utils.http_client.socket.getaddrinfo',
        resolve,
    )
    requested = []

    class _Client(_NoNetwork):
        @asynccontextmanager
        async def stream(self, method, url, **kwargs):
            requested.append(url)
            yield httpx.Response(
                302,
                headers={'location': 'http://internal.example/.well-known/oauth-authorization-server'},
                request=httpx.Request(method, url),
            )

    monkeypatch.setattr(mcp_client.httpx, 'AsyncClient', _Client)

    assert asyncio.run(mcp_client.discover_oauth_metadata('https://mcp.example/mcp', uid='owner')) is None
    assert requested == [
        'https://93.184.216.34/.well-known/oauth-authorization-server',
        'https://93.184.216.34/mcp',
        'https://93.184.216.34/.well-known/oauth-protected-resource/mcp',
        'https://93.184.216.34/.well-known/oauth-protected-resource',
    ]
    assert all(url.startswith('https://93.184.216.34/') for url in requested)
    # Cross-origin redirect is rejected before DNS resolution of internal.example.
    assert resolved_hosts.count('internal.example') == 0


def test_oauth_metadata_same_origin_redirect_to_private_address_is_not_followed(monkeypatch):
    answers = iter(['93.184.216.34', '10.0.0.9'])
    resolved_hosts = []

    def resolve(host, port):
        resolved_hosts.append(host)
        ip = next(answers, '10.0.0.9')
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0))]

    monkeypatch.setattr('utils.http_client.socket.getaddrinfo', resolve)
    requested = []

    class _Client(_NoNetwork):
        @asynccontextmanager
        async def stream(self, method, url, **kwargs):
            requested.append(url)
            yield httpx.Response(
                302,
                headers={'location': 'https://mcp.example/metadata'},
                request=httpx.Request(method, url),
            )

    monkeypatch.setattr(mcp_client.httpx, 'AsyncClient', _Client)

    assert asyncio.run(mcp_client.discover_oauth_metadata('https://mcp.example/mcp', uid='owner')) is None
    assert requested == ['https://93.184.216.34/.well-known/oauth-authorization-server']
    assert resolved_hosts[:2] == ['mcp.example', 'mcp.example']


# --- upload staging paths ----------------------------------------------------------


@pytest.mark.parametrize('app_id', ['01KABCDEF', '../../app/main', '..'])
def test_logo_temp_path_stays_in_staging_dir(app_id):
    path = apps_router._logo_temp_path(app_id)
    assert path.startswith('_temp/apps/')
    assert '/' not in path[len('_temp/apps/') :]


def test_upload_routes_never_use_client_filename():
    import inspect

    from routers import speech_profile

    for module in (apps_router, speech_profile):
        assert 'file.filename' not in inspect.getsource(module), module.__name__
