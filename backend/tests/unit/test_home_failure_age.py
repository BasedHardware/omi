"""Unresolved failures stay visible and actionable regardless of capture age."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import processing_attention as store
from models.conversation import Conversation
from routers import pending_work as routes
from utils.conversations import home_step

NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=8)
RECENT = NOW - timedelta(days=6)
CONTENT = {'title': 'Lunch with the team', 'overview': 'We talked.'}
EMPTY = {'title': '', 'overview': ''}


@pytest.fixture(autouse=True)
def default_switches(monkeypatch):
    for name in (
        'HOME_FAILURE_AGE_CUTOFF_ENABLED',
        'HOME_FAILURE_AGE_CUTOFF_SECONDS',
        'HOME_STEP_PROJECTION',
        'HOME_PROCESSING_MAX_AGE_SECONDS',
    ):
        monkeypatch.delenv(name, raising=False)


def row(at=OLD, structured=CONTENT, **updates):
    base = {
        'id': 'a',
        'status': 'completed',
        'created_at': at,
        'started_at': at,
        'finished_at': at + timedelta(minutes=10),
        'structured': dict(structured),
    }
    base.update(updates)
    return base


FAILURES = {
    'dead_letter': {'finalization_status': 'dead_letter'},
    'summary_retryable': {'summary_retryable': True},
    'record_upload_failed': {'record_upload_failed': True},
    'stranded_processing': {'status': 'processing'},
    'failed_status': {'status': 'failed'},
}


@pytest.mark.parametrize('failure', sorted(FAILURES))
@pytest.mark.parametrize('at', [OLD, RECENT])
def test_failure_keeps_status_and_retryability(failure, at):
    data = row(at=at, **FAILURES[failure])
    assert home_step.project(data) == {**data, 'home_step': 'failed'}


@pytest.mark.parametrize('content', [CONTENT, EMPTY])
def test_old_v3_failure_is_never_completed_or_hidden(content):
    data = row(structured=content, status='failed', v3_derived=True, tile_state='failed', summary_retryable=True)
    wire = Conversation.model_validate(home_step.project(data)).model_dump(mode='json')
    assert wire['home_step'] == wire['status'] == wire['tile_state'] == 'failed'
    assert wire['summary_retryable']
    assert not wire.get('home_hidden')


def test_late_upload_failed_today_keeps_its_failure():
    data = row(created_at=NOW, finalization_status='dead_letter', summary_retryable=True)
    assert home_step.project(data) == {**data, 'home_step': 'failed'}


def test_v3_failed_tile_with_completed_capture_is_not_ready():
    assert home_step.project(row(v3_derived=True, tile_state='failed'))['home_step'] == 'failed'


def test_home_step_projection_off_leaves_the_row_alone(monkeypatch):
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'off')
    data = row(status='failed', tile_state='failed')
    assert home_step.project(data) == data


def attention_client(monkeypatch, items, claims=None):
    claims = claims or {}
    collection = Mock()
    collection.where.return_value = collection
    collection.limit.return_value = collection
    snapshots = []
    conversations = {}
    for item in items:
        snapshot = Mock()
        snapshot.to_dict.side_effect = lambda item=item: dict(item)
        snapshots.append(snapshot)
        conv = Mock(exists=True)
        conv.to_dict.return_value = row(at=OLD, structured={'title': 'Minimum', 'overview': ''})
        claim = claims.get(item['conversation_id'])
        claim_snapshot = Mock(exists=claim is not None)
        claim_snapshot.to_dict.return_value = claim
        conversations[item['conversation_id']] = Mock()
        conversations[item['conversation_id']].get.return_value = conv
        conversations[item['conversation_id']].collection.return_value.document.return_value.get.return_value = (
            claim_snapshot
        )
    collection.stream.return_value = snapshots
    monkeypatch.setattr(store, 'items_ref', lambda uid, **kwargs: collection)
    client = Mock()
    client.collection.return_value.document.return_value.collection.return_value.document.side_effect = (
        conversations.get
    )
    return client, snapshots


def item(cid, created_at, **updates):
    base = {
        'id': cid,
        'conversation_id': cid,
        'generation': '0:0:',
        'active': True,
        'seen': False,
        'retryable': True,
        'failure_code': 'processing_failed',
        'created_at': created_at,
        'retry': {'state': 'none', 'operation_id': None},
    }
    base.update(updates)
    return base


def test_activity_and_badge_include_old_unresolved_items(monkeypatch, no_deletion_markers):
    items = [item('old', OLD), item('late', NOW), item('recent', RECENT)]
    for entry in items:
        entry.update(kind='conversation_summary_failed', started_at=OLD, duration_seconds=60)
    client, snapshots = attention_client(monkeypatch, items)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store, 'pending_conversations', lambda uid: [])
    monkeypatch.setattr(routes.sync_jobs, 'pending_sync_jobs', lambda *a, **k: [])
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'owner'
    http = TestClient(app)
    assert http.get('/v1/pending-work').json()['attention_unseen_count'] == 3
    page = http.get('/v1/attention-items').json()
    assert [entry['id'] for entry in page['items']] == ['old', 'late', 'recent']
    assert page['unseen_count'] == 3
    for snapshot in snapshots:
        snapshot.reference.update.assert_not_called()


def pending(monkeypatch, rows):
    def query_for(*, filter):
        def matches(data):
            value = data.get(filter.field_path)
            if value is None:
                return False
            return value in filter.value if filter.op_string == 'in' else value > filter.value

        query = Mock()
        query.limit.return_value = query
        query.stream.side_effect = lambda: [
            SimpleNamespace(id=cid, to_dict=lambda data=data: data) for cid, data in rows.items() if matches(data)
        ]
        return query

    collection = Mock()
    collection.where.side_effect = query_for
    client = Mock()
    client.collection.return_value.document.return_value.collection.return_value = collection
    monkeypatch.setattr(store, 'db', client)
    return {entry['id']: entry.get('home_step') for entry in store.pending_conversations('owner')}


def test_pending_work_keeps_aged_and_recent_failures(monkeypatch):
    rows = {
        'old': row(status='processing'),
        'recent': row(at=RECENT, status='processing'),
        'live': row(at=NOW - timedelta(minutes=30), status='processing'),
    }
    assert pending(monkeypatch, rows) == {
        'conv:old': 'failed',
        'conv:recent': 'failed',
        'conv:live': 'writing_notes',
    }


def test_old_failure_cutoff_only_counts_unresolved_attention_since_its_last_failure(monkeypatch):
    items = [item('old', OLD), item('recent-retry', OLD), item('late-upload', NOW)]
    claims = {'recent-retry': {'state': 'failed', 'operation_id': 'op', 'completed_at': NOW}}
    client, _ = attention_client(monkeypatch, items, claims)
    aged = home_step.PROCESSING_AGE_TOTAL.labels(reason='aged_unresolved')
    before = aged._value.get()
    assert len(store.list_items('owner', firestore_client=client)) == 3
    assert aged._value.get() == before + 1
    monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_ENABLED', 'false')
    assert len(store.list_items('owner', firestore_client=client)) == 3
    assert aged._value.get() == before + 1
