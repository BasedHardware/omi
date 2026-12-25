"""Async fanout/bound tests for POST /v1/conversations/search and the transcript branch."""

import asyncio
import os
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

import routers.conversations as conv  # noqa: E402
import database.vector_db as vector_db  # noqa: E402
import utils.conversations.mcp_transcript_search as mcp_transcript_search  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from models.conversation import SearchRequest  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from utils.conversations.mcp_transcript_search import search_transcript_conversation_ids  # noqa: E402
from utils.conversations.search import ConversationSearchUnavailableError  # noqa: E402
from utils.other.list_budget import ListReadBudget  # noqa: E402


def _conv(cid: str) -> dict:
    return {'id': cid, 'is_locked': False}


def _typesense_result(ids: list, page: int = 1, per_page: int = 10) -> dict:
    return {
        'items': [{'id': i} for i in ids],
        'total_pages': 1,
        'current_page': page,
        'per_page': per_page,
    }


def _install_base_stubs(monkeypatch, *, ids=('c1',), page: int = 1, per_page: int = 10):
    monkeypatch.setattr(conv, 'search_conversations', lambda **kwargs: _typesense_result(list(ids), page, per_page))
    monkeypatch.setattr(
        conv.conversations_db,
        'get_conversations_by_id_without_photos',
        lambda uid, conversation_ids, include_discarded=False, **kwargs: [_conv(i) for i in conversation_ids],
    )
    monkeypatch.setattr(conv, 'redact_conversations_for_list', lambda convs: convs)
    monkeypatch.setattr(conv, 'attach_match_snippets_to_conversations', lambda convs, query: convs)


def test_typesense_and_transcript_branches_run_concurrently(monkeypatch):
    entered = {'typesense': asyncio.Event(), 'transcript': asyncio.Event()}
    release = asyncio.Event()

    first_call = {'done': False}

    async def gated_run_blocking(_executor, fn, *args, **kwargs):
        # The free-history date floor is read before the two branches start.
        if fn.__name__ != 'floor_timestamp' and not first_call['done']:
            first_call['done'] = True
            entered['typesense'].set()
            await release.wait()
        return fn(*args, **kwargs)

    async def gated_transcript(*_args, **_kwargs):
        entered['transcript'].set()
        await release.wait()
        return ['t1']

    _install_base_stubs(monkeypatch)
    monkeypatch.setattr(conv, 'run_blocking', gated_run_blocking)
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', gated_transcript)
    monkeypatch.setattr(vector_db, 'index', object())

    async def drive():
        task = asyncio.create_task(conv.search_conversations_endpoint(SearchRequest(query='budget'), uid='u1'))
        await asyncio.wait_for(asyncio.gather(entered['typesense'].wait(), entered['transcript'].wait()), timeout=5)
        release.set()
        return await task

    result = asyncio.run(drive())
    assert [item['id'] for item in result['items']] == ['t1', 'c1']


def test_hung_embedding_fails_open_to_keyword_rows(monkeypatch):
    _install_base_stubs(monkeypatch)
    monkeypatch.setattr(vector_db, 'index', object())
    monkeypatch.setattr(mcp_transcript_search, 'TRANSCRIPT_EMBED_TIMEOUT_SECONDS', 0.05)

    async def hung_embed(_query):
        await asyncio.sleep(3600)
        return []

    monkeypatch.setattr(vector_db, 'embeddings', SimpleNamespace(aembed_query=hung_embed))
    monkeypatch.setattr(vector_db, 'search_transcript_chunks', lambda *a, **k: pytest.fail('should time out'))

    result = asyncio.run(conv.search_conversations_endpoint(SearchRequest(query='budget'), uid='u1'))
    assert [item['id'] for item in result['items']] == ['c1']


def test_semantic_branch_skipped_when_index_unconfigured(monkeypatch):
    _install_base_stubs(monkeypatch)
    monkeypatch.setattr(vector_db, 'index', None)
    transcript = AsyncMock(return_value=['t1'])
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', transcript)

    result = asyncio.run(conv.search_conversations_endpoint(SearchRequest(query='budget'), uid='u1'))
    assert [item['id'] for item in result['items']] == ['c1']
    transcript.assert_not_awaited()


