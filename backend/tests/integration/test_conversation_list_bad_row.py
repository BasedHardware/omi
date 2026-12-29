"""Conversation lists against loopback Firestore, with an unreadable middle row."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import dependencies
from database import _client
from dependencies import ApiKeyAuth
from routers import conversations, developer, folders, mcp as rest, tools, users
from services.users import data_export
from utils.mcp_server.handlers import conversations as handlers
from utils.retrieval.tool_services import conversations as chat_tools
from tests.integration.test_direct_transcript_search_emulator import mcp, owner, seed_transcript  # noqa: F401
from tests.integration.test_transcript_parts_omissions import counts

pytestmark = pytest.mark.integration


@pytest.fixture
def page(owner, mcp, monkeypatch):  # noqa: F811
    client, uid, collection = owner
    monkeypatch.setattr(_client, '_customer_firestore_client', client)
    monkeypatch.setattr(dependencies, 'check_api_key_rate_limit', lambda **kwargs: None)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', 'true')
    now = datetime.now(timezone.utc)
    user = collection.parent
    user.set({'data_protection_level': 'standard', 'timezone': 'UTC'})
    user.collection('folders').document('folder').set(
        {'id': 'folder', 'name': 'folder', 'created_at': now, 'updated_at': now}
    )
    for index in range(3):
        seed_transcript(owner, index, 0)
        collection.document(f'c{index}').update(
            dict(
                data_protection_level='standard',
                folder_id='folder',
                source='omi',
                has_photos=False,
                has_content=True,
                home_list_visible=True,
            )
        )
    for module in (conversations, developer, folders, rest, tools):
        mcp.app.include_router(module.router)
    for dep in (
        conversations.auth.get_current_user_uid,
        rest.get_uid_with_mcp_conversations_list_read,
        rest.get_uid_with_mcp_conversations_detail_read,
        rest.get_uid_with_mcp_conversations_read,
        tools.get_current_user_uid,
    ):
        mcp.app.dependency_overrides[dep] = lambda: uid
    mcp.app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: ApiKeyAuth(
        uid, None, key_id='test'
    )
    mcp.app.dependency_overrides[developer.get_auth_with_conversation_detail_read] = mcp.app.dependency_overrides[
        developer.get_auth_with_conversations_read
    ]
    return mcp, collection


def assert_omission(before, site, reason='undecodable'):
    delta = {key: n - before.get(key, 0) for key, n in counts().items() if n != before.get(key, 0)}
    assert delta == {(site, reason): 1}


@pytest.mark.parametrize('mode', ['plain', 'compact', 'in_progress', 'indexed'])
@pytest.mark.parametrize('damage', ['transcript_segments', 'language'])
def test_home_omits_only_invalid_row(page, monkeypatch, mode, damage):
    http, collection = page
    collection.document('c1').update({damage: 'opaque' if damage == 'transcript_segments' else ['wrong']})
    headers, params = {}, {'limit': 3}
    if mode == 'in_progress':
        params['statuses'] = 'in_progress'
        for doc in collection.stream():
            doc.reference.update({'status': 'in_progress', 'recording': True})
    if mode == 'compact':
        headers['X-Omi-Home-List-Transcript'] = '1'
        monkeypatch.setenv('OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT', '100')
    if mode == 'indexed':
        headers['X-Omi-Home-Page-Mode'] = 'indexed'
        monkeypatch.setattr(conversations, 'conversations_v3_enabled', lambda uid: True)
        monkeypatch.setattr(conversations, 'v3_intake_held_out', lambda uid: False)
        monkeypatch.setattr(conversations.home_visibility_index, 'enabled', lambda uid: True)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=36)
        monkeypatch.setattr(conversations.home_visibility_index, 'cutoff', lambda uid: cutoff)
    before = counts()
    response = http.get('/v1/conversations', params=params, headers=headers)
    assert response.status_code == 200
    assert [row['id'] for row in response.json()] == ['c0', 'c2']
    if mode == 'indexed':
        assert response.headers['X-Omi-Home-Page-Mode'] == 'indexed'
    assert response.headers['X-Omi-Conversation-Page-Size'] == '3'
    assert 'X-Omi-List-Truncated' not in response.headers
    assert_omission(before, 'home', 'undecodable' if damage == 'transcript_segments' else 'invalid_row')


@pytest.mark.parametrize(
    'site, endpoint, damage',
    [
        (site, endpoint, damage)
        for site, endpoint in (
            ('folder', '/v1/folders/folder/conversations'),
            ('developer', '/v1/dev/user/conversations?include_transcript=true'),
            ('chat', '/v1/tools/conversations?include_transcript=true'),
            ('mcp_rest_list', '/v1/mcp/conversations?include_transcript=true'),
            ('mcp_list', '/v1/mcp'),
        )
        for damage in ('transcript_segments', 'language')
        if damage == 'transcript_segments' or site != 'mcp_list'  # Tool cards have no Conversation response model.
    ],
)
def test_sibling_list_omits_only_invalid_row(page, site, endpoint, damage):
    http, collection = page
    collection.document('c1').update({damage: 'opaque' if damage == 'transcript_segments' else ['wrong']})
    before = counts()
    if site == 'mcp_list':
        result = call_tool(http, 'get_conversations', include_transcript=True)
        assert not result.get('isError'), result
        rows = result['structuredContent']['conversations']
    else:
        response = http.get(endpoint)
        assert response.status_code == 200
        rows = response.json()
    if site == 'chat':
        assert [row['source_id'] for row in rows['sources']] == ['c0', 'c2']
    else:
        assert [row['id'] for row in rows] == ['c0', 'c2']
    assert_omission(before, site, 'undecodable' if damage == 'transcript_segments' else 'invalid_row')


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.parametrize('truncated', [False, True])
def test_page_resumes_after_invalid_last_row(page, monkeypatch, compact, truncated):
    http, collection = page
    collection.document('c1').update({'transcript_segments': 'opaque'})
    headers = {'X-Omi-Home-List-Transcript': '1'} if compact else {}
    if truncated:
        # Only two rows and their deletion markers fit.
        monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '4')
    before = counts()
    response = http.get('/v1/conversations', params={'limit': 3 if truncated else 2}, headers=headers)
    assert response.status_code == 200
    assert [row['id'] for row in response.json()] == ['c0']
    assert response.headers['X-Omi-Conversation-Page-Size'] == '2'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers.get('X-Omi-List-Truncated') == ('true' if truncated else None)
    monkeypatch.delenv('OMI_LIST_READ_MAX_DOCUMENTS', raising=False)
    for params in ({'cursor': response.headers['X-Omi-Next-Cursor']}, {'offset': 2}):
        resumed = http.get('/v1/conversations', params={'limit': 2, **params}, headers=headers)
        assert resumed.status_code == 200
        assert [row['id'] for row in resumed.json()] == ['c2']
        assert resumed.headers['X-Omi-Has-More'] == 'false'
    assert_omission(before, 'home')


def call_tool(http, name, **arguments):
    response = http.post(
        '/v1/mcp',
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}},
    )
    assert response.status_code == 200
    return response.json()['result']


@pytest.mark.parametrize('site', ['search', 'mcp_search', 'mcp_rest_search'])
def test_search_keeps_other_matches(page, monkeypatch, site):
    http, collection = page
    collection.document('c1').update({'transcript_segments': 'opaque'})
    ids = ['c0', 'c1', 'c2']
    # Supply only the external ranking. Firestore hydration and the HTTP response are real.
    for module in (conversations, handlers):
        monkeypatch.setattr(module, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(handlers, 'keyword_search_conversation_ids', lambda *a, **kw: ids)
    monkeypatch.setattr(
        conversations,
        'search_conversations',
        lambda **kw: {'items': [{'id': cid} for cid in ids], 'current_page': 1, 'total_pages': 1, 'per_page': 10},
    )
    before = counts()
    if site == 'search':
        response = http.post('/v1/conversations/search', json={'query': 'meeting'})
        assert response.status_code == 200
        rows = response.json()['items']
    elif site == 'mcp_search':
        rows = call_tool(http, 'search_conversations', query='meeting')['structuredContent']['conversations']
    else:
        response = http.get('/v1/mcp/conversations/search?query=meeting')
        assert response.status_code == 200
        rows = response.json()
    assert [row['id'] for row in rows] == ['c0', 'c2']
    assert_omission(before, site)


def test_developer_list_without_speech_keeps_the_row(page):
    http, collection = page
    for doc in collection.stream():
        doc.reference.update({'starred': True})
    collection.document('c1').update({'transcript_segments': 'opaque'})
    before = counts()
    response = http.get('/v1/dev/user/conversations?starred=true')
    assert response.status_code == 200
    assert [row['id'] for row in response.json()] == ['c0', 'c1', 'c2']
    assert counts() == before


@pytest.mark.parametrize('include_transcript', [True, False])
def test_chat_search_keeps_other_matches(page, monkeypatch, include_transcript):
    http, collection = page
    collection.document('c1').update({'transcript_segments': 'opaque'})
    monkeypatch.setattr(chat_tools, 'keyword_search_conversation_ids', lambda *a, **kw: ['c0', 'c1', 'c2'])
    monkeypatch.setattr(chat_tools.vector_db, 'query_vectors', lambda *a, **kw: [])
    before = counts()
    response = http.post(
        '/v1/tools/conversations/search', json={'query': 'meeting', 'include_transcript': include_transcript}
    )
    assert response.status_code == 200
    body = response.json()
    assert not body['is_error'], body
    assert sorted(row['source_id'] for row in body['sources']) == ['c0', 'c2']
    assert_omission(before, 'chat')


@pytest.mark.parametrize('stream', [False, True])
def test_export_marks_a_gap_and_keeps_both_neighbors(page, monkeypatch, stream):
    http, collection = page
    http.app.include_router(users.router)
    collection.document('c1').update({'transcript_segments': 'opaque'})
    monkeypatch.setattr(
        data_export,
        'MemoryService',
        MagicMock(return_value=MagicMock(iter_portability_export_memories=lambda *a, **kw: iter([]))),
    )
    monkeypatch.setattr(data_export, 'export_plugin_user_state', MagicMock(return_value={}))
    before = counts()
    response = http.get('/v1/users/export', params={'stream': stream})
    assert response.status_code == 200
    body = response.json()
    assert body['export_complete'] is False
    assert [row['id'] for row in body['conversations']] == ['c0', 'c2']
    assert_omission(before, 'export')


def test_mcp_batch_identifies_the_bad_item(page):
    http, collection = page
    collection.document('c1').update({'transcript_segments': 'opaque'})
    before = counts()
    result = call_tool(http, 'get_conversations_by_ids', conversation_ids=['c0', 'c1', 'c2'])
    rows = result['structuredContent']['conversations']
    assert [row['id'] for row in rows if 'conversation' in row] == ['c0', 'c2']
    assert rows[1]['error']['code'] == 'transcript_unavailable'
    assert_omission(before, 'mcp_batch')


@pytest.mark.parametrize('site', ['mcp_rest', 'mcp', 'developer'])
def test_external_detail_reports_unavailable(page, site):
    http, collection = page
    collection.document('c1').update({'transcript_segments': 'opaque'})
    if site == 'mcp':
        result = call_tool(http, 'get_conversation_by_id', conversation_id='c1')
        assert result['isError']
    else:
        route = 'mcp' if site == 'mcp_rest' else 'dev/user'
        response = http.get(f'/v1/{route}/conversations/c1?include_transcript=true')
        assert response.status_code == 503
