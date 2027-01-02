"""Real list and search paths against loopback Firestore, including the MCP transport."""

from datetime import datetime, timezone

import pytest

import dependencies
from database import _client, transcript_multipart
from dependencies import ApiKeyAuth
from routers import conversations, developer, folders, mcp as rest, tools
from tests.integration.test_direct_transcript_search_emulator import mcp, owner, seed_transcript  # noqa: F401
from utils.mcp_server.handlers import conversations as handlers
from utils.metrics import OMI_JOURNEY_TRANSCRIPT_OMISSIONS_TOTAL as omissions

pytestmark = pytest.mark.integration


def counts():
    return {
        (sample.labels['site'], sample.labels['reason']): sample.value
        for metric in omissions.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
    }


@pytest.mark.parametrize('damage', [None, 'missing', 'undecodable', 'mismatch'])
def test_only_damaged_transcripts_count_once_at_each_reader(owner, mcp, monkeypatch, damage):  # noqa: F811
    client, uid, collection = owner
    monkeypatch.setattr(_client, '_customer_firestore_client', client)
    monkeypatch.setattr(dependencies, 'check_api_key_rate_limit', lambda **kwargs: None)
    user = collection.parent
    user.set({'data_protection_level': 'standard', 'timezone': 'UTC'})
    now = datetime.now(timezone.utc)
    user.collection('folders').document('folder').set(
        {'id': 'folder', 'name': 'folder', 'created_at': now, 'updated_at': now}
    )
    seed_transcript(owner, 0, 3, missing=damage == 'missing')
    card = collection.document('c0')
    card.update({'folder_id': 'folder', 'source': 'omi', 'has_photos': False, 'has_content': True})
    if damage in ('undecodable', 'mismatch'):
        manifest = card.get().get('transcript_segments')
        parts = card.collection(transcript_multipart.COLLECTION)
        key = manifest['parts'][1]
        blob = parts.document(key).get().get('blob')
        changed = blob[:-1] + bytes([blob[-1] ^ 1])
        if damage == 'undecodable':
            key = transcript_multipart.part_id(changed)
            manifest['parts'][1] = key
            card.update({'transcript_segments': manifest})
        parts.document(key).set({'blob': changed})

    app = mcp.app
    for module in (conversations, developer, folders, rest, tools):
        app.include_router(module.router)
    for dep in (
        conversations.auth.get_current_user_uid,
        rest.get_uid_with_mcp_conversations_read,
        tools.get_current_user_uid,
    ):
        app.dependency_overrides[dep] = lambda: uid
    app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: ApiKeyAuth(uid, None, key_id='test')
    monkeypatch.setattr(handlers, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(handlers, 'keyword_search_conversation_ids', lambda *args, **kwargs: ['c0'])
    before = counts()
    for site, endpoint in (
        ('home', '/v1/conversations?limit=10'),
        ('folder', '/v1/folders/folder/conversations'),
        ('developer', '/v1/dev/user/conversations?include_transcript=true'),
        ('chat', '/v1/tools/conversations?include_transcript=true'),
        ('mcp_rest_search', '/v1/mcp/conversations/search?query=lastcanary'),
        ('mcp_search', '/v1/mcp'),
    ):
        if site == 'mcp_search':
            response = mcp.post(
                endpoint,
                json={
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'tools/call',
                    'params': {'name': 'search_conversations', 'arguments': {'query': 'lastcanary'}},
                },
            )
            result = response.json()['result']
            assert not result.get('isError'), result
            assert result['structuredContent']['conversations']
        else:
            response = mcp.get(endpoint)
        assert response.status_code == 200, site
        after = counts()
        delta = {k: n - before.get(k, 0) for k, n in after.items() if n != before.get(k, 0)}
        assert delta == ({(site, damage): 1} if damage else {}), site
        before = after
