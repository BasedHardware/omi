"""Unit tests for MCP OAuth token refresh reliability.

Covers:
1. refresh_oauth_token() rotation detection and normalization (no silent echo).
2. merge_refreshed_oauth_tokens() pure merging semantics and code_verifier cleanup.
3. commit_mcp_oauth_token_refresh() StrictFirestore CAS ordering, conflicts,
   owner/missing fences, sibling field preservation, and code_verifier cleanup.
4. POST /v1/apps/{app_id}/mcp/refresh transactional commit before discovery,
   CAS conflict adoption, ownership 409, and concurrent refresh error recovery.
5. Live chat 401 token refresh persistence, cache invalidation, session token
   reuse, and concurrent refresh recovery for both HTTP and SSE transports.
"""

import copy
import math
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlsplit

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from database import apps as apps_db  # noqa: E402
from models.app import ChatTool  # noqa: E402
from models.app_access import requested_access  # noqa: E402
from routers import apps as apps_router  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from utils import http_client, mcp_client, webhook_delivery  # noqa: E402
from utils.retrieval.tools import app_tools  # noqa: E402

_SERVER_URL = 'https://mcp.example.test/mcp'
_TOKEN_ENDPOINT = 'https://auth.example.test/token'


def _make_app_doc(
    *,
    app_id: str = 'app-1',
    uid: str = 'owner',
    access_token: str = 'access-old',
    refresh_token: str = 'refresh-old',
    code_verifier: str = 'spent-verifier',
    status: str = 'approved',
    private: bool = True,
) -> dict:
    tokens = {
        'client_id': 'client-1',
        'client_secret': 'secret-1',
        'token_endpoint': _TOKEN_ENDPOINT,
        'redirect_uri': 'https://api.example.test/v1/apps/mcp/callback',
        'access_token': access_token,
        'refresh_token': refresh_token,
        'code_verifier': code_verifier,
    }
    return {
        'id': app_id,
        'name': 'Calendar MCP',
        'description': 'Calendar tools',
        'image': 'https://example.test/logo.png',
        'uid': uid,
        'author': 'Owner',
        'email': 'owner@example.test',
        'private': private,
        'approved': False,
        'status': status,
        'category': 'utilities-and-tools',
        'capabilities': ['chat'],
        'external_integration': {
            'mcp_server_url': _SERVER_URL,
            'setup_completed_url': 'https://example.test/setup',
            'mcp_oauth_tokens': tokens,
        },
        'chat_tools': [
            {
                'name': 'list_events',
                'description': 'List calendar events',
                'endpoint': _SERVER_URL,
                'method': 'POST',
                'auth_required': False,
                'is_mcp': True,
                'transport': 'streamable_http',
            },
            {
                'name': 'create_event',
                'description': 'Create calendar event',
                'endpoint': _SERVER_URL,
                'method': 'POST',
                'auth_required': False,
                'is_mcp': True,
                'transport': 'streamable_http',
            },
        ],
    }


def _mock_token_transport(monkeypatch, payload: dict, status_code: int = 200):
    async def safe_targets(url):
        parsed = urlsplit(url)
        pinned = parsed._replace(netloc='8.8.8.8').geturl()
        return [(pinned, {'headers': {'host': parsed.netloc}, 'extensions': {}})]

    def handler(_request):
        return httpx.Response(status_code, json=payload)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(http_client, 'safe_request_targets_async', safe_targets)
    monkeypatch.setattr(
        mcp_client.httpx,
        'AsyncClient',
        lambda **kwargs: real_async_client(transport=httpx.MockTransport(handler), **kwargs),
    )


# ---------------------------------------------------------------------------
# 1. refresh_oauth_token & merge_refreshed_oauth_tokens
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_oauth_token_detects_rotation(monkeypatch):
    _mock_token_transport(
        monkeypatch,
        {
            'access_token': 'access-2',
            'refresh_token': 'refresh-2',
            'expires_in': 3600,
            'token_type': 'Bearer',
        },
    )
    result = await mcp_client.refresh_oauth_token(_TOKEN_ENDPOINT, 'refresh-1', 'client-1', 'secret-1', uid='owner')
    assert result == {
        'access_token': 'access-2',
        'refresh_token': 'refresh-2',
        'refresh_token_rotated': True,
        'expires_in': 3600,
        'token_type': 'Bearer',
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'returned_value',
    [
        None,
        '',
        '   ',
        12345,
        ['not-a-string'],
        {'nested': 'bad'},
    ],
)
async def test_refresh_oauth_token_does_not_mask_omitted_or_invalid_refresh_token(monkeypatch, returned_value):
    body = {'access_token': 'access-2', 'expires_in': 1800}
    if returned_value is not None:
        body['refresh_token'] = returned_value
    _mock_token_transport(monkeypatch, body)

    result = await mcp_client.refresh_oauth_token(_TOKEN_ENDPOINT, 'refresh-1', 'client-1', uid='owner')
    assert result['access_token'] == 'access-2'
    assert result['refresh_token'] is None
    assert result['refresh_token_rotated'] is False
    assert result['expires_in'] == 1800
    assert result['token_type'] == 'Bearer'


@pytest.mark.asyncio
async def test_refresh_oauth_token_same_refresh_token_marks_not_rotated(monkeypatch):
    _mock_token_transport(
        monkeypatch,
        {'access_token': 'access-2', 'refresh_token': 'refresh-1', 'expires_in': 900},
    )
    result = await mcp_client.refresh_oauth_token(_TOKEN_ENDPOINT, 'refresh-1', 'client-1', uid='owner')
    assert result['refresh_token'] == 'refresh-1'
    assert result['refresh_token_rotated'] is False


