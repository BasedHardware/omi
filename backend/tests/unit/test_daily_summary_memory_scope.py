"""Tests that Developer API and MCP daily summaries withhold memory-derived fields without memory read authorization."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import dependencies
from routers import developer as dev_router
from routers import mcp as mcp_router
from utils.mcp_memories import McpVerifiedAuth, build_mcp_default_memory_read_context
from utils.mcp_server.auth import _mcp_memory_context_from_auth_data
from utils.mcp_server.handlers import other as mcp_other

UID = 'scope-owner-uid'
SECRET_MEMORY_TEXT = 'Planted private memory fact alpha-9941'
SECRET_MEMORY_ID = 'mem-secret-9941'


def _raw_summary() -> dict:
    return {
        'id': 'sum-2026-12-13',
        'date': '2026-12-13',
        'created_at': datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc),
        'headline': 'Productive planning day',
        'overview': 'Reviewed roadmap milestones.',
        'memories_learned': [
            {
                'memory_id': SECRET_MEMORY_ID,
                'content': SECRET_MEMORY_TEXT,
                'category': 'interesting',
                'captured_at': datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc),
            }
        ],
        'memories_learned_count': 1,
        'memories_learned_coverage': 'bounded_review_selection_max_3_from_600_newest_updated; not all stored memories',
        'stats': {
            'total_conversations': 3,
            'total_duration_minutes': 45,
            'memories_created': 7,
            'memories_learned_count': 1,
            'action_items_created': 2,
        },
        'highlights': [{'topic': 'Roadmap', 'summary': 'Aligned Q1 deliverables.'}],
        'action_items': [{'description': 'Send roadmap notes', 'completed': False}],
    }


def _dev_client(monkeypatch, *, scopes, app_id='developer_api', key_id='key-1', grant_allowed=False, grant_exc=None):
    auth = dependencies.ApiKeyAuth(uid=UID, scopes=scopes, app_id=app_id, key_id=key_id)
    monkeypatch.setattr(dev_router, '_audit_developer_read', lambda **kwargs: None)
    monkeypatch.setattr(dev_router.polling_cache, 'negative_key', lambda *a, **k: None)
    monkeypatch.setattr(
        dev_router,
        'read_daily_summary_page',
        lambda uid, **kw: [dev_router.require_daily_summary(_raw_summary(), uid=uid, operation='test')],
    )
    monkeypatch.setattr(dev_router.daily_summaries_db, 'get_daily_summary', lambda uid, sid, reader: _raw_summary())

    grant_mock = MagicMock()
    if grant_exc is not None:
        grant_mock.side_effect = grant_exc
    else:
        grant_mock.return_value = SimpleNamespace(allowed=grant_allowed, status_code=200 if grant_allowed else 403)
    monkeypatch.setattr(dev_router, 'authorize_memory_external_default_memory_read', grant_mock)

    app = FastAPI()
    app.include_router(dev_router.router)
    app.dependency_overrides[dependencies.get_auth_with_conversations_read] = lambda: auth
    app.dependency_overrides[dependencies.get_auth_with_conversation_detail_read] = lambda: auth
    return TestClient(app), grant_mock


def test_developer_daily_summaries_redact_memories_for_conversations_read_only_key(monkeypatch):
    client, grant_mock = _dev_client(monkeypatch, scopes=['conversations:read'], grant_allowed=True)

    for path in ('/v1/dev/user/daily-summaries', '/v1/dev/user/daily-summaries/sum-2026-12-13'):
        resp = client.get(path)
        assert resp.status_code == 200
        raw_text = resp.text
        assert SECRET_MEMORY_TEXT not in raw_text
        assert SECRET_MEMORY_ID not in raw_text
        item = resp.json()['summaries'][0] if path.endswith('daily-summaries') else resp.json()
        assert item['headline'] == 'Productive planning day'
        assert item['memories_learned'] == []
        assert 'memories_learned_count' not in item
        assert 'memories_learned_coverage' not in item
        assert item['stats']['memories_created'] is None
        assert item['stats']['memories_learned_count'] is None
        assert item['stats']['total_conversations'] == 3

    grant_mock.assert_not_called()


def test_developer_daily_summaries_redact_when_memories_read_lacks_grant_or_identity_or_errors(monkeypatch):
    # Case 1: memories:read scope present, persisted memory grant denied
    client_denied, grant_denied = _dev_client(
        monkeypatch, scopes=['conversations:read', 'memories:read'], grant_allowed=False
    )
    resp = client_denied.get('/v1/dev/user/daily-summaries')
    assert resp.status_code == 200
    assert SECRET_MEMORY_TEXT not in resp.text
    assert resp.json()['summaries'][0]['memories_learned'] == []
    grant_denied.assert_called_once()

    # Case 2: memories:read scope present, missing key_id fails closed without hitting grant store
    client_no_key, grant_no_key = _dev_client(
        monkeypatch, scopes=['conversations:read', 'memories:read'], key_id=None, grant_allowed=True
    )
    resp2 = client_no_key.get('/v1/dev/user/daily-summaries/sum-2026-12-13')
    assert resp2.status_code == 200
    assert SECRET_MEMORY_TEXT not in resp2.text
    assert resp2.json()['memories_learned'] == []
    grant_no_key.assert_not_called()

    # Case 3: grant lookup raises -> fails closed
    client_err, grant_err = _dev_client(
        monkeypatch, scopes=['conversations:read', 'memories:read'], grant_exc=RuntimeError('transient')
    )
    resp3 = client_err.get('/v1/dev/user/daily-summaries/sum-2026-12-13')
    assert resp3.status_code == 200
    assert SECRET_MEMORY_TEXT not in resp3.text
    assert resp3.json()['memories_learned'] == []
    grant_err.assert_called_once()


def test_developer_daily_summaries_preserve_memories_when_scope_and_grant_allowed(monkeypatch):
    client, grant_mock = _dev_client(monkeypatch, scopes=['conversations:read', 'memories:read'], grant_allowed=True)

    resp_list = client.get('/v1/dev/user/daily-summaries')
    assert resp_list.status_code == 200
    item = resp_list.json()['summaries'][0]
    assert len(item['memories_learned']) == 1
    assert item['memories_learned'][0]['memory_id'] == SECRET_MEMORY_ID
    assert item['memories_learned'][0]['content'] == SECRET_MEMORY_TEXT
    assert item['stats']['memories_created'] == 7

    resp_detail = client.get('/v1/dev/user/daily-summaries/sum-2026-12-13')
    assert resp_detail.status_code == 200
    assert resp_detail.json()['memories_learned'][0]['content'] == SECRET_MEMORY_TEXT
    assert grant_mock.call_count == 2


def test_mcp_tool_get_daily_summaries_enforces_memory_scope_and_grant(monkeypatch):
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_daily_summaries', lambda *a, **k: [_raw_summary()])
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_daily_summary_by_date', lambda *a, **k: _raw_summary())
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_day_recording_count', lambda *a, **k: 3)

    grant_mock = MagicMock(return_value=SimpleNamespace(allowed=True))
    monkeypatch.setattr(mcp_other, 'authorize_memory_external_default_memory_read', grant_mock)

    # 1. Missing auth_context fails closed (both unbounded and bounded windows)
    for args in ({}, {'start_date': '2026-12-13', 'end_date': '2026-12-13'}):
        res = mcp_other.get_daily_summaries(UID, args, auth_context=None)
        body = json.dumps(res, default=str)
        assert SECRET_MEMORY_TEXT not in body
        assert SECRET_MEMORY_ID not in body
        entry = res['daily_summaries'][0]
        assert 'memories_learned' not in entry
        assert 'memories_learned_count' not in entry
        assert 'memories_learned_coverage' not in entry
        for k in (
            'memories_learned_count',
            'memories_created',
            'stored_memories_created',
            'fetchable_memories_created',
            'fetchable_memory_count_status',
            'memory_count_basis',
        ):
            assert k not in entry['stats']
    grant_mock.assert_not_called()

    # 2. conversations.read-only auth_context fails closed without grant lookup
    conv_only_ctx = build_mcp_default_memory_read_context(
        McpVerifiedAuth(uid=UID, app_id='mcp-app', key_id='mcp-key', scopes=('conversations.read',))
    )
    res_conv = mcp_other.get_daily_summaries(UID, {}, auth_context=conv_only_ctx)
    assert SECRET_MEMORY_TEXT not in json.dumps(res_conv, default=str)
    assert 'memories_learned' not in res_conv['daily_summaries'][0]
    grant_mock.assert_not_called()

    # 3. memories.read scope with denied grant fails closed
    full_ctx = build_mcp_default_memory_read_context(
        McpVerifiedAuth(uid=UID, app_id='mcp-app', key_id='mcp-key', scopes=('conversations.read', 'memories.read'))
    )
    grant_mock.return_value = SimpleNamespace(allowed=False)
    res_denied = mcp_other.get_daily_summaries(UID, {}, auth_context=full_ctx)
    assert SECRET_MEMORY_TEXT not in json.dumps(res_denied, default=str)
    assert 'memories_learned' not in res_denied['daily_summaries'][0]
    assert grant_mock.call_count == 1

    # 4. memories.read scope with active grant preserves memories_learned
    grant_mock.return_value = SimpleNamespace(allowed=True)
    res_ok = mcp_other.get_daily_summaries(UID, {}, auth_context=full_ctx)
    assert res_ok['daily_summaries'][0]['memories_learned'][0]['content'] == SECRET_MEMORY_TEXT
    assert res_ok['daily_summaries'][0]['memories_learned_count'] == 1
    assert grant_mock.call_count == 2


def test_mcp_rest_daily_summaries_propagates_auth_context(monkeypatch):
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_daily_summaries', lambda *a, **k: [_raw_summary()])
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_day_recording_count', lambda *a, **k: 3)
    grant_mock = MagicMock(return_value=SimpleNamespace(allowed=True))
    monkeypatch.setattr(mcp_other, 'authorize_memory_external_default_memory_read', grant_mock)

    state = {'scopes': ['conversations.read']}
    app = FastAPI()
    app.include_router(mcp_router.router)
    app.dependency_overrides[mcp_router.get_auth_with_mcp_conversations_read] = lambda: dependencies.ApiKeyAuth(
        uid=UID, scopes=state['scopes'], app_id='mcp-app', key_id='mcp-key'
    )
    client = TestClient(app)

    resp_conv = client.get('/v1/mcp/daily-summaries')
    assert resp_conv.status_code == 200
    assert SECRET_MEMORY_TEXT not in resp_conv.text
    assert 'memories_learned' not in resp_conv.json()[0]
    grant_mock.assert_not_called()

    state['scopes'] = ['conversations.read', 'memories.read']
    resp_full = client.get('/v1/mcp/daily-summaries')
    assert resp_full.status_code == 200
    assert resp_full.json()[0]['memories_learned'][0]['content'] == SECRET_MEMORY_TEXT
    grant_mock.assert_called_once()


def test_mcp_oauth_memory_context_enforces_client_grant_identity(monkeypatch):
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_daily_summaries', lambda *a, **k: [_raw_summary()])
    monkeypatch.setattr(mcp_other.daily_summaries_db, 'get_day_recording_count', lambda *a, **k: 3)
    grant_mock = MagicMock(return_value=SimpleNamespace(allowed=True))
    monkeypatch.setattr(mcp_other, 'authorize_memory_external_default_memory_read', grant_mock)

    oauth_conv_only = _mcp_memory_context_from_auth_data(
        {'uid': UID, 'client_id': 'oauth-client-1', 'grant_id': 'grant-1', 'scopes': ['conversations.read']}
    )
    res_conv = mcp_other.get_daily_summaries(UID, {}, auth_context=oauth_conv_only)
    assert SECRET_MEMORY_TEXT not in json.dumps(res_conv, default=str)
    assert 'memories_learned' not in res_conv['daily_summaries'][0]
    grant_mock.assert_not_called()

    oauth_with_mem = _mcp_memory_context_from_auth_data(
        {
            'uid': UID,
            'client_id': 'oauth-client-1',
            'grant_id': 'grant-1',
            'scopes': ['conversations.read', 'memories.read'],
        }
    )
    res_ok = mcp_other.get_daily_summaries(UID, {}, auth_context=oauth_with_mem)
    assert res_ok['daily_summaries'][0]['memories_learned'][0]['content'] == SECRET_MEMORY_TEXT
    grant_mock.assert_called_once()
    passed_ctx = grant_mock.call_args.args[0]
    assert passed_ctx.app_id == 'oauth-client-1'
    assert passed_ctx.key_id == 'grant-1'