@pytest.mark.parametrize('page,query', [(2, 'budget'), (1, '')])
def test_semantic_branch_skipped_for_later_pages_and_empty_query(monkeypatch, page, query):
    _install_base_stubs(monkeypatch, page=page)
    monkeypatch.setattr(vector_db, 'index', object())
    transcript = AsyncMock(return_value=[])
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', transcript)

    result = asyncio.run(
        conv.search_conversations_endpoint(SearchRequest(query=query, page=page, start_date='2026-01-01'), uid='u1')
    )
    assert result['current_page'] == page
    transcript.assert_not_awaited()


def test_speaker_browse_returns_truncated_page_after_read_deadline(monkeypatch):
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 0.02)
    response = SimpleNamespace(headers={})

    monkeypatch.setattr(conv, 'list_read_budget_for_request', lambda *_args, **_kwargs: budget)

    async def browse_page(_search_request, _uid, _start, _end, _request, response, *, budget):
        await asyncio.sleep(0.05)
        budget.mark_exhausted('deadline')
        conv.finish_list_budget(response, budget)
        return {'items': [], 'total_pages': 1, 'current_page': 1, 'per_page': 10}

    monkeypatch.setattr(conv, '_browse_speaker_conversations', browse_page)

    result = asyncio.run(
        conv.search_conversations_endpoint(SearchRequest(query='', speaker_id='user'), uid='u1', response=response)
    )

    assert result['items'] == []
    assert response.headers[conv.OMI_LIST_TRUNCATED_HEADER] == conv.OMI_LIST_TRUNCATED_VALUE


def test_speaker_lookup_uses_shared_search_read_budget(monkeypatch):
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 5)
    captured = {}

    def get_person(_uid, _person_id, **kwargs):
        captured.update(kwargs)
        return {'id': 'person-1'}

    async def run_blocking(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(conv, 'run_blocking', run_blocking)
    monkeypatch.setattr(conv.users_db, 'get_person', get_person)
    monkeypatch.setattr(
        conv,
        '_browse_speaker_conversations',
        AsyncMock(return_value={'items': [], 'total_pages': 1, 'current_page': 1, 'per_page': 10}),
    )

    asyncio.run(
        conv._search_conversation_page(
            SearchRequest(query='', speaker_id='person-1'), 'u1', None, None, request_budget=budget
        )
    )

    assert captured['budget'] is budget


@pytest.mark.parametrize('is_locked', [False, True])
def test_exact_public_search_applies_lock_gate_and_projection_with_budget(monkeypatch, is_locked):
    conversation_id = 'e8c05000-52f0-4a95-951c-ccd715523429'
    row = {
        'id': conversation_id,
        'is_locked': is_locked,
        'structured': {'title': 'Private title'},
        'transcript_segments': [{'text': 'Private transcript'}],
    }
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 5)
    hydrated = {}
    healed = MagicMock()
    projected = []
    redacted = []

    def get_by_id(_uid, _ids, **kwargs):
        hydrated.update(kwargs)
        return [row]

    def project(conversation):
        projected.append(conversation)
        return conversation

    def redact(conversations):
        redacted.append(list(conversations))
        return conversations

    monkeypatch.setattr(conv, 'parse_exact_conversation_reference', lambda _query: conversation_id)
    monkeypatch.setattr(conv.conversations_db, 'get_conversations_by_id_without_photos', get_by_id)
    monkeypatch.setattr(conv, '_heal_locked_conversations_if_eligible', healed)
    monkeypatch.setattr(conv.transcribing_hold, 'project', project)
    monkeypatch.setattr(conv, 'redact_conversations_for_list', redact)

    result = asyncio.run(
        conv._search_conversation_page(SearchRequest(query=conversation_id), 'u1', None, None, request_budget=budget)
    )

    assert hydrated['read_budget'] is budget
    healed.assert_called_once_with('u1', [row])
    assert result['items'] == ([] if is_locked else [row])
    assert projected == ([] if is_locked else [row])
    assert redacted == ([[]] if is_locked else [[row]])


