"""Conversation search answers in time with the sources that did answer, and says when some did not.

The clock is scaled down: requests are cut at 1.6 seconds instead of 30, and reads stop at 1.2.
"""

import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import transcript_multipart
from database.conversation_markers import ConversationMarkersUnavailable
from dependencies import get_auth_with_conversations_read
from routers import developer_read, mcp
from utils.conversations import search as index_search
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations
from utils.other import list_budget, timeout

REQUEST_CUTOFF = 1.6
READ_BUDGET = 1.2
NOW = datetime(2026, 11, 17, tzinfo=timezone.utc)


def row(cid, *, transcript):
    data = {
        'id': cid,
        'status': 'completed',
        'created_at': NOW,
        'started_at': NOW,
        'finished_at': NOW,
        'structured': {'title': f'Title {cid}', 'overview': 'overview', 'category': 'work'},
    }
    if transcript:
        data['transcript_segments'] = [{'id': 's1', 'text': 'the budget is set', 'speaker_id': 0, 'start': 0, 'end': 1}]
    return data


@pytest.fixture
def world(monkeypatch):
    """A search with one semantic and one keyword hit. Set ``state[step]`` to 'slow' or 'dead'."""
    state = {'vectors': None, 'words': None, 'transcripts': None, 'cards': None, 'words_found': ['k1'], 'reads': []}
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', str(READ_BUDGET))
    monkeypatch.setenv('OMI_LEXICAL_RECALL_ENABLED', 'false')
    monkeypatch.setattr(conversations, '_SEARCH_TOOL_BUDGET_SECONDS', READ_BUDGET)
    monkeypatch.setattr(conversations, 'pinecone_enabled', lambda: True)
    monkeypatch.setattr(conversations, 'local_date_window', lambda *a, **k: (None, None, ZoneInfo('UTC')))
    monkeypatch.setattr(mcp, 'local_date_window', lambda *a, **k: (None, None, ZoneInfo('UTC')))

    def vectors(*args, **kwargs):
        if state['vectors'] == 'slow':
            time.sleep(REQUEST_CUTOFF + 0.4)
        if state['vectors'] == 'dead':
            raise RuntimeError('vector index offline')
        return ['v1']

    class IndexClient:
        """The SDK's own behaviour: every attempt waits, and it sleeps after each failure."""

        def __init__(self, config):
            self.attempts = 1 + config.get('num_retries', 3)
            self.pause = config.get('retry_interval_seconds', 0.05)
            self.wait = config['connection_timeout_seconds']
            self.collections = {'conversations': SimpleNamespace(documents=self)}

        def search(self, parameters):
            if state['words'] is None:
                return {
                    'hits': [
                        {'document': {'id': cid, 'created_at': 1, 'started_at': 1, 'finished_at': 1}}
                        for cid in state['words_found']
                    ]
                }
            for _ in range(self.attempts):
                time.sleep(self.wait if state['words'] == 'slow' else 0)
                time.sleep(self.pause)
            raise TimeoutError('timed out' if state['words'] == 'slow' else 'connection refused')

    def storage(uid, ids, *, include_transcript, budget=None, **kwargs):
        state['reads'].append((include_transcript, list(ids)))
        fault = state['transcripts'] if include_transcript else state['cards']
        if state['cards'] and include_transcript:
            fault = state['cards']
        if fault == 'slow':
            time.sleep(budget.rpc_timeout() if budget is not None else REQUEST_CUTOFF + 0.4)
            raise list_budget.ListReadBudgetExhausted('deadline')
        if fault == 'dead':
            raise ServiceUnavailable('storage offline')
        if fault == 'unverified':
            raise ConversationMarkersUnavailable()
        return [row(cid, transcript=include_transcript) for cid in ids]

    monkeypatch.setattr(conversations, 'resolve_mcp_conversation_search_ids', vectors)
    monkeypatch.setattr(index_search, '_typesense_client', None)
    monkeypatch.setattr(index_search, '_typesense_connection_timeout_seconds', lambda: 0.25)
    monkeypatch.setattr(index_search.typesense, 'Client', IndexClient)
    monkeypatch.setattr(conversations.conversations_db, 'get_mcp_conversations_by_id', storage)

    app = FastAPI()
    app.add_middleware(timeout.TimeoutMiddleware, methods_timeout={'GET': REQUEST_CUTOFF})
    app.include_router(mcp.router)
    app.include_router(developer_read.router)
    app.dependency_overrides[mcp.get_uid_with_mcp_conversations_read] = lambda: 'synthetic-owner'
    app.dependency_overrides[get_auth_with_conversations_read] = lambda: SimpleNamespace(uid='synthetic-owner')
    with TestClient(app) as client:
        state['client'] = client
        yield state


def rest(world):
    return world['client'].get('/v1/mcp/conversations/search', params={'query': 'budget'})


def developer(world):
    return world['client'].get('/v1/dev/user/conversations/search', params={'query': 'budget'})


def test_healthy_search_is_unchanged(world):
    response = rest(world)
    assert response.status_code == 200, response.text
    assert [c['id'] for c in response.json()] == ['v1', 'k1']
    assert all(c['match_snippets'] for c in response.json())
    assert 'X-Omi-List-Truncated' not in response.headers
    assert world['reads'] == [(True, ['v1', 'k1'])]
    assert 'X-Omi-List-Truncated' not in developer(world).headers
    assert conversations.search_conversations('synthetic-owner', {'query': 'budget'})['unavailable_indexes'] == []


