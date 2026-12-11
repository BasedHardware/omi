"""Exercise MCP add against guarded, synthetic OAuth and tool discovery responses."""

import json
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import apps as apps_router
from utils import http_client, mcp_client

MCP_ORIGIN = 'https://mcp.example.test'
MCP_URL = f'{MCP_ORIGIN}/mcp'
OAUTH_ORIGIN = 'https://auth.example.test'
ISSUER = f'{OAUTH_ORIGIN}/auth/v1'
AS_PATH = '/.well-known/oauth-authorization-server'
RESOURCE_PATH = '/.well-known/oauth-protected-resource'
AS_METADATA = {
    'issuer': ISSUER,
    'authorization_endpoint': f'{ISSUER}/authorize',
    'token_endpoint': f'{ISSUER}/token',
    'registration_endpoint': f'{ISSUER}/register',
    'scopes_supported': ['tools:read'],
}


@pytest.fixture
def add_server(monkeypatch):
    def run_fixture(responses):
        guarded = []
        outbound = []
        stored = []

        async def safe_targets(url):
            guarded.append(url)
            parsed = urlsplit(url)
            pinned_url = parsed._replace(netloc='8.8.8.8').geturl()
            return [(pinned_url, {'headers': {'host': parsed.netloc}, 'extensions': {}})]

        def remote(request):
            assert request.url.host == '8.8.8.8'
            url = str(request.url.copy_with(host=request.headers['host']))
            outbound.append((request.method, url))
            return responses[(request.method, url)](request)

        async_client = httpx.AsyncClient
        monkeypatch.setattr(
            mcp_client.httpx,
            'AsyncClient',
            lambda **kwargs: async_client(transport=httpx.MockTransport(remote), **kwargs),
        )
        monkeypatch.setattr(http_client, 'safe_request_targets_async', safe_targets)
        monkeypatch.setattr(mcp_client, 'safe_request_targets_async', safe_targets)
        monkeypatch.setattr(apps_router, 'fetch_brandfetch_logo', AsyncMock(return_value=None))
        monkeypatch.setattr(apps_router, 'get_user_from_uid', lambda uid: {})
        monkeypatch.setattr(apps_router, 'create_mcp_oauth_state', lambda app_id, uid: 'state')
        monkeypatch.setattr(apps_router, 'add_app_to_db', stored.append)
        monkeypatch.setenv('BASE_API_URL', 'https://api.example.test')

        app = FastAPI()
        app.include_router(apps_router.router)
        app.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: 'owner'
        with TestClient(app) as client:
            response = client.post('/v1/apps/mcp', json={'name': 'Fixture MCP', 'mcp_server_url': MCP_URL})
        assert guarded == [url for _, url in outbound]
        return response, outbound, stored

    return run_fixture


def reply(status, **kwargs):
    return lambda _: httpx.Response(status, **kwargs)


@pytest.mark.parametrize('advertised', [True, False], ids=['challenge', 'well-known'])
def test_add_discovers_protected_resource_and_starts_oauth(add_server, advertised):
    resource_url = f'{MCP_ORIGIN}/metadata' if advertised else f'{MCP_ORIGIN}{RESOURCE_PATH}/mcp'
    if advertised:
        challenge = f'Bearer realm="fixture", resource_metadata="{resource_url}"'
    else:
        challenge = 'Bearer realm="fixture"'

    def initialize(request):
        assert json.loads(request.content)['method'] == 'initialize'
        return httpx.Response(401, headers={'www-authenticate': challenge})

    def register(request):
        assert json.loads(request.content)['redirect_uris'] == ['https://api.example.test/v1/apps/mcp/callback']
        return httpx.Response(201, json={'client_id': 'fixture-client'})

    responses = {
        ('GET', MCP_ORIGIN + AS_PATH): reply(404),
        ('POST', MCP_URL): initialize,
        ('GET', resource_url): reply(200, json={'resource': MCP_URL, 'authorization_servers': [ISSUER]}),
        ('GET', OAUTH_ORIGIN + AS_PATH + '/auth/v1'): reply(404),
        ('GET', ISSUER + AS_PATH): reply(302, headers={'location': '/metadata'}),
        ('GET', OAUTH_ORIGIN + '/metadata'): reply(200, json=AS_METADATA),
        ('POST', AS_METADATA['registration_endpoint']): register,
    }
    response, outbound, stored = add_server(responses)

    assert outbound == list(responses)
    assert response.status_code == 200
    payload = response.json()
    assert payload['requires_oauth'] is True
    auth_url = urlsplit(payload['auth_url'])
    assert auth_url._replace(query='').geturl() == AS_METADATA['authorization_endpoint']
    params = parse_qs(auth_url.query)
    assert params['client_id'] == ['fixture-client']
    assert params['scope'] == ['tools:read']
    assert params['code_challenge_method'] == ['S256']
    assert stored[0]['status'] == 'pending_mcp_auth'
    assert stored[0]['external_integration']['mcp_oauth_tokens']['token_endpoint'] == AS_METADATA['token_endpoint']


@pytest.mark.parametrize('upstream_status, expected', [(401, 422), (403, 422), (500, 502)])
def test_add_maps_only_upstream_auth_denial_to_422(add_server, upstream_status, expected):
    responses = {
        ('GET', MCP_ORIGIN + AS_PATH): reply(200, json={'authorization_endpoint': 'https://incomplete.example.test'}),
        ('POST', MCP_URL): reply(upstream_status),
        ('GET', MCP_ORIGIN + RESOURCE_PATH + '/mcp'): reply(404),
        ('GET', MCP_ORIGIN + RESOURCE_PATH): reply(404),
        ('GET', MCP_URL + '/sse'): reply(404),
        ('GET', MCP_URL): reply(404),
    }
    response, outbound, stored = add_server(responses)

    assert ('GET', MCP_ORIGIN + RESOURCE_PATH) in outbound
    assert response.status_code == expected
    assert response.json()['detail'] == (
        'MCP server requires authentication' if expected == 422 else 'Failed to discover MCP tools'
    )
    assert not stored


def test_add_prefers_origin_authorization_server_metadata(add_server):
    responses = {
        ('GET', MCP_ORIGIN + AS_PATH): reply(200, json=AS_METADATA),
        ('POST', AS_METADATA['registration_endpoint']): reply(201, json={'client_id': 'legacy-client'}),
    }
    response, outbound, _ = add_server(responses)

    assert outbound == list(responses)
    assert response.status_code == 200
    assert response.json()['requires_oauth'] is True