def test_exact_candidate_search_keeps_locked_row_raw_without_access_writes(monkeypatch):
    conversation_id = 'e8c05000-52f0-4a95-951c-ccd715523429'
    row = {
        'id': conversation_id,
        'is_locked': True,
        'structured': {'title': 'Private title'},
        'transcript_segments': [{'text': 'Private transcript'}],
    }
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 5)
    healed = MagicMock()
    projected = MagicMock(side_effect=lambda conversation: conversation)
    redacted = MagicMock()
    monkeypatch.setattr(conv, 'parse_exact_conversation_reference', lambda _query: conversation_id)
    monkeypatch.setattr(conv.conversations_db, 'get_conversations_by_id_without_photos', lambda *_a, **_kw: [row])
    monkeypatch.setattr(conv, '_heal_locked_conversations_if_eligible', healed)
    monkeypatch.setattr(conv.transcribing_hold, 'project', projected)
    monkeypatch.setattr(conv, 'redact_conversations_for_list', redacted)

    result = asyncio.run(
        conv.search_task_conversation_candidates(SearchRequest(query=conversation_id), 'u1', budget=budget)
    )

    assert result['items'] == [row]
    healed.assert_not_called()
    projected.assert_not_called()
    redacted.assert_not_called()


@pytest.mark.parametrize('per_page,expected_cap', [(100, 200), (250, 250)])
def test_page_one_candidate_cap_bounds_hydration_ids(monkeypatch, per_page, expected_cap):
    captured = {}

    async def fake_transcript(*_args, **kwargs):
        captured['helper_limit'] = kwargs['limit']
        return [f't{i}' for i in range(expected_cap + 50)]

    _install_base_stubs(monkeypatch, per_page=per_page)
    monkeypatch.setattr(vector_db, 'index', object())
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', fake_transcript)

    def capture_hydration(uid, conversation_ids, include_discarded=False, **kwargs):
        captured['hydrated_ids'] = list(conversation_ids)
        return [_conv(i) for i in conversation_ids]

    monkeypatch.setattr(conv.conversations_db, 'get_conversations_by_id_without_photos', capture_hydration)

    asyncio.run(conv.search_conversations_endpoint(SearchRequest(query='q', per_page=per_page), uid='u1'))
    assert captured['helper_limit'] == expected_cap
    assert len(captured['hydrated_ids']) == expected_cap


def test_snippets_only_attached_to_returned_page_rows(monkeypatch):
    captured = {}

    def attach(convs, _query):
        captured['ids'] = [c['id'] for c in convs]
        return convs

    _install_base_stubs(monkeypatch, ids=('c1',), per_page=1)
    monkeypatch.setattr(vector_db, 'index', object())
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', AsyncMock(return_value=['t1', 't2', 't3']))
    monkeypatch.setattr(conv, 'attach_match_snippets_to_conversations', attach)

    result = asyncio.run(conv.search_conversations_endpoint(SearchRequest(query='q', per_page=1), uid='u1'))
    # The page's Typesense hit stays behind the spoken-word hit; over-fetched t2/t3 are not returned.
    assert [item['id'] for item in result['items']] == ['t1', 'c1']
    assert captured['ids'] == ['t1', 'c1']


