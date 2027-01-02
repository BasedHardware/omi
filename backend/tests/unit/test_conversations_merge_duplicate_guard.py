"""Tests for duplicate conversation ID validation on POST /v1/conversations/merge.

Vulnerability / Invariant:
Merging requires at least 2 distinct conversations.
Supplying duplicate conversation IDs (e.g. ['c1', 'c1'] or ['c1', 'c2', 'c1'])
would otherwise bypass the `len(request.conversation_ids) < 2` count check,
causing perform_merge_async to duplicate segments, photos, and audio files,
and delete the source conversation (irreversible data corruption).
The endpoint and validator must reject duplicate conversation IDs with HTTP 400.
"""

import os
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

_BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def conv():
    """Load a fresh routers.conversations against stubbed dependencies."""
    firebase_auth_stub = ModuleType("firebase_admin.auth")
    firebase_auth_stub.InvalidIdTokenError = type("InvalidIdTokenError", (Exception,), {})

    endpoints_stub = ModuleType("utils.other.endpoints")

    def _fake_get_current_user_uid():
        return "test-uid"

    def _fake_with_rate_limit(dependency, _policy):
        if _policy == 'conversations:merge':
            return lambda: dependency()
        return dependency

    endpoints_stub.get_current_user_uid = _fake_get_current_user_uid

    endpoints_stub.get_current_user_uid_readonly = endpoints_stub.get_current_user_uid
    endpoints_stub.with_rate_limit = _fake_with_rate_limit
    endpoints_stub.get_user = MagicMock()

    class _MemorySystem(str, Enum):
        LEGACY = "legacy"
        CANONICAL = "canonical"

    memory_system_stub = ModuleType("utils.memory.memory_system")
    setattr(memory_system_stub, "MemorySystem", _MemorySystem)

    memory_pkg = ModuleType("utils.memory")
    memory_pkg.__path__ = []

    memory_service_stub = ModuleType("utils.memory.memory_service")
    setattr(memory_service_stub, "MemoryService", MagicMock())

    canonical_activation_stub = ModuleType("utils.memory.canonical_activation")
    setattr(canonical_activation_stub, "canonical_write_enabled", MagicMock(return_value=False))

    retraction_scope_stub = ModuleType("utils.memory.retraction_scope")
    for _name in [
        "canonical_intake_is_fenced",
        "historical_source_conversation_ids",
        "retraction_can_be_skipped",
    ]:
        setattr(retraction_scope_stub, _name, MagicMock())

    canonical_adapter_stub = ModuleType("utils.memory.canonical_memory_adapter")

    class _ConversationReplacementConflictError(RuntimeError):
        pass

    setattr(canonical_adapter_stub, "ConversationReplacementConflictError", _ConversationReplacementConflictError)

    request_validation_stub = ModuleType("utils.request_validation")
    request_validation_stub.NonNegativeOffset = int
    request_validation_stub.PositiveLimit = int

    conversations_db_stub = AutoMockModule("database.conversations")
    conversations_db_stub.get_conversation = MagicMock(return_value={"id": "c1", "status": "completed"})
    conversations_db_stub.is_soft_deleted = lambda row: bool(row.get('deleted'))

    # Deletion's typed lake error is a lazy collaborator of this isolated router.
    object_lake_stub = ModuleType("utils.other.object_lake")
    object_lake_stub.LakeFetchError = type("LakeFetchError", (Exception,), {})

    fakes: dict[str, ModuleType] = {
        "ulid": AutoMockModule("ulid"),
        "pinecone": AutoMockModule("pinecone"),
        "typesense": AutoMockModule("typesense"),
        "database._client": AutoMockModule("database._client"),
        "database.conversations": conversations_db_stub,
        "database.action_items": AutoMockModule("database.action_items"),
        "database.memories": AutoMockModule("database.memories"),
        "database.redis_db": AutoMockModule("database.redis_db"),
        "database.users": AutoMockModule("database.users"),
        "database.vector_db": AutoMockModule("database.vector_db"),
        "firebase_admin": AutoMockModule("firebase_admin"),
        "firebase_admin.messaging": AutoMockModule("firebase_admin.messaging"),
        "firebase_admin.auth": firebase_auth_stub,
        "firebase_admin.credentials": AutoMockModule("firebase_admin.credentials"),
        "firebase_admin.firestore": AutoMockModule("firebase_admin.firestore"),
        "google.cloud.firestore": AutoMockModule("google.cloud.firestore"),
        "utils.other.endpoints": endpoints_stub,
        "utils.other.storage": AutoMockModule("utils.other.storage"),
        "utils.other.object_lake": object_lake_stub,
        "utils.screen_frames": AutoMockModule("utils.screen_frames"),
        "utils.screen_frames.store": AutoMockModule("utils.screen_frames.store"),
        "utils.conversations.factory": AutoMockModule("utils.conversations.factory"),
        "utils.conversations.render": AutoMockModule("utils.conversations.render"),
        "utils.conversations.process_conversation": AutoMockModule("utils.conversations.process_conversation"),
        "utils.conversations.search": AutoMockModule("utils.conversations.search"),
        "utils.conversations.mcp_transcript_search": AutoMockModule("utils.conversations.mcp_transcript_search"),
        "utils.conversations.calendar_linking": AutoMockModule("utils.conversations.calendar_linking"),
        "utils.conversations.calendar_utils": AutoMockModule("utils.conversations.calendar_utils"),
        "utils.conversations.location": AutoMockModule("utils.conversations.location"),
        "utils.conversations.analytics": AutoMockModule("utils.conversations.analytics"),
        "utils.conversations.v3.service": AutoMockModule("utils.conversations.v3.service"),
        "utils.llm.conversation_processing": AutoMockModule("utils.llm.conversation_processing"),
        "utils.speaker_identification": AutoMockModule("utils.speaker_identification"),
        "utils.app_integrations": AutoMockModule("utils.app_integrations"),
        "utils.review_projection": AutoMockModule("utils.review_projection"),
        "utils.retrieval.tools.calendar_tools": AutoMockModule("utils.retrieval.tools.calendar_tools"),
        "utils.retrieval.tools.google_utils": AutoMockModule("utils.retrieval.tools.google_utils"),
        "utils.memory": memory_pkg,
        "utils.memory.memory_service": memory_service_stub,
        "utils.memory.memory_system": memory_system_stub,
        "utils.memory.canonical_activation": canonical_activation_stub,
        "utils.memory.retraction_scope": retraction_scope_stub,
        "utils.memory.canonical_memory_adapter": canonical_adapter_stub,
        "utils.memory.short_term_lifecycle": AutoMockModule("utils.memory.short_term_lifecycle"),
        "utils.request_validation": request_validation_stub,
    }

    with stub_modules(fakes):
        module = load_module_fresh(
            "routers.conversations",
            os.path.join(str(_BACKEND), "routers", "conversations.py"),
        )
        module.deleted_ids = lambda uid, ids: set()
        yield module


