"""An index that hangs or refuses costs one search one attempt, not the SDK's four attempts and sleeps."""

import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest

import utils.conversations.search as search
from utils.memory import atom_keyword_index
from utils.other.list_budget import ListReadBudget


@pytest.fixture(params=['hangs', 'answers_503', 'refuses'])
def broken_index(request, monkeypatch):
    calls = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            calls.append(self.path)
            if request.param == 'hangs':
                release.wait(10)
            self.send_response(503)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'{}')

        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    server = None
    if request.param == 'refuses':
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
    else:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.daemon_threads = True
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv('TYPESENSE_HOST', '127.0.0.1')
    monkeypatch.setenv('TYPESENSE_HOST_PORT', str(port))
    monkeypatch.setenv('TYPESENSE_PROTOCOL', 'http')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'synthetic-key')
    monkeypatch.setattr(search, '_typesense_client', None)
    # The default allowance scaled down from 5.75 seconds.
    monkeypatch.setattr(search, 'CONVERSATION_SEARCH_READ_BUDGET_SECONDS', 0.4, raising=False)
    monkeypatch.setattr(atom_keyword_index, 'user_allows_atom_keyword_index', lambda *a, **k: True)
    yield SimpleNamespace(calls=calls, kind=request.param)
    release.set()
    if server is not None:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('ranked', ['false', 'true'])
@pytest.mark.parametrize(
    'read',
    [
        lambda: search.keyword_search_conversation_ids('owner', 'budget'),
        lambda: atom_keyword_index.keyword_search_memory_ids('owner', 'budget'),
        lambda: atom_keyword_index.keyword_search_ledger_memory_ids('owner', 'budget'),
    ],
    ids=['conversations', 'memories', 'ledger'],
)
def test_search_without_a_budget_makes_one_attempt(monkeypatch, broken_index, read, ranked):
    monkeypatch.setenv('OMI_LEXICAL_RECALL_ENABLED', ranked)
    started = time.monotonic()
    assert read() == []
    # The shared client would sleep for four seconds here even when the connection is refused.
    assert time.monotonic() - started < 2
    assert len(broken_index.calls) == (0 if broken_index.kind == 'refuses' else 1)


def test_callers_budget_wins_and_records_the_missing_source(broken_index, monkeypatch):
    monkeypatch.setenv('OMI_LEXICAL_RECALL_ENABLED', 'false')
    monkeypatch.setattr(search, 'CONVERSATION_SEARCH_READ_BUDGET_SECONDS', 30)
    budget = ListReadBudget.for_request(None, route='', seconds=0.4)
    started = time.monotonic()
    assert atom_keyword_index.keyword_search_memory_ids('owner', 'budget', read_budget=budget) == []
    with pytest.raises(search.ConversationSearchUnavailableError):
        search.keyword_search_conversation_ids('owner', 'budget', raise_on_error=True, read_budget=budget)
    assert time.monotonic() - started < 2
    assert budget.truncated
