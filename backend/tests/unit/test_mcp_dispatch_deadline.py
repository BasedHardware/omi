"""Hosted MCP tool reads count time queued behind the DB executor."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import action_items as action_items_db
from tests.unit.fixtures.work_contracts import RequestClock
from utils.executors import db_executor
from utils.mcp_server import transport
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items as action_item_handlers
from utils.mcp_server.handlers import transcripts
from utils.memory_search_coverage import track_search_coverage
from utils.retrieval import action_item_lexical_search as lexical


def _dispatch(monkeypatch, clock, tool):
    """Run ``tool`` as the body of a real ``tools/call`` dispatch, queue hop included."""
    monkeypatch.setattr(transport, 'time', SimpleNamespace(monotonic=clock.monotonic))
    monkeypatch.setattr(transport, '_write_rate_policy', lambda *args: None)
    monkeypatch.setattr(transport, 'handle_mcp_message', lambda *args: tool())
    result = asyncio.run(transport.dispatch_message(None, {'method': 'tools/call'}, None))
    assert clock.dispatches == [100.0]
    return result


# A queued call keeps its stage budget until less than that is left of the 24s request allowance.
@pytest.mark.parametrize('queued, remaining', [(0, 4), (22, 2), (25, 0)], ids=['prompt', 'late', 'expired'])
def test_transcript_search_charges_queue_delay(monkeypatch, queued, remaining):
    clock = RequestClock(monkeypatch, db_executor, queued)
    timeouts = []

    def read_page(uid, query, *, budget, **kwargs):
        timeouts.append(budget.rpc_timeout())
        return SimpleNamespace(rows=[], exhausted=True, unreadable=0)

    monkeypatch.setattr(transcripts, 'read_transcript_search_page', read_page)
    monkeypatch.setattr(transcripts, 'local_date_window', lambda *args: (None, None, None))
    monkeypatch.setattr(transcripts.history_gate, 'HistoryGate', lambda uid: SimpleNamespace(cutoff=lambda: None))
    monkeypatch.setattr(transcripts, 'localize_timestamps', lambda result, zone: result)

    def search():
        return transcripts.search_transcripts('synthetic-owner', {'query': 'tea'})

    if remaining:
        assert _dispatch(monkeypatch, clock, search)['complete'] is True
        assert timeouts == [remaining]
    else:
        with pytest.raises(ToolExecutionError) as error:
            _dispatch(monkeypatch, clock, search)
        assert error.value.http_status == 503
        assert timeouts == []


@pytest.mark.parametrize('queued, remaining', [(0, 3), (23, 1), (25, -1)], ids=['prompt', 'late', 'expired'])
def test_action_item_lexical_search_charges_queue_delay(monkeypatch, queued, remaining):
    clock = RequestClock(monkeypatch, db_executor, queued)
    db = MagicMock()
    monkeypatch.setattr(action_items_db, 'db', db)
    budgets = []
    real_get = action_items_db.get_action_items

    def get(uid, **kwargs):
        budgets.append(kwargs['budget'].remaining_seconds)
        return real_get(uid, **kwargs)

    monkeypatch.setattr(action_items_db, 'get_action_items', get)

    def search():
        with track_search_coverage() as coverage:
            ids = lexical.lexical_search_action_item_ids('synthetic-owner', 'tea', limit=5)
        return ids, coverage.complete

    ids, complete = _dispatch(monkeypatch, clock, search)

    assert ids == []
    assert budgets[0] == remaining
    assert complete is (remaining > 0)
    if remaining < 0:
        assert not [call for call in db.mock_calls if call[0].endswith('.stream')]


def test_handler_clock_cannot_outlive_the_dispatch(monkeypatch):
    """``get_action_items`` starts its own clock; a call queued past the allowance still answers 503."""
    real_monotonic = transport.time.monotonic
    monkeypatch.setattr(transport, 'time', SimpleNamespace(monotonic=lambda: real_monotonic() - 30))
    monkeypatch.setattr(transport, '_write_rate_policy', lambda *args: None)

    def read(uid, **kwargs):
        kwargs['budget'].check()
        raise AssertionError('an expired budget must not read')

    monkeypatch.setattr(action_items_db, 'get_action_items', read)
    monkeypatch.setattr(
        transport,
        'handle_mcp_message',
        lambda *args: action_item_handlers.get_action_items('synthetic-owner', {}),
    )

    with pytest.raises(ToolExecutionError) as error:
        asyncio.run(transport.dispatch_message(None, {'method': 'tools/call'}, None))
    assert error.value.http_status == 503
