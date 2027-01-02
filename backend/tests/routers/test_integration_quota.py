"""Read, search, task and write quotas of the app-key integration routes."""

import os
from collections import Counter
from unittest.mock import AsyncMock, MagicMock

import pytest
import redis
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from routers import integration  # noqa: E402
from utils.other import endpoints  # noqa: E402

BASE = '/v2/integrations/app-1'
CONVERSATIONS = f'{BASE}/conversations'
SEARCH = f'{BASE}/search/conversations'
MEMORIES = f'{BASE}/memories'
TASKS = f'{BASE}/tasks'


@pytest.fixture
def api(monkeypatch):
    spent: Counter = Counter()

    def check_rate_limit(key, policy, max_requests, window):
        spent[(key, policy)] += 1
        allowed = spent[(key, policy)] <= max_requests
        return allowed, max(max_requests - spent[(key, policy)], 0), 0 if allowed else window

    limiter = MagicMock(side_effect=check_rate_limit)
    monkeypatch.setattr(endpoints, 'check_rate_limit', limiter)
    monkeypatch.setattr(integration, 'verify_api_key', lambda app_id, key: True)
    monkeypatch.setattr(integration, 'require_account_open_to_apps', lambda *a: None)
    apps_utils = MagicMock()
    apps_utils.get_app_for_execution.return_value = MagicMock()
    for capability in (
        'app_can_read_conversations',
        'app_can_read_memories',
        'app_can_read_tasks',
        'app_can_create_conversation',
        'app_can_create_memories',
    ):
        getattr(apps_utils, capability).return_value = True
    monkeypatch.setattr(integration, 'apps_utils', apps_utils)
    enabled = MagicMock(return_value=['app-1'])
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', enabled)

    stores = MagicMock()
    stores.conversations.return_value = []
    stores.search.return_value = dict(items=[], total_pages=0, current_page=1, per_page=10)
    stores.memories.return_value.read.return_value = []
    stores.tasks.return_value = []
    stores.process.return_value = MagicMock(id='conversation-1')
    monkeypatch.setattr(integration.conversations_db, 'get_conversations', stores.conversations)
    monkeypatch.setattr(integration.media_disclosure, 'visible_cards', lambda uid, rows, **kw: rows)
    monkeypatch.setattr(integration, 'history_gate', MagicMock())
    integration.history_gate.HistoryGate.return_value.floor_timestamp.return_value = None
    monkeypatch.setattr(integration, 'search_conversations', stores.search)
    monkeypatch.setattr(integration, 'MemoryService', stores.memories)
    monkeypatch.setattr(integration.action_items_db, 'get_action_items', stores.tasks)
    monkeypatch.setattr(integration, 'visible_action_items', lambda uid, rows: rows)
    monkeypatch.setattr(integration, 'process_conversation', stores.process)
    monkeypatch.setattr(integration, 'trigger_external_integrations', AsyncMock())
    monkeypatch.setattr(integration, 'process_external_integration_memory', stores.save_memory)
    monkeypatch.setattr(integration, 'record_product_event', MagicMock())

    app = FastAPI()
    app.include_router(integration.router)
    client = TestClient(app, headers={'Authorization': 'Bearer synthetic'})

    def call(path, uid='uid-1', **params):
        params = {'uid': uid, **params}
        if path == SEARCH:
            return client.post(path, params=params, json={'query': 'q'})
        if path.endswith('/user/conversations'):
            return client.post(path, params=params, json={'text': 'hello'})
        if path.endswith('/user/memories'):
            return client.post(path, params=params, json={'text': 'hello'})
        return client.get(path, params=params)

    call.limiter, call.enabled, call.stores, call.spent = limiter, enabled, stores, spent
    return call


@pytest.mark.parametrize(
    'path,policy,per_user,app_wide',
    [
        (CONVERSATIONS, 'integration:conversations_read', 60, 600),
        (SEARCH, 'integration:search', 60, 600),
        (MEMORIES, 'integration:memories_read', 120, 1200),
        (TASKS, 'integration:tasks_read', 120, 1200),
    ],
)
def test_read_quota_is_per_user_and_app_wide(api, path, policy, per_user, app_wide):
    for _ in range(per_user):
        assert api(path).status_code == 200
    assert api.spent[('app:app-1:uid:uid-1', policy)] == per_user
    refused = api(path)
    assert refused.status_code == 429
    assert refused.headers['Retry-After'] == '3600'
    # A second user succeeds under the 10x app-wide ceiling, until the app-wide ceiling is spent.
    assert api(path, uid='uid-2').status_code == 200
    api.spent[('app:app-1', f'{policy}_app')] = app_wide
    app_refused = api(path, uid='fresh-uid')
    assert app_refused.status_code == 429
    assert app_refused.headers['Retry-After'] == '3600'
    assert api.spent[('app:app-1', f'{policy}_app')] == app_wide + 1


@pytest.mark.parametrize(
    'path',
    [CONVERSATIONS, SEARCH, MEMORIES, TASKS, f'{BASE}/user/conversations', f'{BASE}/user/memories'],
)
def test_limiter_outage_refuses_without_touching_the_store(api, path):
    api.limiter.side_effect = redis.exceptions.RedisError('down')
    assert api(path).status_code == 503
    assert api.stores.method_calls == []


@pytest.mark.parametrize(
    'path',
    [CONVERSATIONS, SEARCH, MEMORIES, TASKS, f'{BASE}/user/conversations', f'{BASE}/user/memories'],
)
def test_app_the_user_has_not_enabled_spends_no_quota(api, path):
    api.enabled.return_value = []
    assert api(path).status_code == 403
    api.limiter.assert_not_called()


@pytest.mark.parametrize('path', [CONVERSATIONS, SEARCH])
def test_transcript_segments_have_no_unlimited_value(api, path):
    assert api(path, max_transcript_segments=-1).status_code == 422
    assert api(path, max_transcript_segments=0).status_code == 200


@pytest.mark.parametrize('path', [CONVERSATIONS, MEMORIES, TASKS])
def test_offset_is_bounded(api, path):
    assert api(path, offset=10001).status_code == 422
    assert api(path, offset=10000).status_code == 200


@pytest.mark.parametrize(
    'path,policy,per_user,app_wide',
    [
        (f'{BASE}/user/conversations', 'integration:conversations', 10, 100),
        (f'{BASE}/user/memories', 'integration:memories', 60, 600),
    ],
)
def test_write_quota_is_per_user_and_app_wide(api, path, policy, per_user, app_wide):
    for _ in range(per_user):
        assert api(path).status_code == 200
    assert api(path).status_code == 429
    for number in range(per_user, app_wide):
        assert api(path, uid=f'uid-{number // per_user + 1}').status_code == 200
    assert api(path, uid='fresh-uid').status_code == 429
    assert api.spent[('app:app-1', f'{policy}_app')] == app_wide + 1
