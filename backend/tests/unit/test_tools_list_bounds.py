"""Bounds and rate limits on the /v1/tools read and search routes."""

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import tools
from tests.unit.fixtures.counting_rate_limiter import install_counting_limiter
from utils.retrieval.tool_services import conversations as conversations_service


@pytest.fixture
def client(monkeypatch):
    install_counting_limiter(monkeypatch)
    app = FastAPI()
    app.include_router(tools.router)
    app.dependency_overrides[tools.get_current_user_uid] = lambda: 'uid1'
    return TestClient(app)


@pytest.mark.parametrize(
    'url,reader',
    [
        ('/v1/tools/conversations?limit=999999&offset=999', 'get_conversations_text'),
        ('/v1/tools/memories?limit=999999&offset=999', 'get_memories_text'),
    ],
)
def test_oversized_page_is_clamped_for_released_desktop_clients(client, monkeypatch, url, reader):
    read = Mock(return_value='ok')
    monkeypatch.setattr(tools, reader, read)

    response = client.get(url)

    assert response.status_code == 200
    assert read.call_args.kwargs['limit'] == 100
    assert read.call_args.kwargs['offset'] == 500


@pytest.mark.parametrize(
    'url,reader',
    [('/v1/tools/conversations', 'get_conversations_text'), ('/v1/tools/memories', 'get_memories_text')],
)
def test_sixty_first_list_call_is_refused_without_a_read(client, monkeypatch, url, reader):
    read = Mock(return_value='nothing')
    monkeypatch.setattr(tools, reader, read)

    statuses = [client.get(url).status_code for _ in range(61)]

    assert statuses == [200] * 60 + [429]
    assert read.call_count == 60


@pytest.mark.parametrize('bad_offset', [-1, 501])
def test_out_of_range_offset_returns_an_error_before_the_database_read(monkeypatch, bad_offset):
    read = Mock()
    monkeypatch.setattr(conversations_service.conversations_db, 'get_conversations', read)

    result = conversations_service.get_conversations_text('uid1', offset=bad_offset)

    assert result.startswith('Error:')
    read.assert_not_called()


@pytest.mark.parametrize(
    'url,target',
    [
        ('/v1/tools/conversations/search', 'search_conversations_text'),
        ('/v1/tools/memories/search', 'search_memories_text'),
        ('/v1/tools/conversations/search-chunks', 'vector_db.search_transcript_chunks'),
    ],
)
def test_search_query_is_bounded_before_any_embedding(client, monkeypatch, url, target):
    search = Mock(return_value=[] if target.startswith('vector_db') else 'nothing')
    if target.startswith('vector_db'):
        monkeypatch.setattr(tools.vector_db, 'search_transcript_chunks', search)
        monkeypatch.setattr(tools, 'pinecone_enabled', lambda: True)
        monkeypatch.setattr(tools, 'hydrate_chunk_texts', lambda uid, rows, clock: rows)
        monkeypatch.setattr(tools, 'clock_for_uid', Mock())
    else:
        monkeypatch.setattr(tools, target, search)

    assert client.post(url, json={'query': 'q' * 2001}).status_code == 422
    search.assert_not_called()
    assert client.post(url, json={'query': 'q' * 2000}).status_code == 200
    search.assert_called_once()