@pytest.mark.parametrize(
    'transcript_ids',
    [
        ['t1'],  # one spoken-word hit pushes the page's last Typesense hit past per_page
        ['t1', 't2', 't3', 't4', 't5', 't6'],  # spoken-word hits alone fill the page-1 candidate cap
    ],
)
def test_typesense_hits_displaced_by_spoken_word_hits_stay_on_page_one(monkeypatch, transcript_ids):
    typesense_pages = {1: ['s1', 's2', 's3'], 2: ['s4']}

    def typesense_page(**kwargs):
        return _typesense_result(typesense_pages[kwargs['page']], kwargs['page'], kwargs['per_page'])

    _install_base_stubs(monkeypatch, per_page=3)
    monkeypatch.setattr(conv, 'search_conversations', typesense_page)
    monkeypatch.setattr(vector_db, 'index', object())
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', AsyncMock(return_value=transcript_ids))

    pages = []
    for page in (1, 2):
        request = SearchRequest(query='budget', page=page, per_page=3)
        result = asyncio.run(conv.search_conversations_endpoint(request, uid='u1'))
        pages.append([item['id'] for item in result['items']])

    # Page 2 starts at the next Typesense page, so a hit cut from page 1 would never be listed.
    assert [cid for ids in pages for cid in ids if cid.startswith('s')] == ['s1', 's2', 's3', 's4']
    assert pages[0][0] == 't1'


def test_transcript_helper_embeds_once_and_passes_timeout(monkeypatch):
    captured: dict[str, Any] = {}

    async def embed(query):
        captured['query'] = query
        return [0.1, 0.2]

    def chunks(uid, query, limit=None, starts_at=None, ends_at=None, query_vector=None, timeout_seconds=None):
        captured['vector'] = query_vector
        captured['timeout'] = timeout_seconds
        return [{'conversation_id': 'tr1'}]

    ids = asyncio.run(
        search_transcript_conversation_ids('u1', 'budget', limit=5, search_transcript_chunks=chunks, embed_query=embed)
    )
    assert ids == ['tr1']
    assert captured['query'] == 'budget'
    assert captured['vector'] == [0.1, 0.2]
    assert captured['timeout'] == 5.0


def test_transcript_helper_fails_open_on_embed_timeout(monkeypatch):
    monkeypatch.setattr(mcp_transcript_search, 'TRANSCRIPT_EMBED_TIMEOUT_SECONDS', 0.05)

    async def hung(_query):
        await asyncio.sleep(3600)
        return []

    ids = asyncio.run(
        search_transcript_conversation_ids(
            'u1', 'budget', limit=5, search_transcript_chunks=lambda *a, **k: [], embed_query=hung
        )
    )
    assert ids == []


def test_transcript_helper_fails_open_on_chunk_search_error():
    def boom(*_a, **_k):
        raise RuntimeError('pinecone down')

    async def embed(_q):
        return [0.0]

    ids = asyncio.run(
        search_transcript_conversation_ids('u1', 'budget', limit=5, search_transcript_chunks=boom, embed_query=embed)
    )
    assert ids == []


