"""Pinecone Exit PR 1: with OMI_PINECONE_ENABLED=false workstream, X-post, MCP conversation search
and account-deletion readers make zero Pinecone or embedding calls and keep answering from
Typesense/Firestore.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.usefixtures('nothing_deleted')

NOW = datetime.now(timezone.utc)


@pytest.fixture
def pinecone_off(monkeypatch):
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')


def _forbidden(name):
    def call(*args, **kwargs):
        raise AssertionError(f'{name} must not run with OMI_PINECONE_ENABLED=false')

    return call


def test_workstream_candidates_come_from_firestore_without_vectors(monkeypatch, pinecone_off):
    import utils.task_intelligence.workstream_association as association

    def workstream(wid, objective):
        return SimpleNamespace(workstream_id=wid, objective=objective, current_state_summary='')

    listed = [workstream('newest', 'Plan the offsite'), workstream('passport', 'Renew passport application')]
    monkeypatch.setattr(
        association, 'query_workstream_association_candidates', _forbidden('query_workstream_association_candidates')
    )
    monkeypatch.setattr(association.workstreams_db, 'list_open_workstreams', lambda uid, **kwargs: list(listed))

    ids = association.retrieve_workstream_candidate_ids(
        'u', 'Mailed the passport renewal application', account_generation=0, limit=5
    )

    assert ids == ['passport', 'newest']


def test_x_post_search_ranks_recent_posts_without_vectors(monkeypatch, pinecone_off):
    from utils.mcp_server.handlers import other

    posts = [
        {'id': 'p1', 'text': 'Lunch was great', 'kind': 'tweet', 'created_at': '2026-12-01'},
        {'id': 'p2', 'text': 'The rust compiler is fast now', 'kind': 'tweet', 'created_at': '2026-11-30'},
    ]
    monkeypatch.setattr(other.vector_db, 'find_similar_x_posts', _forbidden('find_similar_x_posts'))
    monkeypatch.setattr(other.x_posts_db, 'get_x_posts', lambda uid, limit: list(posts))

    result = other.search_x_posts('u', {'query': 'rust compiler'})

    assert [post['id'] for post in result['posts']] == ['p2']
    assert result['posts'][0]['relevance_score'] == 1.0


def test_mcp_conversation_search_is_keyword_only_without_embedding(monkeypatch, pinecone_off):
    from zoneinfo import ZoneInfo

    from utils.mcp_server.handlers import conversations

    fallbacks = []
    row = {
        'id': 'k1',
        'status': 'completed',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'structured': {'title': 'Budget', 'overview': 'overview'},
        'transcript_segments': [],
    }
    monkeypatch.setattr(
        conversations, 'resolve_mcp_conversation_search_ids', _forbidden('resolve_mcp_conversation_search_ids')
    )
    monkeypatch.setattr(conversations.vector_db, 'embeddings', MagicMock(embed_query=_forbidden('embed_query')))
    monkeypatch.setattr(conversations, 'keyword_search_conversation_ids', lambda *args, **kwargs: ['k1'])
    monkeypatch.setattr(
        conversations.conversations_db, 'get_mcp_conversations_by_id', lambda uid, ids, **kwargs: [dict(row)]
    )
    monkeypatch.setattr(conversations, 'local_date_window', lambda *args, **kwargs: (None, None, ZoneInfo('UTC')))
    monkeypatch.setattr(conversations, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))

    result = conversations.search_conversations('synthetic-owner', {'query': 'budget'})

    assert [c['id'] for c in result['conversations']] == ['k1']
    assert (result['search_coverage'], result['unavailable_indexes']) == ('keyword_only', ['summary_vectors'])
    assert fallbacks == []


def test_account_deletion_recheck_does_not_probe_the_index(monkeypatch, pinecone_off):
    from services.users import account_deletion_recheck

    monkeypatch.setattr(account_deletion_recheck, '_offline', lambda: False)
    monkeypatch.setattr(account_deletion_recheck.vector_db, 'index', MagicMock(side_effect=AssertionError('probe')))

    assert account_deletion_recheck._check_vectors('u', sleep=_forbidden('sleep')) == []
