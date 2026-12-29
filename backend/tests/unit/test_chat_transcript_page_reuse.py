"""A tool attempt still spends budget when its page is already in the same answer."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from tests.unit.test_direct_transcript_search import NOW, continuation, data, page_counts
from utils import conversation_page_cursor
from utils.retrieval import agentic
from utils.retrieval.safety import AgentSafetyGuard
from utils.retrieval.tool_services import transcript_search as pages

TOOL = 'search_conversations_tool'
REMINDER = 'already searched'


@pytest.fixture
def turn():
    guard = AgentSafetyGuard()
    return dict(
        user_id='u1', safety_guard=guard, user_timezone='UTC', conversations_collected=[], evidence_references=[]
    )


def literal(phrase, **kwargs):
    return TOOL, dict(query='Search saved transcript text', transcript_query=phrase, **kwargs)


async def batch(turn, *calls):
    results = await agentic.execute_independent_tool_calls(
        calls,
        name_of=lambda call: call[0],
        input_of=lambda call: call[1],
        id_of=lambda call: 'call',
        tool_registry={
            TOOL: agentic.search_conversations_tool,
            'other': AsyncMock(ainvoke=AsyncMock(return_value='ok')),
        },
        configurable=turn,
        safety_guard=turn['safety_guard'],
        callback=agentic.AsyncStreamingCallback(),
        full_response=[],
        result_factory=lambda call, result: result,
    )
    assert results is not None
    return results


async def gap(turn):
    await batch(turn, literal('fruit'), literal('travel'), literal('music'))


@pytest.mark.parametrize('phrase', ['invoice', 'absent'])
async def test_four_search_cycle_counts_attempts_but_reads_each_finished_page_once(data, page_counts, turn, phrase):
    rows, query = data
    del rows[1:]
    cycle = [literal(p) for p in (phrase, 'fruit', 'travel', 'music')]
    first = await batch(turn, *cycle)
    citations = list(turn['conversations_collected'])
    assert bool(citations) == (phrase == 'invoice')
    assert all(REMINDER not in text for text in first)
    reads = query.counts['reads']
    for _ in range(5):
        assert all(REMINDER in text and '47 dollars' not in text for text in await batch(turn, *cycle))
    last = await batch(turn, literal(phrase), literal('different'))
    assert REMINDER in last[0]
    assert last[1] == agentic.BUDGET_SYNTHESIS_INSTRUCTION
    assert turn['safety_guard'].tool_call_count == turn['safety_guard'].max_tool_calls == 25
    assert turn['conversations_collected'] == citations
    assert query.counts['reads'] == reads
    assert sum(page_counts().values()) == 4


async def test_new_search_in_batch_and_new_answer_still_get_evidence(data, page_counts, turn):
    del data[0][1:]
    await batch(turn, literal('absent'))
    await gap(turn)
    repeat, fresh = await batch(turn, literal('absent'), literal('invoice'))
    assert REMINDER in repeat and '47 dollars' in fresh
    assert page_counts() == {'not_found': 4, 'found': 1}
    other_turn = dict(turn, safety_guard=AgentSafetyGuard(), conversations_collected=[])
    assert '47 dollars' in (await batch(other_turn, literal('invoice')))[0]
    assert page_counts()['found'] == 2


@pytest.mark.parametrize('change', [{'limit': 2}, {'start_date': NOW.isoformat()}, {'include_timestamps': True}])
async def test_different_arguments_are_independent(data, turn, change):
    del data[0][1:]
    await batch(turn, literal('invoice'))
    await gap(turn)
    assert '47 dollars' in (await batch(turn, literal('invoice', **change)))[0]


async def test_cursor_continues_and_expiry_is_checked_even_after_a_completed_page(data, turn, page_counts, monkeypatch):
    rows, _ = data
    del rows[26:]
    for item in rows[:25]:
        item['transcript_segments'] = []
    first = (await batch(turn, literal('invoice')))[0]
    cursor = continuation(first)['transcript_cursor']
    last = literal('invoice', transcript_cursor=cursor)
    assert '72 dollars' in (await batch(turn, last))[0]
    await gap(turn)
    assert REMINDER in (await batch(turn, last))[0]
    await gap(turn)
    monkeypatch.setattr(conversation_page_cursor, '_ttl', lambda: -1)
    assert (await batch(turn, last))[0].startswith('Error: invalid or expired')
    assert page_counts()['found'] == 1


@pytest.mark.parametrize('failure', ['timeout', 'document_limit', 'read_error', 'continuation', 'partial_hit'])
async def test_incomplete_page_is_retried(data, turn, monkeypatch, failure):
    del data[0][1:]
    with monkeypatch.context() as m:

        def incomplete(*args, **kwargs):
            if failure == 'timeout':
                raise TimeoutError
            if failure == 'document_limit':
                raise pages.ListReadBudgetExhausted('documents')
            if failure == 'read_error':
                return pages.TranscriptScanPage([pages.TranscriptScanRow(None, 'next', True)], True, 1)
            value = data[0][0] if failure == 'partial_hit' else None
            return pages.TranscriptScanPage([pages.TranscriptScanRow(value, 'next')], False)

        m.setattr(pages, 'read_transcript_search_page', incomplete)
        await batch(turn, literal('invoice'))
    await gap(turn)
    assert '47 dollars' in (await batch(turn, literal('invoice')))[0]


async def test_non_search_batch_invalidates_completed_pages(data, turn):
    del data[0][1:]
    await batch(turn, literal('invoice'))
    await gap(turn)
    results = await batch(turn, ('other', {}), literal('invoice'))
    assert '47 dollars' in results[1]
    await gap(turn)
    assert '47 dollars' in (await batch(turn, literal('invoice')))[0]


async def test_other_owner_or_scope_cannot_match_a_completed_page(data, turn):
    del data[0][1:]
    await batch(turn, literal('invoice'))
    await gap(turn)
    turn['user_id'] = 'u2'
    assert '47 dollars' in (await batch(turn, literal('invoice')))[0]
    await gap(turn)
    turn['chat_scope'] = {'start_date': (NOW + timedelta(days=1)).isoformat()}
    result = (await batch(turn, literal('invoice')))[0]
    assert 'No matching transcript excerpts' in result


async def test_exact_read_can_only_skip_the_same_conversation(data, turn, monkeypatch):
    rows, _ = data
    first, second = '13e679b3-8ec3-4225-9003-54850c455145', '2eae6682-f007-4ab7-afe6-c3c5f7c8b5ef'
    looked_up = []

    def get(uid, ids, **kwargs):
        looked_up.extend(ids)
        return [dict(rows[0 if ids[0] == first else 1], id=ids[0])]

    monkeypatch.setattr(pages.conversations_db, 'get_conversations_by_id_without_photos', get)
    lookup = (TOOL, dict(query=first, transcript_query='invoice'))
    assert '47 dollars' in (await batch(turn, lookup))[0]
    await gap(turn)
    assert REMINDER in (await batch(turn, lookup))[0]
    result = (await batch(turn, (TOOL, dict(query=second, transcript_query='invoice'))))[0]
    assert '48 dollars' in result
    assert looked_up == [first, second]


async def test_changed_visibility_floor_forces_a_fresh_read(data, turn, monkeypatch):
    del data[0][1:]
    await batch(turn, literal('invoice'))
    await gap(turn)
    monkeypatch.setattr(pages.history_gate.HistoryGate, 'cutoff', lambda self: NOW + timedelta(days=1))
    result = (await batch(turn, literal('invoice')))[0]
    assert 'No matching transcript excerpts' in result and '47 dollars' not in result
