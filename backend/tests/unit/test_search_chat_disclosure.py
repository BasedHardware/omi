"""Search hits are pointers. Only the current owner view supplies evidence."""

from contextlib import nullcontext
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest

from database import conversations, vector_db
from tests.unit.test_direct_transcript_search import NOW, row
from utils.conversations import media_disclosure, search, transcript_chunks
from utils.retrieval.tools import conversation_tools
from utils.retrieval.tool_services import conversations as service, transcript_search


@pytest.fixture
def stored(monkeypatch):
    current: dict[str, Any] = row(0, deleted_spans=[dict(start=NOW, end=NOW + timedelta(seconds=1))])
    current['transcript_segments'].append(dict(text='Keep this line.', start=1, end=3, is_user=True))
    monkeypatch.setattr(conversations, 'get_conversations_by_id_without_photos', lambda *a, **k: [current])
    monkeypatch.setattr(conversations, 'get_conversations_by_id', lambda *a, **k: [current])
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', MagicMock())
    monkeypatch.setattr(media_disclosure, 'deleted_ids', lambda *a, **k: set())
    return current


def test_exact_match_and_citation_use_surviving_lines(stored):
    sources = []
    text = transcript_search.search_saved_transcripts_text('owner', 'keep', conversation_id='c000', source_sink=sources)
    assert 'Keep this line' in text and sources
    assert 'invoice' not in str((text, sources))
    assert 'Weekly sync' not in str((text, sources))


def test_unverified_exact_search_never_reports_a_miss(stored, monkeypatch):
    monkeypatch.setattr(media_disclosure, 'read_card', Mock(side_effect=media_disclosure.CardUnreadable))
    text = transcript_search.search_saved_transcripts_text('owner', 'invoice', conversation_id='c000')
    assert 'unavailable' in text and 'No absence conclusion' in text


def test_stale_chunk_reloads_safe_words(stored):
    hits = transcript_chunks.hydrate_chunk_texts('owner', [dict(conversation_id='c000', chunk_index=0)])
    assert 'Keep this line' in str(hits)
    assert 'invoice' not in str(hits) and 'Weekly sync' not in str(hits)


def test_scoped_chat_rechecks_after_waiting_cut(stored):
    config = {'user_id': 'owner', 'user_timezone': 'UTC', 'chat_scope': {'conversation_id': 'c000'}}
    cuts = stored.pop('deleted_spans')
    assert 'invoice' in conversation_tools.load_attached_conversation(config)
    stored['send_blocked_spans'] = cuts
    body = conversation_tools.load_attached_conversation(config)
    assert 'Keep this line' in body and 'invoice' not in body and 'Weekly sync' not in body


def test_stale_index_fields_never_enter_results(stored, monkeypatch):
    index = MagicMock()
    stale = dict(id='c000', created_at=1, started_at=1, finished_at=4, structured={'title': 'old'}, snippet='old')
    index.collections['conversations'].documents.search.return_value = {'hits': [{'document': stale}]}
    monkeypatch.setattr(search, 'client', index)
    page = search.search_conversations('owner', 'keep')
    assert 'Keep this line' in str(page) and 'old' not in str(page) and 'invoice' not in str(page)


@pytest.fixture
def vector_index(monkeypatch):
    index = MagicMock()
    monkeypatch.setattr(vector_db, 'index', index)
    monkeypatch.setattr(vector_db, 'external_write_fence', lambda *a, **k: nullcontext())
    monkeypatch.setattr(vector_db, 'owner_index', lambda *a, **k: index)
    return index


@pytest.mark.parametrize('action', ['summary', 'metadata', 'chunks', 'replaced'])
def test_vector_writes_use_only_current_whole_speech(stored, monkeypatch, action, vector_index):
    index = vector_index
    embed = Mock(return_value=[[0.5]])
    monkeypatch.setattr(vector_db, 'embeddings', Mock(embed_documents=embed))
    if action == 'replaced':
        stored.pop('deleted_spans')
        stored['transcript_segments'] = stored['transcript_segments'][1:]
        vector_db.upsert_transcript_chunk_vectors('owner', 'c000', [dict(text='invoice', chunk_index=0, created_at=1)])
        assert 'Keep this line' in str(embed.call_args) and 'invoice' not in str(embed.call_args)
        index.upsert.assert_called_once()
        return
    if action == 'summary':
        vector_db.upsert_vector2('owner', 'c000', [0.5], {})
    elif action == 'metadata':
        vector_db.update_vector_metadata('owner', 'c000', {})
    else:
        vector_db.upsert_transcript_chunk_vectors('owner', 'c000', [dict(text='invoice', chunk_index=0, created_at=1)])
    embed.assert_not_called()
    index.upsert.assert_not_called()
    index.update.assert_not_called()


def test_ordinary_chat_does_not_probe_sources(stored):
    stored.pop('deleted_spans')
    client = media_disclosure.get_firestore_client()
    text = transcript_search.search_saved_transcripts_text('owner', 'invoice', conversation_id='c000')
    assert 'invoice' in text
    assert isinstance(client, MagicMock) and not client.mock_calls


def test_summary_vector_hit_rechecks_current_lines(stored, monkeypatch):
    monkeypatch.setattr(service, 'keyword_search_conversation_ids', lambda **k: [])
    monkeypatch.setattr(vector_db, 'query_vectors', lambda **k: ['c000'])
    monkeypatch.setattr(vector_db, 'index', None)
    monkeypatch.setattr(service, 'get_user_name', lambda *a, **k: 'User')
    sources = []
    result = service.search_conversations_text(
        'owner', 'keep', include_transcript=True, max_transcript_segments=-1, source_sink=sources
    )
    assert 'Keep this line' in result and sources
    assert 'invoice' not in str((result, sources)) and 'Weekly sync' not in str((result, sources))


def test_untrusted_page_reuses_anchor_and_reports_outages(monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable
    from database.conversation_markers import ConversationMarkersUnavailable
    from utils.conversations import search_disclosure

    rows = [row(i, capture_time_trust='untrusted') for i in range(5)]
    anchor = Mock(return_value=None)
    monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', anchor)
    search_disclosure.cards('owner', rows)
    anchor.assert_called_once()
    anchor.side_effect = ServiceUnavailable('offline')
    with pytest.raises(ConversationMarkersUnavailable):
        search_disclosure.cards('owner', rows)


def test_plan_lock_keeps_vector_until_removal(stored, vector_index):
    index = vector_index
    purge = index.delete
    stored['is_locked'] = True
    cut = stored.pop('deleted_spans')
    assert vector_db.upsert_vector2('owner', 'c000', [0.5], {})
    index.upsert.assert_called_once()
    purge.assert_not_called()
    for field, value in [('deleted_spans', cut), ('send_blocked_spans', cut), ('deleted', True)]:
        stored[field] = value
        assert not vector_db.upsert_vector2('owner', 'c000', [0.5], {})
        purge.assert_called_once_with(ids=['owner-c000'], namespace='ns1')
        purge.reset_mock()
        stored.pop(field)
    index.upsert.assert_called_once()
