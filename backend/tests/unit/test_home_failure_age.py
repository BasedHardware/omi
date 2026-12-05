"""Failures past Home's age cutoff stop presenting as failures (read time only, hermetic)."""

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


def aged_count():
    return home_step.PROCESSING_AGE_TOTAL.labels(reason='aged_out')._value.get()


@pytest.mark.parametrize('failure', sorted(FAILURES))
def test_old_failure_with_content_presents_ready(failure):
    data = row(**FAILURES[failure])
    assert home_step.classify(data) == 'failed'  # Storage-facing classification is unchanged.
    before = aged_count()
    projected = home_step.project(data)
    assert projected['home_step'] == 'ready'
    # No released client may still draw a failure, a retry or a processing chip.
    assert projected['status'] == 'completed'
    assert projected['summary_retryable'] is False
    assert aged_count() == before + 1
    assert data['status'] == FAILURES[failure].get('status', 'completed')  # Input row not mutated.


@pytest.mark.parametrize('failure', sorted(FAILURES))
def test_recent_failure_still_presents_failed(failure):
    data = row(at=RECENT, **FAILURES[failure])
    projected = home_step.project(data)
    assert projected['home_step'] == 'failed'
    assert projected['status'] == data['status']


@pytest.mark.parametrize('failure', ['dead_letter', 'failed_status', 'stranded_processing'])
def test_old_empty_failure_is_hidden_noise(failure):
    projected = home_step.project(row(structured=EMPTY, **FAILURES[failure]))
    assert projected['home_step'] == 'noise'


def test_transcript_or_user_title_counts_as_content():
    segments = [{'text': 'hello', 'start': 0, 'end': 1}]
    assert (
        home_step.project(row(structured=EMPTY, status='failed', transcript_segments=segments))['home_step'] == 'ready'
    )
    assert home_step.project(row(structured=EMPTY, status='failed', user_title='Mine'))['home_step'] == 'ready'


def test_old_untranscribed_capture_past_its_wait_is_noise():
    data = row(structured=EMPTY)
    assert home_step.classify(data) == 'failed'
    assert home_step.project(data)['home_step'] == 'noise'


@pytest.mark.parametrize('value', ['false', 'off', '0'])
@pytest.mark.parametrize('failure', sorted(FAILURES))
def test_kill_switch_restores_failed(monkeypatch, value, failure):
    monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_ENABLED', value)
    data = row(**FAILURES[failure])
    before = aged_count()
    projected = home_step.project(data)
    assert projected['home_step'] == 'failed'
    assert projected['status'] == data['status']
    assert aged_count() == before


def test_cutoff_is_configurable_and_invalid_values_keep_seven_days(monkeypatch):
    data = row(at=NOW - timedelta(days=2), summary_retryable=True)
    monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_SECONDS', str(86400))
    assert home_step.project(data)['home_step'] == 'ready'
    for invalid in ('0', '-5', 'soon'):
        monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_SECONDS', invalid)
        assert home_step.project(data)['home_step'] == 'failed'
        assert home_step.project(row(summary_retryable=True))['home_step'] == 'ready'


def test_v3_failed_tile_ages_out_to_done():
    data = row(v3_derived=True, tile_state='failed')
    projected = home_step.project(data)
    assert projected['tile_state'] == 'done'
    assert projected['home_step'] == 'ready'
    assert 'home_hidden' not in projected
    assert data['tile_state'] == 'failed'
    wire = Conversation.model_validate(projected).model_dump(mode='json')
    assert wire['tile_state'] == 'done'


def test_empty_v3_failed_tile_is_hidden():
    projected = home_step.project(row(structured=EMPTY, v3_derived=True, tile_state='failed'))
    assert projected['tile_state'] == 'done'
    assert projected['home_step'] == 'noise'
    assert projected['home_hidden'] is True


def test_recent_v3_failed_tile_and_kill_switch_keep_failed(monkeypatch):
    assert home_step.project(row(at=RECENT, v3_derived=True, tile_state='failed'))['tile_state'] == 'failed'
    monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_ENABLED', 'false')
    assert home_step.project(row(v3_derived=True, tile_state='failed'))['tile_state'] == 'failed'


def test_home_step_projection_off_leaves_the_row_alone(monkeypatch):
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'off')
    data = row(status='failed', tile_state='failed')
    assert home_step.project(data) == data


def test_old_ready_rows_are_untouched():
    data = row()
    before = aged_count()
    assert home_step.project(data)['home_step'] == 'ready'
    assert aged_count() == before


@pytest.mark.parametrize('status', ['processing', 'merging'])
def test_aged_stranded_processing_row_is_completed_on_the_wire(status):
    projected = home_step.project(row(status=status, summary_retryable=True))
    assert projected['status'] == 'completed'
    assert projected['summary_retryable'] is False
    assert home_step.project(row(at=RECENT, status=status))['status'] == status


def test_aged_failure_serializes_as_completed():
    wire = Conversation.model_validate(home_step.project(row(status='failed'))).model_dump(mode='json')
    assert wire['status'] == 'completed'
    assert wire['home_step'] == 'ready'


# Attention items: filtered at read time, never written.


def attention_client(monkeypatch, items, claims=None):
    claims = claims or {}
    collection = Mock()
    collection.where.return_value = collection
    collection.limit.return_value = collection
    snapshots = []
    conversations = {}
    for item in items:
        snapshot = Mock()
        snapshot.to_dict.return_value = dict(item)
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