def test_merge_refreshed_oauth_tokens_pure_and_handles_rotation_and_expiry():
    current = {
        'client_id': 'client-1',
        'token_endpoint': _TOKEN_ENDPOINT,
        'access_token': 'access-1',
        'refresh_token': 'refresh-1',
        'code_verifier': 'spent-verifier',
    }
    before = copy.deepcopy(current)

    rotated = mcp_client.merge_refreshed_oauth_tokens(
        current,
        {'access_token': 'access-2', 'refresh_token': 'refresh-2', 'expires_in': 3600},
        now=1000.0,
    )
    assert current == before
    assert rotated['access_token'] == 'access-2'
    assert rotated['refresh_token'] == 'refresh-2'
    assert rotated['expires_at'] == 4600.0
    assert 'code_verifier' not in rotated
    assert rotated['client_id'] == 'client-1'

    non_rotated = mcp_client.merge_refreshed_oauth_tokens(
        current,
        {'access_token': 'access-3', 'refresh_token': None, 'expires_in': 60},
        now=0.0,
        clear_code_verifier=False,
    )
    assert non_rotated['access_token'] == 'access-3'
    assert non_rotated['refresh_token'] == 'refresh-1'
    assert non_rotated['expires_at'] == 60.0
    assert non_rotated['code_verifier'] == 'spent-verifier'


@pytest.mark.parametrize('bad_expires_in', [None, 0, -10, True, False, '3600', math.nan, math.inf])
def test_merge_refreshed_oauth_tokens_ignores_non_positive_or_invalid_expires_in(bad_expires_in):
    current = {'access_token': 'a1', 'refresh_token': 'r1', 'expires_at': 9999.0}
    merged = mcp_client.merge_refreshed_oauth_tokens(
        current,
        {'access_token': 'a2', 'refresh_token': '', 'expires_in': bad_expires_in},
        now=1000.0,
    )
    assert merged['access_token'] == 'a2'
    assert merged['refresh_token'] == 'r1'
    assert merged['expires_at'] == 9999.0


# ---------------------------------------------------------------------------
# 2. commit_mcp_oauth_token_refresh with StrictFirestore
# ---------------------------------------------------------------------------


def test_commit_mcp_oauth_token_refresh_commits_and_preserves_siblings():
    doc = _make_app_doc(status='approved')
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)

    committed, updated = apps_db.commit_mcp_oauth_token_refresh(
        'app-1',
        'refresh-old',
        {'access_token': 'access-new', 'refresh_token': 'refresh-new', 'expires_at': 5000.0},
        expected_uid='owner',
        firestore_client=database,
    )

    assert committed is True
    assert updated is not None
    assert updated['access_token'] == 'access-new'
    assert updated['refresh_token'] == 'refresh-new'
    assert updated['expires_at'] == 5000.0
    assert 'code_verifier' not in updated

    saved = database.rows[path]
    assert saved['external_integration']['mcp_server_url'] == _SERVER_URL
    assert saved['external_integration']['setup_completed_url'] == 'https://example.test/setup'
    assert saved['external_integration']['mcp_oauth_tokens'] == updated
    assert saved['status'] == 'approved'
    assert saved['chat_tools'] == doc['chat_tools']
    assert len(database.transactions[0].updates) == 1


def test_commit_mcp_oauth_token_refresh_non_rotating_and_keep_verifier():
    doc = _make_app_doc()
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)

    committed, updated = apps_db.commit_mcp_oauth_token_refresh(
        'app-1',
        'refresh-old',
        {'access_token': 'access-new', 'refresh_token': None},
        expected_uid='owner',
        clear_code_verifier=False,
        firestore_client=database,
    )

    assert committed is True
    assert updated is not None
    assert updated['access_token'] == 'access-new'
    assert updated['refresh_token'] == 'refresh-old'
    assert updated['code_verifier'] == 'spent-verifier'


def test_commit_mcp_oauth_token_refresh_cas_conflict_writes_nothing_and_returns_current():
    doc = _make_app_doc(access_token='winner-access', refresh_token='winner-refresh')
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)
    before = copy.deepcopy(database.rows)

    committed, current_tokens = apps_db.commit_mcp_oauth_token_refresh(
        'app-1',
        'stale-refresh',
        {'access_token': 'loser-access', 'refresh_token': 'loser-refresh'},
        expected_uid='owner',
        firestore_client=database,
    )

    assert committed is False
    assert current_tokens == doc['external_integration']['mcp_oauth_tokens']
    assert database.rows == before
    assert database.transactions[0].updates == []


@pytest.mark.parametrize('reason', ['missing', 'wrong_owner'])
def test_commit_mcp_oauth_token_refresh_rejects_missing_or_wrong_owner(reason):
    doc = _make_app_doc(uid='other-owner' if reason == 'wrong_owner' else 'owner')
    path = (apps_db.apps_collection, 'app-1')
    rows = {} if reason == 'missing' else {path: doc}
    database = StrictFirestore(rows, require_begun=True)
    before = copy.deepcopy(database.rows)

    committed, persisted = apps_db.commit_mcp_oauth_token_refresh(
        'app-1',
        'refresh-old',
        {'access_token': 'access-new', 'refresh_token': 'refresh-new'},
        expected_uid='owner',
        firestore_client=database,
    )

    assert committed is False
    assert persisted is None
    assert database.rows == before
    assert database.transactions[0].updates == []