def test_merge_rejects_duplicate_conversation_ids(conv):
    """POST /v1/conversations/merge must reject duplicate identical IDs with HTTP 400."""
    from models.conversation import MergeConversationsRequest
    from starlette.background import BackgroundTasks

    req = MergeConversationsRequest(conversation_ids=["c1", "c1"])
    with pytest.raises(HTTPException) as exc_info:
        conv.merge_conversations(
            request=req,
            background_tasks=BackgroundTasks(),
            uid="test-uid",
        )
    assert exc_info.value.status_code == 400
    assert "duplicate" in exc_info.value.detail.lower()


def test_merge_rejects_duplicate_ids_in_mixed_list(conv):
    """POST /v1/conversations/merge must reject duplicate IDs when mixed with distinct ones."""
    from models.conversation import MergeConversationsRequest
    from starlette.background import BackgroundTasks

    req = MergeConversationsRequest(conversation_ids=["c1", "c2", "c1"])
    with pytest.raises(HTTPException) as exc_info:
        conv.merge_conversations(
            request=req,
            background_tasks=BackgroundTasks(),
            uid="test-uid",
        )
    assert exc_info.value.status_code == 400
    assert "duplicate" in exc_info.value.detail.lower()


def test_merge_atomic_admission_loss_schedules_nothing(conv, monkeypatch):
    from models.conversation import MergeConversationsRequest
    from starlette.background import BackgroundTasks
    from unittest.mock import Mock

    monkeypatch.setattr(
        conv.conversations_db, 'get_conversation', lambda _uid, cid, **kwargs: {'id': cid, 'status': 'completed'}
    )
    monkeypatch.setattr(conv.lifecycle_service.merge_jobs, 'admit', Mock(return_value=None))
    legacy_claim = Mock(side_effect=AssertionError('manual admission must be atomic'))
    monkeypatch.setattr(conv.lifecycle_service, 'begin_merge', legacy_claim)
    tasks = BackgroundTasks()
    with pytest.raises(HTTPException) as error:
        conv.merge_conversations(
            request=MergeConversationsRequest(conversation_ids=['c1', 'c2']), background_tasks=tasks, uid='test-account'
        )
    assert error.value.status_code == 409
    legacy_claim.assert_not_called()
    assert tasks.tasks == []


