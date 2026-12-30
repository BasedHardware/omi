"""Exercise the serving exception handlers and real route bodies with offline Firestore failures."""

import logging
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import Cancelled, DeadlineExceeded, PermissionDenied, ServiceUnavailable

from database.firestore_read_scope import budget_firestore_rpc, request_read_budget
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.rpc_deadline import bind_firestore_client, bind_storage_client, rpc_deadline
from routers import batch_pipeline, batch_provider_stt, conversation_finalization, conversations
from routers import conversations_v3_tasks as v3
from routers import developer, enrichment, users
from scripts.cross_service_contract import TASK_EDGES
from utils import cloud_tasks
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.list_budget import ListReadBudget

pytestmark = pytest.mark.slow
ERRORS = [
    (ServiceUnavailable, 'The service is currently unavailable.'),
    (Cancelled, 'CANCELLED'),
    (DeadlineExceeded, 'deadline'),
]


@pytest.fixture(scope='module')
def client():
    app = FastAPI()
    register_account_gate_handlers(app)
    for module in (
        batch_pipeline,
        batch_provider_stt,
        conversation_finalization,
        conversations,
        v3,
        developer,
        enrichment,
        users,
    ):
        app.include_router(module.router)
    for route in app.routes:
        if hasattr(route, 'dependant'):
            for dependency in route.dependant.dependencies:
                app.dependency_overrides[dependency.call] = lambda: 0
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: 'u'
    app.dependency_overrides[users.auth.get_current_user_uid_no_byok_validation] = lambda: 'u'
    app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: SimpleNamespace(uid='u')
    with TestClient(app) as http:
        yield http


def fail_rpc(cls, message):
    def commit(**kwargs):
        assert kwargs['retry'] is None
        assert 0 < kwargs['timeout'] <= 1
        raise cls(message)

    client = bind_firestore_client(SimpleNamespace(_firestore_api=SimpleNamespace(commit=commit)))
    with rpc_deadline(time.monotonic() + 1):
        client._firestore_api.commit()


def fail_stream(cls, message):
    def stream(query, *, retry=None, timeout=None):
        assert retry is FIRESTORE_NO_RETRY
        assert 0 < timeout <= 1
        yield 'unverified'
        raise cls(message)

    token = request_read_budget.set(ListReadBudget(deadline_monotonic=time.monotonic() + 1))
    try:
        list(budget_firestore_rpc(stream, stream=True)(SimpleNamespace(_limit=2)))
    finally:
        request_read_budget.reset(token)


@pytest.mark.parametrize('cls,message', ERRORS)
def test_user_routes(client, monkeypatch, caplog, cls, message):
    def read(*args, **kwargs):
        fail_stream(cls, message)

    def lookup(*args, **kwargs):
        fail_rpc(cls, message)

    monkeypatch.setattr(conversations, 'conversations_v3_enabled', lambda uid: False)
    monkeypatch.setattr(conversations.conversations_db, 'get_conversations_without_photos', read)
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lookup)
    monkeypatch.setattr(users, '_get_user_subscription', lookup)
    monkeypatch.setattr(developer, '_audit_developer_read', lambda **kwargs: None)
    monkeypatch.setattr(developer, 'home_transcription_presentation_gate_enabled', lambda: True)
    monkeypatch.setattr(developer, 'conversation_cards_page_core', read)
    for path in ('/v1/conversations', '/v1/conversations/c', '/v1/users/me/subscription', '/v1/dev/user/conversations'):
        response = client.get(path)
        # The default 100-row indexer can request a retry with 429.
        expected = (429, 503) if path == '/v1/conversations' else (503,)
        assert response.status_code in expected, (path, response.text)
        assert int(response.headers['retry-after']) > 0
        assert 'unverified' not in response.text
    assert not any(record.exc_info or record.levelno >= logging.ERROR for record in caplog.records)


