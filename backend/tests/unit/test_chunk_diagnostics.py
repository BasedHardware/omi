import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import PermissionDenied
from google.cloud import firestore_admin_v1

from database import chunk_diagnostics as store
from routers import device_diagnostics as route


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('MOBILE_CHUNK_DIAGNOSTICS_ENABLED', 'true')
    rule = route.omi_flags.FlagRule(
        key='mobile-private-chunk-diagnostics', active=True, allow_uids=frozenset({'owner'}), surfaces=('mobile',)
    )
    monkeypatch.setattr(route.omi_flags, 'snapshot', lambda: route.omi_flags.Snapshot(1, {rule.key: rule}))
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.chunk_upload_uid] = lambda: 'owner'
    return TestClient(app)


def page():
    now = int(time.time() * 1000)
    return dict(
        version=1,
        window=now // 43200000,
        since_ms=now - 1,
        observed_ms=now,
        platform='ios',
        report_id='a' * 64,
        page=0,
        pages=1,
        omitted=0,
        health={},
        chunks=[dict(key='b' * 64, start_ms=now - 1, end_ms=now, state='uploaded', estimated=False)],
    )


@pytest.mark.parametrize(
    'location,extra',
    [
        ('root', {'uid': 'secret'}),
        ('health', {'description': 'secret'}),
        ('chunk', {'transcript': 'secret'}),
        ('chunk', {'receipt': 'secret'}),
        ('chunk', {'state': 'secret'}),
        ('chunk', {'start_ms': 'secret'}),
    ],
)
def test_rejects_content_without_echo_or_storage(client, monkeypatch, location, extra):
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    data = page()
    target = {'root': data, 'health': data['health'], 'chunk': data['chunks'][0]}[location]
    target.update(extra)
    response = client.post('/v1/mobile/chunk-diagnostics', json=data)
    assert response.status_code == 422
    assert 'secret' not in response.text
    save.assert_not_called()


@pytest.mark.parametrize(
    'field', ['since_ms', 'start_ms', 'end_ms', 'sealed_ms', 'phone_confirmed_ms', 'phone_accepted_ms']
)
def test_rejects_out_of_window_times(client, monkeypatch, field):
    data = page()
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    target = data if field == 'since_ms' else data['chunks'][0]
    target[field] = (
        data['observed_ms'] - 31 * 86400000 if field in ('since_ms', 'start_ms') else data['observed_ms'] + 1
    )
    assert client.post('/v1/mobile/chunk-diagnostics', json=data).status_code == 422
    save.assert_not_called()


def test_owner_from_auth_and_bounded_body(client, monkeypatch):
    data = page()
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    assert client.post('/v1/mobile/chunk-diagnostics', json=data).status_code == 201
    save.assert_called_once_with('owner', data)
    assert client.post('/v1/mobile/chunk-diagnostics', content=b'x' * 131073).status_code == 413


def test_upload_disabled_by_default(client, monkeypatch):
    monkeypatch.delenv('MOBILE_CHUNK_DIAGNOSTICS_ENABLED')
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    assert client.post('/v1/mobile/chunk-diagnostics', json=page()).status_code == 503
    save.assert_not_called()


def test_upload_needs_server_enrollment(client, monkeypatch):
    monkeypatch.setattr(route.omi_flags, 'snapshot', lambda: route.omi_flags.EMPTY)
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    assert client.post('/v1/mobile/chunk-diagnostics', json=page()).status_code == 403
    save.assert_not_called()


