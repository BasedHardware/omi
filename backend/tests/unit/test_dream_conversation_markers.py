"""Dream reads and pages respect conversations with a delete record."""

from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
import pytest

from database import conversation_markers
from models.agent_tools import Search
from utils.agent_capabilities import reads, search
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted


@pytest.fixture
def records(monkeypatch):
    batches = []

    def check(uid, keys, **kwargs):
        batches.append(list(keys))
        return set(keys) & {'marked', 'alias'}

    def snapshot(uid, key, **kwargs):
        return {
            'id': {'other': 'alias', 'linked': 'marked'}.get(key, key),
            'status': 'completed',
            'structured': {'title': 'Synthetic'},
        }

    monkeypatch.setattr(conversation_markers, 'deleted_ids', check)
    monkeypatch.setattr(reads.conversations, 'get_conversation_raw_snapshot', snapshot)
    monkeypatch.setattr(reads.conversations, 'is_visible_conversation', lambda row: True)
    monkeypatch.setattr(reads.conversations, 'decode_transcript_segments_verified', lambda *a: pytest.fail('decoded'))
    return batches


@pytest.mark.parametrize('key', ['marked', 'other'])
def test_preview_and_full(records, key):
    assert reads.preview_record('owner', 'conversations/' + key) is None
    assert reads.read_record('owner', 'conversations/' + key) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('query', ['Synthetic', ''])
async def test_page(records, monkeypatch, query):
    ids = ['marked', 'ok', 'other', 'linked']
    monkeypatch.setattr(search, 'keyword_search_conversation_ids', lambda **kw: ids)
    monkeypatch.setattr(search.dream_history, 'history_page', lambda *a, **kw: ids)
    result = await search.OwnerSearch('owner').search(Search(query=query, collections=['conversations'], limit=4))
    assert [item['ref'] for item in result['results']] == ['conversations/ok']
    assert records == [ids, ['alias'], ['marked']]


@pytest.mark.asyncio
async def test_failed_check(records, monkeypatch):
    def unavailable(*args, **kwargs):
        raise conversation_markers.MarkerReadUnavailable()

    monkeypatch.setattr(conversation_markers, 'deleted_ids', unavailable)
    monkeypatch.setattr(search, 'keyword_search_conversation_ids', lambda **kw: ['ok'])
    with pytest.raises(conversation_markers.MarkerReadUnavailable):
        reads.preview_record('owner', 'conversations/ok')
    with pytest.raises(conversation_markers.MarkerReadUnavailable):
        reads.read_record('owner', 'conversations/ok')
    result = await search.OwnerSearch('owner').search(Search(query='Synthetic', collections=['conversations']))
    assert not result['results'] and not result['complete']


@pytest.mark.asyncio
@pytest.mark.parametrize('malformed', ['a/b', '', 'ok#part/b'])
async def test_a_malformed_id_is_dropped_from_its_page(records, monkeypatch, malformed):
    monkeypatch.setattr(search, 'keyword_search_conversation_ids', lambda **kw: [malformed, 'fine', malformed])
    result = await search.OwnerSearch('owner').search(Search(query='Synthetic', collections=['conversations'], limit=3))
    assert [item['ref'] for item in result['results']] == ['conversations/fine']
    assert records == [['fine']]
    assert result['cursors'] == {'conversations': 'lexical:2'}


@pytest.mark.asyncio
async def test_a_malformed_id_is_not_left_for_later(records, monkeypatch):
    monkeypatch.setattr(search, 'keyword_search_conversation_ids', lambda **kw: ['ok', 'a/b'])
    result = await search.OwnerSearch('owner').search(Search(query='Synthetic', collections=['conversations'], limit=1))
    assert [item['ref'] for item in result['results']] == ['conversations/ok']
    assert result['skipped_refs'] == [] and not result['truncated']
    assert result['cursors'] == {'conversations': 'lexical:2'}


@pytest.mark.parametrize('cause', [ListReadBudgetExhausted('documents'), DeadlineExceeded('slow'), TimeoutError()])
def test_a_spent_budget_ends_a_list_early(records, monkeypatch, cause):
    def spent(*args, **kwargs):
        raise conversation_markers.MarkerReadUnavailable() from cause

    monkeypatch.setattr(conversation_markers, 'deleted_ids', spent)
    budget = ListReadBudget(deadline_monotonic=5, clock=lambda: 0)
    with pytest.raises(ListReadBudgetExhausted):
        reads.read_record('owner', 'conversations/ok', budget=budget)
    with pytest.raises(ListReadBudgetExhausted):
        budget.check()


def test_another_failure_is_not_a_spent_budget(records, monkeypatch):
    def failed(*args, **kwargs):
        raise conversation_markers.MarkerReadUnavailable() from ServiceUnavailable('busy')

    monkeypatch.setattr(conversation_markers, 'deleted_ids', failed)
    budget = ListReadBudget(deadline_monotonic=5, clock=lambda: 0)
    with pytest.raises(conversation_markers.MarkerReadUnavailable):
        reads.read_record('owner', 'conversations/ok', budget=budget)
    budget.check()