@pytest.mark.parametrize('fault', ['slow', 'dead'])
@pytest.mark.parametrize('step, found', [('vectors', ['k1']), ('words', ['v1']), ('transcripts', ['v1', 'k1'])])
def test_rest_search_returns_what_the_other_steps_found(world, step, found, fault):
    world[step] = fault
    response = rest(world)
    assert response.status_code == 200, response.text
    assert [c['id'] for c in response.json()] == found
    assert response.headers['X-Omi-List-Truncated'] == 'true'


@pytest.mark.parametrize('fault', ['slow', 'dead'])
@pytest.mark.parametrize('route', [rest, developer])
def test_storage_down_is_a_retryable_503_and_never_an_empty_list(world, route, fault):
    world['cards'] = fault
    response = route(world)
    assert response.status_code == 503
    assert response.json()['detail']
    assert response.headers['Retry-After']


@pytest.mark.parametrize('fault', ['slow', 'dead'])
def test_every_step_slow_still_answers_before_the_cutoff(world, fault):
    world.update(vectors=fault, words=fault, transcripts=fault)
    response = rest(world)
    assert response.status_code == 503
    assert 'does not establish that the topic is absent' in response.json()['detail']


@pytest.mark.parametrize('fault', ['slow', 'dead'])
@pytest.mark.parametrize(
    'step, found, coverage', [('vectors', ['k1'], 'keyword_only'), ('words', ['v1'], 'summary_vectors_only')]
)
def test_developer_search_returns_partial_hits(world, step, found, coverage, fault):
    world[step] = fault
    response = developer(world)
    assert response.status_code == 200, response.text
    assert [c['id'] for c in response.json()['conversations']] == found
    assert response.json()['search_coverage'] == coverage
    assert response.headers['X-Omi-List-Truncated'] == 'true'


@pytest.mark.parametrize('fault', ['slow', 'dead'])
@pytest.mark.parametrize(
    'step, found, missing',
    [
        ('vectors', ['k1'], ['summary_vectors']),
        ('words', ['v1'], ['keyword']),
        ('transcripts', ['v1', 'k1'], ['transcripts']),
    ],
)
def test_hosted_tool_names_what_it_could_not_search(world, step, found, missing, fault):
    world[step] = fault
    started = time.monotonic()
    result = conversations.search_conversations('synthetic-owner', {'query': 'budget'})
    assert time.monotonic() - started < REQUEST_CUTOFF
    assert [c['id'] for c in result['conversations']] == found
    assert result['unavailable_indexes'] == missing


@pytest.mark.parametrize('fault', ['slow', 'dead', 'unverified'])
def test_first_page_of_hits_survives_a_failed_second_read(world, monkeypatch, fault):
    """Stale index ids open a second read; when it runs out the hits already read are still returned."""
    read = conversations.conversations_db.get_mcp_conversations_by_id
    world['words_found'] = ['k1', 'k2']

    def stale_then_slow(uid, ids, **kwargs):
        if 'k2' in ids:
            world['transcripts'] = world['cards'] = fault
        return [r for r in read(uid, ids, **kwargs) if r['id'] != 'v1']

    monkeypatch.setattr(conversations.conversations_db, 'get_mcp_conversations_by_id', stale_then_slow)
    response = world['client'].get('/v1/mcp/conversations/search', params={'query': 'budget', 'limit': 2})
    assert response.status_code == 200, response.text
    assert [c['id'] for c in response.json()] == ['k1']
    assert response.headers['X-Omi-List-Truncated'] == 'true'


def test_hosted_tool_gives_transcripts_a_full_read_and_the_cards_time_after_it(monkeypatch):
    """Unscaled limits on a fake clock: the index stays silent for 5 seconds, then transcripts are slow."""
    now, reads = [0.0], {}
    for_request = list_budget.ListReadBudget.for_request
    monkeypatch.setattr(
        list_budget.ListReadBudget, 'for_request', lambda *a, **k: for_request(*a, clock=lambda: now[0], **k)
    )
    monkeypatch.setattr(conversations, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(conversations, 'local_date_window', lambda *a, **k: (None, None, ZoneInfo('UTC')))

    def words(*args, **kwargs):
        now[0] += 5
        return ['k1']

    def storage(uid, ids, *, include_transcript, budget, **kwargs):
        reads[include_transcript] = budget.remaining_seconds
        if include_transcript:
            now[0] += budget.remaining_seconds
            raise list_budget.ListReadBudgetExhausted('deadline')
        return [row(cid, transcript=False) for cid in ids]

    monkeypatch.setattr(conversations, 'keyword_search_conversation_ids', words)
    monkeypatch.setattr(conversations.conversations_db, 'get_mcp_conversations_by_id', storage)
    result = conversations.search_conversations('synthetic-owner', {'query': 'budget'})
    assert [c['id'] for c in result['conversations']] == ['k1']
    assert 'transcripts' in result['unavailable_indexes']
    assert reads[True] >= transcript_multipart.READ_ATTEMPT_SECONDS
    assert reads[False] >= 10
    assert now[0] + reads[False] < 50


def test_hosted_tool_storage_down_is_unavailable_not_empty(world):
    world['cards'] = 'slow'
    with pytest.raises(ToolExecutionError) as error:
        conversations.search_conversations('synthetic-owner', {'query': 'budget'})
    assert error.value.http_status == 503
