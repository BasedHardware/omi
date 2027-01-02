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
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from urllib3.exceptions import ProtocolError

from database import vector_db
from database.legal_holds import DestructiveOperationInProgress
from routers import action_items as action_items_router
from utils.other.account_gate_app import register_account_gate_handlers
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


@pytest.mark.parametrize('batch', [False, True])
@pytest.mark.parametrize('outcome', ['recovered', 'exhausted', 'permanent', 'throttled', 'transport'])
def test_task_upsert_retries_only_the_provider_write(monkeypatch, batch, outcome):
    scoped = MagicMock()
    scoped.upsert.side_effect = {
        'recovered': [TimeoutError(), {}],
        'throttled': [vector_db.pinecone.PineconeApiException(status=429), {}],
        'transport': [ProtocolError(), {}],
        'exhausted': [TimeoutError(), TimeoutError()],
        'permanent': [ValueError('invalid payload')],
    }[outcome]
    embeddings = MagicMock()
    embeddings.embed_query.return_value = [0.1]
    embeddings.embed_documents.return_value = [[0.1]]
    monkeypatch.setattr(vector_db, 'index', MagicMock())
    monkeypatch.setattr(vector_db, 'owner_index', lambda *a, **k: scoped)
    monkeypatch.setattr(vector_db, 'embeddings', embeddings)
    monkeypatch.setattr(vector_db, 'external_write_fence', lambda *a, **k: nullcontext())

    recovered = outcome in ('recovered', 'throttled', 'transport')
    if batch:
        result = vector_db.upsert_action_item_vectors_batch('u', [{'action_item_id': 'a', 'description': 'task'}])
        assert result == (1 if recovered else 0)
        embeddings.embed_documents.assert_called_once_with(['task'])
    else:
        result = vector_db.upsert_action_item_vector('u', 'a', 'task')
        assert result == ([0.1] if recovered else None)
        embeddings.embed_query.assert_called_once_with('task')

    calls = scoped.upsert.call_args_list
    assert len(calls) == (1 if outcome == 'permanent' else 2)
    assert calls[0] == calls[-1]
    assert calls[0].kwargs['namespace'] == 'ns4'
    assert calls[0].kwargs['vectors'][0]['id'] == 'u-ai-a'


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


@pytest.fixture
def account_gate_held(monkeypatch):
    """A destructive operation owns the account gate: the real fence refuses the index write."""

    def refuse(*args, **kwargs):
        raise DestructiveOperationInProgress('external data write blocked by destructive operation')

    monkeypatch.setattr(vector_db, 'index', MagicMock(), raising=False)
    monkeypatch.setattr(vector_db, 'external_write_fence', refuse)


def test_index_writes_cannot_fail_a_request_while_the_gate_is_held(account_gate_held):
    assert vector_db.upsert_action_item_vector('uid-1', 'task-1', 'Ship the fix') is None
    action_items_router._index_saved_tasks('uid-1', [{'action_item_id': 'a', 'description': 'd'}])
    vector_db.index.upsert.assert_not_called()


def test_a_refused_batch_still_reaches_background_processing_so_it_retries(account_gate_held):
    with pytest.raises(DestructiveOperationInProgress):
        vector_db.upsert_action_item_vectors_batch('uid-1', [{'action_item_id': 'a', 'description': 'd'}])


def test_create_that_commits_during_a_fence_succeeds_with_exactly_one_item(account_gate_held, monkeypatch):
    saved = {}

    def create(uid, data, **kwargs):
        task_id = f'task-{len(saved) + 1}'
        saved[task_id] = {'id': task_id, 'description': data['description'], 'completed': False}
        return task_id

    monkeypatch.setattr(action_items_router.task_links, 'validate_task_links', lambda *args, **kwargs: None)
    monkeypatch.setattr(action_items_router.action_items_db, 'create_action_item', create, raising=False)
    monkeypatch.setattr(
        action_items_router.action_items_db, 'get_action_item', lambda uid, task_id: saved[task_id], raising=False
    )
    monkeypatch.setattr(action_items_router, 'submit_with_context', lambda *args, **kwargs: None)
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'

    response = TestClient(app, raise_server_exceptions=False).post('/v1/action-items', json={'description': 'Once'})

    assert response.status_code == 200
    assert list(saved) == ['task-1'] and response.json()['id'] == 'task-1'
