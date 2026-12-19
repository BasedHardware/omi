"""Action-item vector indexing must never fail the write it follows.

Prod incident (2026-07-29 20:47-20:51Z, `backend`/`backend-sync`): every
embeddings call returned ``openai.NotFoundError: 404 Invalid URL (POST
/v1/embeddings)``. ``PATCH /v1/action-items/{id}`` returned HTTP 500 *after*
``action_items_db.update_action_item`` had already committed the Firestore write
— the user saw "failed" on a task edit that had actually landed (and retries
re-applied it). The create / batch / accept-share paths had the same shape.

Post-commit index maintenance is best-effort when a durable repair task is
available. Unkeyed creates wait for that task when the retry queue is configured;
an absent queue binding degrades vector maintenance without blocking task creation.
"""

from contextlib import nullcontext
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from database import action_items as action_items_db
from database import vector_db
from database.firestore_transaction_retry import FirestoreContentionExhausted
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
    monkeypatch.setattr(action_items_router, 'validate_task_sources', lambda *args, **kwargs: None)
    monkeypatch.setattr(action_items_router, 'create_task', lambda *args, **kwargs: 'task-1')
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'create_action_item',
        MagicMock(side_effect=lambda _uid, _data, **kwargs: kwargs['document_id']),
    )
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
    upsert = MagicMock(side_effect=[DestructiveOperationInProgress('busy'), [0.2, 0.3]])
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', upsert)

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post('/v1/action-items', json={'description': 'Ship the fix'})

    assert response.status_code == 200
    assert response.json()['id'] == upsert.call_args.args[1]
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

    assert response.id == enqueue.call_args.args[1]
    assert upsert.call_count == 1
    enqueue.assert_called_once_with('uid-1', response.id)
    assert action_items_router.action_items_db.create_action_item.call_args.kwargs['document_id'] == response.id


def test_unkeyed_create_returns_retryable_gate_error_if_durable_retry_cannot_be_queued(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'ACTION_ITEM_VECTOR_GATE_RETRY_BUDGET_SECONDS', 0)
    create = MagicMock(return_value='task-1')
    monkeypatch.setattr(action_items_router.action_items_db, 'create_action_item', create)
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
    fallback = MagicMock()
    monkeypatch.setattr(action_items_router, 'record_fallback', fallback)

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post('/v1/action-items', json={'description': 'Ship the fix'})

    assert response.status_code == 409
    assert response.json() == {'detail': 'account_gate_busy'}
    assert response.headers['Retry-After'] == '2'
    create.assert_not_called()
    fallback.assert_called_once_with(
        component='other',
        from_mode='action_item_vector_gate',
        to_mode='best_effort',
        reason='enqueue_failed',
        outcome='degraded',
        log=action_items_router.logger,
    )


