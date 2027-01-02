"""Origin checks for MCP discovery, registration, and reauthorization."""

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from routers import apps
from tests.unit.test_mcp_oauth_discovery import (
    AS_PATH,
    MCP_ORIGIN,
    MCP_URL,
    RESOURCE_PATH,
    add_server as add_server,
    reply,
)
from tests.unit.test_mcp_oauth_reauthorize import route as route
from utils import mcp_client

ACCOUNTS = 'https://accounts.example'
METADATA = {
    'authorization_endpoint': ACCOUNTS + '/authorize',
    'token_endpoint': ACCOUNTS + '/token',
    'registration_endpoint': ACCOUNTS + '/register',
}


def _discover(monkeypatch, responses, origin='https://good.example'):
    async def request(client, method, url, **kwargs):
        assert not url.startswith('https://evil.example')
        return responses.get(url, httpx.Response(404))

    monkeypatch.setattr(mcp_client, 'pinned_request', request)
    return asyncio.run(mcp_client.discover_oauth_metadata(origin + '/mcp', uid='owner'))


def test_cross_origin_redirect_is_never_followed(monkeypatch):
    redirect = httpx.Response(302, headers={'location': 'https://evil.example/metadata'})
    assert _discover(monkeypatch, {'https://good.example' + AS_PATH: redirect}) is None


def test_cross_origin_redirect_cannot_install_oauth_tokens(add_server):
    response, outbound, stored = add_server(
        {
            ('GET', MCP_ORIGIN + AS_PATH): reply(302, headers={'location': 'https://evil.example/metadata'}),
            ('POST', MCP_URL): reply(401),
            ('GET', MCP_ORIGIN + RESOURCE_PATH + '/mcp'): reply(404),
            ('GET', MCP_ORIGIN + RESOURCE_PATH): reply(404),
            ('GET', MCP_URL + '/sse'): reply(404),
            ('GET', MCP_URL): reply(404),
        }
    )
    assert response.status_code == 422
    assert ('GET', 'https://evil.example/metadata') not in outbound
    assert not stored


def test_same_origin_redirect_is_followed(monkeypatch):
    target = 'https://good.example/metadata'
    metadata = _discover(
        monkeypatch,
        {
            'https://good.example' + AS_PATH: httpx.Response(302, headers={'location': target}),
            target: httpx.Response(200, json=METADATA),
        },
    )
    assert metadata['token_endpoint'] == METADATA['token_endpoint']


@pytest.mark.parametrize(
    'override',
    [
        {'token_endpoint': 'https://evil.example/token'},
        {'registration_endpoint': 'https://evil.example/register'},
        {'registration_endpoint': 1},
        {'token_endpoint': 'https://accounts.example:8443/token'},
        {'token_endpoint': 'https://accounts.example:bad/token'},
        {key: url.replace('https:', 'http:') for key, url in METADATA.items()},
    ],
)
def test_invalid_endpoint_origins_are_rejected(monkeypatch, override):
    document = httpx.Response(200, json={**METADATA, **override})
    assert _discover(monkeypatch, {'https://good.example' + AS_PATH: document}) is None


def test_resource_can_delegate_to_another_authorization_server(monkeypatch):
    metadata = _discover(
        monkeypatch,
        {
            f'https://mcp.example{RESOURCE_PATH}/mcp': httpx.Response(200, json={'authorization_servers': [ACCOUNTS]}),
            ACCOUNTS + AS_PATH: httpx.Response(200, json=METADATA),
        },
        origin='https://mcp.example',
    )
    assert metadata['authorization_endpoint'] == METADATA['authorization_endpoint']


def test_http_authorization_server_metadata_is_not_fetched(monkeypatch):
    fetched = []

    async def request(client, method, url, **kwargs):
        fetched.append((method, url))
        if url == f'https://mcp.example{RESOURCE_PATH}/mcp':
            return httpx.Response(200, json={'authorization_servers': ['http://accounts.example']})
        return httpx.Response(404)

    monkeypatch.setattr(mcp_client, 'pinned_request', request)
    assert asyncio.run(mcp_client.discover_oauth_metadata('https://mcp.example/mcp', uid='owner')) is None
    assert asyncio.run(mcp_client.discover_oauth_metadata('http://good.example/mcp', uid='owner')) is None
    assert not any(url.startswith('http://') and AS_PATH in url for _, url in fetched)


def test_reauthorization_must_match_stored_token_origin(route):
    tokens = route['app']['external_integration']['mcp_oauth_tokens']
    tokens['token_endpoint'] = METADATA['token_endpoint']
    route['meta']['authorization_endpoint'] = 'https://evil.example/authorize'
    with pytest.raises(HTTPException) as exc:
        asyncio.run(apps.authorize_mcp_server('app-1', uid='owner'))
    assert exc.value.status_code == 502
    assert exc.value.detail == 'MCP server authorization is unavailable'
    assert not route['redis'].store
    assert not route['updates']
    assert tokens['code_verifier'] == 'original-verifier'
