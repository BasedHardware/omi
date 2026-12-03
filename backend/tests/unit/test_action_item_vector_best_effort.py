"""Action-item vector indexing must never fail the write it follows.

Prod incident (2026-07-29 20:47-20:51Z, `backend`/`backend-sync`): every
embeddings call returned ``openai.NotFoundError: 404 Invalid URL (POST
/v1/embeddings)``. ``PATCH /v1/action-items/{id}`` returned HTTP 500 *after*
``action_items_db.update_action_item`` had already committed the Firestore write
— the user saw "failed" on a task edit that had actually landed (and retries
re-applied it). The create / batch / accept-share paths had the same shape.

Index maintenance is best-effort by design (like ``find_similar_action_items``):
losing the vector only drops the task out of semantic search until it is next
indexed, which is strictly better than reporting a committed write as failed.
"""

from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import vector_db
from database.legal_holds import DestructiveOperationInProgress
from routers import action_items as action_items_router
from routers import conversation_finalization as finalization_router
from utils import action_item_vector_retry
from utils.other import endpoints as auth


class _EmbeddingsOutage:
    """Stands in for `clients.embeddings` while the embeddings provider is 404ing."""

    def embed_query(self, text):
        raise RuntimeError('404 Invalid URL (POST /v1/embeddings)')

    def embed_documents(self, texts):
        raise RuntimeError('404 Invalid URL (POST /v1/embeddings)')


@pytest.fixture
def embeddings_down(monkeypatch):
    monkeypatch.setattr(vector_db, 'index', MagicMock(), raising=False)
    monkeypatch.setattr(vector_db, 'embeddings', _EmbeddingsOutage(), raising=False)
    monkeypatch.setattr(vector_db, 'external_write_fence', lambda *args, **kwargs: nullcontext())


def test_upsert_action_item_vector_degrades_to_none(embeddings_down):
    assert vector_db.upsert_action_item_vector('uid-1', 'task-1', 'Ship the fix') is None


def test_upsert_action_item_vectors_batch_degrades_to_zero(embeddings_down):
    items = [
        {'action_item_id': 'task-1', 'description': 'Ship the fix'},
        {'action_item_id': 'task-2', 'description': 'Write the test'},
    ]
    assert vector_db.upsert_action_item_vectors_batch('uid-1', items) == 0


def test_action_item_vector_upsert_keeps_external_write_fence(monkeypatch):
    monkeypatch.setattr(vector_db, 'index', MagicMock(), raising=False)
    blocked = DestructiveOperationInProgress('busy')

    def refuse_write(*args, **kwargs):
        raise blocked

    monkeypatch.setattr(vector_db, 'external_write_fence', refuse_write)
    provider = MagicMock()
    monkeypatch.setattr(vector_db, 'owner_index', provider)

    with pytest.raises(DestructiveOperationInProgress):
        vector_db.upsert_action_item_vector('uid-1', 'task-1', 'Ship the fix')

    provider.assert_not_called()


@pytest.fixture
def committed_description_edit(monkeypatch):
    """Firestore accepts the edit; only the vector index is broken."""
    existing = {'id': 'task-1', 'description': 'Old text', 'completed': False}
    updated = {'id': 'task-1', 'description': 'New text', 'completed': False}

    monkeypatch.setattr(action_items_router, '_get_valid_action_item', lambda *args, **kwargs: existing)
    monkeypatch.setattr(action_items_router.task_links, 'validate_task_links', lambda *args, **kwargs: None)
    monkeypatch.setattr(
        action_items_router.action_items_db, 'update_action_item', lambda *args, **kwargs: True, raising=False
    )
    monkeypatch.setattr(
        action_items_router.action_items_db, 'get_action_item', lambda *args, **kwargs: updated, raising=False
    )
    monkeypatch.setattr(action_items_router, 'sync_action_item_reminder', lambda *args, **kwargs: None, raising=False)


def test_patch_action_item_succeeds_while_embeddings_are_down(embeddings_down, committed_description_edit):
    """The handler must return the updated task, not raise, when indexing it fails."""
    response = action_items_router.update_action_item(
        'task-1',
        action_items_router.ActionItemUpdateRequest(description='New text'),
        uid='uid-1',
    )

    assert response.description == 'New text'


def test_patch_action_item_http_200_while_embeddings_are_down(embeddings_down, committed_description_edit):
    """The same edit over HTTP: the client saw 500 during the incident even though the
    write had committed, so assert the real status code the app returns."""
    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'

    response = TestClient(app).patch('/v1/action-items/task-1', json={'description': 'New text'})

    assert response.status_code == 200
    assert response.json()['description'] == 'New text'


def _prepare_action_item_create(monkeypatch):
    monkeypatch.setattr(action_items_router.task_links, 'validate_task_links', lambda *args, **kwargs: None)
    monkeypatch.setattr(action_items_router, 'create_task', lambda *args, **kwargs: 'task-1')
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'get_action_item',
        lambda uid, task_id: {'id': task_id, 'description': 'Ship the fix', 'completed': False},
    )
    monkeypatch.setattr(action_items_router, 'record_product_event', lambda *args, **kwargs: None)
    monkeypatch.setattr(action_items_router.time, 'sleep', lambda _seconds: None)
    monkeypatch.setattr(action_items_router, 'submit_with_context', lambda *args, **kwargs: None)


