"""HTTP list reads over synthetic source documents, including the historical-deletion path."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded

from database import _client, conversation_sources, rpc_deadline, transcript_multipart
from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import action_items, memories, users
from tests.unit.test_external_list_nested_budget import Snapshot, Store
from utils.daily_summary_validation import DailySummaryUnavailable, read_daily_summary_page
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudget

AT = datetime(2026, 10, 18, tzinfo=timezone.utc)
TASKS = '/v1/action-items?limit=100&completed=false'
IDS = '/v1/action-items/ids?completed=false'
SUMMARIES = '/v1/users/daily-summaries?limit=30&offset=0'
MEMORIES = '/v3/memories?limit='


class SourceStore(Store):
    def __init__(self):
        super().__init__({'users/owner/deleted_conversations/c000': {}})
        self.batches = []
        self.failure = 'slow'

    def get_all(self, refs, **kwargs):
        if '/conversations/' not in refs[0].path or kwargs.get('field_paths') == ['id']:
            return super().get_all(refs, **kwargs)
        fields = kwargs['field_paths']
        self.batches.append([ref.path for ref in refs])
        assert kwargs['retry'] is FIRESTORE_NO_RETRY
        assert 0 < kwargs['timeout'] <= 2
        remaining = rpc_deadline.remaining()
        assert remaining is not None and 0 < remaining <= 24
        assert transcript_multipart.current_read_deadline() is not None
        if self.failure == 'slow' and len(self.batches) == 1:
            raise DeadlineExceeded('slow source batch')
        if self.failure == 'missing' or (self.failure == 'once' and len(self.batches) == 1):
            return []
        return [
            Snapshot(ref.path, {k: row[k] for k in fields if k in row} if (row := self.rows.get(ref.path)) else None)
            for ref in reversed(refs)
        ]


@pytest.fixture
def store(monkeypatch):
    db = SourceStore()
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setenv('MEMORY_V3_CURSOR_SECRET', 'synthetic')
    monkeypatch.setattr(action_items, 'list_cache_ttl_seconds', lambda *args: 0)
    monkeypatch.setattr(action_items, 'lever_enabled', lambda *args: False)
    monkeypatch.setattr(users, 'refresh_recap_learning_refs', lambda uid, rows: rows)
    for i in range(500):
        cid = f'c{i:03}'
        at = AT - timedelta(seconds=i)
        common = dict(id=cid, conversation_id=cid, created_at=at, updated_at=at)
        db.rows[f'users/owner/memories/{cid}'] = dict(
            common, content='Synthetic fact', category='work', data_protection_level='standard', reviewed=False
        )
        if i < 100:
            db.rows[f'users/owner/action_items/{cid}'] = dict(common, completed=False, description='Task')
        if i < 34:
            refs = [{'id': cid}, *[{'id': f'c{j:03}'} for j in range(100 + 10 * i, 110 + 10 * i)]]
            db.rows[f'users/owner/daily_summaries/{cid}'] = dict(
                id=cid, date=(AT - timedelta(days=i)).date().isoformat(), conversation_refs=refs
            )
        if i != 4:  # An explicit absent snapshot still permits the released legacy record.
            db.rows[f'users/owner/conversations/{cid}'] = dict(id=cid, transcript_segments=[])
    db.rows['users/owner/conversations/c001']['v3_text_erased'] = AT
    db.rows['users/owner/conversations/c002']['transcript_segments'] = b'broken'
    db.rows['users/owner/conversations/c003']['pre_pairing_quarantined'] = True
    return db


@pytest.fixture(scope='module')
def api():
    app = FastAPI()
    register_account_gate_handlers(app)
    for module in (action_items, users, memories):
        app.include_router(module.router)
    for route in app.routes:
        for dep in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if dep.name == 'uid':
                app.dependency_overrides[dep.call] = lambda: 'owner'
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(
    'path,count',
    [(IDS, 100), (TASKS, 100), (SUMMARIES, 34), (MEMORIES + '8', 8), (MEMORIES + '200', 200), (MEMORIES + '5000', 500)],
)
def test_owner_pages_retry_a_slow_batch_and_only_serve_verified_rows(store, api, path, count):
    response = api.get(path)
    assert response.status_code == 200, response.text[:200]
    assert 'X-Omi-List-Truncated' not in response.headers
    body = response.json()
    if path == IDS:
        keys = body['ids']
    elif path == TASKS:
        keys = [row['id'] for row in body['action_items']]
    elif path == SUMMARIES:
        keys = [row['id'] for row in body['summaries']]
    else:
        keys = [row['id'] for row in body]
    assert sorted(keys) == [f'c{i:03}' for i in range(4, count)]
    assert store.batches[0] == store.batches[1]
    assert max(map(len, store.batches)) <= 50
    assert len(store.batches) <= 11


def test_cached_tasks_recheck_live_sources(store, api, monkeypatch):
    store.failure = 'once'
    rows = [dict(id=f'c{i:03}', conversation_id=f'c{i:03}', description='Task') for i in range(100)]
    entry = {'body': {'action_items': rows, 'truncated': False, 'has_more': False}, 'etag': '"stale"'}
    monkeypatch.setattr(action_items, 'list_cache_ttl_seconds', lambda: 30)
    monkeypatch.setattr(action_items, 'get_action_items_list_version', lambda uid: 'v1')
    monkeypatch.setattr(action_items, 'read_cached_list', lambda key: entry)
    monkeypatch.setattr(action_items.action_items_db, 'get_action_items', Mock(side_effect=AssertionError))
    response = api.get(TASKS, headers={'If-None-Match': '"stale"'})
    assert response.status_code == 200
    assert [row['id'] for row in response.json()['action_items']] == [f'c{i:03}' for i in range(4, 100)]


@pytest.mark.parametrize('path', [IDS, TASKS, SUMMARIES, MEMORIES + '8'])
def test_persistently_incomplete_batch_cannot_authorize_a_page(store, api, path):
    store.failure = 'missing'
    response = api.get(path)
    assert response.status_code == 503
    assert len(store.batches) == 2


def test_retry_charged_and_bounded_by_the_same_clock(store, monkeypatch):
    now = 0
    budget = ListReadBudget.for_request(None, route='action-item-ids', seconds=2.5, clock=lambda: now)
    timeouts = []

    def slow(refs, *, timeout, **kwargs):
        nonlocal now
        timeouts.append(timeout)
        now += timeout
        raise DeadlineExceeded('slow')

    # A prior request may have bound the shared SDK client to the RPC deadline.
    monkeypatch.setattr(rpc_deadline, 'now', lambda: now)
    monkeypatch.setattr(transcript_multipart, 'monotonic', lambda: now)
    store._firestore_api = SimpleNamespace(batch_get_documents=slow)
    rpc_deadline.bind_firestore_client(store)
    monkeypatch.setattr(store, 'get_all', store._firestore_api.batch_get_documents)
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.withheld_sources('owner', {f'c{i:03}' for i in range(100)}, client=store, budget=budget)
    assert timeouts == [2, 0.5]
    assert budget.docs_scanned == 100


@pytest.mark.parametrize('path', [MEMORIES + '8', MEMORIES + '5000', TASKS, SUMMARIES, IDS])
def test_owner_list_isolates_unreadable_source(store, api, path):
    store.failure = None
    store.rows['users/owner/conversations/c005'].update(
        _recovery_transcript_decoded=False, claims=[{'conversation_id': 'c006'}]
    )
    response = api.get(path)
    if path == IDS:
        # Clients treat a missing ID as a deletion, so a partial census is unsafe.
        assert response.status_code == 503 and 'ids' not in response.json()
        return
    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    body = response.json()
    if path == TASKS:
        assert body['truncated'] and body['has_more']
        rows = body['action_items']
    elif path == SUMMARIES:
        rows = body['summaries']
    else:
        assert 'X-Omi-Memory-Next-Cursor' not in response.headers
        rows = body
    keys = {row['id'] for row in rows}
    assert {'c004', 'c006', 'c007'} <= keys
    assert keys.isdisjoint({'c000', 'c001', 'c002', 'c003', 'c005'})
    if path == MEMORIES + '5000':
        assert 'c499' in keys


def test_unreadable_redirect_target_on_plain_memory_page(store, api):
    store.failure = None
    store.rows['users/owner/conversations/c005']['sync_merged_into'] = 'c006'
    store.rows['users/owner/conversations/c006']['_recovery_transcript_decoded'] = False
    response = api.get(MEMORIES + '8')
    assert response.status_code == 200
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert {row['id'] for row in response.json()} == {'c004', 'c007'}


def test_recap_reader_without_truncation_support_stays_strict(store):
    store.failure = None
    store.rows['users/owner/conversations/c005']['_recovery_transcript_decoded'] = False
    with pytest.raises(DailySummaryUnavailable):
        read_daily_summary_page('owner', limit=30, offset=0)