# ---------------------------------------------------------------------------
# 3. POST /v1/apps/{app_id}/mcp/refresh
# ---------------------------------------------------------------------------


@pytest.fixture
def refresh_route_env(monkeypatch):
    doc = _make_app_doc()
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)
    events: list[str] = []
    cache_cleared: list[str] = []
    updates: list[dict] = []

    async def _passthrough(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def _get_app(app_id):
        row = database.rows.get((apps_db.apps_collection, app_id))
        return copy.deepcopy(row) if row is not None else None

    def _commit(app_id, expected_refresh, payload, *, expected_uid=None, clear_code_verifier=True):
        events.append('commit')
        return apps_db.commit_mcp_oauth_token_refresh(
            app_id,
            expected_refresh,
            payload,
            expected_uid=expected_uid,
            clear_code_verifier=clear_code_verifier,
            firestore_client=database,
        )

    def _update_app(update_dict):
        events.append('update_app')
        updates.append(copy.deepcopy(update_dict))
        row = database.rows[(apps_db.apps_collection, update_dict['id'])]
        row.update(update_dict)

    def _delete_cache(app_id):
        events.append('delete_cache')
        cache_cleared.append(app_id)

    monkeypatch.setattr(apps_router, 'run_blocking', _passthrough)
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', _get_app)
    monkeypatch.setattr(apps_router, 'commit_mcp_oauth_token_refresh', _commit)
    monkeypatch.setattr(apps_router, 'update_app_in_db', _update_app)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', _delete_cache)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', lambda: None)

    return SimpleNamespace(
        database=database,
        path=path,
        events=events,
        cache_cleared=cache_cleared,
        updates=updates,
    )


@pytest.mark.asyncio
async def test_refresh_mcp_tools_commits_before_discovery_and_updates_only_chat_tools(refresh_route_env, monkeypatch):
    seen_tokens: list[str | None] = []

    async def _discover(url, token=None, *, uid):
        seen_tokens.append(token)
        refresh_route_env.events.append(f'discover:{token}')
        if token == 'access-old':
            raise mcp_client.McpAuthenticationRequired('401')
        return [ChatTool(name='search_events', description='Search', endpoint=url, is_mcp=True)]

    monkeypatch.setattr(apps_router, 'discover_mcp_tools', _discover)
    monkeypatch.setattr(
        apps_router,
        'refresh_oauth_token',
        AsyncMock(
            return_value={
                'access_token': 'access-new',
                'refresh_token': 'refresh-new',
                'refresh_token_rotated': True,
                'expires_in': 3600,
                'token_type': 'Bearer',
            }
        ),
    )

    result = await apps_router.refresh_mcp_tools('app-1', uid='owner')

    assert result == {'tools_count': 1, 'tool_names': ['search_events']}
    assert seen_tokens == ['access-old', 'access-new']
    # Commit + cache invalidation must happen strictly BEFORE retrying discover_mcp_tools.
    assert refresh_route_env.events.index('commit') < refresh_route_env.events.index('discover:access-new')
    assert refresh_route_env.events.index('delete_cache') < refresh_route_env.events.index('discover:access-new')
    # Non-transactional update_app_in_db must never overwrite external_integration.
    assert len(refresh_route_env.updates) == 1
    assert 'external_integration' not in refresh_route_env.updates[0]
    assert set(refresh_route_env.updates[0]) == {'id', 'chat_tools'}

    saved = refresh_route_env.database.rows[refresh_route_env.path]
    saved_tokens = saved['external_integration']['mcp_oauth_tokens']
    assert saved_tokens['access_token'] == 'access-new'
    assert saved_tokens['refresh_token'] == 'refresh-new'
    assert 'expires_at' in saved_tokens
    assert 'code_verifier' not in saved_tokens
    assert saved['external_integration']['setup_completed_url'] == 'https://example.test/setup'


@pytest.mark.asyncio
async def test_refresh_mcp_tools_preserves_rotated_refresh_token_when_retry_discovery_fails(
    refresh_route_env, monkeypatch
):
    async def _discover(_url, token=None, *, uid):
        if token == 'access-old':
            raise mcp_client.McpAuthenticationRequired('401')
        raise RuntimeError('upstream MCP 500 with raw secret_token_12345')

    monkeypatch.setattr(apps_router, 'discover_mcp_tools', _discover)
    monkeypatch.setattr(
        apps_router,
        'refresh_oauth_token',
        AsyncMock(
            return_value={
                'access_token': 'access-rotated',
                'refresh_token': 'refresh-rotated',
                'refresh_token_rotated': True,
                'expires_in': 1200,
                'token_type': 'Bearer',
            }
        ),
    )

    with pytest.raises(HTTPException) as exc:
        await apps_router.refresh_mcp_tools('app-1', uid='owner')

    assert exc.value.status_code == 502
    assert 'secret_token_12345' not in exc.value.detail
    saved_tokens = refresh_route_env.database.rows[refresh_route_env.path]['external_integration']['mcp_oauth_tokens']
    assert saved_tokens['access_token'] == 'access-rotated'
    assert saved_tokens['refresh_token'] == 'refresh-rotated'
    assert 'app-1' in refresh_route_env.cache_cleared


