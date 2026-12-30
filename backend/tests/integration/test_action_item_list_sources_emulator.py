"""Task lists check the same sources as the single read, over real Firestore projections; loopback only."""

from datetime import date, datetime, timedelta, timezone
import os
from unittest.mock import Mock
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client
from routers import action_items, candidates, developer
from testing.hermetic_network import block_local_redis, block_outbound_network
from utils.mcp_server.handlers import action_items as mcp
from utils.open_loops import daily
from utils.retrieval.tool_services import action_items as service
from utils.retrieval.tools import action_item_tools as tools
from utils.task_intelligence import candidate_service

HEADERS = {'X-Account-Generation': '3'}
TEXT = 'Pay the plumber'
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def person(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if urlparse(f'//{host}').hostname not in {'localhost', '127.0.0.1', '::1'}:
        pytest.fail('A loopback Firestore emulator is required')
    db = firestore.Client(project='demo-list-sources', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', db)
    monkeypatch.setenv('MEMORY_ENABLED', 'on')
    monkeypatch.setenv('OMI_PINECONE_ENABLED', 'false')
    for name in ('_dispatch_task_integration', '_sync_task_reminder'):
        monkeypatch.setattr(candidate_service, name, Mock())
    uid = uuid4().hex
    user = db.collection('users').document(uid)
    user.collection('task_intelligence_control').document('state').set({'account_generation': 3})
    for source in ('a', 'b'):
        user.collection('conversations').document(source).set({'id': source, 'status': 'completed'})
    app = FastAPI()
    for module in (action_items, candidates, developer):
        app.include_router(module.router)
    for route in app.routes:
        if isinstance(route, APIRoute):
            for dependency in route.dependant.dependencies:
                if dependency.name == 'uid':
                    app.dependency_overrides[dependency.call] = lambda: uid
    app.dependency_overrides[developer.get_api_key_auth] = lambda: developer.ApiKeyAuth(uid, ['action_items:read'])
    with block_outbound_network(), block_local_redis(), TestClient(app) as client:
        yield client, user, uid
    db.close()


def accept(client, *sources):
    proposal = {
        'subject_kind': 'task',
        'proposed_action': 'create',
        'task_change': {'description': TEXT},
        'capture_confidence': 0.9,
        'ownership_confidence': 0.9,
        'source_surface': 'conversation',
        'evidence_refs': [{'kind': 'conversation', 'scope': 'canonical', 'id': source} for source in sources],
    }
    made = client.post('/v1/candidates', headers={**HEADERS, 'Idempotency-Key': 'capture'}, json=proposal)
    assert made.status_code == 200, made.text
    done = client.post(f"/v1/candidates/{made.json()['candidate_id']}/accept", headers=HEADERS, json={})
    assert done.status_code == 200, done.text
    return done.json()['task_id']


def remove(user, source, **merge):
    user.collection('deleted_conversations').document(source).set({'id': source, **merge})


def shown(client, uid, task_id):
    rows = lambda path: [row['id'] for row in client.get(path).json()['action_items']]
    tool = lambda arguments: [row['id'] for row in mcp.get_action_items(uid, arguments)['action_items']]
    config = {'configurable': {'user_id': uid}}
    return {
        'list': task_id in rows('/v1/action-items'),
        'open list': task_id in rows('/v1/action-items?completed=false'),
        'ids': task_id in client.get('/v1/action-items/ids?completed=false').json()['ids'],
        'developer': task_id in [row['id'] for row in client.get('/v1/dev/user/action-items').json()],
        'mcp': task_id in tool({}),
        'mcp changes': task_id in tool({'updated_since': '2020-01-01T00:00:00Z'}),
        'mcp search': bool(mcp.search_action_items(uid, {'query': 'plumber'})['action_items']),
        'service': TEXT in service.get_action_items_text(uid),
        'daily': task_id in [row['task_id'] for row in daily.open_tasks_view(uid, date.today(), None)],
        'chat': TEXT in tools.get_action_items_tool.invoke({}, config=config),
    }


@pytest.mark.parametrize(
    ('sources', 'removed', 'merge', 'visible'),
    [
        ('a', '', {}, True),
        ('a', 'a', {}, False),
        ('ab', 'a', {}, True),
        ('ab', 'ab', {}, False),
        ('a', 'a', {'sync_merged_into': 'b'}, True),
    ],
)
def test_lists_and_single_read_agree(person, sources, removed, merge, visible):
    client, user, uid = person
    task_id = accept(client, *sources)
    assert user.collection('action_items').document(task_id).get().to_dict().get('conversation_id') is None
    for source in removed:
        remove(user, source, **merge)
    assert client.get(f'/v1/action-items/{task_id}').status_code == (200 if visible else 404)
    seen = shown(client, uid, task_id)
    assert seen == dict.fromkeys(seen, visible)


SOURCED = {'description': TEXT, 'created_at': NOW, 'provenance': [{'kind': 'conversation', 'id': 'a'}]}


def test_rows_without_a_completed_field_are_checked_too(person):
    client, user, _ = person
    user.collection('action_items').document('legacy').set(SOURCED)
    assert [row['id'] for row in client.get('/v1/action-items').json()['action_items']] == ['legacy']
    remove(user, 'a')
    assert client.get('/v1/action-items').json()['action_items'] == []


def test_rows_behind_many_removed_ones_are_checked_too(person):
    client, user, _ = person
    rows = user.collection('action_items')
    for index in range(40):
        rows.document(f'gone-{index}').set(
            {'description': TEXT, 'completed': False, 'deleted': True, 'due_at': NOW + timedelta(minutes=index)}
        )
    rows.document('last').set({**SOURCED, 'completed': False, 'due_at': NOW + timedelta(days=1)})
    path = '/v1/action-items?limit=1&due_start_date=2026-11-01T00:00:00Z'
    assert [row['id'] for row in client.get(path).json()['action_items']] == ['last']
    remove(user, 'a')
    assert client.get(path).json()['action_items'] == []


def test_list_response_stays_lean(person):
    client, _, _ = person
    accept(client, 'a')
    [row] = client.get('/v1/action-items').json()['action_items']
    assert row['provenance'] == []
