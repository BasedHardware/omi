"""Pinecone Exit PR 1: OMI_PINECONE_ENABLED=false makes zero Pinecone, embedding and ns1 metadata-LLM calls.

Every reader keeps answering from Typesense/Firestore. tests/conftest.py defaults the switch on so
legacy vector tests keep their path; each test here states the value it needs.
"""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import database.vector_db as vector_db
from config.llm_spend import pinecone_enabled
from utils.retrieval import action_item_lexical_search
from utils.retrieval.token_overlap import rank_by_overlap

NOW = datetime.now(timezone.utc)


@pytest.fixture
def pinecone_off(monkeypatch):
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')


def _forbidden(name):
    def call(*args, **kwargs):
        raise AssertionError(f'{name} must not run with OMI_PINECONE_ENABLED=false')

    return call


def test_switch_defaults_off_and_parses_truthy_words(monkeypatch):
    monkeypatch.delenv('OMI_PINECONE_ENABLED', raising=False)
    assert pinecone_enabled() is False
    for value in ('true', '1', 'on', ' YES '):
        monkeypatch.setenv('OMI_PINECONE_ENABLED', value)
        assert pinecone_enabled() is True
    for value in ('false', '0', 'off', '', 'enabled'):
        monkeypatch.setenv('OMI_PINECONE_ENABLED', value)
        assert pinecone_enabled() is False


# Every vector_db entry point that reaches the provider, with its clean disabled result.
_DISABLED_CALLS = {
    'upsert_vector2': (('u', 'c', [0.1], {}), {}, False),
    'update_vector_metadata': (('u', 'c', {}), {}, {}),
    'query_vectors': (('q', 'u'), {}, []),
    'query_vectors_by_metadata': (('u', [0.1], [], ['p'], [], [], []), {}, []),
    'delete_vector': (('u', 'c'), {}, None),
    'upsert_workstream_association_vector': (('u', 'w'), {'objective': 'o', 'current_state_summary': 's'}, False),
    'query_workstream_association_candidates': (('u', 'summary'), {}, []),
    'delete_workstream_association_vector': (('u', 'w'), {}, False),
    'reset_workstream_association_vectors': (('u',), {}, False),
    'upsert_memory_vector': (('u', 'm', 'content', 'cat'), {}, None),
    'upsert_memory_vectors_batch': (('u', [{'memory_id': 'm', 'content': 'c', 'category': 'x'}]), {}, 0),
    'find_similar_memories': (('u', 'q'), {'timeout_seconds': 1.0}, []),
    'upsert_canonical_memory_vector': ((object(),), {}, None),
    'delete_canonical_memory_vectors': (('u', 'm'), {}, True),
    'delete_canonical_memory_vectors_by_ids': (('u', [('m', 'commit')]), {}, 0),
    'query_memory_vector_candidates': (('u', 'q'), {'timeout_seconds': 1.0}, vector_db.VectorCandidateQueryResult()),
    'delete_memory_vector': (('u', 'm'), {}, None),
    'upsert_x_post_vectors_batch': (('u', [{'post_id': 'p', 'content': 'c'}]), {}, 0),
    'find_similar_x_posts': (('u', 'q'), {}, []),
    'upsert_screen_activity_vectors': (('u', [{'id': 's', 'embedding': [0.1], 'timestamp': 1}]), {}, 0),
    'search_screen_activity_vectors': (('u', [0.1]), {}, []),
    'delete_screen_activity_vectors': (('u', ['s']), {}, None),
    'upsert_action_item_vector': (('u', 'a', 'description'), {}, None),
    'upsert_action_item_vectors_batch': (('u', [{'action_item_id': 'a', 'description': 'd'}]), {}, 0),
    'search_action_items_by_vector': (('u', 'q'), {}, []),
    'find_similar_action_items': (('u', 'q'), {}, []),
    'delete_action_item_vector': (('u', 'a'), {}, None),
    'delete_action_item_vectors_batch': (('u', ['a']), {}, None),
    'delete_conversation_vectors_batch': (('u', ['c']), {}, None),
    'delete_memory_vectors_batch': (('u', ['m']), {}, 0),
    'upsert_transcript_chunk_vectors': (('u', 'c', [{'text': 't', 'created_at': 1, 'chunk_index': 0}]), {}, 0),
    'search_transcript_chunks': (('u', 'q'), {}, []),
    'delete_transcript_chunk_vectors': (('u', 'c'), {}, None),
    'delete_transcript_chunk_vectors_batch': (('u', ['c']), {'raise_on_failure': True}, 0),
    'delete_all_user_vector_copies': (('u',), {}, None),
}