@pytest.mark.asyncio
async def test_refresh_mcp_tools_adopts_cas_winner_on_concurrent_conflict(refresh_route_env, monkeypatch):
    seen_tokens: list[str | None] = []

    async def _refresh(*_args, **_kwargs):
        # Simulate another worker committing newer tokens while our refresh is in flight.
        tokens = refresh_route_env.database.rows[refresh_route_env.path]['external_integration']['mcp_oauth_tokens']
        tokens['access_token'] = 'winner-access'
        tokens['refresh_token'] = 'winner-refresh'
        return {
            'access_token': 'loser-access',
            'refresh_token': 'loser-refresh',
            'refresh_token_rotated': True,
            'expires_in': 3600,
            'token_type': 'Bearer',
        }

    async def _discover(url, token=None, *, uid):
        seen_tokens.append(token)
        if token == 'access-old':
            raise mcp_client.McpAuthenticationRequired('401')
        return [ChatTool(name='winner_tool', description='d', endpoint=url, is_mcp=True)]

    monkeypatch.setattr(apps_router, 'refresh_oauth_token', _refresh)
    monkeypatch.setattr(apps_router, 'discover_mcp_tools', _discover)

    result = await apps_router.refresh_mcp_tools('app-1', uid='owner')

    assert result == {'tools_count': 1, 'tool_names': ['winner_tool']}
    assert seen_tokens == ['access-old', 'winner-access']
    saved_tokens = refresh_route_env.database.rows[refresh_route_env.path]['external_integration']['mcp_oauth_tokens']
    assert saved_tokens['access_token'] == 'winner-access'
    assert saved_tokens['refresh_token'] == 'winner-refresh'


@pytest.mark.asyncio
async def test_refresh_mcp_tools_returns_409_when_cas_returns_none(refresh_route_env, monkeypatch):
    async def _refresh(*_args, **_kwargs):
        # Simulate ownership change during refresh.
        refresh_route_env.database.rows[refresh_route_env.path]['uid'] = 'different-owner'
        return {
            'access_token': 'access-new',
            'refresh_token': 'refresh-new',
            'refresh_token_rotated': True,
            'expires_in': 3600,
            'token_type': 'Bearer',
        }

    discover = AsyncMock(side_effect=mcp_client.McpAuthenticationRequired('401'))
    monkeypatch.setattr(apps_router, 'refresh_oauth_token', _refresh)
    monkeypatch.setattr(apps_router, 'discover_mcp_tools', discover)

    with pytest.raises(HTTPException) as exc:
        await apps_router.refresh_mcp_tools('app-1', uid='owner')

    assert exc.value.status_code == 409
    assert exc.value.detail == 'Authorization superseded'
    assert discover.await_count == 1


@pytest.mark.asyncio
async def test_refresh_mcp_tools_recovers_from_refresh_error_using_fresh_store_tokens(refresh_route_env, monkeypatch):
    seen_tokens: list[str | None] = []

    async def _refresh(*_args, **_kwargs):
        # Another request rotated the single-use refresh token milliseconds earlier.
        tokens = refresh_route_env.database.rows[refresh_route_env.path]['external_integration']['mcp_oauth_tokens']
        tokens['access_token'] = 'concurrent-fresh-access'
        tokens['refresh_token'] = 'concurrent-fresh-refresh'
        req = httpx.Request('POST', _TOKEN_ENDPOINT)
        resp = httpx.Response(400, request=req, text='{"error":"invalid_grant","secret":"raw_leaked_token_999"}')
        raise httpx.HTTPStatusError('400 Bad Request', request=req, response=resp)

    async def _discover(url, token=None, *, uid):
        seen_tokens.append(token)
        if token == 'access-old':
            raise mcp_client.McpAuthenticationRequired('401')
        return [ChatTool(name='recovered_tool', description='d', endpoint=url, is_mcp=True)]

    monkeypatch.setattr(apps_router, 'refresh_oauth_token', _refresh)
    monkeypatch.setattr(apps_router, 'discover_mcp_tools', _discover)

    result = await apps_router.refresh_mcp_tools('app-1', uid='owner')

    assert result == {'tools_count': 1, 'tool_names': ['recovered_tool']}
    assert seen_tokens == ['access-old', 'concurrent-fresh-access']


@pytest.mark.asyncio
async def test_refresh_mcp_tools_returns_sanitized_401_when_refresh_fails_without_newer_tokens(
    refresh_route_env, monkeypatch
):
    secret_body = 'invalid_grant_raw_secret_token_999999'

    async def _refresh(*_args, **_kwargs):
        req = httpx.Request('POST', _TOKEN_ENDPOINT)
        resp = httpx.Response(400, request=req, text=secret_body)
        raise httpx.HTTPStatusError(f'bad grant {secret_body}', request=req, response=resp)

    monkeypatch.setattr(apps_router, 'refresh_oauth_token', _refresh)
    monkeypatch.setattr(
        apps_router, 'discover_mcp_tools', AsyncMock(side_effect=mcp_client.McpAuthenticationRequired('401'))
    )

    with pytest.raises(HTTPException) as exc:
        await apps_router.refresh_mcp_tools('app-1', uid='owner')

    assert exc.value.status_code == 401
    assert exc.value.detail == 'MCP server requires re-authorization'
    assert secret_body not in str(exc.value.detail)