@pytest.mark.parametrize('setting', ['false', ' OFF ', '0', 'no'])
def test_paused_manual_merge_leaves_sources_and_quota_untouched(conv, monkeypatch, setting):
    from inspect import signature

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    def unexpected():
        pytest.fail('closed admission must precede the quota check')

    app = FastAPI()
    app.include_router(conv.router)
    limited = signature(conv.merge_conversations).parameters['uid'].default.dependency
    app.dependency_overrides[limited] = unexpected
    read = MagicMock()
    admit = MagicMock()
    run = MagicMock()
    monkeypatch.setattr(conv, '_get_valid_conversation_by_id', read)
    monkeypatch.setattr(conv.lifecycle_service.merge_jobs, 'admit', admit)
    monkeypatch.setattr(conv.lifecycle_service.merge_jobs, 'run', run)
    monkeypatch.setenv('MANUAL_CONVERSATION_MERGE_ENABLED', setting)
    with TestClient(app) as client:
        response = client.post('/v1/conversations/merge', json={'conversation_ids': ['c1', 'c2']})
    assert response.status_code == 409
    assert 'Retry-After' not in response.headers
    assert response.json() == {'detail': 'manual_merge_unavailable'}
    read.assert_not_called()
    admit.assert_not_called()
    run.assert_not_called()


@pytest.mark.parametrize('mode', ['off', 'shadow', 'serve'])
def test_merge_endpoint_always_uses_durable_admission_and_returns_exact_target(conv, monkeypatch, mode):
    """Exercise the HTTP route; unrelated capture canaries cannot disable recovery."""
    import utils.conversations.merge_conversations as worker

    monkeypatch.setenv('LIFECYCLE_V2_MODE', mode)
    monkeypatch.setattr(
        conv.conversations_db, 'get_conversation', lambda _uid, cid, **kwargs: {'id': cid, 'status': 'completed'}
    )
    monkeypatch.setattr(worker, 'validate_merge_compatibility', lambda _rows: (True, None, None))
    monkeypatch.setattr(
        conv.lifecycle_service, 'begin_merge', lambda *_args: pytest.fail('nonrecoverable admission must not run')
    )
    admitted = {'job_id': 'synthetic-job', 'dispatch_generation': 4, 'merge_target_id': 'durable-target'}
    monkeypatch.setattr(conv.lifecycle_service.merge_jobs, 'admit', lambda *_args: admitted)
    calls = []
    monkeypatch.setattr(conv.lifecycle_service.merge_jobs, 'run', lambda *args: calls.append(args))
    monkeypatch.setattr(worker, 'perform_merge_async', lambda **kwargs: pytest.fail('must run leased coordinator'))
    app = FastAPI()
    app.include_router(conv.router)
    with TestClient(app) as client:
        response = client.post('/v1/conversations/merge', json={'conversation_ids': ['c1', 'c2']})
    assert response.status_code == 200, response.text
    assert response.json()['job_id'] == admitted['job_id']
    assert response.json()['merged_conversation_id'] == 'durable-target'
    assert calls == [('synthetic-job', 4)]


