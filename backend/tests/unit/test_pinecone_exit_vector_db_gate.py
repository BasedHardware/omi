"""Pinecone Exit PR 1: with OMI_PINECONE_ENABLED=false every vector_db provider entry point
returns its clean disabled result and makes zero Pinecone, embedding or write-fence calls.

tests/conftest.py defaults the switch on so legacy vector tests keep their path; each test here
states the value it needs. Readers: test_pinecone_exit_task_readers.py, test_pinecone_exit_search_readers.py.
"""

from contextlib import contextmanager, nullcontext
from unittest.mock import MagicMock

import pytest

import database.vector_db as vector_db
from config.llm_spend import pinecone_enabled
from models.memory_evidence import SourceState
from models.product_memory import MemoryItem, MemoryItemStatus, MemoryTier, ProcessingState


class _ReachedProvider(BaseException):
    """Raised by the owner_index stand-in; BaseException so broad provider excepts cannot hide it."""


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
    'upsert_memory_vectors_batch': (('u', [{'memory_id': 'm', 'content': 'c', 'category': 'x'}]), {}, 0),
    'find_similar_memories': (('u', 'q'), {'timeout_seconds': 1.0}, []),
    'upsert_canonical_memory_vector': ((object(),), {}, None),
    'delete_canonical_memory_vectors': (('u', 'm'), {}, True),
    'delete_canonical_memory_vectors_by_ids': (('u', [('m', 'commit')]), {}, 0),
    'query_memory_vector_candidates': (('u', 'q'), {'timeout_seconds': 1.0}, vector_db.VectorCandidateQueryResult()),
    'delete_memory_vector': (('u', 'm'), {}, None),
    'upsert_x_post_vectors_batch': (('u', [{'post_id': 'p', 'content': 'c'}]), {}, 0),
    'delete_x_post_vectors': (('u',), {}, None),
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


def _memory_item():
    return MemoryItem.model_construct(
        uid='u',
        memory_id='m',
        content='c',
        ledger_commit_id='commit',
        sensitivity_labels=[],
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        source_state=SourceState.active,
        tier=MemoryTier.short_term,
        visibility='private',
    )


# Enabled-path arguments where the disabled-table argument cannot reach the provider.
_ENABLED_ARGS = {'upsert_canonical_memory_vector': ((_memory_item(),), {})}


@pytest.mark.parametrize('name', sorted(_DISABLED_CALLS))
def test_vector_db_entry_point_is_gated_by_the_switch(monkeypatch, name):
    """Off: the clean result and no provider, embedding or fence call. On: the same entry point
    reaches owner_index, so every row is a real provider path behind the gate."""
    monkeypatch.setattr(
        'database.conversations.get_conversations_by_id_without_photos',
        lambda uid, ids, **kwargs: [{'id': cid, 'transcript_segments': [{'text': 'Current line'}]} for cid in ids],
    )
    index = MagicMock()
    embeddings = MagicMock()
    embeddings.embed_query.return_value = [0.1]
    embeddings.embed_documents.return_value = [[0.1]]
    side_calls = []

    @contextmanager
    def fence(uid, **kwargs):
        side_calls.append(kwargs.get('kind', 'external_write_fence'))
        yield 'token'

    def embed_once(text, **kwargs):
        side_calls.append('embed_query_once')
        return [0.1]

    def reach(*args, **kwargs):
        raise _ReachedProvider(name)

    monkeypatch.setattr(vector_db, 'index', index)
    monkeypatch.setattr(vector_db, 'embeddings', embeddings)
    monkeypatch.setattr(vector_db, 'owner_index', reach)
    monkeypatch.setattr(vector_db, 'external_write_fence', fence)
    monkeypatch.setattr(vector_db, 'destructive_operation_gate', fence)
    monkeypatch.setattr(vector_db, 'embed_query_once', embed_once)
    args, kwargs, expected = _DISABLED_CALLS[name]

    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')
    assert getattr(vector_db, name)(*args, **kwargs) == expected
    assert (index.mock_calls, embeddings.mock_calls, side_calls) == ([], [], [])
    assert vector_db.vector_index_available() is False

    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'true')
    args, kwargs = _ENABLED_ARGS.get(name, (args, kwargs))
    with pytest.raises(_ReachedProvider):
        getattr(vector_db, name)(*args, **kwargs)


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