# ---------------------------------------------------------------------------
# 4. Live chat 401 refresh persistence (mcp_client + app_tools)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['streamable_http', 'sse'])
async def test_call_mcp_tool_persists_before_retry_and_updates_in_memory(monkeypatch, transport):
    events: list[str] = []
    oauth_tokens = {
        'token_endpoint': _TOKEN_ENDPOINT,
        'client_id': 'client-1',
        'client_secret': 'secret-1',
        'access_token': 'access-old',
        'refresh_token': 'refresh-old',
        'code_verifier': 'spent-verifier',
    }

    if transport == 'streamable_http':

        async def _init(_url, token=None, *, uid):
            events.append(f'call:{token}')
            if token == 'access-old':
                raise mcp_client.McpAuthenticationRequired('401')
            return 'sess-1'

        async def _post(_url, _req, token=None, _sid=None, *, uid):
            assert token == 'access-persisted'
            return {'result': {'content': [{'type': 'text', 'text': 'http ok'}]}}, 'sess-1'

        monkeypatch.setattr(mcp_client, '_initialize_session', _init)
        monkeypatch.setattr(mcp_client, '_mcp_post', _post)
    else:

        async def _sse(_url, _tool, _args, token=None, *, uid):
            events.append(f'call:{token}')
            if token == 'access-old':
                raise mcp_client.McpAuthenticationRequired('401')
            assert token == 'access-persisted'
            return {'result': {'content': [{'type': 'text', 'text': 'sse ok'}]}}

        monkeypatch.setattr(mcp_client, '_call_tool_via_sse', _sse)

    monkeypatch.setattr(
        mcp_client,
        'refresh_oauth_token',
        AsyncMock(
            return_value={
                'access_token': 'access-new',
                'refresh_token': 'refresh-new',
                'refresh_token_rotated': True,
                'expires_in': 3600,
                'token_type': 'Bearer',
            }
        ),
    )

    seen_persist_args = []

    async def _on_refresh(old_refresh, payload):
        events.append('persist')
        seen_persist_args.append((old_refresh, payload))
        return {
            'token_endpoint': _TOKEN_ENDPOINT,
            'client_id': 'client-1',
            'client_secret': 'secret-1',
            'access_token': 'access-persisted',
            'refresh_token': 'refresh-persisted',
            'expires_at': payload['expires_at'],
        }

    result = await mcp_client.call_mcp_tool(
        _SERVER_URL,
        'list_events',
        {},
        access_token='access-old',
        oauth_tokens=oauth_tokens,
        transport=transport,
        on_token_refresh=_on_refresh,
        uid='owner',
    )

    assert result == ('http ok' if transport == 'streamable_http' else 'sse ok')
    assert events == ['call:access-old', 'persist', 'call:access-persisted']
    assert seen_persist_args[0][0] == 'refresh-old'
    assert seen_persist_args[0][1]['access_token'] == 'access-new'
    assert seen_persist_args[0][1]['refresh_token'] == 'refresh-new'
    assert seen_persist_args[0][1]['expires_at'] > 0
    assert oauth_tokens['access_token'] == 'access-persisted'
    assert oauth_tokens['refresh_token'] == 'refresh-persisted'
    assert 'code_verifier' not in oauth_tokens


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['streamable_http', 'sse'])
async def test_call_mcp_tool_recovers_via_reload_tokens_when_refresh_fails(monkeypatch, transport):
    oauth_tokens = {
        'token_endpoint': _TOKEN_ENDPOINT,
        'client_id': 'client-1',
        'access_token': 'access-old',
        'refresh_token': 'refresh-old',
    }
    if transport == 'streamable_http':

        async def _init(_url, token=None, *, uid):
            if token == 'access-old':
                raise mcp_client.McpAuthenticationRequired('401')
            return 'sess-1'

        async def _post(_url, _req, token=None, _sid=None, *, uid):
            assert token == 'access-reloaded'
            return {'result': {'content': [{'type': 'text', 'text': 'recovered'}]}}, 'sess-1'

        monkeypatch.setattr(mcp_client, '_initialize_session', _init)
        monkeypatch.setattr(mcp_client, '_mcp_post', _post)
    else:

        async def _sse(_url, _tool, _args, token=None, *, uid):
            if token == 'access-old':
                raise mcp_client.McpAuthenticationRequired('401')
            assert token == 'access-reloaded'
            return {'result': {'content': [{'type': 'text', 'text': 'recovered'}]}}

        monkeypatch.setattr(mcp_client, '_call_tool_via_sse', _sse)

    req = httpx.Request('POST', _TOKEN_ENDPOINT)
    resp = httpx.Response(400, request=req, text='{"error":"invalid_grant","secret":"raw_secret_123"}')
    monkeypatch.setattr(
        mcp_client,
        'refresh_oauth_token',
        AsyncMock(side_effect=httpx.HTTPStatusError('bad grant', request=req, response=resp)),
    )

    async def _reload():
        return {**oauth_tokens, 'access_token': 'access-reloaded', 'refresh_token': 'refresh-reloaded'}

    result = await mcp_client.call_mcp_tool(
        _SERVER_URL,
        'list_events',
        {},
        access_token='access-old',
        oauth_tokens=oauth_tokens,
        transport=transport,
        reload_tokens=_reload,
        uid='owner',
    )

    assert result == 'recovered'
    assert oauth_tokens['access_token'] == 'access-reloaded'
    assert oauth_tokens['refresh_token'] == 'refresh-reloaded'


def _refuse_every_bearer(monkeypatch, transport):
    target = '_initialize_session' if transport == 'streamable_http' else '_call_tool_via_sse'
    monkeypatch.setattr(mcp_client, target, AsyncMock(side_effect=mcp_client.McpAuthenticationRequired('401')))