@pytest.fixture
def merge_status(conv, monkeypatch):
    db = StrictFirestore({})
    monkeypatch.setattr(
        conv.lifecycle_service.merge_jobs.conversation_finalization_jobs, 'get_firestore_client', lambda: db
    )
    app = FastAPI()
    app.include_router(conv.router)
    with TestClient(app) as client:
        yield client, db.rows


@pytest.mark.parametrize(
    'status, phase, code, state, outcome',
    [
        ('queued', 'preparing', None, 'queued', 'unknown'),
        ('leased', 'target_started', None, 'running', 'unknown'),
        ('leased', 'source_retraction', None, 'running', 'unknown'),
        ('queued', 'source_cleanup', None, 'queued', 'unknown'),
        ('leased', 'recovering', None, 'running', 'unknown'),
        ('completed', 'source_cleanup', None, 'completed', 'success'),
        ('completed', 'rolled_back', None, 'rolled_back', 'rolled_back'),
        ('dead_letter', 'rolled_back', 'merge_target_unproven', 'rolled_back', 'rolled_back'),
        ('dead_letter', 'rolled_back', 'merge_lease_expired', 'rolled_back', 'rolled_back'),
        ('dead_letter', 'held', 'merge_deletion_unproven', 'held', 'held'),
        ('dead_letter', 'source_cleanup', 'merge_cleanup_exhausted', 'dead_letter', 'failed'),
        ('cleanup_owed', 'source_cleanup', None, 'dead_letter', 'failed'),
    ],
)
def test_merge_status_returns_only_owner_visible_job_fields(merge_status, status, phase, code, state, outcome):
    client, rows = merge_status
    updated = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows['conversation_finalization_jobs', 'merge-1'] = {
        'uid': 'test-uid',
        'kind': 'conversation_merge',
        'status': status,
        'phase': phase,
        'failure_code': code,
        'conversation_ids': ['c2', 'c1'],
        'merge_target_id': 'durable-target',
        'updated_at': updated,
        'settled_at': updated if status == 'completed' else None,
        'audio_path': 'private',
        'transcript_segments': ['private'],
    }
    response = client.get('/v1/conversations/merge/merge-1')
    assert response.status_code == 200, response.text
    assert response.json() == {
        'job_id': 'merge-1',
        'state': state,
        'terminal': status in ('completed', 'dead_letter', 'cleanup_owed'),
        'outcome': outcome,
        'failure_code': code,
        'source_conversation_ids': ['c2', 'c1'],
        'merged_conversation_id': 'durable-target',
        'updated_at': '2026-12-01T00:00:00Z',
        'settled_at': '2026-12-01T00:00:00Z' if status == 'completed' else None,
    }


def test_merge_status_hides_missing_foreign_unrelated_and_expired_jobs(merge_status):
    client, rows = merge_status
    job = {'uid': 'test-uid', 'kind': 'conversation_merge'}
    rows['conversation_finalization_jobs', 'foreign'] = job | {'uid': 'another-user'}
    rows['conversation_finalization_jobs', 'unrelated'] = job | {'kind': 'conversation_finalization'}
    rows['conversation_finalization_jobs', 'expired'] = job | {'expires_at': datetime(2000, 1, 1, tzinfo=timezone.utc)}
    for job_id in ('missing', 'foreign', 'unrelated', 'expired'):
        response = client.get(f'/v1/conversations/merge/{job_id}')
        assert response.status_code == 404
        assert response.json() == {'detail': 'Merge job not found'}


def test_oversized_merge_is_a_request_rejection_not_an_internal_job_error(conv):
    from models.conversation import MergeConversationsRequest
    from starlette.background import BackgroundTasks

    tasks = BackgroundTasks()
    with pytest.raises(HTTPException) as error:
        conv.merge_conversations(
            request=MergeConversationsRequest(conversation_ids=[str(i) for i in range(101)]),
            background_tasks=tasks,
            uid='test-account',
        )
    assert error.value.status_code == 400
    assert tasks.tasks == []