def test_every_provider_entry_point_is_covered():
    """A new function that reaches owner_index must join the gate and this table."""
    reaching = {
        name
        for name, fn in inspect.getmembers(vector_db, inspect.isfunction)
        if fn.__module__ == vector_db.__name__ and 'owner_index(' in inspect.getsource(inspect.unwrap(fn))
    }
    assert reaching == set(_DISABLED_CALLS)


@pytest.mark.parametrize('name', sorted(_DISABLED_CALLS))
def test_disabled_vector_db_makes_no_provider_embedding_or_fence_call(monkeypatch, pinecone_off, name):
    index = MagicMock()
    embeddings = MagicMock()
    monkeypatch.setattr(vector_db, 'index', index)
    monkeypatch.setattr(vector_db, 'embeddings', embeddings)
    monkeypatch.setattr(vector_db, 'owner_index', _forbidden('owner_index (pinecone_partition_routes)'))
    monkeypatch.setattr(vector_db, 'external_write_fence', _forbidden('external_write_fence'))
    monkeypatch.setattr(vector_db, 'embed_query_once', _forbidden('embed_query_once'))
    args, kwargs, expected = _DISABLED_CALLS[name]

    assert getattr(vector_db, name)(*args, **kwargs) == expected
    assert index.mock_calls == []
    assert embeddings.mock_calls == []
    assert vector_db.vector_index_available() is False


def test_enabled_switch_keeps_the_legacy_vector_query(monkeypatch):
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'true')
    index = MagicMock()
    index.query.return_value = {'matches': [{'id': 'u-c1'}]}
    embeddings = MagicMock()
    embeddings.embed_query.return_value = [0.5]
    monkeypatch.setattr(vector_db, 'index', index)
    monkeypatch.setattr(vector_db, 'embeddings', embeddings)
    monkeypatch.setattr(vector_db, 'owner_index', lambda raw, uid, **kwargs: raw)

    assert vector_db.query_vectors('budget', 'u') == ['c1']
    embeddings.embed_query.assert_called_once_with('budget')
    assert index.query.call_args.kwargs['namespace'] == 'ns1'
    assert vector_db.vector_index_available() is True


@pytest.mark.parametrize('update_only', [False, True])
def test_structured_vector_skips_embedding_and_metadata_llm(monkeypatch, pinecone_off, update_only):
    import utils.conversations.process_conversation as pc

    monkeypatch.setattr(pc, 'is_pre_pairing_quarantined', lambda conversation: False)
    for name in (
        'generate_embedding',
        'retrieve_metadata_fields_from_structured',
        'retrieve_metadata_from_text',
        'retrieve_metadata_from_message',
        'upsert_vector2',
        'update_vector_metadata',
    ):
        monkeypatch.setattr(pc, name, _forbidden(name))
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', _forbidden('get_user_time_zone'))
    conversation = SimpleNamespace(id='c1', structured=SimpleNamespace(title='t'), discarded=False)

    assert pc.save_structured_vector('synthetic', conversation, update_only=update_only) is True


def test_canonical_vector_sync_settles_outbox_event_without_provider(pinecone_off):
    from utils.memory.canonical_vector_sync import sync_canonical_memory_vector

    # The item is never inspected: no embedding, no fence, no delete, and the event is acked.
    assert sync_canonical_memory_vector(object(), projection_commit_id='commit') is True


def test_rank_by_overlap_scores_query_and_row_coverage():
    rows = ['Call the dentist', 'Buy milk', 'Dentist invoice and insurance claim']
    by_query = rank_by_overlap('dentist invoice', rows, lambda row: row, limit=5)
    assert [row for row, _ in by_query] == ['Dentist invoice and insurance claim', 'Call the dentist']
    by_row = rank_by_overlap(
        'I will call the dentist tomorrow', rows, lambda row: row, limit=5, min_shared=2, coverage='row'
    )
    assert by_row == [('Call the dentist', 1.0)]
    assert rank_by_overlap('the and', rows, lambda row: row, limit=5) == []