def test_attention_items_are_filtered_by_age_without_writes(monkeypatch):
    items = [
        item('old', OLD),
        item('old-iso', OLD.isoformat().replace('+00:00', 'Z')),
        item('recent', RECENT),
        item('old-running', OLD, retry={'state': 'in_progress'}),
        item('old-recent-retry', OLD),
        item('old-old-retry', OLD),
    ]
    claims = {
        'old-running': {
            'state': 'in_progress',
            'operation_id': 'op1',
            'created_at': OLD,
            'lease_expires_at': NOW + timedelta(minutes=30),
        },
        'old-recent-retry': {'state': 'failed', 'operation_id': 'op2', 'created_at': RECENT, 'completed_at': RECENT},
        'old-old-retry': {'state': 'failed', 'operation_id': 'op3', 'created_at': OLD, 'completed_at': OLD},
    }
    client, snapshots = attention_client(monkeypatch, items, claims)
    before = aged_count()
    shown = store.list_items('owner', firestore_client=client, hide_aged=True)
    assert [entry['id'] for entry in shown] == ['recent', 'old-running', 'old-recent-retry']
    assert aged_count() == before + 3
    for snapshot in snapshots:
        snapshot.reference.update.assert_not_called()
    # Unfiltered readers (retry-all, seen-all) still see every active item.
    client, _ = attention_client(monkeypatch, items, claims)
    assert len(store.list_items('owner', firestore_client=client)) == len(items)


def test_expired_retry_lease_does_not_keep_an_old_item_visible(monkeypatch):
    claims = {
        'stale': {
            'state': 'in_progress',
            'operation_id': 'op',
            'created_at': OLD,
            'lease_expires_at': OLD + timedelta(minutes=30),
        },
        'live': {
            'state': 'in_progress',
            'operation_id': 'op2',
            'created_at': OLD,
            'lease_expires_at': NOW + timedelta(minutes=30),
        },
    }
    items = [item('stale', OLD, retry={'state': 'in_progress'}), item('live', OLD, retry={'state': 'in_progress'})]
    client, _ = attention_client(monkeypatch, items, claims)
    assert [entry['id'] for entry in store.list_items('owner', firestore_client=client, hide_aged=True)] == ['live']


def test_hidden_aged_items_count_toward_the_read_limit(monkeypatch):
    items = [item(f'old{index}', OLD) for index in range(3)] + [item('recent', RECENT)]
    client, snapshots = attention_client(monkeypatch, items)
    assert store.list_items('owner', limit=2, firestore_client=client, hide_aged=True) == []
    # The bounded read stopped after two candidates instead of walking every aged item.
    assert sum(snapshot.to_dict.called for snapshot in snapshots) == 2


def test_expired_and_resolved_items_also_count_toward_the_hidden_read_limit(monkeypatch):
    permanent = {'retryable': False, 'failure_code': 'recovery_structure_unavailable'}
    items = [item(f'expired{index}', OLD, **permanent) for index in range(3)] + [item('recent', RECENT)]
    client, snapshots = attention_client(monkeypatch, items)
    monkeypatch.setattr(store, 'run_transactional', lambda *args, **kwargs: True)  # The expiry write succeeds.
    assert store.list_items('owner', limit=2, firestore_client=client, hide_aged=True) == []
    assert sum(snapshot.to_dict.called for snapshot in snapshots) == 2
    # Without hide_aged the existing read keeps its old contract: expired items do not count.
    client, _ = attention_client(monkeypatch, items)
    assert [entry['id'] for entry in store.list_items('owner', limit=2, firestore_client=client)] == ['recent']


def test_attention_kill_switch_shows_old_items(monkeypatch):
    monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_ENABLED', 'false')
    client, _ = attention_client(monkeypatch, [item('old', OLD)])
    assert [entry['id'] for entry in store.list_items('owner', firestore_client=client, hide_aged=True)] == ['old']


def test_presentation_routes_hide_aged_attention_items(monkeypatch):
    calls = []

    class Listed(Exception):
        pass

    def list_items(uid, **kwargs):
        calls.append(kwargs)
        if len(calls) == 3:
            raise Listed  # Retry-all's item source is all this test needs; stop before its Firestore batch.
        return []

    monkeypatch.setattr(store, 'list_items', list_items)
    monkeypatch.setattr(store, 'pending_conversations', lambda uid: [])
    monkeypatch.setattr(routes.sync_jobs, 'pending_sync_jobs', lambda *a, **k: [])
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: 'owner'
    client = TestClient(app)
    assert client.get('/v1/attention-items').status_code == 200
    assert client.get('/v1/pending-work').status_code == 200
    with pytest.raises(Listed):
        client.post('/v1/attention-items/retry-all', json={'idempotency_key': 'k'})
    assert [call.get('hide_aged') for call in calls] == [True, True, True]


# Pending work: a stranded processing row past the cutoff is not offered as a failure.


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


def test_pending_work_drops_aged_failures_and_keeps_recent(monkeypatch):
    rows = {
        'old': row(status='processing'),
        'recent': row(at=RECENT, status='processing'),
        'live': row(at=NOW - timedelta(minutes=30), status='processing'),
    }
    assert pending(monkeypatch, rows) == {'conv:recent': 'failed', 'conv:live': 'writing_notes'}
    monkeypatch.setenv('HOME_FAILURE_AGE_CUTOFF_ENABLED', 'false')
    assert pending(monkeypatch, rows) == {
        'conv:old': 'failed',
        'conv:recent': 'failed',
        'conv:live': 'writing_notes',
    }