def _failed_refresh(status: int, text: str = ''):
    request = httpx.Request('POST', _TOKEN_ENDPOINT)
    response = httpx.Response(status, request=request, text=text)
    return AsyncMock(side_effect=httpx.HTTPStatusError(text or str(status), request=request, response=response))


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['streamable_http', 'sse'])
@pytest.mark.parametrize('status', [403, 429, 503])
async def test_call_mcp_tool_passing_refresh_failure_is_sanitized(monkeypatch, transport, status):
    secret_text = 'super_secret_token_987654321'
    oauth_tokens = _make_app_doc()['external_integration']['mcp_oauth_tokens']
    _refuse_every_bearer(monkeypatch, transport)
    monkeypatch.setattr(mcp_client, 'refresh_oauth_token', _failed_refresh(status, secret_text))

    result = await mcp_client.call_mcp_tool(
        _SERVER_URL,
        'list_events',
        {},
        access_token='access-old',
        oauth_tokens=oauth_tokens,
        transport=transport,
        reload_tokens=AsyncMock(return_value=dict(oauth_tokens)),
        uid='owner',
    )

    assert result.startswith('Error:')
    assert secret_text not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['streamable_http', 'sse'])
@pytest.mark.parametrize('status', [400, 401, None], ids=['refused-400', 'refused-401', 'no-refresh-token'])
async def test_call_mcp_tool_reports_a_dead_sign_in(monkeypatch, transport, status):
    secret_text = 'super_secret_token_987654321'
    oauth_tokens = _make_app_doc()['external_integration']['mcp_oauth_tokens']
    if status is None:
        oauth_tokens['refresh_token'] = None
    _refuse_every_bearer(monkeypatch, transport)
    monkeypatch.setattr(mcp_client, 'refresh_oauth_token', _failed_refresh(status or 500, secret_text))

    with pytest.raises(mcp_client.McpSignInRequired) as refused:
        await mcp_client.call_mcp_tool(
            _SERVER_URL,
            'list_events',
            {},
            access_token='access-old',
            oauth_tokens=oauth_tokens,
            transport=transport,
            reload_tokens=AsyncMock(return_value=dict(oauth_tokens)),
            uid='owner',
        )

    assert (refused.value.access_token, refused.value.refresh_token) == ('access-old', oauth_tokens['refresh_token'])
    for leaked in (secret_text, 'access-old', 'refresh-old'):
        assert leaked not in str(refused.value)


# ---------------------------------------------------------------------------
# 5. The sign-in mark: set on a dead connection, cleared by any new credentials
# ---------------------------------------------------------------------------


def _sign_in_mark(database, path):
    return database.rows[path]['external_integration'].get('mcp_sign_in_required')


def test_mark_mcp_sign_in_required_changes_only_the_mark():
    doc = _make_app_doc()
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: copy.deepcopy(doc)}, require_begun=True)

    assert apps_db.mark_mcp_sign_in_required('app-1', 'owner', 'access-old', 'refresh-old', firestore_client=database)

    doc['external_integration']['mcp_sign_in_required'] = True
    assert database.rows[path] == doc


@pytest.mark.parametrize(
    'uid, access, refresh',
    [
        ('someone-else', 'access-old', 'refresh-old'),
        ('owner', 'stale', 'refresh-old'),
        ('owner', 'access-old', 'stale'),
    ],
    ids=['other-owner', 'newer-access', 'newer-refresh'],
)
def test_mark_mcp_sign_in_required_skips_replaced_credentials(uid, access, refresh):
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: _make_app_doc()}, require_begun=True)

    assert not apps_db.mark_mcp_sign_in_required('app-1', uid, access, refresh, firestore_client=database)
    assert _sign_in_mark(database, path) is None


@pytest.mark.parametrize('restored_by', ['refresh', 'sign-in'])
def test_new_credentials_clear_the_sign_in_mark(restored_by):
    doc = _make_app_doc()
    doc['external_integration']['mcp_sign_in_required'] = True
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)

    if restored_by == 'refresh':
        restored, _ = apps_db.commit_mcp_oauth_token_refresh(
            'app-1', 'refresh-old', {'access_token': 'access-new'}, expected_uid='owner', firestore_client=database
        )
    else:
        tokens = {**doc['external_integration']['mcp_oauth_tokens'], 'access_token': 'access-new'}
        restored = apps_db.complete_mcp_oauth_authorization(
            'app-1', 'owner', tokens, _SERVER_URL, doc['chat_tools'], firestore_client=database
        )

    assert restored
    assert _sign_in_mark(database, path) is False