# Account-wipe purge helpers: only services/users/account_deletion.py passes bypass_kill_switch=True.
_ACCOUNT_PURGE_HELPERS = (
    'delete_action_item_vectors_batch',
    'delete_all_user_vector_copies',
    'delete_conversation_vectors_batch',
    'delete_memory_vectors_batch',
    'delete_screen_activity_vectors',
    'delete_transcript_chunk_vectors_batch',
)


@pytest.mark.parametrize('name', _ACCOUNT_PURGE_HELPERS)
def test_account_purge_bypass_reaches_provider_with_switch_off(monkeypatch, name):
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')
    monkeypatch.setattr(vector_db, 'index', MagicMock())

    def reach(*args, **kwargs):
        raise _ReachedProvider(name)

    monkeypatch.setattr(vector_db, 'owner_index', reach)
    args, kwargs, expected = _DISABLED_CALLS[name]

    assert getattr(vector_db, name)(*args, **kwargs) == expected
    with pytest.raises(_ReachedProvider):
        getattr(vector_db, name)(*args, **kwargs, bypass_kill_switch=True)


def test_bypass_is_refused_outside_the_account_purge_helpers(monkeypatch):
    gated = set(_DISABLED_CALLS) - set(_ACCOUNT_PURGE_HELPERS)
    assert 'delete_vector' in gated and 'delete_canonical_memory_vectors' in gated
    # With the switch on the wrapper forwards the keyword, which only the purge helpers strip.
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'true')
    with pytest.raises(TypeError):
        vector_db.delete_vector('u', 'c', bypass_kill_switch=True)


def test_account_purge_index_resolves_lazily_only_when_configured(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(vector_db.pinecone, 'Pinecone', MagicMock(return_value=client))
    monkeypatch.setattr(vector_db, 'index', None)
    monkeypatch.setattr(vector_db, '_pinecone_api_key', 'key')
    monkeypatch.setattr(vector_db, '_pinecone_index_name', None)
    assert vector_db.pinecone_configured() is False
    assert vector_db.ensure_account_purge_index() is None
    client.Index.assert_not_called()

    vector_db._pinecone_index_name = 'idx'  # restored by the monkeypatch above
    assert vector_db.ensure_account_purge_index() is client.Index.return_value
    assert vector_db.ensure_account_purge_index() is client.Index.return_value
    client.Index.assert_called_once_with('idx')


def test_disconnect_delete_is_scoped_to_one_owner_and_namespace(monkeypatch):
    owner = MagicMock()
    monkeypatch.setattr(vector_db, 'index', MagicMock())
    monkeypatch.setattr(vector_db, 'owner_index', owner)
    vector_db.delete_x_post_vectors('u')
    owner.assert_called_once_with(vector_db.index, 'u', index_name=vector_db._pinecone_index_name)
    owner.return_value.delete.assert_called_once_with(namespace='ns_x', filter={'uid': {'$eq': 'u'}})


@pytest.mark.parametrize('operation', ['list', 'delete'])
def test_strict_chunk_cleanup_propagates_provider_failures(monkeypatch, operation):
    scoped = MagicMock()
    scoped.list.return_value = [['u-c-c0']]
    getattr(scoped, operation).side_effect = TimeoutError()
    monkeypatch.setattr(vector_db, 'index', MagicMock())
    monkeypatch.setattr(vector_db, 'owner_index', lambda *a, **k: scoped)
    monkeypatch.setattr(vector_db, 'external_write_fence', lambda *a, **k: nullcontext())
    with pytest.raises(TimeoutError):
        vector_db.delete_transcript_chunk_vectors('u', 'c', raise_on_failure=True)
    scoped.list.assert_called_once_with(prefix='u-c-c', namespace='ns_tchunks')
    vector_db.delete_transcript_chunk_vectors('u', 'c')  # ordinary refresh remains best effort