def test_unkeyed_create_fails_before_commit_if_provider_and_queue_are_unavailable(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', MagicMock(return_value=None))
    monkeypatch.setattr(
        action_items_router,
        'enqueue_action_item_vector_retry',
        MagicMock(side_effect=RuntimeError('queue unavailable')),
    )
    create = action_items_router.action_items_db.create_action_item

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post('/v1/action-items', json={'description': 'Ship the fix'})

    assert response.status_code == 503
    create.assert_not_called()


def test_unkeyed_create_degrades_if_retry_binding_is_not_configured(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', MagicMock(return_value=None))
    monkeypatch.setattr(
        action_item_vector_retry,
        'listen_finalization_binding',
        lambda: {'queue': '', 'handler': '', 'audience': '', 'invoker_sa': ''},
    )
    fallback = MagicMock()
    monkeypatch.setattr(action_items_router, 'record_fallback', fallback)

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post('/v1/action-items', json={'description': 'Ship the fix'})

    assert response.status_code == 200
    assert (
        response.json()['id'] == action_items_router.action_items_db.create_action_item.call_args.kwargs['document_id']
    )
    fallback.assert_called_once_with(
        component='other',
        from_mode='action_item_vector_retry',
        to_mode='best_effort',
        reason='binding_unavailable',
        outcome='degraded',
        log=action_items_router.logger,
    )


def test_unkeyed_create_cleans_preflight_vector_after_atomic_contention_failure(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', MagicMock(return_value=[0.1]))
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'create_action_item',
        MagicMock(side_effect=FirestoreContentionExhausted('contention')),
    )
    monkeypatch.setattr(action_items_router, 'external_write_fence', lambda _uid: nullcontext())
    delete = MagicMock()
    monkeypatch.setattr(action_items_router, 'delete_action_item_vector', delete)

    with pytest.raises(HTTPException) as error:
        action_items_router.create_action_item(
            action_items_router.ActionItemCreateRequest(description='Ship the fix'),
            uid='uid-1',
        )

    assert error.value.status_code == 503
    delete.assert_called_once_with(
        'uid-1', action_items_router.action_items_db.create_action_item.call_args.kwargs['document_id']
    )


def test_failed_fenced_cleanup_enqueues_an_opaque_delete_repair(monkeypatch):
    def refuse_cleanup(_uid):
        raise DestructiveOperationInProgress('busy')

    monkeypatch.setattr(action_items_router, 'external_write_fence', refuse_cleanup)
    enqueue = MagicMock()
    monkeypatch.setattr(action_items_router, 'enqueue_action_item_vector_retry', enqueue)

    action_items_router._discard_uncommitted_action_item_vector('uid-1', 'task-1')

    enqueue.assert_called_once_with('uid-1', 'task-1', operation='delete')


def test_keyed_create_does_not_report_success_when_vector_retry_cannot_be_queued(monkeypatch):
    _prepare_action_item_create(monkeypatch)
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', MagicMock(return_value=None))
    monkeypatch.setattr(
        action_items_router,
        'enqueue_action_item_vector_retry',
        MagicMock(side_effect=RuntimeError('queue unavailable')),
    )

    app = FastAPI()
    app.include_router(action_items_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    response = TestClient(app).post(
        '/v1/action-items',
        json={'description': 'Ship the fix'},
        headers={'Idempotency-Key': 'attempt-1'},
    )

    assert response.status_code == 503


def test_durable_vector_retry_payload_has_no_raw_uid_or_description(monkeypatch):
    uid_hash = hashlib.sha256(b'uid-1').hexdigest()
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

    action_item_vector_retry.enqueue_action_item_vector_retry('uid-1', 'task-1')

    payload = enqueue.call_args.args[3]
    assert set(payload) == {'kind', 'uid_hash', 'uid_token', 'action_item_id', 'operation', 'attempt'}
    assert payload['kind'] == 'action_item_vector_retry'
    assert payload['uid_hash'] == uid_hash
    assert payload['action_item_id'] == 'task-1'
    assert payload['operation'] == 'upsert'
    assert payload['attempt'] == 0
    assert 'uid-1' not in json.dumps(payload)
    assert 'Ship the fix' not in json.dumps(payload)
    assert action_item_vector_retry._unprotect_uid(payload['uid_token'], uid_hash) == 'uid-1'
    assert enqueue.call_args.kwargs['schedule_at'] == 160


def test_durable_vector_retry_reads_current_item_and_reschedules_gate_refusal(monkeypatch):
    uid_hash = hashlib.sha256(b'uid-1').hexdigest()
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': uid_hash,
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'upsert',
        'attempt': 0,
    }
    current_item = {'id': 'task-1', 'description': 'Edited after create', 'deleted': False}
    monkeypatch.setattr(
        action_items_db,
        'get_action_item',
        MagicMock(return_value=current_item),
    )
    monkeypatch.setattr(action_item_vector_retry, 'account_deletion_blocks_user_work', lambda _uid: False)
    upsert = MagicMock(side_effect=[DestructiveOperationInProgress('busy'), [0.2, 0.3]])
    monkeypatch.setattr(vector_db, 'upsert_action_item_vector', upsert)
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_action_item_vector_retry', enqueue)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'rescheduled'
    enqueue.assert_called_once_with('uid-1', 'task-1', attempt=1)

    retry_payload = {**payload, 'attempt': 1}
    assert action_item_vector_retry.run_action_item_vector_retry(retry_payload) == 'complete'
    assert upsert.call_args_list == [
        (("uid-1", "task-1", "Edited after create"),),
        (("uid-1", "task-1", "Edited after create"),),
    ]


def test_durable_vector_retry_rejects_tampered_uid_token_before_reading(monkeypatch):
    uid_token = action_item_vector_retry._protect_uid('uid-1')
    tampered_token = ('A' if uid_token[0] != 'A' else 'B') + uid_token[1:]
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': hashlib.sha256(b'uid-1').hexdigest(),
        'uid_token': tampered_token,
        'action_item_id': 'task-1',
        'operation': 'upsert',
        'attempt': 0,
    }
    get_item = MagicMock()
    monkeypatch.setattr(action_items_db, 'get_action_item', get_item)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'invalid_payload'
    get_item.assert_not_called()


def test_durable_vector_retry_reschedules_provider_failure_and_logs_repair_at_cap(monkeypatch, caplog):
    uid_hash = hashlib.sha256(b'uid-1').hexdigest()
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': uid_hash,
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'upsert',
        'attempt': 0,
    }
    monkeypatch.setattr(
        action_items_db,
        'get_action_item',
        lambda *_args: {'id': 'task-1', 'description': 'Ship the fix'},
    )
    monkeypatch.setattr(action_item_vector_retry, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(vector_db, 'upsert_action_item_vector', MagicMock(return_value=None))
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_action_item_vector_retry', enqueue)
    monkeypatch.setattr(action_item_vector_retry, 'ACTION_ITEM_VECTOR_RETRY_MAX_ATTEMPTS', 2)
    fallback = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'record_fallback', fallback)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'rescheduled'
    enqueue.assert_called_once_with('uid-1', 'task-1', attempt=1)
    with caplog.at_level('ERROR', logger=action_item_vector_retry.logger.name):
        assert action_item_vector_retry.run_action_item_vector_retry({**payload, 'attempt': 1}) == 'exhausted'
    assert enqueue.call_count == 1
    fallback.assert_called_once_with(
        component='other',
        from_mode='action_item_vector_retry',
        to_mode='terminal',
        reason='unavailable',
        outcome='exhausted',
    )
    assert 'event=action_item_vector_repair status=required' in caplog.text
    assert 'action_item_id=task-1' in caplog.text


