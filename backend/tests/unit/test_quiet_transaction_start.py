"""Exercise the real Firestore transactional decorator with offline RPCs."""

from datetime import datetime, timedelta, timezone
from unittest.mock import DEFAULT, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import Cancelled, ServiceUnavailable
from google.cloud.firestore_v1.transaction import Transaction

from database import conversation_finalization_jobs as jobs
from database import conversation_quiet_checks as checks
from routers import conversation_finalization as worker
from services import conversation_finalization as service
from utils.conversations import quiet_finalization as quiet
from utils.observability import queue_flow_transaction as flow

JOB = {'job_id': 'quiet-synthetic', 'dispatch_generation': 1}


@pytest.fixture
def db(monkeypatch):
    client = MagicMock()
    client.transaction.side_effect = lambda: Transaction(client)
    client._firestore_api.begin_transaction.return_value.transaction = b'active'
    monkeypatch.setattr(checks, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(quiet, 'enabled', lambda: True)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(quiet, 'is_listen_finalization_dispatch_configured', lambda: True)
    monkeypatch.setattr(quiet, '_dispatch', MagicMock())
    monkeypatch.setattr(flow, 'record_queue_rows', MagicMock())
    monkeypatch.setattr(flow, 'observe_drain_age', MagicMock())
    return client


@pytest.fixture(params=[Cancelled, ServiceUnavailable])
def unavailable(db, request):
    failure = request.param('sensitive detail')
    api = db._firestore_api
    api.begin_transaction.side_effect = failure
    yield failure
    db.collection.return_value.document.return_value.get.assert_not_called()
    api.commit.assert_not_called()
    api.rollback.assert_not_called()
    flow.record_queue_rows.assert_not_called()
    flow.observe_drain_age.assert_not_called()
    quiet._dispatch.assert_not_called()


@pytest.mark.parametrize(
    'operation, args',
    [
        (checks.evaluate_quiet_check, ('quiet-synthetic', 1)),
        (checks.arm_quiet_check, ('u', 'c', 120)),
        (checks.ensure_quiet_check_progress, ('quiet-synthetic',)),
    ],
)
def test_failed_begin_preserves_original(db, unavailable, operation, args):
    with pytest.raises(type(unavailable)) as caught:
        operation(*args, firestore_client=db)
    assert caught.value is unavailable
    db._firestore_api.begin_transaction.assert_called_once()


def test_failed_begin_retries_task(db, unavailable):
    app = FastAPI()
    app.include_router(worker.router)
    app.dependency_overrides[worker.verify_listen_finalization_cloud_tasks_oidc] = lambda: 0
    with TestClient(app) as client:
        response = client.post('/v1/conversation-finalization-jobs/run', json=JOB)
    assert response.status_code == 409
    assert response.json() == {'status': 'retry', 'reason': 'dependency_warming'}
    db._firestore_api.begin_transaction.assert_called_once()


def test_failed_begin_defers_exact_candidate(db, unavailable, monkeypatch, caplog):
    defer = MagicMock(wraps=jobs.defer_finalization_replay)
    monkeypatch.setattr(jobs, 'defer_finalization_replay', defer)
    assert service._reconcile_quiet_candidate(JOB, firestore_client=db) == 'error'
    defer.assert_called_once_with(JOB, firestore_client=db)
    assert db._firestore_api.begin_transaction.call_count == 2
    assert type(unavailable).__name__ in caplog.text
    assert 'sensitive detail' not in caplog.text
    assert not any(record.exc_info for record in caplog.records)


def test_background_backoff_commits_when_storage_recovers(db, monkeypatch, caplog):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(jobs, '_now', lambda: now)
    candidate = dict(JOB, status=checks.QUIET_CHECK_STATUS, reconcile_after_at=now)
    ref = db.collection.return_value.document.return_value
    ref._document_path = 'projects/test/databases/(default)/documents/jobs/quiet-synthetic'
    ref.get.return_value.to_dict.return_value = candidate
    api = db._firestore_api
    api.begin_transaction.side_effect = [Cancelled('offline'), DEFAULT]
    assert service._reconcile_quiet_candidate(candidate, firestore_client=db) == 'error'
    api.commit.assert_called_once()
    (write,) = api.commit.call_args.kwargs['request']['writes']
    due = write.update.fields['reconcile_after_at'].timestamp_value
    assert due == now + timedelta(seconds=60)
    assert not any(record.exc_info for record in caplog.records)
    quiet._dispatch.assert_not_called()


def test_active_failure_rolls_back(db):
    db.collection.return_value.document.return_value.get.side_effect = ValueError('bad row')
    with pytest.raises(ValueError, match='bad row'):
        checks._evaluate_quiet_check('quiet-synthetic', 1, firestore_client=db)
    api = db._firestore_api
    api.rollback.assert_called_once()
    assert api.rollback.call_args.kwargs['request']['transaction'] == b'active'
    api.commit.assert_not_called()
    flow.record_queue_rows.assert_not_called()


@pytest.mark.parametrize('commit_fails', [False, True])
def test_retirement_publishes_only_after_commit(db, commit_fails):
    ref = db.collection.return_value.document.return_value
    ref._document_path = 'projects/test/databases/(default)/documents/jobs/quiet-synthetic'
    ref.get.return_value.to_dict.side_effect = [
        dict(JOB, kind=checks.QUIET_CHECK_KIND, status=checks.QUIET_CHECK_STATUS, uid='u', conversation_id='c'),
    ]
    ref.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {}
    api = db._firestore_api
    if commit_fails:
        api.commit.side_effect = ServiceUnavailable('uncertain')
        with pytest.raises(ServiceUnavailable):
            checks.evaluate_quiet_check('quiet-synthetic', 1, firestore_client=db)
        api.begin_transaction.assert_called_once()
        api.commit.assert_called_once()
        flow.record_queue_rows.assert_not_called()
        return

    def commit(**kwargs):
        flow.record_queue_rows.assert_not_called()
        return MagicMock()

    api.commit.side_effect = commit
    assert checks.evaluate_quiet_check('quiet-synthetic', 1, firestore_client=db)['status'] == 'done'
    api.commit.assert_called_once()
    api.rollback.assert_not_called()
    flow.record_queue_rows.assert_called_once_with('conversation_finalization', 'done', 1)