@pytest.mark.parametrize('state', ['STATE_UNSPECIFIED', 'CREATING', 'READ_DENIED'])
def test_upload_waits_for_active_retention(client, monkeypatch, state):
    db = Mock(_database_string='projects/data-plane/databases/named')
    schema = Mock()
    if state == 'READ_DENIED':
        schema.get_field.side_effect = PermissionDenied('field read denied')
    else:
        schema.get_field.return_value = firestore_admin_v1.Field(ttl_config={'state': state})
    monkeypatch.setattr(store, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(store, '_schema_client', lambda: schema)
    assert client.post('/v1/mobile/chunk-diagnostics', json=page()).status_code == 503
    schema.get_field.assert_called_once_with(
        request={
            'name': 'projects/data-plane/databases/named/collectionGroups/mobile_chunk_diagnostics/fields/expires_at'
        },
        timeout=2,
        retry=None,
    )
    db.collection.assert_not_called()


def test_named_support_only(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    lookup = Mock(return_value={'report': None, 'next': None})
    monkeypatch.setattr(store, 'read_page', lookup)
    data = {'uid': 'owner', 'window': 15}
    assert (
        client.post('/v1/admin/chunk-diagnostics/lookup', json=data, headers={'X-Admin-Key': 'test-key'}).status_code
        == 403
    )
    lookup.assert_not_called()
    response = client.post(
        '/v1/admin/chunk-diagnostics/lookup', json=data, headers={'X-Admin-Key': 'test-key', 'X-Admin-User': 'support'}
    )
    assert response.status_code == 200 and response.json() == {'report': None, 'next': None}
    lookup.assert_called_once()
    assert lookup.call_args.args[:3] == ('owner', 15, None)


def test_owner_scoped_projection_keeps_server_and_phone_clocks_separate(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')

    def snap(key, **fields):
        return SimpleNamespace(id=key, to_dict=lambda: fields)

    db = Mock()
    db.get_all.side_effect = [
        [
            snap('bp_a', owner_id='owner', content_id='content', accepted_at=10),
            snap('bp_b', owner_id='foreign', content_id='other'),
        ],
        [snap('content', status='completed', completed_at=12.125)],
    ]
    monkeypatch.setattr(store, 'get_sync_job', lambda _: {'uid': 'foreign', 'status': 'completed', 'completed_at': 30})
    assert store.server_evidence(db, 'owner', {'bp_a', 'bp_b', 'legacy'}) == {
        'bp_a': {'accepted_ms': 10000, 'content_processed': True, 'processed_ms': 12125}
    }
    assert all('result' not in call.kwargs['field_paths'] for call in db.get_all.call_args_list)


def test_firestore_page_replay_lookup_pagination_and_expiry(monkeypatch):
    import os
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from google.cloud import firestore

    if not os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:', '[::1]:')):
        pytest.skip('requires loopback Firestore emulator')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    schema = Mock()
    schema.get_field.return_value = firestore_admin_v1.Field(ttl_config={'state': 'ACTIVE'})
    monkeypatch.setattr(store, '_schema_client', lambda: schema)
    db = firestore.Client(project='demo-chunk-diagnostics')
    monkeypatch.setattr(store, 'get_data_plane_firestore_client', lambda: db)
    uid = uuid4().hex
    payload = page()
    now = datetime.now(timezone.utc)
    handle = 'bp_' + uuid4().hex + uuid4().hex
    payload['chunks'][0]['receipt'] = handle
    intake = store.FirestoreTransaction.intake_reference(db, 'batch_pipeline_dev', handle)
    intake.set({'owner_id': uid, 'content_id': 'fixture-content', 'accepted_at': 100})
    ledger = store.sync_content_reference(db, uid, 'fixture-content')
    ledger.set({'status': 'pending'})
    store.save_page(uid, payload)
    pending_row = store.read_page(uid, payload['window'], None, now)['report']['chunks'][0]
    assert pending_row['server'] == {'accepted_ms': 100000}
    ledger.set({'status': 'completed', 'completed_at': 120.125, 'result': 'private fixture'})
    completed_row = store.read_page(uid, payload['window'], None, now)['report']['chunks'][0]
    assert completed_row['server'] == {'accepted_ms': 100000, 'processed_ms': 120125, 'content_processed': True}
    assert 'phone_confirmed_ms' not in completed_row and 'receipt' not in completed_row
    store.save_page(uid, payload)
    second = {**payload, 'observed_ms': payload['observed_ms'] - 1, 'chunks': []}
    store.save_page(uid, second)
    assert len(list(store.reports(db, uid).stream())) == 2
    first = store.read_page(uid, payload['window'], None, now)
    assert first['next'] and first['report']
    following = store.read_page(uid, payload['window'], first['next'], now)
    assert following['next'] is None and following['report'] != first['report']
    assert store.read_page(uid, payload['window'], None, now + timedelta(days=31))['report'] is None
    assert store.read_page('different-owner', payload['window'], None, now)['report'] is None


def test_route_serializes_phone_intervals_and_rejects_extra_or_overlapping_fields(client, monkeypatch):
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    data = page()
    observation = dict(
        interval_id='a' * 64,
        start_ms=data['since_ms'],
        end_ms=data['observed_ms'],
        mode='phone_live',
        app_state='paused',
        network='wifi',
        rss_start_bytes=12345,
        rss_end_bytes=12350,
        wal_written_bytes=0,
        batch_body_attempted_bytes=0,
        ble_bytes=0,
        websocket_bytes=10,
    )
    data['phone_intervals'] = [observation]
    assert client.post('/v1/mobile/chunk-diagnostics', json=data).status_code == 201
    save.assert_called_once_with('owner', data)
    for intervals in ([observation, observation], [dict(observation, path='secret')]):
        response = client.post('/v1/mobile/chunk-diagnostics', json=dict(data, phone_intervals=intervals))
        assert response.status_code == 422
        assert 'secret' not in response.text
    assert client.post('/v1/mobile/chunk-diagnostics', json=dict(data, page=1, pages=2)).status_code == 422
    assert save.call_count == 1


def test_counts_distinguish_upload_only_from_observed_zero(client, monkeypatch):
    data = page()
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    end = data['observed_ms']
    data['since_ms'] = end - 30000
    counts = dict(persisted_frames=0, upload_attempts=0, receipts=0, pending_ranges=0, pending_wals=0)
    data['capture_intervals'] = [
        dict(counts, start_ms=end - 30000, end_ms=end - 15000, ble_frames=0),
        dict(counts, start_ms=end - 15000, end_ms=end, receipts=1),
    ]
    assert client.post('/v1/mobile/chunk-diagnostics', json=data).status_code == 201
    save.assert_called_once_with('owner', data)


@pytest.mark.parametrize(
    'extra', [{'audio': 'secret'}, {'receipts': -1}, {'ble_frames': True}, {'start_ms': 1}, {'pending_ranges': 2**31}]
)
def test_capture_counts_are_strict_and_bounded(client, monkeypatch, extra):
    data = page()
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    row = dict(start_ms=data['since_ms'], end_ms=data['observed_ms'], persisted_frames=1, upload_attempts=1, receipts=0)
    data['capture_intervals'] = [{**row, **extra}]
    response = client.post('/v1/mobile/chunk-diagnostics', json=data)
    assert response.status_code == 422
    assert 'secret' not in response.text
    save.assert_not_called()


def test_capture_counts_require_disjoint_first_page_intervals(client, monkeypatch):
    data = page()
    save = Mock()
    monkeypatch.setattr(store, 'save_page', save)
    row = dict(start_ms=data['since_ms'], end_ms=data['observed_ms'], persisted_frames=1, upload_attempts=1, receipts=0)
    data['capture_intervals'] = [row, row]
    assert client.post('/v1/mobile/chunk-diagnostics', json=data).status_code == 422
    data.update(page=1, pages=2, capture_intervals=[row])
    assert client.post('/v1/mobile/chunk-diagnostics', json=data).status_code == 422
    save.assert_not_called()