@pytest.mark.parametrize(
    ('item', 'account_blocked', 'expected_status', 'attempt'),
    [
        (None, False, 'item_missing', action_item_vector_retry.ACTION_ITEM_VECTOR_ITEM_CREATION_GRACE_ATTEMPTS),
        ({'id': 'task-1', 'description': 'Ship the fix', 'deleted': True}, False, 'deleted', 0),
        ({'id': 'task-1', 'description': 'Ship the fix'}, True, 'account_blocked', 0),
    ],
)
def test_durable_vector_retry_stops_for_missing_deleted_or_blocked_items(
    monkeypatch, item, account_blocked, expected_status, attempt
):
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': hashlib.sha256(b'uid-1').hexdigest(),
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'upsert',
        'attempt': attempt,
    }
    get_item = MagicMock(return_value=item)
    monkeypatch.setattr(action_items_db, 'get_action_item', get_item)
    monkeypatch.setattr(action_item_vector_retry, 'account_deletion_blocks_user_work', lambda _uid: account_blocked)
    monkeypatch.setattr(action_item_vector_retry, 'external_write_fence', lambda _uid: nullcontext())
    upsert = MagicMock()
    monkeypatch.setattr(vector_db, 'upsert_action_item_vector', upsert)
    delete = MagicMock()
    monkeypatch.setattr(vector_db, 'delete_action_item_vector', delete)
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_action_item_vector_retry', enqueue)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == expected_status
    if account_blocked:
        get_item.assert_not_called()
    else:
        get_item.assert_called_once_with('uid-1', 'task-1')
    upsert.assert_not_called()
    if item and item.get('deleted'):
        delete.assert_called_once_with('uid-1', 'task-1')
    else:
        delete.assert_not_called()
    enqueue.assert_not_called()


def test_durable_vector_retry_gives_precommit_create_a_bounded_grace(monkeypatch):
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': hashlib.sha256(b'uid-1').hexdigest(),
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'upsert',
        'attempt': 0,
    }
    monkeypatch.setattr(action_items_db, 'get_action_item', lambda *_args: None)
    monkeypatch.setattr(action_item_vector_retry, 'account_deletion_blocks_user_work', lambda _uid: False)
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_action_item_vector_retry', enqueue)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'rescheduled'
    enqueue.assert_called_once_with('uid-1', 'task-1', attempt=1)


