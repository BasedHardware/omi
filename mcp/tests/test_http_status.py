"""REST helpers must not return unsuccessful HTTP responses as tool results."""

import logging

import pytest
import requests

from mcp_server_omi import server


LOGGER = logging.getLogger(__name__)
OPERATIONS = [
    ("get", lambda: server.get_memories(LOGGER, "synthetic-key")),
    ("post", lambda: server.create_memory("synthetic-key", "fixture", server.MemoryCategory.core)),
    ("delete", lambda: server.delete_memory("synthetic-key", "fixture-id")),
    ("patch", lambda: server.edit_memory("synthetic-key", "fixture-id", "fixture")),
    ("get", lambda: server.get_conversations(LOGGER, "synthetic-key")),
    ("get", lambda: server.get_conversation_by_id("synthetic-key", "fixture-id")),
    ("get", lambda: server.search_memories(LOGGER, "synthetic-key", "fixture")),
    ("get", lambda: server.search_conversations(LOGGER, "synthetic-key", "fixture")),
]


@pytest.mark.parametrize("method,operation", OPERATIONS)
@pytest.mark.parametrize("status", [401, 429, 503])
def test_http_errors_propagate(monkeypatch, method, operation, status):
    response = requests.Response()
    response.status_code = status
    response.url = "https://example.invalid/fixture?value=private-memory"
    response._content = b'{"detail":"request failed"}'
    monkeypatch.setattr(server.requests, method, lambda *args, **kwargs: response)
    with pytest.raises(requests.HTTPError) as caught:
        operation()
    assert caught.value.response is response
    assert str(caught.value) == f"Omi API request failed (HTTP {status})"


@pytest.mark.parametrize("method,operation", OPERATIONS)
def test_successful_json_is_preserved(monkeypatch, method, operation):
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"id":"fixture-id"}'
    monkeypatch.setattr(server.requests, method, lambda *args, **kwargs: response)
    assert operation() == {"id": "fixture-id"}


@pytest.mark.parametrize("truncated", [True, False])
def test_an_unfinished_read_is_not_an_empty_answer(monkeypatch, truncated):
    response = requests.Response()
    response.status_code = 200
    response._content = b"[]"
    if truncated:
        response.headers["x-omi-list-truncated"] = "true"
    monkeypatch.setattr(server.requests, "get", lambda *args, **kwargs: response)
    if truncated:
        with pytest.raises(requests.HTTPError, match="could not finish"):
            server.get_conversations(LOGGER, "synthetic-key")
    else:
        assert server.get_conversations(LOGGER, "synthetic-key") == []
