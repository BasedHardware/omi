"""Task search over the real list reader: how far back it looks, what it reads, when it says so."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY

from database import action_items as items
from tests.unit.test_dev_action_items_read_cost import Query
from models.agent_tools import Search
from utils import mcp_action_items
from utils.agent_capabilities import search as agent_search
from utils.mcp_server.handlers import action_items as handler
from utils.memory_search_coverage import track_search_coverage
from utils.retrieval import action_item_lexical_search as lexical

NOW = datetime.now(timezone.utc)
UID = 'synthetic-task-owner'


def _task(index, **changes):
    return {
        'id': f't{index:05}',
        'description': f'Routine chore {index}',
        'completed': False,
        'created_at': NOW - timedelta(minutes=index + 1),
    } | changes


@pytest.fixture
def account(monkeypatch):
    state = SimpleNamespace(rows=[], ledger=[])
    monkeypatch.setattr(
        items,
        'db',
        SimpleNamespace(
            collection=lambda _: SimpleNamespace(
                document=lambda _: SimpleNamespace(collection=lambda _: Query(state.rows, state.ledger))
            )
        ),
    )
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')
    monkeypatch.setattr(handler, 'visible_action_items', lambda uid, rows, **_k: rows)
    monkeypatch.setattr(
        mcp_action_items.action_items_db,
        'get_action_items_by_ids',
        lambda uid, ids: [dict(row) for row in state.rows if row['id'] in ids],
    )
    return state


def _search(query, limit=10):
    with track_search_coverage() as coverage:
        ids = lexical.lexical_search_action_item_ids(UID, query, limit=limit)
    return ids, coverage.complete


def _reads(state):
    return sum(amount for _kind, amount in state.ledger)


def test_an_open_task_older_than_the_newest_100_is_found(account):
    account.rows = [_task(i) for i in range(600)] + [_task(600, description='Renew the canoe permit')]

    ids, complete = _search('canoe permit')

    assert ids == ['t00600'] and complete
    # 601 open rows, one empty finished query, two one-unit counts and at most one probe row.
    assert _reads(account) <= 610


def test_a_crowded_open_list_is_read_no_further_than_the_newest_page(account):
    """A task list ranks the whole open set first. A search must not: it says that it read the newest rows."""
    account.rows = [_task(i) for i in range(2500)]
    account.rows[1500] |= {'due_at': NOW, 'description': 'Renew the canoe permit'}

    assert _search('canoe permit') == ([], False)
    assert _reads(account) <= lexical.OPEN_SCAN_LIMIT + 50


def test_more_open_tasks_than_the_scan_reads_is_reported(account):
    account.rows = [_task(i) for i in range(1100)] + [_task(1100, description='Renew the canoe permit')]

    ids, complete = _search('canoe permit')
    result = handler.search_action_items(UID, {'query': 'canoe permit'})

    assert ids == [] and complete is False
    assert result == {'action_items': [], 'message': lexical.CUT_SHORT_MESSAGE}


def test_deleted_rows_that_use_up_the_scan_are_reported(account):
    account.rows = [_task(i, deleted=i % 2 == 0) for i in range(2500)]

    assert _search('canoe permit') == ([], False)


def test_a_full_look_says_nothing_extra(account):
    account.rows = [_task(i) for i in range(5)]

    result = handler.search_action_items(UID, {'query': 'routine chore 3'})
    assert result['action_items'] and 'message' not in result


def test_no_match_says_that_tasks_older_than_a_year_were_not_searched(account):
    account.rows = [_task(0), _task(1, description='Renew the canoe permit', created_at=NOW - timedelta(days=400))]

    assert handler.search_action_items(UID, {'query': 'canoe permit'}) == {
        'action_items': [],
        'message': lexical.NONE_IN_LOOKBACK_MESSAGE,
    }


def test_an_older_finished_task_past_the_scan_is_reported(account):
    account.rows = [_task(i, completed=True) for i in range(60)] + [
        _task(60, completed=True, description='Renew the canoe permit')
    ]

    assert _search('canoe permit') == ([], False)


def test_a_few_open_tasks_do_not_pull_in_the_whole_finished_history(account):
    """An open bucket short of its limit used to be filled with finished rows; at 1,000 that is 1,000 reads."""
    account.rows = [_task(0, description='Renew the canoe permit')] + [_task(i, completed=True) for i in range(1, 2500)]

    ids, _complete = _search('canoe permit')

    assert ids == ['t00000']
    assert _reads(account) <= 100


def test_legacy_open_rows_are_found_and_the_second_pass_stays_bounded(account):
    account.rows = [_task(i, completed=True) for i in range(3000)]
    legacy = _task(1, description='Renew the canoe permit')
    del legacy['completed']
    account.rows[1] = legacy

    ids, complete = _search('canoe permit')

    assert ids == ['t00001']
    assert complete is False  # the second pass stopped at its bound before the oldest rows
    assert _reads(account) <= lexical.MAX_READS + 100


@pytest.mark.asyncio
async def test_the_agent_search_reports_a_cut_short_task_scan_as_incomplete(account, monkeypatch):
    account.rows = [_task(i) for i in range(1100)]

    result = await agent_search.OwnerSearch(UID).search(
        Search(query='canoe permit', collections=['action_items'], mode='semantic', limit=4)
    )

    assert result['results'] == [] and result['complete'] is False


def _counted(name, **labels):
    return REGISTRY.get_sample_value(name, {'route': 'action-item-search', **labels}) or 0.0


@pytest.mark.parametrize('stored, outcome', [(600, 'complete'), (1100, 'truncated')])
def test_the_documents_a_search_reads_are_counted_under_its_route(account, stored, outcome):
    account.rows = [_task(i) for i in range(stored)]
    documents = _counted('list_read_documents_total')
    requests = _counted('list_read_requests_total', outcome=outcome)

    _search('canoe permit')

    # The empty finished query is billed as one read and returns no document to count.
    assert _counted('list_read_documents_total') - documents == _reads(account) - 1 >= stored - 100
    assert _counted('list_read_requests_total', outcome=outcome) - requests == 1