def test_typesense_unavailable_returns_503(monkeypatch):
    def unavailable(**_kwargs):
        raise ConversationSearchUnavailableError('Typesense search temporarily unavailable')

    _install_base_stubs(monkeypatch)
    monkeypatch.setattr(conv, 'search_conversations', unavailable)
    monkeypatch.setattr(vector_db, 'index', None)

    async def inline_run_blocking(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(conv, 'run_blocking', inline_run_blocking)

    app = FastAPI()
    app.include_router(conv.router)
    app.dependency_overrides[conv.auth.get_current_user_uid] = lambda: 'u1'
    resp = TestClient(app, raise_server_exceptions=False).post('/v1/conversations/search', json={'query': 'budget'})
    assert resp.status_code == 503


def test_injected_typesense_timeout_keeps_503_contract_and_emits_attribution(monkeypatch, caplog):
    from utils.conversations import search as conversation_search

    monkeypatch.setenv('TYPESENSE_API_KEY', 'test-key')
    monkeypatch.setenv('TYPESENSE_HOST', 'localhost')
    monkeypatch.setenv('TYPESENSE_HOST_PORT', '8108')
    monkeypatch.setattr(conv.auth, '_enforce_rate_limit', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(vector_db, 'index', None)

    fake_client = MagicMock()

    def timeout_after_one_read(*_args, **_kwargs):
        time.sleep(5.05)
        raise TimeoutError('injected read timeout')

    fake_client.collections['conversations'].documents.search.side_effect = timeout_after_one_read
    constructor = MagicMock(return_value=fake_client)
    monkeypatch.setattr(conversation_search.typesense, 'Client', constructor, raising=False)

    app = FastAPI()
    app.include_router(conv.router)
    app.dependency_overrides[conv.auth.get_current_user_uid] = lambda: 'u1'
    started = time.monotonic()
    response = TestClient(app, raise_server_exceptions=False).post('/v1/conversations/search', json={'query': 'budget'})
    elapsed = time.monotonic() - started

    assert response.status_code == 503
    assert response.json() == {'detail': 'Search temporarily unavailable'}
    assert elapsed <= 6
    client_config = constructor.call_args.args[0]
    assert client_config['connection_timeout_seconds'] <= 5
    assert client_config['num_retries'] == 0
    assert client_config['retry_interval_seconds'] == 0

    records = [record for record in caplog.records if getattr(record, 'event', None) == 'conversation_search_503']
    assert len(records) == 1
    record = records[0]
    assert record.route == '/v1/conversations/search'
    assert record.http_status == 503
    assert record.raise_site == 'conversation_search_typesense_unavailable'
    assert record.body_bytes == len(response.content)
    assert record.elapsed_ms <= 6000
    assert not hasattr(record, 'uid')
    assert not hasattr(record, 'query')


def test_search_transcript_chunks_passes_pinecone_request_timeout(monkeypatch):
    captured: dict[str, Any] = {}

    class FakeIndex:
        def query(self, **kwargs):
            captured.update(kwargs)
            return {
                'matches': [{'metadata': {'conversation_id': 'c9', 'created_at': 1, 'chunk_index': 0}, 'score': 0.5}]
            }

    def forbidden_embed(_query):
        raise AssertionError('embed_query must not run when query_vector is supplied')

    monkeypatch.setattr(vector_db, 'index', FakeIndex())
    monkeypatch.setattr(vector_db, 'owner_index', lambda raw, uid, **kwargs: raw)
    monkeypatch.setattr(vector_db, 'embeddings', SimpleNamespace(embed_query=forbidden_embed))

    rows = vector_db.search_transcript_chunks('u1', 'budget', limit=10, query_vector=[0.1, 0.2], timeout_seconds=5.0)
    assert captured['_request_timeout'] == 5.0
    assert captured['vector'] == [0.1, 0.2]
    assert rows == [{'conversation_id': 'c9', 'created_at': 1, 'chunk_index': 0, 'score': 0.5}]


@pytest.mark.parametrize('exact', [False, True])
def test_search_checks_current_visibility_for_index_and_link(monkeypatch, exact):
    hidden = 'e8c05000-52f0-4a95-951c-ccd715523429'
    ids = [hidden, 'current']
    client = StrictFirestore(
        {
            **{
                ('users', 'u1', 'conversations', cid): dict(
                    _conv(cid), status='completed', deleted=False, has_photos=False
                )
                for cid in ids
            },
            ('users', 'u1', 'deleted_conversations', hidden): {'conversation_id': hidden},
            ('users', 'other', 'deleted_conversations', 'current'): {'conversation_id': 'current'},
        }
    )
    get_all = client.get_all
    monkeypatch.setattr(client, 'get_all', lambda refs, **kwargs: get_all(refs))
    monkeypatch.setattr(conv.conversations_db, 'db', client)
    monkeypatch.setattr(conv, 'search_conversations', lambda **kwargs: _typesense_result(ids))
    monkeypatch.setattr(conv, 'search_transcript_conversation_ids', AsyncMock(return_value=[hidden]))
    monkeypatch.setattr(conv, 'attach_match_snippets_to_conversations', lambda rows, query: rows)
    query = f'https://h.omi.me/conversations/{hidden}' if exact else 'review'
    result = asyncio.run(conv.search_conversations_endpoint(SearchRequest(query=query), uid='u1'))
    assert [item['id'] for item in result['items']] == ([] if exact else ['current'])
    assert [item['id'] for item in conv.conversations_db.get_conversations_by_id('u1', ids)] == ['current']