def test_create_action_item_retries_unkeyed_vector_write_while_gate_clears(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    upsert = MagicMock(side_effect=[DestructiveOperationInProgress('busy'), None])
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', upsert)

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post('/v1/action-items', json={'description': 'Ship the fix'})

    assert response.status_code == 200
    assert response.json()['id'] == 'task-1'
    assert upsert.call_count == 2


def test_create_action_item_maps_keyed_gate_refusal_to_retryable_409(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    upsert = MagicMock(side_effect=DestructiveOperationInProgress('busy'))
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', upsert)

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post(
        '/v1/action-items',
        json={'description': 'Ship the fix'},
        headers={'Idempotency-Key': 'attempt-1'},
    )

    assert response.status_code == 409
    assert response.json() == {'detail': 'account_gate_busy'}
    assert response.headers['Retry-After'] == '2'
    assert upsert.call_count == 1


def test_create_action_item_persists_durable_retry_after_request_budget(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'ACTION_ITEM_VECTOR_GATE_RETRY_BUDGET_SECONDS', 0)
    upsert = MagicMock(side_effect=DestructiveOperationInProgress('busy'))
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', upsert)
    enqueue = MagicMock()
    monkeypatch.setattr(action_items_router, 'enqueue_action_item_vector_retry', enqueue)

    response = action_items_router.create_action_item(
        action_items_router.ActionItemCreateRequest(description='Ship the fix'),
        uid='uid-1',
    )

    assert response.id == 'task-1'
    assert upsert.call_count == 1
    enqueue.assert_called_once_with('uid-1', 'task-1', 'Ship the fix')


def test_unkeyed_create_does_not_return_success_if_durable_retry_cannot_be_queued(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'ACTION_ITEM_VECTOR_GATE_RETRY_BUDGET_SECONDS', 0)
    monkeypatch.setattr(
        action_items_router,
        'upsert_action_item_vector',
        MagicMock(side_effect=DestructiveOperationInProgress('busy')),
    )
    monkeypatch.setattr(
        action_items_router,
        'enqueue_action_item_vector_retry',
        MagicMock(side_effect=RuntimeError('queue unavailable')),
    )

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post('/v1/action-items', json={'description': 'Ship the fix'})

    assert response.status_code == 503


def test_durable_vector_retry_reschedules_with_same_item_identity(monkeypatch):
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid': 'uid-1',
        'action_item_id': 'task-1',
        'description': 'Ship the fix',
        'attempt': 0,
    }
    upsert = MagicMock(side_effect=[DestructiveOperationInProgress('busy'), None])
    monkeypatch.setattr(vector_db, 'upsert_action_item_vector', upsert)
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_action_item_vector_retry', enqueue)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'rescheduled'
    enqueue.assert_called_once_with('uid-1', 'task-1', 'Ship the fix', attempt=1)

    retry_payload = {**payload, 'attempt': 1}
    assert action_item_vector_retry.run_action_item_vector_retry(retry_payload) == 'complete'
    assert upsert.call_args_list == [
        (("uid-1", "task-1", "Ship the fix"),),
        (("uid-1", "task-1", "Ship the fix"),),
    ]


def test_vector_retry_task_uses_stable_named_task_and_existing_binding(monkeypatch):
    binding = {
        'queue': 'conversation-finalization',
        'handler': 'https://worker.invalid/v1/conversation-finalization-jobs/run',
        'audience': 'https://worker.invalid/v1/conversation-finalization-jobs/run',
        'invoker_sa': 'tasks@project.iam.gserviceaccount.com',
    }
    monkeypatch.setattr(action_item_vector_retry, 'listen_finalization_binding', lambda: binding)
    monkeypatch.setattr(action_item_vector_retry.time, 'time', lambda: 100)
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_named_task', enqueue)

    action_item_vector_retry.enqueue_action_item_vector_retry('uid-1', 'task-1', 'Ship the fix')
    action_item_vector_retry.enqueue_action_item_vector_retry('uid-1', 'task-1', 'Ship the fix')

    first = enqueue.call_args_list[0]
    second = enqueue.call_args_list[1]
    assert first.args[:2] == ('conversation-finalization', binding['handler'])
    assert first.args[2] == second.args[2]
    assert first.args[3] == {
        'kind': 'action_item_vector_retry',
        'uid': 'uid-1',
        'action_item_id': 'task-1',
        'description': 'Ship the fix',
        'attempt': 0,
    }
    assert first.kwargs == {
        'audience': binding['audience'],
        'invoker_sa': binding['invoker_sa'],
        'schedule_at': 102,
    }


@pytest.mark.anyio
async def test_conversation_task_route_dispatches_vector_retry_payload(monkeypatch):
    payload = {
        'kind': 'action_item_vector_retry',
        'uid': 'uid-1',
        'action_item_id': 'task-1',
        'description': 'Ship the fix',
        'attempt': 0,
    }

    async def inline(executor, function, *args, **kwargs):
        assert executor is finalization_router.postprocess_executor
        return function(*args, **kwargs)

    run_retry = MagicMock(return_value='rescheduled')
    monkeypatch.setattr(finalization_router, 'run_blocking', inline)
    monkeypatch.setattr(action_item_vector_retry, 'run_action_item_vector_retry', run_retry)
    request = SimpleNamespace(json=AsyncMock(return_value=payload))

    response = await finalization_router.run_listen_finalization_job(request, task_retry_count=0)

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'rescheduled'}
    run_retry.assert_called_once_with(payload)
