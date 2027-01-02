"""Run the real four FastAPI routes with offline auth/storage dependencies."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded
from requests.exceptions import Timeout as RequestsTimeout

from database import auth as auth_db
from database import conversation_markers
from database import folders as folders_db
from database.conversation_markers import ConversationMarkersUnavailable
from dependencies import ApiKeyAuth
from routers import developer, mcp
from utils import external_list_reads as cache
from utils.conversations import media_disclosure, render
from utils.mcp_server.cursors import encode_cursor
from utils.mcp_server.handlers import memories as memory_handlers
from utils.observability.external_lists import ExternalListMetricsMiddleware
from utils.other import list_budget as budgets
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted
from tests.unit.test_external_list_cache import FakeRedis, immediate_population

PATHS = ['/v1/dev/user/conversations', '/v1/dev/user/memories', '/v1/dev/user/action-items', '/v1/mcp/memories']


@pytest.fixture
def routes(monkeypatch, source_documents):
    monkeypatch.setattr(developer, 'has_markers', lambda uid, **kwargs: False)
    monkeypatch.setattr(media_disclosure, 'visible_cards', lambda uid, rows, **kwargs: rows)
    # Legacy cache contract; the transcription gate has independent time-dependent responses.
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', 'off')
    storage = FakeRedis()
    monkeypatch.setattr(cache.action_item_versions, 'version', lambda uid: 'stable-' + uid)
    monkeypatch.setattr(cache, 'submit_with_context', immediate_population)
    monkeypatch.setattr(cache, '_client', storage)
    app = FastAPI()
    app.include_router(developer.router)
    app.include_router(mcp.router)
    app.add_middleware(ExternalListMetricsMiddleware)
    calls = Mock()
    state = SimpleNamespace(uid='owner', app_id='app', key_id='key', status=200, grant=True, truncated=False, rows=[])

    async def auth(request: Request):
        calls.auth()
        if state.status != 200:
            raise HTTPException(state.status)
        return ApiKeyAuth(
            state.uid,
            ['memories:read', 'conversations:read', 'action_items:read'],
            app_id=state.app_id,
            key_id=state.key_id,
        )

    async def memory_auth(request: Request):
        return await auth(request)

    async def action_auth(context=Depends(auth)):
        return context.uid

    for dependency in [
        developer.get_api_key_auth,
        developer.get_auth_with_conversations_read,
        developer.get_auth_with_conversation_detail_read,
    ]:
        app.dependency_overrides[dependency] = auth
    for dependency in [
        developer.get_developer_memory_default_memory_read_context,
        mcp.get_mcp_memory_default_memory_read_context,
    ]:
        app.dependency_overrides[dependency] = memory_auth
    app.dependency_overrides[developer.get_uid_with_action_items_read] = action_auth
    app.dependency_overrides[developer.get_uid_with_goals_read] = action_auth

    def grant(*args, **kwargs):
        calls.grant()
        return SimpleNamespace(allowed=state.grant, status_code=403, reason='denied', observability='denied')

    monkeypatch.setattr(developer, 'authorize_memory_external_default_memory_read', grant)
    monkeypatch.setattr(mcp, 'authorize_memory_external_default_memory_read', grant)
    monkeypatch.setattr(developer, 'check_conversation_transcript_read_limit', lambda *a, **k: calls.transcript_rate())
    monkeypatch.setattr(developer, 'populate_speaker_names', lambda *a, **kwargs: None)
    monkeypatch.setattr(developer, 'populate_folder_names', lambda *a, **kwargs: None)

    def origin(name):
        def read(*args, **kwargs):
            getattr(calls, name)(*args, **kwargs)
            budget = kwargs.get('budget')
            if budget is not None and state.truncated:
                budget.mark_exhausted('documents')
            return deepcopy(state.rows)

        return read

    def cards(*args, **kwargs):
        return origin('cards')(*args, **kwargs), None

    def mcp_memories(*args, **kwargs):
        return {'memories': origin('mcp_memories')(*args, **kwargs), 'scan_truncated': state.truncated}

    monkeypatch.setattr(developer, 'conversation_cards_page_core', cards)
    monkeypatch.setattr(developer.conversations_db, 'get_conversations_without_photos', origin('legacy'))
    monkeypatch.setattr(developer, 'read_developer_memories', origin('memories'))
    monkeypatch.setattr(developer.action_items_db, 'get_action_items', origin('actions'))
    monkeypatch.setattr(mcp.mcp_memory_handlers, 'memories_page_core', mcp_memories)
    return TestClient(app), state, calls, storage


@pytest.mark.parametrize('path,origin', zip(PATHS, ['cards', 'memories', 'actions', 'mcp_memories']))
def test_real_routes_cache_final_array_bytes_and_still_authorize(routes, path, origin):
    client, state, calls, storage = routes
    first = client.get(path, headers={'Authorization': 'Bearer synthetic-key'})
    second = client.get(path, headers={'Authorization': 'Bearer synthetic-key'})
    assert first.status_code == second.status_code == 200
    assert first.content == second.content == b'[]'
    assert first.headers == second.headers
    assert getattr(calls, origin).call_count == 1
    assert calls.auth.call_count >= 2
    state.status = 429
    assert client.get(path, headers={'Authorization': 'Bearer synthetic-key'}).status_code == 429
    state.status = 401
    assert client.get(path, headers={'Authorization': 'Bearer synthetic-key'}).status_code == 401
    state.status = 403
    assert client.get(path, headers={'Authorization': 'Bearer synthetic-key'}).status_code == 403
    assert getattr(calls, origin).call_count == 1
    assert storage.entries


@pytest.mark.parametrize('kind', ['conversations', 'daily-summaries', 'goals'])
def test_item_404_cache_runs_after_auth_and_isolates_owner_key_and_item(routes, monkeypatch, kind):
    client, state, calls, _ = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_POLLING_CACHE_ENABLED', 'true')
    monkeypatch.setenv('OMI_EXTERNAL_LIST_POLLING_CACHE_PERCENT', '100')
    if kind == 'conversations':
        reader = Mock(return_value=None)
        monkeypatch.setattr(developer.conversations_db, 'get_conversation', reader)
    elif kind == 'daily-summaries':
        reader = Mock(return_value=None)
        monkeypatch.setattr(developer.daily_summaries_db, 'get_daily_summary', reader)
    else:
        reader = Mock(return_value=None)
        monkeypatch.setattr(developer.goals_db, 'get_goal_by_id', reader)
        monkeypatch.setattr(
            developer.goals_db, 'get_all_goals', Mock(side_effect=AssertionError('cohort uses point read'))
        )
    path = f'/v1/dev/user/{kind}/missing'
    assert client.get(path).status_code == 404
    cached = client.get(path)
    assert cached.status_code == 404
    assert cached.headers['X-Omi-List-Cache'] == 'negative; max-age=10'
    assert reader.call_count == 1
    for status in [401, 403]:
        state.status = status
        assert client.get(path).status_code == status
    assert reader.call_count == 1
    state.status = 200
    assert client.get(path + '-other').status_code == 404
    assert reader.call_count == 2
    state.uid = 'other-owner'
    assert client.get(path).status_code == 404
    assert reader.call_count == 3
    state.key_id = 'other-key'
    assert client.get(path).status_code == 404
    assert reader.call_count == 4


def test_malformed_goal_is_not_negative_cached_and_repair_is_immediately_visible(routes, monkeypatch):
    client, _, _, storage = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_POLLING_CACHE_ENABLED', 'true')
    monkeypatch.setenv('OMI_EXTERNAL_LIST_POLLING_CACHE_PERCENT', '100')
    now = datetime.now(timezone.utc)
    repaired = developer.goals_db.normalize_goal_storage(
        dict(
            id='repaired',
            title='Repaired',
            goal_type='boolean',
            target_value=1,
            current_value=0,
            min_value=0,
            max_value=1,
            created_at=now,
            updated_at=now,
        ),
        goal_id='repaired',
    )
    point_read = Mock(side_effect=[ValueError('malformed stored goal'), repaired])
    monkeypatch.setattr(developer.goals_db, 'get_goal_by_id', point_read)
    monkeypatch.setattr(developer.goals_db, 'get_all_goals', Mock(side_effect=AssertionError('cohort uses point read')))
    first = client.get('/v1/dev/user/goals/repaired')
    assert first.status_code == 404 and not storage.entries
    second = client.get('/v1/dev/user/goals/repaired')
    assert second.status_code == 200 and second.json()['title'] == 'Repaired'
    assert point_read.call_count == 2


def test_goal_item_off_cohort_keeps_the_original_list_reader_and_no_negative_cache(routes, monkeypatch):
    client, _, _, storage = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_POLLING_CACHE_ENABLED', 'false')
    reader = Mock(return_value=[])
    monkeypatch.setattr(developer.goals_db, 'get_all_goals', reader)
    monkeypatch.setattr(developer.goals_db, 'get_goal_by_id', Mock(side_effect=AssertionError('off cohort stays live')))
    for _ in range(2):
        assert client.get('/v1/dev/user/goals/missing').status_code == 404
    assert reader.call_count == 2 and not storage.entries


@pytest.mark.parametrize('path,origin', zip(PATHS, ['cards', 'memories', 'actions', 'mcp_memories']))
def test_real_route_isolation_filters_pages_and_cache_off_parity(routes, monkeypatch, path, origin):
    client, state, calls, _ = routes
    original = client.get(path)
    for attr in ['uid', 'app_id', 'key_id']:
        previous = getattr(state, attr)
        setattr(state, attr, 'other')
        assert client.get(path).status_code == 200
        setattr(state, attr, previous)
    assert client.get(path + '?limit=2').status_code == 200
    assert client.get(path + '?offset=2').status_code == 200
    if path != PATHS[2]:
        assert client.get(path + '?categories=work').status_code == 200
    else:
        assert client.get(path + '?completed=true').status_code == 200
    count = getattr(calls, origin).call_count
    assert count == 7
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    off = client.get(path)
    assert off.content == original.content and off.headers == original.headers
    assert getattr(calls, origin).call_count == count + 1


@pytest.mark.parametrize('path', [PATHS[1], PATHS[3]])
def test_grant_revocation_is_checked_before_hit_and_errors_never_cached(routes, path):
    client, state, calls, _ = routes
    assert client.get(path).status_code == 200
    state.grant = False
    assert client.get(path).status_code == 403
    assert client.get(path + '?limit=10').status_code == 403
    state.grant = True
    assert client.get(path + '?limit=10').status_code == 200
    assert calls.grant.call_count == 4


@pytest.mark.parametrize(
    'query,origin',
    [
        ('', 'cards'),
        ('&include_transcript=true', 'legacy'),
        ('&folder_id=folder', 'legacy'),
        ('&starred=true', 'legacy'),
    ],
)
def test_conversation_offset_budget_guidance_truncation_and_off_switch(routes, monkeypatch, query, origin):
    client, state, calls, storage = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    path = PATHS[0] + '?offset=30000' + query
    state.truncated = True
    result = client.get(path)
    assert result.status_code == 200
    assert result.headers['X-Omi-List-Truncated'] == 'true'
    assert result.headers['X-Omi-Has-More'] == 'true'
    assert 'X-Omi-Next-Offset' not in result.headers
    assert 'cursor' in result.headers['X-Pagination-Guidance']
    assert getattr(calls, origin).call_args.kwargs['budget'].max_documents == 25000
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'false')
    off = client.get(path)
    assert off.status_code == 200
    assert 'X-Omi-List-Truncated' not in off.headers and 'X-Pagination-Guidance' not in off.headers
    assert 'budget' not in getattr(calls, origin).call_args.kwargs
    assert 'X-Omi-Has-More' in off.headers


def test_developer_conversation_budget_covers_first_page_cursor_and_transcript(routes, monkeypatch):
    client, _, calls, _ = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')

    for params, origin in (
        ({'limit': 100}, 'cards'),
        ({'limit': 200}, 'cards'),
        ({'cursor': 'opaque-position'}, 'cards'),
        ({'include_transcript': 'true'}, 'legacy'),
        ({'folder_id': 'folder-1', 'starred': 'false'}, 'legacy'),
    ):
        response = client.get(PATHS[0], params=params)
        assert response.status_code == 200, response.text
        budget = getattr(calls, origin).call_args.kwargs['budget']
        assert isinstance(budget, ListReadBudget)
        assert budget.route == 'developer-conversations'


def test_cached_developer_conversation_body_uses_a_bounded_marker_check(routes, monkeypatch):
    client, _, _, _ = routes
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')
    cached = Response(content=b'[]', media_type='application/json')
    marker_check = Mock(return_value=False)
    monkeypatch.setattr(developer.external_lists, 'cached_external_list', lambda *args: cached)
    monkeypatch.setattr(developer, 'has_markers', marker_check)

    response = client.get(PATHS[0])

    assert response.status_code == 200
    marker_check.assert_called_once()
    assert marker_check.call_args.kwargs['budget'].route == 'developer-conversations'


@pytest.mark.parametrize(
    'surface,params,row',
    [
        (
            'speaker',
            {'include_transcript': 'true'},
            {'id': 'c1', 'transcript_segments': [{'person_id': 'p1', 'speaker_id': 1}]},
        ),
        ('folder', {}, {'id': 'c1', 'folder_id': 'folder-1'}),
    ],
)
def test_stalled_developer_enrichment_returns_retryable_503(routes, monkeypatch, surface, params, row):
    client, state, _, _ = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')
    state.rows = [row]

    def stall(uid, conversations, **kwargs):
        assert isinstance(kwargs.get('budget'), ListReadBudget)
        raise DeadlineExceeded(f'{surface} enrichment stalled')

    target = 'populate_speaker_names' if surface == 'speaker' else 'populate_folder_names'
    monkeypatch.setattr(developer, target, stall)

    response = client.get(PATHS[0], params=params)

    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '60'
    assert 'X-Omi-Next-Cursor' not in response.headers


def test_developer_first_window_without_progress_has_no_rest_retry_cursor(routes, monkeypatch):
    client, _, _, _ = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')

    def exhausted(*args, **kwargs):
        kwargs['budget'].mark_exhausted('deadline')
        return [], 'rest-offset-retry-cursor'

    monkeypatch.setattr(developer, 'conversation_cards_page_core', exhausted)

    response = client.get(PATHS[0], params={'limit': 100})

    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '60'
    assert 'X-Omi-Next-Cursor' not in response.headers


@pytest.mark.parametrize(
    'params',
    [
        {'include_transcript': 'true'},
        {'folder_id': 'folder'},
        {'starred': 'true'},
    ],
    ids=['transcript', 'folder', 'starred'],
)
def test_developer_empty_truncated_offset_zero_is_retryable_without_resume_position(routes, monkeypatch, params):
    client, state, _, _ = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')
    state.truncated = True

    response = client.get(PATHS[0], params={'limit': 100, 'offset': 0, **params})

    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '60'
    assert 'X-Omi-Next-Offset' not in response.headers
    assert 'X-Omi-Next-Cursor' not in response.headers


@pytest.mark.parametrize('timeout_source', ['firebase', 'firestore'])
def test_developer_speaker_owner_lookup_timeout_is_retryable_without_person_ids(routes, monkeypatch, timeout_source):
    client, state, _, _ = routes
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')
    monkeypatch.setattr(developer, 'populate_speaker_names', render.populate_speaker_names)
    monkeypatch.setattr(auth_db, 'cache_user_name', lambda *args, **kwargs: None)
    state.rows = [{'id': 'c1', 'transcript_segments': []}]

    if timeout_source == 'firebase':
        timeouts = []

        def firebase_timeout(uid, *, timeout):
            assert uid == 'owner'
            timeouts.append(timeout)
            raise RequestsTimeout('Firebase Auth timed out')

        monkeypatch.setattr(auth_db, '_firebase_get_user', firebase_timeout)
    else:
        monkeypatch.setattr(
            auth_db,
            '_firebase_get_user',
            lambda uid, **kwargs: SimpleNamespace(
                display_name=None,
                uid=uid,
                email=None,
                email_verified=False,
                phone_number=None,
                photo_url=None,
                disabled=False,
            ),
        )
        firestore = MagicMock()
        snapshot = firestore.collection.return_value.document.return_value.get.return_value
        snapshot.exists = True
        firestore.collection.return_value.document.return_value.get.side_effect = DeadlineExceeded(
            'Firestore profile timed out'
        )
        monkeypatch.setattr(auth_db, 'get_firestore_client', lambda: firestore)

    response = client.get(PATHS[0], params={'limit': 100, 'offset': 0, 'include_transcript': 'true'})

    assert response.status_code == 503, response.text
    assert response.headers['Retry-After'] == '60'
    assert 'X-Omi-Next-Offset' not in response.headers
    if timeout_source == 'firebase':
        assert 0 < timeouts[0] <= 10
    else:
        get_call = firestore.collection.return_value.document.return_value.get
        assert 0 < get_call.call_args.kwargs['timeout'] <= 10


def test_folder_name_firestore_read_uses_budget_and_converts_deadline(monkeypatch):
    client = MagicMock()
    folder_query = client.collection.return_value.document.return_value.collection.return_value.order_by.return_value
    folder_query.stream.side_effect = DeadlineExceeded('folder list stalled')
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)

    with pytest.raises(ListReadBudgetExhausted):
        folders_db.FirestoreFolders('owner', firestore_client=client).list_with_budget(budget=budget)

    assert folder_query.stream.call_args.kwargs['timeout'] <= 10
    assert budget.exhaustion_reason == 'deadline'


@pytest.mark.parametrize('surface', ['cards', 'transcript'])
@pytest.mark.parametrize(
    'failure',
    [
        ConversationMarkersUnavailable('marker timeout'),
        ListReadBudgetExhausted('deadline'),
        DeadlineExceeded('read deadline'),
    ],
    ids=['marker-timeout', 'budget-exhausted', 'read-deadline'],
)
def test_developer_list_failures_return_a_retryable_503(routes, monkeypatch, surface, failure):
    client, _, _, _ = routes
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')

    def fail(*args, **kwargs):
        raise failure

    if surface == 'cards':
        monkeypatch.setattr(developer, 'conversation_cards_page_core', fail)
        params = {'limit': 100}
    else:
        monkeypatch.setattr(developer.conversations_db, 'get_conversations_without_photos', fail)
        params = {'include_transcript': 'true'}

    response = client.get(PATHS[0], params=params)

    assert response.status_code == 503, response.text
    assert response.json() == {'detail': 'Conversation list temporarily unavailable. Retry shortly.'}
    assert response.headers['Retry-After'] == '60'


@pytest.mark.parametrize(
    'failure',
    [ConversationMarkersUnavailable('marker timeout'), ListReadBudgetExhausted('deadline')],
    ids=['marker-timeout', 'budget-exhausted'],
)
def test_cached_marker_failure_returns_retryable_503_within_the_request_budget(routes, monkeypatch, failure):
    client, _, _, _ = routes
    monkeypatch.setenv('OMI_DEV_CONVERSATION_LIST_BUDGET_ENABLED', 'true')
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '10')
    cached = Response(content=b'[]', media_type='application/json')
    monkeypatch.setattr(developer.external_lists, 'cached_external_list', lambda *args: cached)
    marker_check = Mock(side_effect=failure)
    monkeypatch.setattr(developer, 'has_markers', marker_check)

    response = client.get(PATHS[0])

    assert response.status_code == 503, response.text
    assert response.json() == {'detail': 'Conversation list temporarily unavailable. Retry shortly.'}
    assert response.headers['Retry-After'] == '60'
    marker_check.assert_called_once()
    assert marker_check.call_args.kwargs['budget'].route == 'developer-conversations'


def test_mcp_budget_truncation_and_off_switch(routes, monkeypatch):
    client, state, calls, storage = routes
    state.truncated = True
    for _ in range(2):
        result = client.get(PATHS[3])
        assert result.status_code == 200
        assert result.headers['X-Omi-List-Truncated'] == result.headers['X-Scan-Truncated'] == 'true'
    assert calls.mcp_memories.call_count == 2 and not storage.entries
    monkeypatch.setenv('OMI_MCP_MEMORY_LIST_BUDGET_ENABLED', 'false')
    assert 'X-Omi-List-Truncated' not in client.get(PATHS[3]).headers
    assert 'budget' not in calls.mcp_memories.call_args.kwargs


def test_real_query_validation_not_bypassed_on_warm_cache(routes):
    client, _, calls, _ = routes
    assert client.get(PATHS[0]).status_code == 200
    assert client.get(PATHS[0] + '?limit=not-a-number').status_code == 422
    assert client.get(PATHS[0] + '?categories=invalid').status_code == 400
    assert client.get(PATHS[1] + '?offset=5000').status_code == 413
    assert client.get(PATHS[3] + '?sort=invalid').status_code == 400
    # Previously accepted unknown parameters stay accepted and retain per-request count.
    result = client.get(PATHS[0] + '?include_discarded=true&statuses=completed')
    assert result.status_code == 200
    assert result.headers['X-Omi-Ignored-Query-Params'] == '2'
    assert calls.cards.call_count == 1


@pytest.mark.parametrize('path,origin', zip(PATHS, ['cards', 'memories', 'actions', 'mcp_memories']))
def test_real_routes_fail_open_on_cache_read_and_write_outages(routes, path, origin):
    client, _, calls, storage = routes
    storage.fail_get = storage.fail_set = True
    for _ in range(2):
        result = client.get(path)
        assert result.status_code == 200 and result.content == b'[]'
    assert getattr(calls, origin).call_count == 2
    assert not storage.entries


@pytest.mark.parametrize('path', PATHS)
def test_nonempty_final_response_model_bytes_are_cached(routes, monkeypatch, path):
    client, state, _, _ = routes
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    if path == PATHS[0]:
        row = {
            'id': 'synthetic',
            'created_at': now,
            'started_at': None,
            'finished_at': None,
            'structured': {'title': 'Offline', 'overview': 'Synthetic', 'category': 'work'},
        }
    elif path == PATHS[2]:
        row = {'id': 'synthetic', 'description': 'Offline task', 'completed': False, 'created_at': now}
    else:
        row = {'id': 'synthetic', 'content': 'Offline fact', 'category': 'work', 'created_at': now}
    state.rows = [dict(row, internal_secret='must be projected out')]
    first = client.get(path)
    hit = client.get(path)
    monkeypatch.setenv('OMI_EXTERNAL_LIST_CACHE_ENABLED', 'false')
    off = client.get(path)
    assert first.status_code == hit.status_code == off.status_code == 200
    assert first.json()[0]['id'] == 'synthetic'
    assert first.content == hit.content == off.content
    assert b'internal_secret' not in hit.content


@pytest.mark.parametrize('path,origin', [(PATHS[0], 'cards'), (PATHS[3], 'mcp_memories')])
def test_category_multiplicity_keeps_cursor_fingerprints_separate(routes, path, origin):
    client, _, calls, _ = routes
    assert client.get(path + '?categories=work').status_code == 200
    assert client.get(path + '?categories=work,work').status_code == 200
    assert getattr(calls, origin).call_count == 2


def test_mcp_signed_continuations_bypass_cache_authority_reuse(routes):
    client, _, calls, storage = routes
    cursor = encode_cursor(
        kind='rest_get_memories',
        uid='owner',
        position={'uml': 'signed-inner-cursor'},
        filters={
            'categories': [],
            'sort': 'updated_desc',
            'reviewed': None,
            'manually_added': None,
            'updated_after': None,
            'include_activity': False,
            'include_sensitive': True,
        },
    )
    for _ in range(2):
        assert client.get(PATHS[3], params={'sort': 'updated_desc', 'cursor': cursor}).status_code == 200
    assert calls.mcp_memories.call_count == 2
    assert not storage.entries


@pytest.mark.parametrize('populated', [False, True])
def test_conversation_cache_hit_retains_successful_audit_count(routes, monkeypatch, populated):
    client, state, calls, _ = routes
    if populated:
        state.rows = [
            {
                'id': 'synthetic',
                'started_at': None,
                'finished_at': None,
                'created_at': datetime(2026, 10, 18, tzinfo=timezone.utc),
                'structured': {'title': 'Offline', 'overview': 'Synthetic', 'category': 'work'},
            }
        ]
    audit = Mock()
    monkeypatch.setattr(developer, '_audit_developer_read', audit)
    first = client.get(PATHS[0])
    hit = client.get(PATHS[0])
    assert first.status_code == hit.status_code == 200
    assert first.content == hit.content and first.headers == hit.headers
    assert calls.cards.call_count == (2 if populated else 1)
    assert audit.call_count == 2
    assert [call.kwargs['returned_count'] for call in audit.call_args_list] == [int(populated)] * 2
    assert all(call.kwargs['status'] == 200 for call in audit.call_args_list)


@pytest.mark.parametrize(
    'path,origin',
    [
        (PATHS[0] + '?offset=1', 'cards'),
        (PATHS[0] + '?offset=1&include_transcript=true', 'legacy'),
        (PATHS[0] + '?offset=1&folder_id=folder', 'legacy'),
        (PATHS[0] + '?offset=1&starred=true', 'legacy'),
        (PATHS[1], 'memories'),
        (PATHS[2], 'actions'),
        (PATHS[3], 'mcp_memories'),
    ],
)
def test_real_routes_resolve_owner_budget_and_keep_truncated_200(routes, monkeypatch, path, origin):
    client, state, calls, _ = routes
    seen = []

    def resolve(*, owner_uid=None, context=None):
        seen.append((owner_uid, context))
        return 7

    monkeypatch.setattr(budgets, 'resolve_list_read_max_documents', resolve)
    state.truncated = True
    response = client.get(path, headers={'X-Read-Budget': '100000000'})
    assert response.status_code == 200 and response.content == b'[]'
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert len(seen) == 1
    owner, context = seen[0]
    assert owner == context.uid == state.uid
    assert context.app_id == state.app_id and context.key_id == state.key_id
    assert getattr(calls, origin).call_args.kwargs['budget'].max_documents == 7


@pytest.mark.parametrize(
    'path,origin',
    [
        (PATHS[0] + '?offset=1', 'cards'),
        (PATHS[1], 'memories'),
        (PATHS[2], 'actions'),
        (PATHS[3], 'mcp_memories'),
    ],
)
def test_real_route_cache_separates_effective_read_limits_and_owner(routes, monkeypatch, path, origin):
    client, state, calls, storage = routes
    allowance = [100]
    seen = []

    def resolve(*, owner_uid=None, context=None):
        seen.append((owner_uid, context.uid))
        return allowance[0]

    monkeypatch.setattr(budgets, 'resolve_list_read_max_documents', resolve)
    first = client.get(path)
    assert client.get(path).content == first.content
    assert getattr(calls, origin).call_count == 1
    allowance[0] = 2
    assert client.get(path).content == first.content
    assert getattr(calls, origin).call_count == 2
    assert getattr(calls, origin).call_args.kwargs['budget'].max_documents == 2
    allowance[0] = 100
    assert client.get(path).content == first.content
    assert getattr(calls, origin).call_count == 2
    state.uid = 'other-owner'
    assert client.get(path).content == first.content
    assert getattr(calls, origin).call_count == 3
    assert seen == [('owner', 'owner')] * 4 + [('other-owner', 'other-owner')]
    assert len(storage.entries) == 3


def test_transcribing_recording_keeps_its_empty_title_and_bypasses_cache(routes, monkeypatch):
    client, state, calls, storage = routes
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', 'on')
    now = datetime.now(timezone.utc)
    # Keep this route/cache contract independent of another test module's heavy
    # import graph; it needs only the stamped batch presentation fields.
    state.rows = [
        {
            'id': 'capture',
            'created_at': now,
            'started_at': now,
            'finished_at': now,
            'status': 'completed',
            'record_lane_owner': 'batch_live_v1',
            'go_recording_state': 'transcribing',
            'home_transcription_deadline_at': now + timedelta(hours=2),
            'structured': {'title': '', 'overview': '', 'category': 'other'},
            'transcript_segments': [],
        }
    ]
    for _ in range(2):
        result = client.get('/v1/dev/user/conversations', headers={'Authorization': 'Bearer synthetic-key'})
        assert result.status_code == 200, result.text
        assert result.json()[0]['structured']['title'] == ''
    assert calls.cards.call_count == 2
    assert not storage.entries


@pytest.mark.parametrize('path,origin', [(PATHS[0], 'cards'), (PATHS[1], 'memories'), (PATHS[3], 'mcp_memories')])
def test_warm_cache_rechecks_sources_before_returning_a_page(routes, monkeypatch, path, origin, source_documents):
    client, state, calls, _ = routes
    state.rows = [
        {
            'id': 'synthetic',
            'content': 'Synthetic',
            'category': 'work',
            'created_at': datetime(2026, 10, 18, tzinfo=timezone.utc),
            'started_at': None,
            'finished_at': None,
            'structured': {'title': 'Offline', 'overview': 'Synthetic', 'category': 'work'},
        }
    ]
    assert client.get(path).json()[0]['id'] == 'synthetic'
    assert client.get(path).json()[0]['id'] == 'synthetic'
    # A clean account authorizes reuse of a memory page. Conversation pages recheck individual cards.
    reads = 2 if path == PATHS[0] else 1
    source_documents['users/owner/deleted_conversations/withdrawn'] = {'deleted': True}
    assert getattr(calls, origin).call_count == reads
    state.rows = []
    monkeypatch.setattr(developer, 'has_markers', lambda uid, **kwargs: True)
    assert client.get(path).json() == []
    assert getattr(calls, origin).call_count == reads + 1


def test_developer_item_omits_a_marked_conversation(routes, monkeypatch):
    client, *_ = routes
    monkeypatch.setattr(
        developer.conversations_db, 'get_conversation', lambda *args, **kwargs: {'id': 'hidden', 'deleted': False}
    )
    monkeypatch.setattr(media_disclosure, 'visible_cards', lambda uid, rows, **kwargs: [])
    assert client.get('/v1/dev/user/conversations/hidden').status_code == 404


def test_cached_developer_tasks_recheck_every_source(routes, monkeypatch, intact_conversation_sources):
    client, state, calls, _ = routes
    state.rows = [
        {
            'id': 'accepted',
            'description': 'Pay the plumber',
            'completed': False,
            'provenance': [{'kind': 'conversation', 'scope': 'canonical', 'id': 'source'}],
        }
    ]
    removed = set()
    monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda *args, **kwargs: set(removed))
    headers = {'Authorization': 'Bearer synthetic-key'}
    first = client.get(PATHS[2], headers=headers)
    assert [row['id'] for row in first.json()] == ['accepted']
    assert 'provenance' not in first.json()[0]
    assert client.get(PATHS[2], headers=headers).content == first.content
    removed.add('source')
    assert client.get(PATHS[2], headers=headers).json() == []
    assert calls.actions.call_count == 1


@pytest.mark.parametrize('field', ['is_locked', 'v3_text_erased', 'send_blocked_spans'])
def test_memory_page_reuses_clean_bytes_until_source_changes(routes, monkeypatch, field):
    client, state, calls, _ = routes
    now = datetime(2026, 10, 18, tzinfo=timezone.utc)
    state.rows = [dict(id='example', content='first', category='work', created_at=now)]
    from database import generation_sources

    flags = {}
    monkeypatch.setattr(generation_sources, 'clean_account', lambda *a, **kw: not flags, raising=False)
    assert client.get(PATHS[1]).json()[0]['content'] == 'first'
    assert client.get(PATHS[1]).json()[0]['content'] == 'first'
    assert calls.memories.call_count == 1
    state.rows = []
    flags[field] = True
    assert client.get(PATHS[1]).json() == []
    assert calls.memories.call_count == 2


def test_exhausted_external_cache_check_falls_through(monkeypatch):
    request = SimpleNamespace(
        url=SimpleNamespace(path='/v1/dev/user/memories'),
        state=SimpleNamespace(external_list_sources={'memory_visibility': 'whole_sources_v1'}),
    )
    monkeypatch.setattr(cache, 'lever_enabled', lambda *a: True)
    monkeypatch.setattr(cache, 'cached_list_response', Mock(return_value=SimpleNamespace(body=b'[{}]')))
    check = Mock(side_effect=cache.ListReadBudgetExhausted('deadline'))
    monkeypatch.setattr(cache.generation_sources, 'clean_account', check)
    result = cache.cached_external_list(
        request, None, SimpleNamespace(uid='owner'), dict(limit=1, offset=0, categories=[], category_list=[])
    )
    assert result is None
    check.assert_called_once()
