"""Authenticated rollback-read guard for the completed Go binding comparison."""

from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.cloud import firestore
import pytest

from database import conversation_finalization_jobs as jobs_db
from routers import conversations
from tests.integration.test_sync_reprocess_emulator import loopback_only_network, store  # noqa: F401
from utils.conversations import workerd_finalization_status

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('handed_back', [False, True], ids=['go-owns', 'python-handback'])
def test_status_route_requires_folded_job_binding(store, monkeypatch, handed_back):  # noqa: F811
    client, uid, _ = store
    cid = 'capture'
    row = client.document(f'users/{uid}/conversations/{cid}')
    job_id = 'sync_canonical_fixture_job'
    custody = {
        'job_id': job_id,
        'uid': uid,
        'conversation_id': cid,
        'generation': 'conversation_v1',
        'processing_trigger': 'sync_update',
        'finalization_engine': 'go',
        'finalization_owner_epoch': 2,
        'finalization_revision': 1,
        'status': 'completed',
        'fanout_status': 'completed',
        'terminal_outcome': 'success',
        'go_fanout_sync_revision': 1,
    }
    if handed_back:
        custody['handed_back_sync_revision'] = 1
    row.set(
        {
            'id': cid,
            'status': 'completed',
            'data_protection_level': 'standard',
            'sync_content_revision': 1,
            'finalization_job_id': job_id,
            'finalization_engine': 'python' if handed_back else 'go',
            'finalization_owner_epoch': 3 if handed_back else 2,
            'finalization_revision': 1,
            'go_finalization_custody': custody,
        }
    )
    monkeypatch.setattr('database.conversations.db', client)
    read = Mock(side_effect=workerd_finalization_status.StatusUnavailable())
    monkeypatch.setattr(workerd_finalization_status, 'read_status', read)

    app = FastAPI()
    app.include_router(conversations.router)
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: uid
    http = TestClient(app)
    path = f'/v1/conversations/{cid}/finalization'
    try:
        completed = http.get(path)
        assert completed.status_code == 200
        response = completed.json()
        assert response['job_id'] == job_id
        assert response['status'] == 'completed'
        assert response['terminal_outcome'] == 'success'
        assert response['fanout_status'] == 'completed'
        if handed_back:
            read.assert_not_called()
        else:
            read.assert_called_once_with(uid, cid, job_id, 1)

        read.reset_mock()
        for fields in (
            {'finalization_job_id': firestore.DELETE_FIELD},
            {'finalization_job_id': 'different_job'},
        ):
            row.update(fields)
            missing = http.get(path)
            assert missing.status_code == 404
            assert missing.json() == {'detail': 'Conversation finalization job not found'}
            read.assert_not_called()
        assert row.get().get('go_finalization_custody') == custody
    finally:
        row.delete()


def test_status_route_resolves_unreadable_terminal_custody_without_live_binding(store, monkeypatch):  # noqa: F811
    client, uid, _ = store
    cid = 'unreadable-capture'
    row = client.document(f'users/{uid}/conversations/{cid}')
    job_id = jobs_db.derive_job_id(uid, cid, 1)
    row.set(
        {
            'id': cid,
            'status': 'completed',
            'data_protection_level': 'enhanced',
            'finalization_status': 'dead_letter',
            'finalization_engine': 'go',
            'finalization_owner_epoch': 2,
            'finalization_revision': 1,
            'go_finalization_custody': {
                'job_id': job_id,
                'uid': uid,
                'conversation_id': cid,
                'generation': 'conversation_v1',
                'processing_trigger': 'sync_update',
                'finalization_engine': 'go',
                'finalization_owner_epoch': 2,
                'finalization_revision': 1,
                'status': 'dead_letter',
                'terminal_outcome': 'failure',
                'last_failure_code': 'conversation_unreadable',
            },
        }
    )
    monkeypatch.setattr('database.conversations.db', client)
    read = Mock(side_effect=workerd_finalization_status.StatusUnavailable())
    monkeypatch.setattr(workerd_finalization_status, 'read_status', read)
    app = FastAPI()
    app.include_router(conversations.router)
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: uid
    http = TestClient(app)
    path = f'/v1/conversations/{cid}/finalization'
    try:
        terminal = http.get(path)
        assert terminal.status_code == 200
        assert terminal.json()['job_id'] == job_id
        assert terminal.json()['status'] == 'dead_letter'
        assert terminal.json()['terminal_outcome'] == 'failure'
        read.assert_called_once_with(uid, cid, job_id, 1)

        read.reset_mock()
        row.update({'finalization_job_id': 'different_job'})
        assert http.get(path).status_code == 404
        row.update({'finalization_job_id': firestore.DELETE_FIELD, 'go_finalization_custody.status': 'queued'})
        assert http.get(path).status_code == 404
        row.update(
            {'go_finalization_custody.status': 'dead_letter', 'go_finalization_custody.finalization_owner_epoch': 1}
        )
        assert http.get(path).status_code == 404
        read.assert_not_called()
    finally:
        row.delete()
