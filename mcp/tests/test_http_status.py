"""REST helpers must not return unsuccessful HTTP responses as tool results."""

import asyncio
import json
import logging
from types import SimpleNamespace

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


ROW = {"id": "a"}
CUT = {"x-omi-list-truncated": "true"}


def _serve(monkeypatch, *pages, waits=None):
    """Answer list requests with these ``(rows, headers)`` in turn; return the params of each."""
    asked = []

    def get(_url, params, timeout=None, **_kwargs):
        rows, headers = pages[len(asked)]
        asked.append(dict(params))
        if waits is not None:
            waits.append(timeout)
        if isinstance(rows, Exception):
            raise rows
        response = requests.Response()
        response.status_code = 503 if rows is None else 200
        response._content = json.dumps(rows).encode()
        response.headers.update(headers)
        return response

    monkeypatch.setattr(server.requests, "get", get)
    return asked


def _call(tool):
    arguments = {"api_key": "synthetic-key", "limit": 3, "offset": 7}
    return [content.text for content in asyncio.run(server._execute_tool(tool, arguments, LOGGER))]


@pytest.mark.parametrize("tool", ["get_memories", "get_conversations"])
class TestAPageTheServerCutShort:
    def test_a_finished_page_is_the_answer(self, monkeypatch, tool):
        asked = _serve(monkeypatch, ([ROW], {"X-Next-Cursor": "more"}))
        assert [json.loads(text) for text in _call(tool)] == [[ROW]]
        assert len(asked) == 1

    def test_is_continued_from_the_servers_position(self, monkeypatch, tool):
        asked = _serve(monkeypatch, ([ROW], {**CUT, "X-Next-Cursor": "c1"}), ([{"id": "b"}], {}))
        assert [json.loads(text) for text in _call(tool)] == [[ROW, {"id": "b"}]]
        position = [(params.get("cursor"), params["offset"], params["limit"]) for params in asked]
        assert position == [(None, 7, 3), ("c1", 0, 2)]

    @pytest.mark.parametrize(
        "pages",
        [
            [([ROW], CUT)],  # no position to continue from
            [([ROW], {**CUT, "X-Next-Cursor": "c1"}), ([], {**CUT, "X-Next-Cursor": "c1"})],
            [([ROW], {**CUT, "X-Next-Cursor": "c1"}), (None, {})],
        ],
    )
    def test_is_called_incomplete_when_it_cannot_be_finished(self, monkeypatch, tool, pages):
        asked = _serve(monkeypatch, *pages)
        rows, notice = _call(tool)
        assert json.loads(rows) == [ROW]
        assert notice.startswith("Incomplete: only the first 1 results")
        assert len(asked) == len(pages)

    def test_without_a_row_is_an_error_not_an_empty_answer(self, monkeypatch, tool):
        _serve(monkeypatch, ([], {**CUT, "X-Next-Cursor": "c1"}))
        with pytest.raises(requests.RequestException, match="could not finish"):
            _call(tool)

    def test_reads_have_a_limit(self, monkeypatch, tool):
        asked = _serve(monkeypatch, *[([ROW], {**CUT, "X-Next-Cursor": "c"})] * 9)
        monkeypatch.setattr(server, "_MAX_LIST_READS", 2)
        assert len(_call(tool)) == 2
        assert len(asked) == 2

    @pytest.mark.parametrize(
        "failure,reason",
        [
            (requests.ReadTimeout("url?value=private-memory"), "did not answer in time"),
            (requests.ConnectionError("url?value=private-memory"), "Could not reach"),
        ],
    )
    def test_keeps_what_was_read_when_a_later_page_never_arrives(self, monkeypatch, tool, failure, reason):
        asked = _serve(monkeypatch, ([ROW], {**CUT, "X-Next-Cursor": "c1"}), (failure, {}))
        rows, notice = _call(tool)
        assert json.loads(rows) == [ROW]
        assert notice.startswith("Incomplete: only the first 1 results") and reason in notice
        assert "private-memory" not in notice
        assert len(asked) == 2

    def test_all_reads_share_one_deadline(self, monkeypatch, tool):
        clock = iter([0, 0, 30, 44.5])
        monkeypatch.setattr(server, "time", SimpleNamespace(monotonic=lambda: next(clock)))
        waits = []
        asked = _serve(monkeypatch, *[([ROW], {**CUT, "X-Next-Cursor": "c"})] * 9, waits=waits)
        assert len(_call(tool)) == 2
        assert len(asked) == 2
        assert waits == [(10, 45), (10, 15)]


@pytest.mark.parametrize("method,operation", OPERATIONS)
def test_every_request_ends_and_its_error_hides_the_url(monkeypatch, method, operation):
    waits = []

    def hang(*_args, timeout=None, **_kwargs):
        waits.append(timeout)
        raise requests.ReadTimeout("https://example.invalid/fixture?value=private-memory")

    monkeypatch.setattr(server.requests, method, hang)
    with pytest.raises(requests.Timeout) as caught:
        operation()
    (connect, read), = waits
    assert connect <= 10 and 44 < read <= 45
    assert "private-memory" not in str(caught.value)
    assert ("may have been saved" in str(caught.value)) == (method != "get")
