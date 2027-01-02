"""MCP retry/callback integration: real local HTTP, Redis and Firestore transactions.

Run with a loopback FIRESTORE_EMULATOR_HOST via test.sh (integration marker).
The OAuth/MCP provider is synthetic; Firebase login and external provider-console
configuration are not exercised. No cloud credentials or user data are accepted.
"""

import asyncio
import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
import pytest
import redis
from fastapi import FastAPI
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import apps as apps_db, cache, redis_db
from routers import apps as apps_router
from utils import http_client, mcp_client
from utils.retrieval.tools import app_tools

pytestmark = pytest.mark.integration

SYNTHETIC_CALLBACK = 'http://omi.test/v1/apps/mcp/callback'


@pytest.fixture
def local_redis(monkeypatch):
    binary = shutil.which('redis-server')
    assert binary, 'Install local redis-server before running this integration check'
    with tempfile.TemporaryDirectory(prefix='omi-mcp-oauth-', dir='/tmp') as temporary:
        socket = temporary + '/redis.sock'
        process = subprocess.Popen(
            [binary, '--port', '0', '--unixsocket', socket, '--save', '', '--appendonly', 'no'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        client = redis.Redis(unix_socket_path=socket, socket_timeout=2)
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    if client.ping():
                        break
                except redis.ConnectionError:
                    assert time.monotonic() < deadline, 'Local Redis did not start'
                    time.sleep(0.02)
            # Catalog invalidation holds its own Redis binding and starts a subscriber lazily.
            monkeypatch.setattr(cache, 'r', client)
            monkeypatch.setattr(cache, '_initialized', False)
            monkeypatch.setattr(cache, '_memory_cache', None)
            monkeypatch.setattr(cache, '_pubsub_manager', None)
            try:
                yield client
            finally:
                manager = getattr(cache, '_pubsub_manager')
                if manager is not None:
                    manager.stop()
        finally:
            client.close()
            process.terminate()
            process.wait(timeout=5)


@pytest.fixture
def oauth_provider(monkeypatch):
    state: dict[str, Any] = {
        'codes': {},
        'tokens': set(),
        'refresh_tokens': set(),
        'refresh_count': 0,
        'fail_mcp_with_500': False,
        'hold': None,
    }
    lock = threading.Lock()
    entered, release = threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def send_json(self, status, value):
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == '/.well-known/oauth-authorization-server':
                self.send_json(
                    200,
                    {
                        'authorization_endpoint': state['origin'] + '/authorize',
                        'token_endpoint': state['origin'] + '/token',
                        'scopes_supported': ['read'],
                    },
                )
                return
            if parsed.path == '/authorize':
                query = parse_qs(parsed.query)
                assert query['client_id'] == ['synthetic-client']
                if query.get('redirect_uri') != [SYNTHETIC_CALLBACK]:
                    self.send_json(400, {'error': 'invalid_redirect_uri'})
                    return
                assert query['code_challenge_method'] == ['S256']
                code = uuid4().hex
                state['codes'][code] = query['code_challenge'][0]
                self.send_response(302)
                self.send_header(
                    'Location', SYNTHETIC_CALLBACK + '?' + urlencode({'code': code, 'state': query['state'][0]})
                )
                self.end_headers()
                return
            self.send_error(404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.path == '/token':
                form = parse_qs(body.decode())
                if form.get('grant_type') == ['refresh_token']:
                    incoming_rt = (form.get('refresh_token') or [''])[0]
                    with lock:
                        if incoming_rt not in state['refresh_tokens']:
                            self.send_json(400, {'error': 'invalid_grant'})
                            return
                        state['refresh_tokens'].remove(incoming_rt)
                        state['refresh_count'] += 1
                        seq = state['refresh_count']
                        access = f'synthetic-refreshed-access-{seq}'
                        new_rt = f'synthetic-refreshed-rt-{seq}'
                        state['tokens'].add(access)
                        state['refresh_tokens'].add(new_rt)
                    self.send_json(
                        200,
                        {
                            'access_token': access,
                            'refresh_token': new_rt,
                            'expires_in': 3600,
                            'token_type': 'Bearer',
                        },
                    )
                    return
                code = form['code'][0]
                challenge = state['codes'].pop(code, None)
                actual = base64.urlsafe_b64encode(hashlib.sha256(form['code_verifier'][0].encode()).digest())
                if challenge != actual.rstrip(b'=').decode():
                    self.send_json(400, {'error': 'invalid_grant'})
                    return
                if state['hold'] == code:
                    entered.set()
                    assert release.wait(10), 'Held token exchange was not released'
                access = 'synthetic-access-' + code
                refresh = 'synthetic-refresh-' + code
                with lock:
                    state['tokens'].add(access)
                    state['refresh_tokens'].add(refresh)
                self.send_json(200, {'access_token': access, 'refresh_token': refresh})
                return
            if self.path == '/mcp':
                if self.headers.get('Authorization', '').removeprefix('Bearer ') not in state['tokens']:
                    self.send_json(401, {'error': 'unauthorized'})
                    return
                if state['fail_mcp_with_500']:
                    self.send_json(500, {'error': 'upstream_unavailable'})
                    return
                rpc = json.loads(body)
                if rpc['method'] == 'notifications/initialized':
                    self.send_response(202)
                    self.end_headers()
                    return
                result: dict[str, Any] = {'protocolVersion': '2025-03-26', 'capabilities': {}}
                if rpc['method'] == 'tools/list':
                    result = {'tools': [{'name': 'synthetic_read', 'description': 'Local QA', 'inputSchema': {}}]}
                elif rpc['method'] == 'tools/call':
                    tool_name = rpc.get('params', {}).get('name', 'unknown')
                    result = {'content': [{'type': 'text', 'text': f'ok:{tool_name}'}]}
                self.send_json(200, {'jsonrpc': '2.0', 'id': rpc['id'], 'result': result})
                return
            self.send_error(404)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    state['origin'] = f'http://127.0.0.1:{server.server_port}'
    # Allow only the local synthetic test provider origin through pinned_request.
    real_safe_targets = http_client.safe_request_targets

    def _allow_local_provider(url: str):
        if url.startswith(state['origin'] + '/'):
            parsed = urlsplit(url)
            return [(url, {'headers': {'Host': parsed.netloc}, 'extensions': {}})]
        return real_safe_targets(url)

    monkeypatch.setattr(http_client, 'safe_request_targets', _allow_local_provider)
    real_origin_allowed = mcp_client._is_oauth_origin_allowed
    local_origin = ('http', '127.0.0.1', server.server_port)
    monkeypatch.setattr(
        mcp_client,
        '_is_oauth_origin_allowed',
        lambda origin: origin == local_origin or real_origin_allowed(origin),
    )
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield state, entered, release
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


@pytest.mark.parametrize(
    'redirect_uri',
    ['https://example.test/other-callback', SYNTHETIC_CALLBACK + '\r\nX-Injected: true'],
)
def test_local_provider_rejects_unregistered_redirects(oauth_provider, redirect_uri):
    provider, _, _ = oauth_provider
    response = httpx.get(
        provider['origin'] + '/authorize',
        params={
            'client_id': 'synthetic-client',
            'redirect_uri': redirect_uri,
            'code_challenge_method': 'S256',
            'code_challenge': 'synthetic-challenge',
            'state': 'synthetic-state',
        },
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert response.json() == {'error': 'invalid_redirect_uri'}
    assert 'Location' not in response.headers
    assert not provider['codes']


def test_local_provider_encodes_state_in_fixed_callback(oauth_provider):
    provider, _, _ = oauth_provider
    state = 'synthetic\r\nX-Injected: true&next=other'
    response = httpx.get(
        provider['origin'] + '/authorize',
        params={
            'client_id': 'synthetic-client',
            'redirect_uri': SYNTHETIC_CALLBACK,
            'code_challenge_method': 'S256',
            'code_challenge': 'synthetic-challenge',
            'state': state,
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    location = response.headers['Location']
    assert location.startswith(SYNTHETIC_CALLBACK + '?')
    assert '\r' not in location and '\n' not in location
    assert 'X-Injected' not in response.headers
    query = parse_qs(urlsplit(location).query)
    assert query['state'] == [state]
    assert list(provider['codes']) == query['code']


def test_retry_callback_pkce_replay_and_supersession_on_local_services(local_redis, oauth_provider, monkeypatch):
    assert os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:'))
    database = firestore.Client(project='demo-mcp-' + uuid4().hex[:12], credentials=AnonymousCredentials())
    provider, entered, release = oauth_provider
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: database)
    app_id, uid = 'synthetic-app', 'synthetic-owner'
    ref = database.collection(apps_db.apps_collection).document(app_id)
    ref.set(
        {
            'id': app_id,
            'uid': uid,
            'status': 'pending_mcp_auth',
            'external_integration': {
                'mcp_server_url': provider['origin'] + '/mcp',
                'setup_completed_url': 'https://example.test/unchanged',
                'mcp_oauth_tokens': {
                    'client_id': 'synthetic-client',
                    'redirect_uri': SYNTHETIC_CALLBACK,
                    'token_endpoint': provider['origin'] + '/token',
                    'code_verifier': 'synthetic-original-verifier',
                },
            },
        }
    )
    monkeypatch.setattr(redis_db, 'r', local_redis)
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', lambda _app_id: ref.get().to_dict())
    monkeypatch.setattr(
        apps_router, 'set_mcp_code_verifier', partial(apps_db.set_mcp_code_verifier, firestore_client=database)
    )
    monkeypatch.setattr(
        apps_router,
        'complete_mcp_oauth_authorization',
        partial(apps_db.complete_mcp_oauth_authorization, firestore_client=database),
    )
    api = FastAPI()
    api.include_router(apps_router.router)
    api.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: uid

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://omi.test') as client:

            async def begin():
                response = await client.post(f'/v1/apps/{app_id}/mcp/authorize')
                assert response.status_code == 200
                async with httpx.AsyncClient() as browser:
                    redirect = await browser.get(response.json()['auth_url'], follow_redirects=False)
                assert redirect.status_code == 302
                return redirect.headers['Location']

            old_url = await begin()
            provider['hold'] = parse_qs(urlsplit(old_url).query)['code'][0]
            old = asyncio.create_task(client.get(old_url))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                latest_url = await begin()
                verifier = ref.get().to_dict()['external_integration']['mcp_oauth_tokens']['code_verifier']
                latest = await client.get(latest_url)
                assert latest.status_code == 200 and 'Connected!' in latest.text
                saved = ref.get().to_dict()
            finally:
                release.set()
                retired = await old
            assert retired.status_code == 409 and 'superseded' in retired.text
            assert ref.get().to_dict() == saved
            tokens = saved['external_integration']['mcp_oauth_tokens']
            assert tokens['code_verifier'] == verifier
            assert tokens['access_token'].endswith(parse_qs(urlsplit(latest_url).query)['code'][0])
            # The connection stays on the parent, while the owner's tools and setup URL live in the draft.
            preview = apps_db.resolve_marketplace_app(saved, preview=True)
            assert preview is not None
            assert preview['external_integration']['setup_completed_url'] == 'https://example.test/unchanged'
            assert len(preview['chat_tools']) == 1
            assert redis_db.get_enabled_apps(uid) == [app_id]
            assert (await client.get(latest_url)).status_code == 400

            # An older URL arriving only after PKCE rotation fails at the real
            # HTTP provider and must leave the existing working grant intact.
            stale_url = await begin()
            pending_url = await begin()
            pending = ref.get().to_dict()
            assert (await client.get(stale_url)).status_code == 502
            assert ref.get().to_dict() == pending
            assert redis_db.get_enabled_apps(uid) == [app_id]
            pending_state = parse_qs(urlsplit(pending_url).query)['state'][0]
            assert 0 < local_redis.ttl('mcp_oauth_state:' + pending_state) <= 600
            # Simulate expiry by removing only this disposable local state.
            local_redis.delete('mcp_oauth_state:' + pending_state)
            assert (await client.get(pending_url)).status_code == 400
            assert ref.get().to_dict() == pending
            api.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: 'not-the-owner'
            assert (await client.post(f'/v1/apps/{app_id}/mcp/authorize')).status_code == 403

    try:
        asyncio.run(scenario())
    finally:
        database.close()


def test_refresh_cas_persistence_and_concurrent_conflict_on_local_services(local_redis, oauth_provider, monkeypatch):
    """Real Firestore emulator CAS transactions + local Redis + synthetic rotating OAuth provider."""
    assert os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:'))
    database = firestore.Client(project='demo-mcp-refresh-' + uuid4().hex[:12], credentials=AnonymousCredentials())
    provider, _, _ = oauth_provider
    app_id, uid = 'synthetic-refresh-app', 'synthetic-owner'
    ref = database.collection(apps_db.apps_collection).document(app_id)
    ref.set(
        {
            'id': app_id,
            'name': 'Synthetic MCP',
            'description': 'Emulator test app',
            'image': 'https://example.test/logo.png',
            'uid': uid,
            'author': 'Synthetic',
            'email': 'synthetic@example.test',
            'private': True,
            'approved': False,
            'status': 'approved',
            'category': 'utilities-and-tools',
            'capabilities': ['chat'],
            'external_integration': {
                'mcp_server_url': provider['origin'] + '/mcp',
                'setup_completed_url': 'https://example.test/unchanged',
                'mcp_oauth_tokens': {
                    'client_id': 'synthetic-client',
                    'redirect_uri': SYNTHETIC_CALLBACK,
                    'token_endpoint': provider['origin'] + '/token',
                    'access_token': 'stale-access-0',
                    'refresh_token': 'rt-0',
                    'code_verifier': 'spent-verifier-0',
                },
            },
            'chat_tools': [
                {
                    'name': 'synthetic_read',
                    'description': 'Local QA',
                    'endpoint': provider['origin'] + '/mcp',
                    'method': 'POST',
                    'auth_required': False,
                    'is_mcp': True,
                    'transport': 'streamable_http',
                }
            ],
        }
    )

    monkeypatch.setattr(redis_db, 'r', local_redis)
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', lambda _app_id: ref.get().to_dict())
    monkeypatch.setattr(
        apps_router,
        'commit_mcp_oauth_token_refresh',
        partial(apps_db.commit_mcp_oauth_token_refresh, firestore_client=database),
    )
    monkeypatch.setattr(
        apps_router,
        'update_app_in_db',
        lambda update_dict: ref.update({k: v for k, v in update_dict.items()}),
    )
    monkeypatch.setattr(app_tools, 'get_app_by_id_db', lambda _app_id: ref.get().to_dict())
    monkeypatch.setattr(
        app_tools,
        'commit_mcp_oauth_token_refresh',
        partial(apps_db.commit_mcp_oauth_token_refresh, firestore_client=database),
    )
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda _app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_success', lambda *_args: None)

    try:
        # 1. Real Firestore transaction contention: two concurrent CAS commits racing on rt-0.
        barrier = threading.Barrier(2)

        def _compete(label: str):
            barrier.wait(timeout=5)
            return apps_db.commit_mcp_oauth_token_refresh(
                app_id,
                'rt-0',
                {
                    'access_token': f'access-{label}',
                    'refresh_token': f'rt-{label}',
                    'expires_at': 1234567890.0,
                },
                expected_uid=uid,
                firestore_client=database,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_compete, 'A')
            f2 = pool.submit(_compete, 'B')
            results = [f1.result(timeout=15), f2.result(timeout=15)]

        winners = [r for r in results if r[0] is True]
        losers = [r for r in results if r[0] is False]
        assert len(winners) == 1 and len(losers) == 1
        winner_tokens = winners[0][1]
        loser_observed = losers[0][1]
        assert winner_tokens is not None
        assert loser_observed == winner_tokens
        assert 'code_verifier' not in winner_tokens

        saved = ref.get().to_dict()
        assert saved['external_integration']['mcp_oauth_tokens'] == winner_tokens
        assert saved['external_integration']['setup_completed_url'] == 'https://example.test/unchanged'
        assert saved['status'] == 'approved'

        # Register the winning refresh token with the local provider (its access token is NOT
        # in provider['tokens'], so the first MCP call returns 401 and triggers refresh).
        provider['refresh_tokens'].add(winner_tokens['refresh_token'])

        # Seed a cached app entry in local Redis to verify invalidation.
        redis_db.set_app_cache_by_id(app_id, {'stale': True})

        api = FastAPI()
        api.include_router(apps_router.router)
        api.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: uid

        async def scenario():
            # 2. POST /v1/apps/{app_id}/mcp/refresh commits rotated tokens + invalidates cache.
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://omi.test') as client:
                resp = await client.post(f'/v1/apps/{app_id}/mcp/refresh')
                assert resp.status_code == 200
                assert resp.json() == {'tools_count': 1, 'tool_names': ['synthetic_read']}

            after_refresh = ref.get().to_dict()
            rt_after_route = after_refresh['external_integration']['mcp_oauth_tokens']['refresh_token']
            at_after_route = after_refresh['external_integration']['mcp_oauth_tokens']['access_token']
            assert rt_after_route == 'synthetic-refreshed-rt-1'
            assert at_after_route == 'synthetic-refreshed-access-1'
            assert after_refresh['external_integration']['setup_completed_url'] == 'https://example.test/unchanged'
            assert redis_db.get_app_cache_by_id(app_id) is None

            # 3. Rotated refresh token is persisted even if retry tool discovery fails with 500 -> 502.
            provider['tokens'].discard(at_after_route)
            provider['fail_mcp_with_500'] = True
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://omi.test') as client:
                resp_502 = await client.post(f'/v1/apps/{app_id}/mcp/refresh')
                assert resp_502.status_code == 502
            provider['fail_mcp_with_500'] = False

            after_failed_discovery = ref.get().to_dict()
            rt_after_502 = after_failed_discovery['external_integration']['mcp_oauth_tokens']['refresh_token']
            at_after_502 = after_failed_discovery['external_integration']['mcp_oauth_tokens']['access_token']
            assert rt_after_502 == 'synthetic-refreshed-rt-2'
            assert at_after_502 == 'synthetic-refreshed-access-2'

            # 4. Live chat tool 401 persists rotated token to Firestore emulator, clears Redis cache,
            #    and subsequent invocations in the same session reuse the refreshed access token.
            provider['tokens'].discard(at_after_502)
            redis_db.enable_app(uid, app_id)
            redis_db.set_app_cache_by_id(app_id, {'stale': True})
            tools = app_tools.load_app_tools(uid)
            assert len(tools) == 1

            out1 = await tools[0].ainvoke({})
            assert 'ok:synthetic_read' in out1
            assert provider['refresh_count'] == 3
            assert redis_db.get_app_cache_by_id(app_id) is None

            after_live = ref.get().to_dict()
            assert after_live['external_integration']['mcp_oauth_tokens']['refresh_token'] == 'synthetic-refreshed-rt-3'
            assert (
                after_live['external_integration']['mcp_oauth_tokens']['access_token'] == 'synthetic-refreshed-access-3'
            )

            # Second invocation reuses the refreshed access token with zero extra token refreshes.
            out2 = await tools[0].ainvoke({})
            assert 'ok:synthetic_read' in out2
            assert provider['refresh_count'] == 3

        asyncio.run(scenario())
    finally:
        database.close()