@pytest.mark.parametrize('cls,message', ERRORS)
def test_task_routes(client, monkeypatch, caplog, cls, message):
    async def fail(*args, **kwargs):
        fail_rpc(cls, message)

    monkeypatch.setattr(v3.service, 'reconcile', fail)
    monkeypatch.setattr(v3, 'live_title_enabled', lambda: True)
    for module in (v3, users, conversation_finalization, batch_pipeline):
        monkeypatch.setattr(module, 'run_blocking', fail)
    monkeypatch.setattr(
        batch_pipeline.RedriveRequest,
        'service',
        lambda self: SimpleNamespace(recovery=True, store=SimpleNamespace(run=None)),
    )
    monkeypatch.setattr(batch_provider_stt, 'run_delivery_async', fail)
    monkeypatch.setattr(enrichment, '_deliver_task', fail)
    for path, payload in {
        '/v1/conversations-v3/reconcile': {'uid': 'u'},
        '/v1/conversations-v3/early-name': {'uid': 'u', 'cid': 'c', 'revision': 1, 'due': 1},
        '/v1/conversations/deletion-batch-purges/run': {'job_id': 'j', 'generation': 1},
        '/v1/conversation-finalization-jobs/run': {'job_id': 'j', 'dispatch_generation': 1},
        '/v2/batch-pipeline/recover-quarantine': {'stage': 'dev', 'segment_id': 's'},
        '/v2/batch-pipeline/provider-stt/run': {
            'kind': batch_provider_stt.OutboxKind.PROVIDER_STT.value,
            'row_id': 'r',
            'wake_token': 'w',
        },
        '/v2/enrichment/run': {'kind': 'enrichment', 'key': 'a' * 64, 'task_token': 'b' * 32},
    }.items():
        response = client.post(path, json=payload)
        assert response.status_code == 409, (path, response.text)
        assert response.json() == {'status': 'retry', 'reason': 'dependency_warming'}
    assert not any(record.exc_info or record.levelno >= logging.ERROR for record in caplog.records)


@pytest.mark.parametrize('cls', [Cancelled, ServiceUnavailable, DeadlineExceeded, PermissionDenied, RuntimeError])
def test_unrelated_failures_still_escape(cls):
    app = FastAPI()
    register_account_gate_handlers(app)

    @app.get('/read')
    def read():
        if cls in (PermissionDenied, RuntimeError):
            fail_rpc(cls, 'other')

        def storage_request():
            raise cls('other')

        storage = bind_storage_client(SimpleNamespace(_http=SimpleNamespace(request=storage_request)))
        storage._http.request()

    with TestClient(app) as http, pytest.raises(cls, match='other'):
        http.get('/read')


def test_finalization_claim_failure_releases_lock_and_retries(client, monkeypatch):
    released = []

    async def run(executor, fn, *args, **kwargs):
        if fn is conversation_finalization.jobs_db.get_finalization_job:
            return None
        if fn is conversation_finalization.jobs_db.claim_finalization_job:
            fail_rpc(Cancelled, 'CANCELLED')
        if fn is conversation_finalization.release_job_run_lock:
            released.append(args)
        return True

    monkeypatch.setattr(conversation_finalization, 'run_blocking', run)
    response = client.post('/v1/conversation-finalization-jobs/run', json={'job_id': 'j', 'dispatch_generation': 1})
    assert released == [('listen-finalization:j', True)]
    assert response.status_code == 409
    assert response.json() == {'status': 'retry', 'reason': 'dependency_warming'}


def test_task_and_scheduler_inventory_uses_queue_safe_retry():
    # Keep deployment tooling out of the serving image. Exercise the shared
    # handler against the dispatch inventory independently of the route bodies.
    paths = {edge.route for edge in TASK_EDGES}
    paths.update(
        {
            cloud_tasks.CONVERSATION_BATCH_PURGE_PATH,
            cloud_tasks.IMPORT_JOBS_PATH,
            '/v2/audio-merge-jobs/run',
            '/v1/speaker-learning-jobs/run',
            '/v1/conversations-v3/memory',
            '/v1/conversations-v3/backfill',
            '/v1/payments/new-owner-offer/last-call-sweep',
            '/v2/internal/superwall/first-report',
        }
    )
    jobs = Path(__file__).resolve().parents[2] / 'deploy/scheduler/jobs.yaml'
    for environment in yaml.safe_load(jobs.read_text())['environments'].values():
        for job in environment['jobs']:
            target = job['target']
            if target.get('method') == 'POST':
                uri = urlsplit(target['uri'])
                if uri.netloc == 'api.omi.me' or uri.netloc.startswith('backend-'):
                    paths.add(uri.path)

    def fail():
        fail_rpc(ServiceUnavailable, 'The service is currently unavailable.')

    app = FastAPI()
    register_account_gate_handlers(app)
    for path in paths:
        app.post(path)(fail)
    app.post('/v1/user-action')(fail)
    with TestClient(app) as http:
        for path in sorted(paths):
            response = http.post(path)
            assert response.status_code == 409, path
            assert response.json() == {'status': 'retry', 'reason': 'dependency_warming'}
        response = http.post('/v1/user-action', headers={'X-CloudTasks-TaskName': 'spoofed'})
        assert response.status_code == 503
        assert int(response.headers['Retry-After']) > 0