def test_retry_removes_vector_if_item_is_deleted_during_the_upsert(monkeypatch):
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': hashlib.sha256(b'uid-1').hexdigest(),
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'upsert',
        'attempt': 0,
    }
    get_item = MagicMock(
        side_effect=[
            {'id': 'task-1', 'description': 'Ship the fix', 'deleted': False},
            None,
        ]
    )
    monkeypatch.setattr(action_items_db, 'get_action_item', get_item)
    monkeypatch.setattr(action_item_vector_retry, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(action_item_vector_retry, 'external_write_fence', lambda _uid: nullcontext())
    monkeypatch.setattr(vector_db, 'upsert_action_item_vector', MagicMock(return_value=[0.1]))
    delete = MagicMock()
    monkeypatch.setattr(vector_db, 'delete_action_item_vector', delete)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'deleted'
    assert get_item.call_count == 2
    delete.assert_called_once_with('uid-1', 'task-1')


def test_orphan_cleanup_task_deletes_only_when_item_is_missing_or_deleted(monkeypatch):
    payload = {
        'kind': action_item_vector_retry.ACTION_ITEM_VECTOR_RETRY_KIND,
        'uid_hash': hashlib.sha256(b'uid-1').hexdigest(),
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'delete',
        'attempt': 0,
    }
    monkeypatch.setattr(action_item_vector_retry, 'account_deletion_blocks_user_work', lambda _uid: False)
    get_item = MagicMock(return_value=None)
    monkeypatch.setattr(action_items_db, 'get_action_item', get_item)
    monkeypatch.setattr(action_item_vector_retry, 'external_write_fence', lambda _uid: nullcontext())
    delete = MagicMock()
    monkeypatch.setattr(vector_db, 'delete_action_item_vector', delete)

    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'deleted'
    delete.assert_called_once_with('uid-1', 'task-1')

    get_item.return_value = {'id': 'task-1', 'description': 'Current item', 'deleted': False}
    get_item.side_effect = None
    delete.reset_mock()
    assert action_item_vector_retry.run_action_item_vector_retry(payload) == 'delete_superseded'
    delete.assert_not_called()


def test_vector_retry_task_uses_stable_named_task_and_existing_binding(monkeypatch):
    binding = {
        'queue': 'conversation-finalization',
        'handler': 'https://worker.invalid/v1/conversation-finalization-jobs/run',
        'audience': 'https://worker.invalid/v1/conversation-finalization-jobs/run',
        'invoker_sa': 'tasks@project.iam.gserviceaccount.com',
    }
    uid_hash = hashlib.sha256(b'uid-1').hexdigest()
    monkeypatch.setattr(action_item_vector_retry, 'listen_finalization_binding', lambda: binding)
    monkeypatch.setattr(action_item_vector_retry.time, 'time', lambda: 100)
    enqueue = MagicMock()
    monkeypatch.setattr(action_item_vector_retry, 'enqueue_named_task', enqueue)

    action_item_vector_retry.enqueue_action_item_vector_retry('uid-1', 'task-1')
    action_item_vector_retry.enqueue_action_item_vector_retry('uid-1', 'task-1')

    first = enqueue.call_args_list[0]
    second = enqueue.call_args_list[1]
    assert first.args[:2] == ('conversation-finalization', binding['handler'])
    assert first.args[2] == second.args[2]
    assert 'uid-1' not in first.args[2]
    assert set(first.args[3]) == {'kind', 'uid_hash', 'uid_token', 'action_item_id', 'operation', 'attempt'}
    assert first.args[3]['kind'] == 'action_item_vector_retry'
    assert first.args[3]['uid_hash'] == uid_hash
    assert first.args[3]['action_item_id'] == 'task-1'
    assert first.args[3]['operation'] == 'upsert'
    assert first.args[3]['attempt'] == 0
    assert action_item_vector_retry._unprotect_uid(first.args[3]['uid_token'], uid_hash) == 'uid-1'
    assert first.kwargs == {
        'audience': binding['audience'],
        'invoker_sa': binding['invoker_sa'],
        'schedule_at': 160,
    }


@pytest.mark.anyio
async def test_conversation_task_route_dispatches_vector_retry_payload(monkeypatch):
    payload = {
        'kind': 'action_item_vector_retry',
        'uid_hash': hashlib.sha256(b'uid-1').hexdigest(),
        'uid_token': action_item_vector_retry._protect_uid('uid-1'),
        'action_item_id': 'task-1',
        'operation': 'upsert',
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