@pytest.mark.asyncio
@pytest.mark.parametrize('refresh_status, marked', [(400, True), (503, False)], ids=['refused', 'provider-down'])
async def test_chat_marks_and_explains_only_a_dead_sign_in(monkeypatch, refresh_status, marked):
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: _make_app_doc()}, require_begun=True)
    recorded: list[str] = []

    async def _passthrough(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(app_tools, 'run_blocking', _passthrough)
    monkeypatch.setattr(app_tools, 'get_enabled_apps', lambda _uid: ['app-1'])
    monkeypatch.setattr(
        app_tools, 'get_app_grants', lambda uid, ids: {i: requested_access(_make_app_doc()) for i in ids}
    )
    monkeypatch.setattr(app_tools, 'get_app_by_id_db', lambda _app_id: copy.deepcopy(database.rows[path]))
    monkeypatch.setattr(
        app_tools,
        'mark_mcp_sign_in_required',
        lambda *args: apps_db.mark_mcp_sign_in_required(*args, firestore_client=database),
    )
    monkeypatch.setattr(app_tools, 'delete_app_cache_by_id', lambda _app_id: recorded.append('cache cleared'))
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda _app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_failure', lambda *_args: recorded.append('app failure') or 0)
    monkeypatch.setattr(
        app_tools,
        'get_webhook_circuit_breaker',
        lambda _url: SimpleNamespace(
            allow_request=lambda: True,
            record_success=lambda: None,
            record_failure=lambda: recorded.append('server failure'),
        ),
    )
    _refuse_every_bearer(monkeypatch, 'streamable_http')
    monkeypatch.setattr(mcp_client, 'refresh_oauth_token', _failed_refresh(refresh_status))

    [tool, _] = app_tools.load_app_tools('owner')
    reply = await tool.ainvoke({})

    assert bool(_sign_in_mark(database, path)) is marked
    assert ('needs a new sign-in' in reply) is marked
    assert recorded == (['cache cleared'] if marked else ['server failure', 'app failure'])


@pytest.mark.asyncio
async def test_live_app_tools_persists_rotated_tokens_invalidates_cache_and_reuses_in_session(monkeypatch):
    doc = _make_app_doc()
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)
    cache_invalidations: list[str] = []
    seen_bearer_tokens: list[str | None] = []

    async def _passthrough(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def _get_app(app_id):
        row = database.rows.get((apps_db.apps_collection, app_id))
        return copy.deepcopy(row) if row is not None else None

    def _commit(app_id, expected_refresh, payload, *, expected_uid=None, clear_code_verifier=True):
        return apps_db.commit_mcp_oauth_token_refresh(
            app_id,
            expected_refresh,
            payload,
            expected_uid=expected_uid,
            clear_code_verifier=clear_code_verifier,
            firestore_client=database,
        )

    async def _init(_url, token=None, *, uid):
        seen_bearer_tokens.append(token)
        if token == 'access-old':
            raise mcp_client.McpAuthenticationRequired('401')
        return 'sess-1'

    async def _post(_url, req, token=None, _sid=None, *, uid):
        tool_name = req['params']['name']
        return {'result': {'content': [{'type': 'text', 'text': f'{tool_name}:{token}'}]}}, 'sess-1'

    refresh_mock = AsyncMock(
        return_value={
            'access_token': 'access-rotated',
            'refresh_token': 'refresh-rotated',
            'refresh_token_rotated': True,
            'expires_in': 3600,
            'token_type': 'Bearer',
        }
    )

    monkeypatch.setattr(app_tools, 'run_blocking', _passthrough)
    monkeypatch.setattr(app_tools, 'get_enabled_apps', lambda _uid: ['app-1'])
    monkeypatch.setattr(
        app_tools, 'get_app_grants', lambda uid, ids: {i: requested_access(_make_app_doc()) for i in ids}
    )
    monkeypatch.setattr(app_tools, 'get_app_by_id_db', _get_app)
    monkeypatch.setattr(app_tools, 'commit_mcp_oauth_token_refresh', _commit)
    monkeypatch.setattr(app_tools, 'delete_app_cache_by_id', cache_invalidations.append)
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda _app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_success', lambda *_args: None)
    monkeypatch.setattr(
        app_tools,
        'get_webhook_circuit_breaker',
        lambda _url: SimpleNamespace(allow_request=lambda: True, record_success=lambda: None),
    )
    monkeypatch.setattr(mcp_client, '_initialize_session', _init)
    monkeypatch.setattr(mcp_client, '_mcp_post', _post)
    monkeypatch.setattr(mcp_client, 'refresh_oauth_token', refresh_mock)

    tools = app_tools.load_app_tools('owner')
    assert len(tools) == 2

    # First call hits 401 -> refreshes -> persists to Firestore -> invalidates cache -> succeeds.
    first_out = await tools[0].ainvoke({})
    assert 'list_events:access-rotated' in first_out
    assert refresh_mock.await_count == 1
    assert cache_invalidations == ['app-1']

    saved_tokens = database.rows[path]['external_integration']['mcp_oauth_tokens']
    assert saved_tokens['access_token'] == 'access-rotated'
    assert saved_tokens['refresh_token'] == 'refresh-rotated'
    assert 'code_verifier' not in saved_tokens
    assert saved_tokens['expires_at'] > 0

    # Second call on the same tool AND on a sibling tool from the same app reuse
    # the refreshed access token immediately without another 401 or refresh.
    second_out = await tools[0].ainvoke({})
    sibling_out = await tools[1].ainvoke({})
    assert 'list_events:access-rotated' in second_out
    assert 'create_event:access-rotated' in sibling_out
    assert refresh_mock.await_count == 1
    assert seen_bearer_tokens == ['access-old', 'access-rotated', 'access-rotated', 'access-rotated']


@pytest.mark.asyncio
async def test_live_app_tools_reload_fences_owner_uid_on_concurrent_refresh_error(monkeypatch):
    doc = _make_app_doc()
    path = (apps_db.apps_collection, 'app-1')
    database = StrictFirestore({path: doc}, require_begun=True)

    async def _passthrough(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def _get_app(app_id):
        row = database.rows.get((apps_db.apps_collection, app_id))
        return copy.deepcopy(row) if row is not None else None

    async def _init(_url, token=None, *, uid):
        if token == 'access-old':
            raise mcp_client.McpAuthenticationRequired('401')
        return 'sess-1'

    async def _post(_url, _req, token=None, _sid=None, *, uid):
        return {'result': {'content': [{'type': 'text', 'text': f'ok:{token}'}]}}, 'sess-1'

    async def _failing_refresh(*_args, **_kwargs):
        # Concurrent worker already committed newer tokens to Firestore.
        stored = database.rows[path]['external_integration']['mcp_oauth_tokens']
        stored['access_token'] = 'access-from-other-worker'
        stored['refresh_token'] = 'refresh-from-other-worker'
        req = httpx.Request('POST', _TOKEN_ENDPOINT)
        raise httpx.HTTPStatusError('400', request=req, response=httpx.Response(400, request=req))

    monkeypatch.setattr(app_tools, 'run_blocking', _passthrough)
    monkeypatch.setattr(app_tools, 'get_enabled_apps', lambda _uid: ['app-1'])
    monkeypatch.setattr(
        app_tools, 'get_app_grants', lambda uid, ids: {i: requested_access(_make_app_doc()) for i in ids}
    )
    monkeypatch.setattr(app_tools, 'get_app_by_id_db', _get_app)
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda _app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_success', lambda *_args: None)
    monkeypatch.setattr(app_tools, 'record_app_webhook_failure', lambda *_args: 0)
    monkeypatch.setattr(app_tools, '_handle_app_webhook_disable', lambda *_args: None)
    monkeypatch.setattr(
        app_tools,
        'mark_mcp_sign_in_required',
        lambda *args: apps_db.mark_mcp_sign_in_required(*args, firestore_client=database),
    )
    monkeypatch.setattr(
        app_tools,
        'get_webhook_circuit_breaker',
        lambda _url: SimpleNamespace(
            allow_request=lambda: True, record_success=lambda: None, record_failure=lambda: None
        ),
    )
    monkeypatch.setattr(mcp_client, '_initialize_session', _init)
    monkeypatch.setattr(mcp_client, '_mcp_post', _post)
    monkeypatch.setattr(mcp_client, 'refresh_oauth_token', _failing_refresh)

    [tool, _] = app_tools.load_app_tools('owner')
    out = await tool.ainvoke({})
    assert 'ok:access-from-other-worker' in out

    # Now verify owner mismatch prevents adopting another owner's tokens.
    doc2 = _make_app_doc(app_id='app-2')
    path2 = (apps_db.apps_collection, 'app-2')
    database.rows[path2] = doc2

    async def _failing_refresh_with_owner_change(*_args, **_kwargs):
        database.rows[path2]['uid'] = 'different-owner'
        database.rows[path2]['external_integration']['mcp_oauth_tokens']['access_token'] = 'other-owner-token'
        req = httpx.Request('POST', _TOKEN_ENDPOINT)
        raise httpx.HTTPStatusError('400', request=req, response=httpx.Response(400, request=req))

    monkeypatch.setattr(app_tools, 'get_enabled_apps', lambda _uid: ['app-2'])
    monkeypatch.setattr(mcp_client, 'refresh_oauth_token', _failing_refresh_with_owner_change)

    [tool2, _] = app_tools.load_app_tools('owner')
    out2 = await tool2.ainvoke({})
    assert 'other-owner-token' not in out2
    assert 'needs a new sign-in' in out2
    assert 'mcp_sign_in_required' not in database.rows[path2]['external_integration']


@pytest.mark.asyncio
@pytest.mark.parametrize('decision', [True, TimeoutError()])
async def test_refresh_delivery_during_discovery(refresh_route_env, monkeypatch, decision):
    monkeypatch.setattr(apps_router, 'discover_mcp_tools', AsyncMock(side_effect=PermissionError()))
    monkeypatch.setattr(
        http_client,
        'safe_request_targets_async',
        AsyncMock(return_value=[(_TOKEN_ENDPOINT, {'headers': {}, 'extensions': {}})]),
    )
    sent = AsyncMock(return_value=httpx.Response(401, request=httpx.Request('POST', _TOKEN_ENDPOINT)))
    monkeypatch.setattr(httpx.AsyncClient, 'request', sent)
    checks = MagicMock(side_effect=[decision])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', checks)
    with pytest.raises(HTTPException) as error:
        await apps_router.refresh_mcp_tools('app-1', uid='owner')
    assert error.value.status_code == 503
    sent.assert_not_awaited()
    checks.assert_called_once_with('owner', fresh=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('allowed', [0, 1, 2, 3])
async def test_callback_delivery_sequence(monkeypatch, allowed):
    monkeypatch.setattr(apps_router, 'consume_mcp_oauth_state', lambda state: ('app-1', 'owner'))
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', lambda app_id: _make_app_doc())
    monkeypatch.setattr(apps_router, 'is_app_creator_deletion_blocked', lambda app: False)
    monkeypatch.setattr(apps_router, 'complete_mcp_oauth_authorization', MagicMock(return_value=False))

    async def targets(url):
        return [(url, {'headers': {}, 'extensions': {}})]

    monkeypatch.setattr(http_client, 'safe_request_targets_async', targets)
    sent = []

    async def respond(request):
        sent.append(request.url)
        if request.url == httpx.URL(_TOKEN_ENDPOINT):
            return httpx.Response(200, json={'access_token': 'new'})
        return httpx.Response(200, json={'result': {'tools': [{'name': 'calendar'}]}})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    checks = MagicMock(side_effect=[False] * allowed + [True])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', checks)
    response = await apps_router.mcp_oauth_callback('code', 'state')
    assert response.status_code == 503
    assert len(sent) == allowed
    assert checks.call_count == allowed + 1
    assert all(c.args == ('owner',) and c.kwargs == {'fresh': True} for c in checks.call_args_list)