def test_lexical_action_item_search_reads_newest_first_with_legacy_rows(monkeypatch):
    rows = [
        {'id': 'a1', 'description': 'Send the budget review to Dana', 'completed': False},
        {'id': 'a2', 'description': 'Book flights', 'completed': False},
        {'id': 'legacy', 'description': 'Budget review notes'},
        {'id': 'a3', 'description': 'Budget draft', 'deleted': True},
        {'id': 'a4', 'description': 'Finish budget review slides', 'completed': True},
    ]
    calls = []

    # A full open bucket cannot crowd out recent completed rows: they come from their own read.
    done_rows = [
        {'id': 'a4', 'description': 'Finish budget review slides', 'completed': True},
        {'id': 'a5', 'description': 'Budget review sign-off', 'completed': True},
    ]

    def get_action_items(uid, **kwargs):
        calls.append((uid, kwargs))
        return list(done_rows if kwargs.get('completed') else rows)

    monkeypatch.setattr(action_item_lexical_search.action_items_db, 'get_action_items', get_action_items)

    ids = action_item_lexical_search.lexical_search_action_item_ids('u', 'budget review', limit=10)

    assert ids == ['a1', 'legacy', 'a4', 'a5']
    (_, open_kwargs), (_, done_kwargs) = calls
    # start_date selects the indexed created_at-descending read; the probe keeps legacy open rows.
    assert open_kwargs['limit'] == 100 and open_kwargs['probe_filtered_legacy'] is True
    assert 'completed' not in open_kwargs
    assert done_kwargs['completed'] is True and done_kwargs['limit'] == 50
    for kwargs in (open_kwargs, done_kwargs):
        assert timedelta(days=364) < NOW - kwargs['start_date'] < timedelta(days=366)


def test_action_item_search_routes_use_lexical_ids(monkeypatch, pinecone_off):
    import utils.mcp_action_items as mcp_action_items

    monkeypatch.setattr(mcp_action_items, 'search_action_items_by_vector', _forbidden('search_action_items_by_vector'))
    monkeypatch.setattr(mcp_action_items, 'lexical_search_action_item_ids', lambda uid, query, limit: ['a2', 'a1'])
    monkeypatch.setattr(
        mcp_action_items.action_items_db,
        'get_action_items_by_ids',
        lambda uid, ids: [{'id': 'a1', 'description': 'one'}, {'id': 'a2', 'description': 'two'}],
    )
    monkeypatch.setattr(mcp_action_items, 'clean_action_item', lambda item: item['id'])

    assert mcp_action_items.search_action_items('u', 'two', limit=5) == ['a2', 'a1']


def test_notes_dedup_ranks_recent_open_tasks_without_pinecone(monkeypatch, pinecone_off):
    import utils.conversations.notes_task_context as notes

    recent = NOW - timedelta(days=1)
    rows = [
        {'id': 'match', 'description': 'Call the dentist about the appointment', 'created_at': recent},
        {'id': 'unrelated', 'description': 'Buy milk', 'created_at': recent},
        {'id': 'own', 'description': 'Call the dentist', 'created_at': recent, 'conversation_id': 'c1'},
        {'id': 'old', 'description': 'Call the dentist', 'created_at': NOW - timedelta(days=30)},
        {'id': 'locked', 'description': 'Call the dentist', 'created_at': recent, 'is_locked': True},
        {'id': 'done', 'description': 'Call the dentist', 'created_at': recent, 'completed': True},
    ]
    monkeypatch.setattr(notes, 'probe_recent_dedup_ids', lambda uid, cutoff, excluded: ['x'])
    monkeypatch.setattr(notes, 'find_similar_action_items', _forbidden('find_similar_action_items'))
    reads = []
    monkeypatch.setattr(
        notes.action_items_db, 'get_action_items', lambda uid, **kwargs: reads.append(kwargs) or list(rows)
    )
    conversation = SimpleNamespace(id='c1', external_data=None)

    found = notes.fetch_dedup_candidates_for_query(
        'u', 'I need to call the dentist about the appointment tomorrow', conversation
    )

    assert [item['id'] for item in found] == ['match']
    assert reads[0]['limit'] == 50 and reads[0]['probe_filtered_legacy'] is True
    assert NOW - reads[0]['start_date'] < timedelta(days=7, minutes=1)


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
