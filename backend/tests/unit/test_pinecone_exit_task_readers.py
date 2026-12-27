"""Pinecone Exit PR 1: with OMI_PINECONE_ENABLED=false conversation processing, memory sync and
action-item readers make zero Pinecone, embedding or ns1 metadata-LLM calls and keep answering
from Firestore.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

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
    (_, done_kwargs), (_, open_kwargs) = calls
    # start_date selects the indexed created_at-descending read; the probe keeps legacy open rows.
    assert open_kwargs['limit'] == 1000 and open_kwargs['probe_filtered_legacy'] is True
    assert open_kwargs['fill_with_completed'] is False and open_kwargs['budget'] is done_kwargs['budget']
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
