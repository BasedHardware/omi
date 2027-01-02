"""Cloud Tasks task-schema contract for durable listen finalization."""

from __future__ import annotations

import asyncio
import json
import logging
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import DEFAULT, AsyncMock, MagicMock, patch

import pytest

from testing.bounded_http import mock_post
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from database import conversation_finalization_jobs as jobs_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.conversation_effect_fence import ConversationEffectSourceChanged, UndeletedConversation
from database.firestore_transaction_retry import FirestoreContentionExhausted
from database import action_item_versions, finalization_tasks
from models.conversation import Conversation
from models.conversation_enums import ConversationSource, ConversationStatus
from models.structured import ActionItem, Structured
from models.transcript_segment import TranscriptSegment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreCollection
from utils.conversations import process_conversation as pc
from utils.conversations.processing_trigger import ProcessingTrigger
from routers.conversation_finalization import _parse_task_payload
import routers.conversation_finalization as finalization_router
import routers.pusher as pusher_router
import utils.pusher_finalization as pusher_finalization
import utils.pusher_protocol as pusher_protocol
from utils.conversations import lifecycle as lifecycle_service
from utils import app_integrations
from utils import cloud_tasks
from utils.conversations.finalizer import ConversationFinalizationDisposition, ConversationFinalizationError
from utils.conversations.recovery import RecoveryStructureUnavailableError
import utils.conversations.finalizer as persisted_finalizer
import services.conversation_finalization as finalization_service


def test_prod_listen_has_replay_binding_without_enabling_live_admission(monkeypatch):
    backend_root = Path(__file__).resolve().parents[2]
    renderer = runpy.run_path(str(backend_root / 'scripts/render_backend_runtime_env.py'))
    # Preserve the safe schema and renderer normalization while avoiding Python
    # YAML tokenization of the large manifest inside the fast-unit CPU budget.
    monkeypatch.setattr(yaml, 'safe_load', lambda stream: yaml.load(stream, Loader=yaml.CSafeLoader))
    manifest = renderer['_load_yaml'](renderer['DEFAULT_MANIFEST'])
    entries = manifest['environments']['prod']['gke']['backend-listen']['env']
    monkeypatch.delenv('LISTEN_FINALIZATION_DISPATCH_MODE', raising=False)
    for name in (
        'SYNC_TASKS_PROJECT',
        'SYNC_TASKS_LOCATION',
        'LISTEN_FINALIZATION_TASKS_QUEUE',
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
        'LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS',
        'LISTEN_FINALIZATION_REPLAY_ENABLED',
    ):
        monkeypatch.setenv(name, entries[name]['value'])
    assert 'LISTEN_FINALIZATION_DISPATCH_MODE' not in entries
    assert cloud_tasks.is_listen_finalization_tasks_configured()
    assert not cloud_tasks.is_listen_finalization_dispatch_enabled()
    assert not cloud_tasks.is_listen_finalization_dispatch_configured()
    assert finalization_service.replay_enabled()
    assert cloud_tasks.get_listen_finalization_tasks_max_attempts() == 5


def _prod_backend_sync_runtime_env(monkeypatch):
    """Render the production backend-sync contract instead of duplicating it here."""
    backend_root = Path(__file__).resolve().parents[2]
    renderer = runpy.run_path(
        str(backend_root / 'scripts/render_backend_runtime_env.py'), run_name='render_backend_runtime_env_contract'
    )
    validator = runpy.run_path(
        str(backend_root / 'scripts/validate-backend-runtime-env.py'), run_name='validate_backend_runtime_env_contract'
    )
    assert validator['validate_runtime_env'](env='prod', check_workflows=True) == []

    manifest = renderer['_load_yaml'](renderer['DEFAULT_MANIFEST'])
    env_entries = manifest['environments']['prod']['cloud_run']['services']['backend-sync']['env']
    for entry in env_entries.values():
        if env_var := entry.get('env_var'):
            monkeypatch.setenv(env_var, f'{env_var.lower()}.contract.invalid')

    handler_path = next(
        route.path for route in finalization_router.router.routes if route.name == 'run_listen_finalization_job'
    )
    handler_url = f'https://backend-sync.contract.invalid{handler_path}'
    invoker_sa = 'finalization-contract@project.iam.gserviceaccount.com'
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_HANDLER_URL', handler_url)
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_INVOKER_SA', invoker_sa)

    rendered_env = dict(line.split('=', 1) for line in renderer['_render_env_vars'](env_entries).splitlines())
    return renderer, env_entries, rendered_env, handler_path


@pytest.fixture
def prod_backend_sync_runtime_env(monkeypatch):
    return _prod_backend_sync_runtime_env(monkeypatch)


@pytest.fixture(autouse=True)
def _isolate_optional_capture_metadata(monkeypatch):
    """External effects have focused service/transaction tests."""
    monkeypatch.setattr(persisted_finalizer, 'save_structured_vector', MagicMock())
    monkeypatch.setattr(persisted_finalizer.conversations_db, "get_conversations_finished_after", lambda *a, **kw: [])

    async def disabled(*_args, **_kwargs):
        return SimpleNamespace(enabled=False, account_generation=None)

    monkeypatch.setattr(persisted_finalizer, "resolve_frame_request_authority", disabled)
    monkeypatch.setattr(
        persisted_finalizer,
        "ensure_conversation_keyframe_job",
        lambda *_args, **_kwargs: pytest.fail("dark rollout must create zero keyframe jobs"),
    )


def _finalization_task_client():
    app = FastAPI()
    app.include_router(finalization_router.router)
    return TestClient(app, raise_server_exceptions=False)


def _cloud_tasks_headers():
    return {
        'authorization': 'Bearer contract-token',
        'x-cloudtasks-taskretrycount': '2',
    }


def _opaque_finalization_task():
    return {'job_id': 'opaque-finalization-job', 'dispatch_generation': 7}


def test_prod_backend_sync_finalization_task_route_uses_rendered_oidc_contract(
    monkeypatch, prod_backend_sync_runtime_env
):
    _, _, rendered_env, handler_path = prod_backend_sync_runtime_env
    verified_claims = {
        'email': rendered_env['LISTEN_FINALIZATION_TASKS_INVOKER_SA'],
        'email_verified': True,
    }
    verify = MagicMock(return_value=verified_claims)
    monkeypatch.setattr(cloud_tasks.id_token, 'verify_oauth2_token', verify)
    # A missing durable job and lock contention are the narrow post-auth seams:
    # they prove the real FastAPI route accepted the task without processing it.
    monkeypatch.setattr(jobs_db, 'get_finalization_job', lambda _job_id: None)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda _key: None)

    with _finalization_task_client() as client:
        response = client.post(
            handler_path,
            json=_opaque_finalization_task(),
            headers=_cloud_tasks_headers(),
        )

    assert response.status_code == 409
    assert response.json() == {'status': 'locked'}
    assert verify.call_args.kwargs['audience'] == rendered_env['LISTEN_FINALIZATION_TASKS_HANDLER_URL']
    assert verify.call_args.args[0] == 'contract-token'


def test_prod_backend_sync_finalization_task_route_fails_closed_without_rendered_handler_binding(
    monkeypatch, prod_backend_sync_runtime_env
):
    renderer, env_entries, _, handler_path = prod_backend_sync_runtime_env
    monkeypatch.delenv('LISTEN_FINALIZATION_TASKS_HANDLER_URL')

    with pytest.raises(ValueError, match='LISTEN_FINALIZATION_TASKS_HANDLER_URL requires'):
        renderer['_render_env_vars'](env_entries)

    verify = MagicMock()
    monkeypatch.setattr(cloud_tasks.id_token, 'verify_oauth2_token', verify)
    with _finalization_task_client() as client:
        response = client.post(handler_path, json=_opaque_finalization_task(), headers=_cloud_tasks_headers())

    assert response.status_code == 403
    verify.assert_not_called()


def test_prod_backend_sync_finalization_task_route_rejects_wrong_audience(monkeypatch, prod_backend_sync_runtime_env):
    _, _, rendered_env, handler_path = prod_backend_sync_runtime_env
    expected_audience = rendered_env['LISTEN_FINALIZATION_TASKS_HANDLER_URL']

    def reject_wrong_audience(_token, _request, *, audience):
        if audience != expected_audience:
            raise ValueError('wrong audience')
        return {
            'email': rendered_env['LISTEN_FINALIZATION_TASKS_INVOKER_SA'],
            'email_verified': True,
        }

    monkeypatch.setattr(cloud_tasks.id_token, 'verify_oauth2_token', reject_wrong_audience)
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE', 'https://wrong-audience.contract.invalid')
    with _finalization_task_client() as client:
        wrong_audience = client.post(handler_path, json=_opaque_finalization_task(), headers=_cloud_tasks_headers())

    assert wrong_audience.status_code == 403


def test_prod_backend_sync_finalization_task_route_rejects_untrusted_identity(
    monkeypatch, prod_backend_sync_runtime_env
):
    _, _, rendered_env, handler_path = prod_backend_sync_runtime_env
    monkeypatch.setattr(
        cloud_tasks.id_token,
        'verify_oauth2_token',
        MagicMock(return_value={'email': 'untrusted@project.iam.gserviceaccount.com', 'email_verified': True}),
    )
    with _finalization_task_client() as client:
        untrusted_identity = client.post(
            handler_path,
            json=_opaque_finalization_task(),
            headers=_cloud_tasks_headers(),
        )

    assert untrusted_identity.status_code == 403


def _mock_lifecycle_conversation(monkeypatch, *, status: str = 'in_progress'):
    monkeypatch.setattr(
        lifecycle_service.conversations_db,
        'get_conversation',
        lambda uid, conversation_id, **kwargs: {'id': conversation_id, 'status': status},
    )


def test_enqueue_uses_only_opaque_job_routing_fields():
    with patch.object(cloud_tasks, 'enqueue_named_task') as enqueue:
        cloud_tasks.enqueue_listen_finalization_job('9ee6f9ce-d6dc-4b5d-bf13-f80eb4fabd36', 7)

    queue, url, task_id, payload = enqueue.call_args.args
    assert queue == ''
    assert url == ''
    assert task_id == 'listen-finalization-9ee6f9ce-d6dc-4b5d-bf13-f80eb4fabd36-7'
    assert payload == {'job_id': '9ee6f9ce-d6dc-4b5d-bf13-f80eb4fabd36', 'dispatch_generation': 7}
    assert set(enqueue.call_args.kwargs) == {'audience', 'invoker_sa', 'schedule_at'}
    assert enqueue.call_args.kwargs['schedule_at'] is None


def test_worker_rejects_task_payloads_with_content_or_credentials():
    assert _parse_task_payload({'job_id': 'job-1', 'dispatch_generation': 1}) == ('job-1', 1)
    assert _parse_task_payload({'job_id': 'job-1', 'dispatch_generation': 1, 'byok_keys': {'openai': 'secret'}}) is None
    assert _parse_task_payload({'job_id': 'job-1', 'dispatch_generation': 1, 'transcript': 'private'}) is None
    assert _parse_task_payload({'job_id': 'job-1', 'dispatch_generation': 1, 'authorization': 'Bearer secret'}) is None


def test_platform_key_job_dispatches_to_cloud_tasks(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'queued', 'dispatch_generation': 2, 'requires_byok': False}
    enqueue = MagicMock()
    _mock_lifecycle_conversation(monkeypatch)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(lifecycle_service, 'enqueue_listen_finalization_job', enqueue)

    result = lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    assert result['route'] == 'cloud_tasks'
    enqueue.assert_called_once_with('job-1', 2)


def test_durable_finalization_acceptance_counts_only_a_new_outbox_job(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'queued', 'dispatch_generation': 2, 'requires_byok': False, 'created': True}
    accepted = MagicMock()
    client_accepted = MagicMock()
    _mock_lifecycle_conversation(monkeypatch)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: False)
    monkeypatch.setattr(lifecycle_service, 'record_journey_accepted', accepted)
    monkeypatch.setattr(lifecycle_service, 'record_client_journey_accepted', client_accepted)

    result = lifecycle_service.request_finalization(
        'uid-1', 'conversation-1', has_byok_keys=False, client_kind='mobile_android'
    )

    assert result['route'] == 'pusher'
    accepted.assert_called_once_with('capture_finalization')
    client_accepted.assert_called_once_with('conversation_finalization', 'mobile_android')


def test_durable_finalization_redelivery_does_not_count_as_new_traffic(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'queued', 'dispatch_generation': 2, 'requires_byok': False, 'created': False}
    accepted = MagicMock()
    client_accepted = MagicMock()
    _mock_lifecycle_conversation(monkeypatch)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: False)
    monkeypatch.setattr(lifecycle_service, 'record_journey_accepted', accepted)
    monkeypatch.setattr(lifecycle_service, 'record_client_journey_accepted', client_accepted)

    lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    accepted.assert_not_called()
    client_accepted.assert_not_called()


def test_enqueue_failure_leaves_job_queued_for_reconciler(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'queued', 'dispatch_generation': 2, 'requires_byok': False}
    fallback = MagicMock()
    _mock_lifecycle_conversation(monkeypatch)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(
        lifecycle_service, 'enqueue_listen_finalization_job', MagicMock(side_effect=RuntimeError('offline'))
    )
    monkeypatch.setattr(lifecycle_service, 'record_fallback', fallback)

    result = lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    assert result['route'] == 'queued'
    fallback.assert_called_once()
    assert fallback.call_args.kwargs['reason'] == 'enqueue_failed'


def test_required_cloud_tasks_rejects_rest_admission_before_outbox_mutation(monkeypatch):
    create = MagicMock()
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', create)
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_configured', lambda: False)

    with pytest.raises(lifecycle_service.FinalizationDispatchUnavailable):
        lifecycle_service.request_finalization(
            'uid-1',
            'conversation-1',
            has_byok_keys=False,
            require_cloud_tasks=True,
        )

    create.assert_not_called()


def test_required_cloud_tasks_rejects_disabled_dispatch_before_outbox_mutation(monkeypatch):
    """A configured-but-disabled worker has no owning pusher for a REST caller."""
    create = MagicMock()
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', create)
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_configured', lambda: True)
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: False)

    with pytest.raises(lifecycle_service.FinalizationDispatchUnavailable):
        lifecycle_service.request_finalization(
            'uid-1',
            'conversation-1',
            has_byok_keys=False,
            require_cloud_tasks=True,
        )

    create.assert_not_called()


def test_non_required_caller_keeps_pusher_route_when_dispatch_disabled(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'queued', 'dispatch_generation': 2, 'requires_byok': False}
    _mock_lifecycle_conversation(monkeypatch)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_configured', lambda: True)
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: False)

    result = lifecycle_service.request_finalization(
        'uid-1', 'conversation-1', has_byok_keys=False, require_cloud_tasks=False
    )

    assert result['route'] == 'pusher'


def test_durable_finalization_maps_exhausted_firestore_contention_to_retryable_admission_failure(monkeypatch):
    create = MagicMock(side_effect=FirestoreContentionExhausted('contention'))
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', create)

    with pytest.raises(lifecycle_service.FinalizationDispatchUnavailable) as raised:
        lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    assert isinstance(raised.value.__cause__, FirestoreContentionExhausted)
    create.assert_called_once()


def test_listen_finalization_dispatch_configuration_requires_every_static_binding(monkeypatch):
    for name in (
        'SYNC_TASKS_PROJECT',
        'SYNC_TASKS_LOCATION',
        'SYNC_TASKS_INVOKER_SA',
        'LISTEN_FINALIZATION_TASKS_QUEUE',
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', 'cloud_tasks')

    assert cloud_tasks.is_listen_finalization_dispatch_configured() is False

    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'project')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'us-central1')
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_QUEUE', 'conversation-finalization')
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://example.invalid/finalize')
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'worker@project.iam.gserviceaccount.com')

    assert cloud_tasks.is_listen_finalization_dispatch_configured() is True


@pytest.mark.parametrize(
    'key,value',
    [
        ('SYNC_TASKS_PROJECT', '  project'),
        ('SYNC_TASKS_PROJECT', 'project/other'),
        ('SYNC_TASKS_LOCATION', 'not-a-region'),
        ('SYNC_TASKS_LOCATION', 'us-central1/other'),
        ('LISTEN_FINALIZATION_TASKS_QUEUE', 'queue/other'),
        ('LISTEN_FINALIZATION_TASKS_QUEUE', ' '),
        ('LISTEN_FINALIZATION_TASKS_QUEUE', 'q' * 101),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'relative/path'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://-invalid/run'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://worker..invalid/run'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://@worker.invalid/run'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://worker.invalid:bad/run'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://worker.invalid:0/run'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://user:password@worker.invalid/run'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://worker.invalid/run#fragment'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://worker.invalid/\nrun'),
        ('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'https://worker.invalid/' + 'x' * 2083),
        ('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'worker@example.invalid'),
        ('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'worker@project..iam.gserviceaccount.com'),
        ('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'worker.@project.iam.gserviceaccount.com'),
        ('LISTEN_FINALIZATION_TASKS_INVOKER_SA', 'worker@project.iam.gserviceaccount.com '),
    ],
)
def test_finalization_binding_rejects_malformed_nonempty_values(monkeypatch, key, value):
    for name, valid in {
        'SYNC_TASKS_PROJECT': 'synthetic-project',
        'SYNC_TASKS_LOCATION': 'us-central1',
        'LISTEN_FINALIZATION_TASKS_QUEUE': 'conversation-finalization',
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL': 'https://worker.invalid/run',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA': 'worker@synthetic-project.iam.gserviceaccount.com',
    }.items():
        monkeypatch.setenv(name, valid)
    assert cloud_tasks.is_listen_finalization_tasks_configured()
    monkeypatch.setenv(key, value)
    assert not cloud_tasks.is_listen_finalization_tasks_configured()


@pytest.mark.parametrize(
    'invoker', ['worker@project.iam.gserviceaccount.com', '123-compute@developer.gserviceaccount.com']
)
def test_finalization_binding_accepts_invoker_fallback_and_loopback_harness(monkeypatch, invoker):
    monkeypatch.setenv('SYNC_TASKS_PROJECT', 'synthetic-project')
    monkeypatch.setenv('SYNC_TASKS_LOCATION', 'us-central1')
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_QUEUE', 'conversation-finalization')
    monkeypatch.setenv('LISTEN_FINALIZATION_TASKS_HANDLER_URL', 'http://127.0.0.1:8080/run')
    monkeypatch.delenv('LISTEN_FINALIZATION_TASKS_INVOKER_SA', raising=False)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', invoker)
    assert cloud_tasks.is_listen_finalization_tasks_configured()


@pytest.mark.parametrize('mode', ['inline', 'cloud_tasks'])
def test_replay_syntax_guard_keeps_existing_live_admission_contract(monkeypatch, mode):
    monkeypatch.setenv('LISTEN_FINALIZATION_DISPATCH_MODE', mode)
    for key in (
        'SYNC_TASKS_PROJECT',
        'SYNC_TASKS_LOCATION',
        'LISTEN_FINALIZATION_TASKS_QUEUE',
        'LISTEN_FINALIZATION_TASKS_HANDLER_URL',
        'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
    ):
        monkeypatch.setenv(key, 'synthetic-nonempty')
    # Live admission has always used mode + presence, with actual enqueue
    # validation owned by Cloud Tasks. This change validates replay only.
    assert cloud_tasks.is_listen_finalization_dispatch_configured() is (mode == 'cloud_tasks')
    assert not cloud_tasks.is_listen_finalization_tasks_configured()


def test_finalization_status_exposes_retry_and_terminal_state(monkeypatch):
    monkeypatch.setattr(
        lifecycle_service.conversations_db,
        'get_conversation',
        lambda uid, conversation_id, **kwargs: {'finalization_job_id': 'job-1'},
    )
    job = {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'status': 'queued', 'attempt_count': 2}
    monkeypatch.setattr(lifecycle_service.jobs_db, 'get_finalization_job', lambda job_id: job)

    assert lifecycle_service.get_finalization_status('uid-1', 'conversation-1') == {
        'job_id': 'job-1',
        'status': 'queued',
        'terminal': False,
        'retryable': True,
        'attempt_count': 2,
        'task_retry_count': 0,
        'meeting_treatment_eligible': False,
        'terminal_outcome': 'unknown',
        'fanout_status': 'unknown',
    }

    job['status'] = 'dead_letter'
    job['task_retry_count'] = 3
    job['meeting_treatment_eligible'] = True
    job['terminal_outcome'] = 'failure'
    job['fanout_status'] = 'fenced'
    assert lifecycle_service.get_finalization_status('uid-1', 'conversation-1') == {
        'job_id': 'job-1',
        'status': 'dead_letter',
        'terminal': True,
        'retryable': False,
        'attempt_count': 2,
        'task_retry_count': 3,
        'meeting_treatment_eligible': True,
        'terminal_outcome': 'failure',
        'fanout_status': 'fenced',
    }


def test_finalization_status_distinguishes_success_from_fenced_completion(monkeypatch):
    monkeypatch.setattr(
        lifecycle_service.conversations_db,
        'get_conversation',
        lambda uid, conversation_id, **kwargs: {'finalization_job_id': 'job-1'},
    )
    job = {
        'uid': 'uid-1',
        'conversation_id': 'conversation-1',
        'status': 'completed',
        'terminal_outcome': 'stale',
        'fanout_status': 'fenced',
    }
    monkeypatch.setattr(lifecycle_service.jobs_db, 'get_finalization_job', lambda job_id: job)

    status = lifecycle_service.get_finalization_status('uid-1', 'conversation-1')

    assert status is not None
    assert status['status'] == 'completed'
    assert status['terminal'] is True
    assert status['terminal_outcome'] == 'stale'
    assert status['fanout_status'] == 'fenced'


def test_go_finalization_status_uses_workerd_for_current_binding(monkeypatch):
    from utils.conversations import workerd_finalization_status

    binding = {
        'finalization_engine': 'go',
        'finalization_owner_epoch': 2,
        'finalization_revision': 3,
    }
    job = {
        **binding,
        'uid': 'uid-1',
        'conversation_id': 'conversation-1',
        'processing_trigger': 'sync_update',
        'status': 'leased',
        'attempt_count': 0,
    }
    monkeypatch.setattr(
        lifecycle_service.conversations_db,
        'get_conversation',
        lambda *_: {**binding, 'finalization_job_id': 'job-1'},
    )
    monkeypatch.setattr(lifecycle_service.jobs_db, 'get_finalization_job', lambda _: job)
    read = MagicMock(return_value={'status': 'queued', 'attempt_count': 2, 'terminal_outcome': 'unknown'})
    monkeypatch.setattr(workerd_finalization_status, 'read_status', read)
    status = lifecycle_service.get_finalization_status('uid-1', 'conversation-1')
    read.assert_called_once_with('uid-1', 'conversation-1', 'job-1', 3)
    assert status is not None
    assert (status['status'], status['terminal'], status['retryable'], status['attempt_count']) == (
        'queued',
        False,
        True,
        2,
    )

    read.side_effect = workerd_finalization_status.StatusUnavailable()
    status = lifecycle_service.get_finalization_status('uid-1', 'conversation-1')
    assert status is not None
    assert (status['status'], status['terminal'], status['retryable'], status['attempt_count']) == (
        'leased',
        False,
        True,
        0,
    )

    read.reset_mock()
    job['finalization_owner_epoch'] = 1
    assert lifecycle_service.get_finalization_status('uid-1', 'conversation-1') is None
    read.assert_not_called()


def test_completed_folded_job_status_survives_handback(monkeypatch):
    from utils.conversations import workerd_finalization_status

    custody = {
        'generation': 'conversation_v1',
        'job_id': 'job-1',
        'uid': 'uid-1',
        'conversation_id': 'conversation-1',
        'processing_trigger': 'sync_update',
        'finalization_engine': 'go',
        'finalization_owner_epoch': 2,
        'finalization_revision': 3,
        'status': 'completed',
        'terminal_outcome': 'success',
        'fanout_status': 'completed',
        'go_fanout_sync_revision': 5,
        'handed_back_sync_revision': 5,
    }
    source = {
        'finalization_engine': 'python',
        'finalization_owner_epoch': 3,
        'finalization_revision': 3,
        'finalization_job_id': 'job-1',
        'go_finalization_custody': custody,
    }
    monkeypatch.setattr(lifecycle_service.conversations_db, 'get_conversation', lambda *_: source)
    lookup = MagicMock(return_value=None)
    read = MagicMock()
    monkeypatch.setattr(lifecycle_service.jobs_db, 'get_finalization_job', lookup)
    monkeypatch.setattr(workerd_finalization_status, 'read_status', read)

    status = lifecycle_service.get_finalization_status('uid-1', 'conversation-1')
    assert status is not None
    assert status['job_id'] == 'job-1'
    assert status['status'] == 'completed' and status['terminal'] is True
    assert status['terminal_outcome'] == 'success' and status['fanout_status'] == 'completed'
    assert lifecycle_service.get_finalization_status('wrong-user', 'conversation-1') is None
    source['finalization_owner_epoch'] = 4
    assert lifecycle_service.get_finalization_status('uid-1', 'conversation-1') is None
    lookup.assert_not_called()
    read.assert_not_called()


def test_byok_live_session_uses_pusher_even_when_platform_jobs_use_cloud_tasks(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'blocked_byok', 'dispatch_generation': 1, 'requires_byok': True}
    enqueue = MagicMock()
    _mock_lifecycle_conversation(monkeypatch)
    resumed = {'job_id': 'job-1', 'status': 'queued', 'dispatch_generation': 1, 'requires_byok': True}
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: True)
    monkeypatch.setattr(lifecycle_service, 'enqueue_listen_finalization_job', enqueue)
    monkeypatch.setattr(
        lifecycle_service.jobs_db, 'resume_blocked_byok_job_for_live_session', MagicMock(return_value=resumed)
    )

    result = lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=True)

    assert result['route'] == 'pusher'
    enqueue.assert_not_called()


def test_byok_job_without_current_keys_remains_explicitly_blocked(monkeypatch):
    intent = {'job_id': 'job-1', 'status': 'blocked_byok', 'dispatch_generation': 1, 'requires_byok': True}
    resume = MagicMock()
    _mock_lifecycle_conversation(monkeypatch)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', MagicMock(return_value=intent))
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: False)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'resume_blocked_byok_job_for_live_session', resume)

    result = lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    assert result['route'] == 'blocked_byok'
    resume.assert_not_called()


def test_lifecycle_runtime_persists_the_fuzzer_decisions_fanout_key(monkeypatch):
    original_decider = lifecycle_service.decide_finalization
    decider = MagicMock(side_effect=original_decider)
    intent = {
        'job_id': 'job-1',
        'status': 'queued',
        'dispatch_generation': 1,
        'requires_byok': False,
        'fanout_key': 'conversation:conversation-1:finalization:1',
    }
    create_intent = MagicMock(return_value=intent)
    monkeypatch.setattr(lifecycle_service, 'decide_finalization', decider)
    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', create_intent)
    monkeypatch.setattr(lifecycle_service, 'is_listen_finalization_dispatch_enabled', lambda: False)

    result = lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    assert result['route'] == 'pusher'
    admission = create_intent.call_args.kwargs['finalization_admission'](
        {'id': 'conversation-1', 'status': ConversationStatus.in_progress.value}
    )
    decider.assert_called_once()
    assert admission['fanout_key'] == 'conversation:conversation-1:finalization:1'


@pytest.mark.parametrize(
    ('status', 'discarded'),
    [
        (ConversationStatus.failed.value, False),
        (ConversationStatus.in_progress.value, True),
    ],
    ids=['failed', 'discarded'],
)
def test_lifecycle_runtime_rejects_late_terminal_finalization(monkeypatch, status, discarded):
    observed = {}

    def create_intent(_uid, _conversation_id, **kwargs):
        admission = kwargs['finalization_admission'](
            {
                'id': 'conversation-1',
                'status': status,
                'discarded': discarded,
                'transcript_segments': [{'text': 'persisted'}],
            }
        )
        observed.update(admission)
        return {
            'job_id': None,
            'status': admission['reason'],
            'dispatch_generation': None,
            'requires_byok': False,
            'fanout_key': None,
        }

    monkeypatch.setattr(lifecycle_service.jobs_db, 'create_or_get_finalization_intent', create_intent)

    result = lifecycle_service.request_finalization('uid-1', 'conversation-1', has_byok_keys=False)

    assert result['route'] == 'noop'
    assert observed == {'accepted': False, 'terminal': True, 'reason': 'terminal', 'fanout_key': None}


class _Request:
    def __init__(self, payload):
        self.payload = payload

    async def json(self):
        return self.payload


class _PusherWebSocket:
    def __init__(self):
        self.sent: list[bytes] = []

    async def send_bytes(self, payload: bytes) -> None:
        self.sent.append(payload)


class _PusherLifecycleWebSocket:
    def __init__(self, receive_bytes):
        self._receive_bytes = receive_bytes
        self.accepted = False
        self.client_state = pusher_router.WebSocketState.DISCONNECTED

    async def accept(self) -> None:
        self.accepted = True

    async def receive_bytes(self) -> bytes:
        return await self._receive_bytes()


class _PusherJourneyAttempt:
    outcomes: list[str] = []

    def __init__(self, journey: str) -> None:
        assert journey == 'pusher_session'

    def finish(self, outcome: str) -> None:
        self.outcomes.append(outcome)


def _patch_pusher_session_dependencies(monkeypatch) -> None:
    monkeypatch.setattr(pusher_router, 'get_audio_bytes_webhook_seconds', lambda _uid: None)
    monkeypatch.setattr(pusher_router, 'is_audio_bytes_app_enabled', lambda _uid: False)
    monkeypatch.setattr(pusher_router.users_db, 'get_user_private_cloud_sync_enabled', lambda _uid: False)
    monkeypatch.setattr(pusher_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(pusher_router, 'PUSHER_ACTIVE_WS_CONNECTIONS', MagicMock())
    monkeypatch.setattr(pusher_router, 'JourneyAttempt', _PusherJourneyAttempt)
    monkeypatch.setattr(pusher_router, 'create_named_task', lambda coro, *, name: asyncio.create_task(coro, name=name))

    async def drain(tasks, *, cancel, **_kwargs):
        if not cancel:
            return
        tasks = list(tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    monkeypatch.setattr(pusher_router, 'drain_tasks', drain)


async def _inline_run_blocking(_executor, func, *args, **kwargs):
    return func(*args, **kwargs)


@pytest.mark.anyio
@pytest.mark.parametrize(('status', 'expected_code'), [('busy', 409), ('completed', 200)])
@pytest.mark.parametrize('deadline', ['true'])
async def test_sync_reprocess_response_preserves_status_and_logs_busy_without_ids(
    monkeypatch, caplog, status, expected_code, deadline
):
    from utils.batch_pipeline import enrichment

    async def run(executor, func, *args, **kwargs):
        expected = finalization_router.postprocess_executor
        assert executor is expected
        return func(*args, **kwargs)

    monkeypatch.setattr(finalization_router, 'run_blocking', run)
    monkeypatch.setattr(enrichment, 'run_enrichment', MagicMock(return_value=status))
    caplog.set_level(logging.INFO, logger=finalization_router.__name__)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}),
        task_retry_count=0,
    )

    assert response.status_code == expected_code
    assert json.loads(response.body) == {'status': status}
    if status == 'busy':
        messages = [record.getMessage() for record in caplog.records if record.levelno == logging.INFO]
        assert messages == ['event=conversation_finalization_sync_reprocess outcome=busy']


@pytest.mark.anyio
async def test_sync_reprocess_expected_retry_answers_409_never_503(monkeypatch):
    # Contract (d): a pending first summary is an expected retry. 503 would make Cloud Tasks
    # system-throttle the whole queue; the route must answer the 409 retry shape instead.
    from utils.batch_pipeline import enrichment
    from utils.enrichment.outbox import FirstSummaryCallbackPending

    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(enrichment, 'run_enrichment', MagicMock(side_effect=FirstSummaryCallbackPending()))

    response = await finalization_router.run_listen_finalization_job(
        _Request({'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}),
        task_retry_count=0,
    )

    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'callback_pending'}


@pytest.mark.anyio
@pytest.mark.parametrize('path', ['merge', 'quiet', 'preclaim', 'claim'])
async def test_pending_deletion_finalization_task_uses_retry_contract(monkeypatch, path):
    """Keep durable work available for a restored owner without using queue-wide 5xx throttling."""
    from utils.conversations import demand_processing

    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    if path == 'merge':
        monkeypatch.setattr(lifecycle_service.merge_jobs, 'run', AsyncMock(return_value='account_pending_deletion'))
        job_id = 'merge-job-1'
    elif path == 'quiet':
        monkeypatch.setattr(
            finalization_router.quiet_finalization,
            'run',
            MagicMock(return_value='account_pending_deletion'),
        )
        job_id = 'quiet-job-1'
    else:
        monkeypatch.setattr(
            jobs_db,
            'get_finalization_job',
            lambda _job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'},
        )
        monkeypatch.setattr(
            finalization_router,
            'account_deletion_blocks_user_work',
            lambda _uid: path == 'preclaim',
        )
        if path == 'claim':
            monkeypatch.setattr(demand_processing, 'admit', lambda *args, **kwargs: True)
            monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda _key: 'lock-token')
            monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda *_args: None)
            monkeypatch.setattr(
                jobs_db,
                'claim_finalization_job',
                lambda *args, **kwargs: {'status': 'account_pending_deletion'},
            )
        job_id = 'job-1'

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': job_id, 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'persistence_fenced'}


@pytest.mark.anyio
async def test_sync_reprocess_unexpected_failure_answers_500(monkeypatch):
    from utils.batch_pipeline import enrichment

    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(enrichment, 'run_enrichment', MagicMock(side_effect=RuntimeError('boom')))

    response = await finalization_router.run_listen_finalization_job(
        _Request({'kind': 'sync_reprocess', 'key': 'a' * 64, 'task_token': 'b' * 32}),
        task_retry_count=0,
    )

    assert response.status_code == 500
    assert json.loads(response.body) == {'status': 'retry'}


@pytest.mark.anyio
async def test_worker_acknowledges_owner_contention_without_spending_retry_budget(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *a, **kw: {
            'status': 'claimed',
            'lease_epoch': 1,
            'attempt_count': 4,
        },
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'attempt_count': 4,
        },
    )
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)
    monkeypatch.setattr(
        finalization_router,
        'finalize_persisted_conversation',
        AsyncMock(
            return_value=ConversationFinalizationDisposition.deferred,
        ),
    )
    retry, complete = AsyncMock(), MagicMock()
    monkeypatch.setattr(finalization_router, '_retry_or_dead_letter', retry)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', complete)
    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}),
        task_retry_count=99,
    )
    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'deferred'}
    retry.assert_not_called()
    complete.assert_not_called()


@pytest.mark.anyio
async def test_worker_retries_processing_failure_before_final_attempt(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1}
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(
        finalization_router,
        'finalize_persisted_conversation',
        AsyncMock(side_effect=ConversationFinalizationError('processing_failed')),
    )
    retryable = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 3)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 500
    assert json.loads(response.body) == {'status': 'retry'}
    retryable.assert_called_once_with('job-1', 1, 1, 'deterministic_processing_failed')


@pytest.mark.anyio
async def test_worker_acknowledges_stale_generation_without_cloud_task_retry(monkeypatch, caplog):
    # Reconciliation has already enqueued the newer generation. Retrying this
    # old named task would return stale_generation forever without claiming an
    # attempt or making progress.
    caplog.set_level(logging.INFO, logger=finalization_router.__name__)
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda _job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'},
    )
    monkeypatch.setattr(finalization_router, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'stale_generation'})

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=2
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dropped', 'reason': 'stale_generation'}
    assert any(
        record.levelno == logging.INFO
        and record.getMessage()
        == 'listen finalization stale generation task acknowledged job=job-1 dispatch_generation=1'
        for record in caplog.records
    )


def test_final_failed_attempt_records_client_failure_after_dead_letter(monkeypatch):
    job = {
        'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc),
        'client_platform': 'android',
    }
    client_terminal = MagicMock()
    grant = MagicMock(return_value='already_requeued')
    monkeypatch.setattr(finalization_service.jobs_db, 'grant_finalization_budget_requeue', grant)
    monkeypatch.setattr(finalization_service.jobs_db, 'mark_finalization_dead_letter', MagicMock(return_value=True))
    monkeypatch.setattr(finalization_service.jobs_db, 'get_finalization_job', MagicMock(return_value=job))
    monkeypatch.setattr(finalization_service, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_service, 'record_conversation_finalization_client_terminal', client_terminal)

    assert finalization_service.final_attempt_failed('job-1', 1, 7, 3) == 'dead_letter'

    client_terminal.assert_called_once_with('failure', job, issue_class='unknown')


@pytest.mark.anyio
async def test_worker_dead_letters_the_final_failed_attempt(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1}
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(
        finalization_router,
        'finalize_persisted_conversation',
        AsyncMock(side_effect=ConversationFinalizationError('processing_failed')),
    )
    dead_letter = MagicMock(return_value='dead_letter')
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 3)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=2
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    dead_letter.assert_called_once_with('job-1', 1, 1, 3, failure_code='deterministic_processing_failed')


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('enabled', 'source_error', 'terminal_expected'),
    [
        (True, RecoveryStructureUnavailableError('minimum'), True),
        (False, RecoveryStructureUnavailableError('minimum'), False),
        (True, TimeoutError('provider timeout'), False),
    ],
)
async def test_recovery_minimum_ends_on_first_failure_only_when_enabled(
    monkeypatch, enabled, source_error, terminal_expected
):
    monkeypatch.setenv('LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED', str(enabled).lower())
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3, 'attempt_count': 1},
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'processing_trigger': 'server_recovery',
            'fanout_status': 'pending',
        },
    )
    error = ConversationFinalizationError('processing_failed')
    error.__cause__ = source_error
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', AsyncMock(side_effect=error))
    terminal = MagicMock(return_value='dead_letter')
    retryable = MagicMock(return_value=True)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', terminal)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    if terminal_expected:
        assert response.status_code == 200
        assert json.loads(response.body) == {'status': 'dead_letter'}
        terminal.assert_called_once_with('job-1', 1, 3, 2, failure_code='recovery_structure_unavailable')
        retryable.assert_not_called()
    else:
        assert response.status_code == 500
        terminal.assert_not_called()
        failure_code = (
            'transient_processing_failed'
            if isinstance(source_error, TimeoutError)
            else 'deterministic_processing_failed'
        )
        retryable.assert_called_once_with('job-1', 1, 3, failure_code)


@pytest.mark.anyio
async def test_recovery_minimum_completes_committed_fanout(monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED', 'true')
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3, 'attempt_count': 1},
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'processing_trigger': 'server_recovery',
            'fanout_status': 'completed',
        },
    )
    error = ConversationFinalizationError('processing_failed')
    error.__cause__ = RecoveryStructureUnavailableError('minimum')
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', AsyncMock(side_effect=error))
    terminal = MagicMock()
    complete = MagicMock(return_value=True)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', terminal)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', complete)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'done'}
    complete.assert_called_once_with('job-1', 1, 3)
    terminal.assert_not_called()


@pytest.mark.anyio
async def test_worker_durable_failure_budget_survives_a_new_task_generation(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 8, 'attempt_count': 4},
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    finalizer = AsyncMock(side_effect=ConversationFinalizationError('processing_failed'))
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', finalizer)
    dead_letter = MagicMock(return_value='dead_letter')
    retryable = MagicMock()
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 9}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    assert finalizer.await_args.kwargs['final_attempt'] is True
    dead_letter.assert_called_once_with('job-1', 9, 8, 5, failure_code='deterministic_processing_failed')
    retryable.assert_not_called()


@pytest.mark.anyio
async def test_worker_closes_exhausted_crash_budget_before_processing(monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true')
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    claim = MagicMock(return_value={'status': 'claimed', 'lease_epoch': 9, 'attempt_count': 5})
    monkeypatch.setattr(jobs_db, 'claim_finalization_job', claim)
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    finalizer = AsyncMock()
    terminal = MagicMock(return_value='dead_letter')
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', finalizer)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', terminal)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 6}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    claim.assert_called_once_with('job-1', 6, count_worker_claim=True)
    terminal.assert_called_once_with('job-1', 6, 9, 5)
    finalizer.assert_not_awaited()


@pytest.mark.anyio
async def test_worker_completes_committed_fanout_after_crashes_exhaust_budget(monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true')
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    claim = MagicMock(return_value={'status': 'claimed', 'lease_epoch': 6, 'attempt_count': 5})
    monkeypatch.setattr(jobs_db, 'claim_finalization_job', claim)
    job = {
        'uid': 'uid-1',
        'conversation_id': 'conversation-1',
        'fanout_status': 'completed',
        'created_at': 'accepted-at',
    }
    monkeypatch.setattr(jobs_db, 'get_finalization_job', lambda job_id: job)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    complete = MagicMock(return_value=True)
    dead_letter = MagicMock()
    finalizer = AsyncMock()
    capture_terminal = MagicMock()
    client_terminal = MagicMock()
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', complete)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', finalizer)
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', capture_terminal)
    monkeypatch.setattr(finalization_router, 'record_conversation_finalization_client_terminal', client_terminal)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 6}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'done'}
    claim.assert_called_once_with('job-1', 6, count_worker_claim=True)
    complete.assert_called_once_with('job-1', 6, 6)
    dead_letter.assert_not_called()
    finalizer.assert_not_awaited()
    capture_terminal.assert_called_once_with('success', 'accepted-at')
    client_terminal.assert_called_once_with('success', job)


@pytest.mark.anyio
async def test_worker_completes_claimed_job(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1}
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'created_at': 'accepted-at'},
    )
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', AsyncMock())
    completed = MagicMock(return_value=True)
    terminal = MagicMock()
    client_terminal = MagicMock()
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', completed)
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', terminal)
    monkeypatch.setattr(finalization_router, 'record_conversation_finalization_client_terminal', client_terminal)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'done'}
    completed.assert_called_once_with('job-1', 1, 1)
    terminal.assert_called_once_with('success', 'accepted-at')
    client_terminal.assert_called_once_with(
        'success', {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'created_at': 'accepted-at'}
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('force_process', 'trigger', 'background_flex_eligible'),
    [
        (True, ProcessingTrigger.CLIENT_FINALIZE, False),
        (False, ProcessingTrigger.CAPTURE_END, True),
    ],
)
async def test_worker_forwards_processing_mode_from_the_durable_job(
    monkeypatch, force_process, trigger, background_flex_eligible
):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1}
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'force_process': force_process,
            'created_at': 'accepted-at',
        },
    )
    finalizer = AsyncMock()
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', finalizer)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', MagicMock(return_value=True))
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', MagicMock())

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    finalizer.assert_awaited_once_with(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=1,
        lease_epoch=1,
        trigger=trigger,
        selfheal_pilot_id=None,
        background_flex_eligible=background_flex_eligible,
        final_attempt=False,
    )


@pytest.mark.anyio
async def test_worker_marks_the_terminal_attempt_so_delivery_cannot_strand_the_conversation(monkeypatch):
    """The last attempt dead-letters regardless, so the finalizer may drop a failing webhook."""
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1}
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'created_at': 'accepted-at'},
    )
    finalizer = AsyncMock()
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', finalizer)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', MagicMock(return_value=True))
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 3)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=2
    )

    assert response.status_code == 200
    assert finalizer.await_args.kwargs['final_attempt'] is True


@pytest.mark.anyio
async def test_worker_closes_a_fenced_finalization_without_fanout(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1}
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'created_at': 'accepted-at'},
    )
    monkeypatch.setattr(
        finalization_router,
        'finalize_persisted_conversation',
        AsyncMock(return_value=ConversationFinalizationDisposition.fenced),
    )
    normal_completion = MagicMock()
    fenced_completion = MagicMock(return_value=True)
    retryable = MagicMock()
    dead_letter = MagicMock()
    terminal = MagicMock()
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', normal_completion)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(finalization_router.lifecycle_service, 'complete_fenced_finalization', fenced_completion)
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', terminal)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'done'}
    normal_completion.assert_not_called()
    fenced_completion.assert_called_once_with('job-1', 1, 1)
    retryable.assert_not_called()
    dead_letter.assert_not_called()
    terminal.assert_called_once_with('stale', 'accepted-at')


@pytest.mark.anyio
@pytest.mark.parametrize('preview,owned', [(False, True), (True, True), (True, False)])
@pytest.mark.parametrize('reason', ['recording_privacy_changed', 'account_deleted'])
async def test_worker_drops_batch_recording_privacy_refusal_at_registration(
    monkeypatch, caplog, preview, owned, reason
):
    row = {
        'id': 'conversation-1',
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': True,
        'server_batch_only': True,
        'has_content': True,
        'server_batch_audio_start': 1,
        'server_batch_audio_end': 2,
    }
    conversation = SimpleNamespace(
        transcript_segments=[object()] if preview else [],
        status=ConversationStatus.completed,
        geolocation=None,
        discarded=False,
        model_dump=lambda: {},
    )
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 9}
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 3)
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer, '_load_admitted_conversation', AsyncMock(return_value=(None, row, conversation))
    )
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    failure = MagicMock()
    monkeypatch.setattr(persisted_finalizer, 'record_finalization_failure', failure)
    refusal = BatchPrivacyBlocked(reason)
    error: Exception = refusal
    if preview:
        wrapped = HTTPException(
            status_code=500, detail=persisted_finalizer.GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
        )
        wrapped.__cause__ = refusal
        error = wrapped
    register = MagicMock(side_effect=error)
    monkeypatch.setattr(persisted_finalizer, 'register_recording', register)
    fanout = MagicMock()
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', fanout)
    fenced_completion = MagicMock(return_value=owned)
    retryable = MagicMock()
    dead_letter = MagicMock()
    monkeypatch.setattr(jobs_db, 'mark_finalization_fenced', fenced_completion)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', dead_letter)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=2
    )

    failure.assert_not_called()
    assert 'failure=processing_failed' not in caplog.text
    if owned:
        assert response.status_code == 200
        assert json.loads(bytes(response.body)) == {'status': 'dropped', 'reason': 'batch_privacy_blocked'}
        assert f'failure=batch_privacy_blocked reason={reason}' in caplog.text
    else:
        assert response.status_code == 409
        assert json.loads(bytes(response.body)) == {'status': 'completion_conflict'}
    register.assert_called_once()
    fenced_completion.assert_called_once_with('job-1', 1, 9, privacy_reason=refusal.reason)
    fanout.assert_not_called()
    retryable.assert_not_called()
    dead_letter.assert_not_called()


@pytest.mark.anyio
async def test_worker_requeues_an_unexpected_failure_after_claim(monkeypatch, caplog):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 9}
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(
        finalization_router, 'finalize_persisted_conversation', AsyncMock(side_effect=RuntimeError('raw text'))
    )
    retryable = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 3)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 500
    assert json.loads(response.body) == {'status': 'retry'}
    retryable.assert_called_once_with('job-1', 1, 9, 'worker_failed')
    assert 'reason=worker_failed' in caplog.text
    assert 'raw text' not in caplog.text


@pytest.mark.anyio
async def test_pusher_rejects_legacy_finalization_without_a_durable_job():
    websocket = _PusherWebSocket()

    await pusher_finalization.process_conversation_task('uid-1', 'conversation-1', 'en', websocket)

    frame_type = int.from_bytes(websocket.sent[0][:4], 'little')
    result = json.loads(websocket.sent[0][4:])
    assert frame_type == 201
    assert result == {'conversation_id': 'conversation-1', 'error': 'durable_job_required'}


@pytest.mark.parametrize(
    ('close_code', 'application_failed', 'outcome'),
    [
        (1000, False, 'success'),
        (1001, False, 'success'),
        (1006, False, 'cancelled'),
        (1011, False, 'failure'),
        (1000, True, 'failure'),
    ],
)
def test_pusher_session_outcome_keeps_normal_disconnects_out_of_failures(close_code, application_failed, outcome):
    assert pusher_protocol.pusher_session_outcome(close_code, application_failed=application_failed) == outcome


@pytest.mark.anyio
async def test_pusher_setup_cancellation_terminalizes_an_accepted_session(monkeypatch):
    _PusherJourneyAttempt.outcomes = []

    async def cancel_during_setup(*_args, **_kwargs):
        raise asyncio.CancelledError

    websocket = _PusherLifecycleWebSocket(receive_bytes=AsyncMock())
    monkeypatch.setattr(pusher_router, 'get_audio_bytes_webhook_seconds', lambda _uid: None)
    monkeypatch.setattr(pusher_router, 'run_blocking', cancel_during_setup)
    monkeypatch.setattr(pusher_router, 'JourneyAttempt', _PusherJourneyAttempt)

    with pytest.raises(asyncio.CancelledError):
        await pusher_router._websocket_util_trigger(websocket, 'uid-1')

    assert websocket.accepted is True
    assert _PusherJourneyAttempt.outcomes == ['cancelled']


@pytest.mark.anyio
async def test_pusher_background_task_crash_terminalizes_as_failure(monkeypatch):
    _PusherJourneyAttempt.outcomes = []
    _patch_pusher_session_dependencies(monkeypatch)
    websocket = _PusherLifecycleWebSocket(receive_bytes=AsyncMock())

    async def supervisor(**_kwargs):
        return SimpleNamespace(reason='crash', task_name='ws:uid-1:transcripts')

    monkeypatch.setattr(pusher_router, 'supervise_tasks', supervisor)

    await pusher_router._websocket_util_trigger(websocket, 'uid-1')

    assert websocket.accepted is True
    assert _PusherJourneyAttempt.outcomes == ['failure']


@pytest.mark.anyio
async def test_pusher_dead_peer_timeout_terminalizes_as_failure(monkeypatch):
    _PusherJourneyAttempt.outcomes = []
    _patch_pusher_session_dependencies(monkeypatch)

    async def timeout() -> bytes:
        raise asyncio.TimeoutError

    websocket = _PusherLifecycleWebSocket(receive_bytes=timeout)

    async def supervisor(*, receive_task, **_kwargs):
        await receive_task
        return SimpleNamespace(reason='disconnect', task_name='ws:uid-1:receive')

    monkeypatch.setattr(pusher_router, 'supervise_tasks', supervisor)

    await pusher_router._websocket_util_trigger(websocket, 'uid-1')

    assert websocket.accepted is True
    assert _PusherJourneyAttempt.outcomes == ['failure']


@pytest.mark.anyio
@pytest.mark.parametrize('rollover', [False, True])
async def test_pusher_claims_the_durable_job_before_finalizing(monkeypatch, rollover):
    websocket = _PusherWebSocket()
    claim = MagicMock(return_value={'status': 'claimed', 'lease_epoch': 7, 'attempt_count': 1})
    completed = MagicMock(return_value=True)
    finalizer = AsyncMock()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(jobs_db, 'claim_finalization_job', claim)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', completed)
    monkeypatch.setattr(pusher_finalization, 'finalize_persisted_conversation', finalizer)

    await pusher_finalization.process_conversation_task(
        'uid-1',
        'conversation-1',
        'en',
        websocket,
        finalization_job_id='job-1',
        dispatch_generation=3,
        background_rollover=rollover,
    )

    claim.assert_called_once_with(
        'job-1',
        3,
        allow_byok=False,
        expected_uid='uid-1',
        expected_conversation_id='conversation-1',
    )
    finalizer.assert_awaited_once_with(
        'uid-1',
        'conversation-1',
        'en',
        finalization_job_id='job-1',
        dispatch_generation=3,
        lease_epoch=7,
        background_structure=rollover,
        final_attempt=False,
    )
    completed.assert_called_once_with('job-1', 3, 7)
    assert json.loads(websocket.sent[0][4:]) == {'conversation_id': 'conversation-1', 'success': True}


@pytest.mark.anyio
async def test_pusher_keeps_a_completed_job_terminal_when_source_result_delivery_fails(monkeypatch):
    """#9995: source disconnect after 104 cannot reclassify durable success."""
    websocket = _PusherWebSocket()

    async def closed_send(_payload: bytes) -> None:
        raise RuntimeError('Cannot call send once closed')

    websocket.send_bytes = closed_send
    completed = MagicMock(return_value=True)
    retryable = MagicMock()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 7, 'attempt_count': 1},
    )
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', completed)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(pusher_finalization, 'finalize_persisted_conversation', AsyncMock())

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    completed.assert_called_once_with('job-1', 3, 7)
    retryable.assert_not_called()


@pytest.mark.anyio
async def test_pusher_closes_a_fenced_finalization_without_fanout(monkeypatch):
    websocket = _PusherWebSocket()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 7, 'attempt_count': 1},
    )
    monkeypatch.setattr(
        pusher_finalization,
        'finalize_persisted_conversation',
        AsyncMock(return_value=ConversationFinalizationDisposition.fenced),
    )
    normal_completion = MagicMock()
    fenced_completion = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', normal_completion)
    monkeypatch.setattr(pusher_finalization.lifecycle_service, 'complete_fenced_finalization', fenced_completion)

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    normal_completion.assert_not_called()
    fenced_completion.assert_called_once_with('job-1', 3, 7)
    assert json.loads(websocket.sent[0][4:]) == {'conversation_id': 'conversation-1', 'fenced': True}


@pytest.mark.anyio
async def test_pusher_replays_a_terminal_fenced_job_without_completed_signal(monkeypatch):
    websocket = _PusherWebSocket()
    finalizer = AsyncMock()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'fenced', 'lease_epoch': None}
    )
    monkeypatch.setattr(pusher_finalization, 'finalize_persisted_conversation', finalizer)

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    finalizer.assert_not_awaited()
    assert json.loads(websocket.sent[0][4:]) == {'conversation_id': 'conversation-1', 'fenced': True}


@pytest.mark.anyio
async def test_pusher_requeues_an_unexpected_failure_after_claim(monkeypatch):
    websocket = _PusherWebSocket()
    retryable = MagicMock(return_value=True)
    retries = MagicMock()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 4, 'attempt_count': 0},
    )
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(pusher_finalization.LISTEN_FINALIZATION_RETRIES_TOTAL, 'inc', retries)
    monkeypatch.setattr(pusher_finalization, 'get_listen_finalization_tasks_max_attempts', lambda: 5)
    monkeypatch.setattr(
        pusher_finalization, 'finalize_persisted_conversation', AsyncMock(side_effect=RuntimeError('raw transcript'))
    )

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    retryable.assert_called_once_with('job-1', 3, 4, 'deterministic_processing_failed')
    retries.assert_called_once_with()
    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'deterministic_processing_failed',
        'terminal': False,
    }


@pytest.mark.anyio
async def test_pusher_does_not_dead_letter_a_job_whose_only_claims_were_session_handoffs(monkeypatch):
    """Reconnect re-claims must not consume the processing attempt budget.

    Production MIC dead-letters tracked lease handoffs, not failed processing.
    """
    websocket = _PusherWebSocket()
    retryable = MagicMock(return_value=True)
    dead_letter = MagicMock(return_value='dead_letter')
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 9, 'attempt_count': 0},
    )
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(pusher_finalization, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(pusher_finalization, 'get_listen_finalization_tasks_max_attempts', lambda: 5)
    monkeypatch.setattr(
        pusher_finalization,
        'finalize_persisted_conversation',
        AsyncMock(side_effect=ConversationFinalizationError('processing_failed')),
    )

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    retryable.assert_called_once_with('job-1', 3, 9, 'deterministic_processing_failed')
    dead_letter.assert_not_called()
    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'deterministic_processing_failed',
        'terminal': False,
    }


@pytest.mark.anyio
async def test_pusher_dead_letters_a_job_that_exhausted_its_attempt_budget(monkeypatch):
    """Inline dispatch owns the attempt budget: no Cloud Tasks worker will ever exhaust it.

    Without this the conversation stays `processing` forever and every later
    listen session re-runs the same failing LLM finalization.
    """
    websocket = _PusherWebSocket()
    retryable = MagicMock(return_value=True)
    dead_letter = MagicMock(return_value='dead_letter')
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 4, 'attempt_count': 4},
    )
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(pusher_finalization, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(pusher_finalization, 'get_listen_finalization_tasks_max_attempts', lambda: 5)
    monkeypatch.setattr(
        pusher_finalization,
        'finalize_persisted_conversation',
        AsyncMock(side_effect=ConversationFinalizationError('processing_failed')),
    )

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    dead_letter.assert_called_once_with('job-1', 3, 4, 5, failure_code='deterministic_processing_failed')
    retryable.assert_not_called()
    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'deterministic_processing_failed',
        'terminal': True,
    }


@pytest.mark.anyio
async def test_pusher_lease_loss_never_terminalizes_a_newer_finalization_owner(monkeypatch):
    websocket = _PusherWebSocket()
    dead_letter = MagicMock(return_value='conflict')
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 4, 'attempt_count': 4},
    )
    monkeypatch.setattr(pusher_finalization, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(pusher_finalization, 'get_listen_finalization_tasks_max_attempts', lambda: 5)
    monkeypatch.setattr(
        pusher_finalization,
        'finalize_persisted_conversation',
        AsyncMock(side_effect=ConversationFinalizationError('processing_failed')),
    )

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    dead_letter.assert_called_once_with('job-1', 3, 4, 5, failure_code='deterministic_processing_failed')
    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'deterministic_processing_failed',
        'terminal': False,
    }


@pytest.mark.anyio
async def test_pusher_tells_the_live_session_a_dead_lettered_job_is_terminal(monkeypatch):
    websocket = _PusherWebSocket()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'dead_letter', 'lease_epoch': None, 'attempt_count': 0},
    )

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'job_dead_letter',
        'terminal': True,
    }


@pytest.mark.anyio
async def test_legacy_pusher_result_keeps_stale_generation_response_backward_compatible(monkeypatch):
    websocket = _PusherWebSocket()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'stale_generation', 'lease_epoch': None, 'attempt_count': 0},
    )

    await pusher_finalization.process_conversation_task(
        'uid-1', 'conversation-1', 'en', websocket, finalization_job_id='job-1', dispatch_generation=3
    )

    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'job_stale_generation',
        'terminal': False,
    }


@pytest.mark.anyio
async def test_v2_pusher_result_includes_rejected_generation(monkeypatch):
    websocket = _PusherWebSocket()
    monkeypatch.setattr(pusher_finalization, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'stale_generation', 'lease_epoch': None, 'attempt_count': 0},
    )

    await pusher_finalization.process_conversation_task(
        'uid-1',
        'conversation-1',
        'en',
        websocket,
        finalization_job_id='job-1',
        dispatch_generation=3,
        finalization_result_protocol=2,
    )

    assert json.loads(websocket.sent[0][4:]) == {
        'conversation_id': 'conversation-1',
        'error': 'job_stale_generation',
        'dispatch_generation': 3,
        'terminal': False,
    }


def _stub_real_finalizer_over_failing_webhook(monkeypatch, status_code):
    """Real finalizer and real fanout; one installed app's webhook answers ``status_code``.

    Returns the webhook client and the fanout-completion mock.
    """

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1',
        status=ConversationStatus.completed,
        language='en',
        source=SimpleNamespace(value='omi'),
        external_data=None,
        discarded=False,
        is_locked=False,
        started_at=datetime(2026, 8, 19, 12, tzinfo=timezone.utc),
        finished_at=datetime(2026, 8, 19, 12, tzinfo=timezone.utc) + timedelta(minutes=10),
        transcript_segments=[SimpleNamespace(text='substantive exchange', start=0, end=60)],
        structured=SimpleNamespace(title='Captured title', overview='Captured overview'),
    )
    app = SimpleNamespace(
        id='app-1',
        uid='owner-1',
        enabled=True,
        external_integration=SimpleNamespace(webhook_url='https://app.test/hook'),
        triggers_on_conversation_creation=lambda: True,
    )
    response = MagicMock(status_code=status_code, text='origin unreachable')
    client = AsyncMock()
    client.post = AsyncMock(return_value=response)

    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(app_integrations, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.completed.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        lambda *args, **kwargs: {'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'},
    )
    completed = MagicMock(return_value=True)
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', completed)
    monkeypatch.setattr(app_integrations, 'as_sent', lambda uid, conversation, **_: conversation)
    monkeypatch.setattr(app_integrations, 'get_available_apps', lambda uid, **kwargs: [app])
    monkeypatch.setattr(app_integrations, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_integrations, 'conversation_to_dict', lambda value: {})
    monkeypatch.setattr(app_integrations, 'safe_request_target', lambda url: (url, {'headers': {}, 'extensions': {}}))
    monkeypatch.setattr(app_integrations, 'get_webhook_circuit_breaker', lambda url: MagicMock())
    monkeypatch.setattr(app_integrations, 'send_bounded', mock_post)
    monkeypatch.setattr(app_integrations, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(app_integrations, 'record_app_webhook_failure', MagicMock(return_value=0))
    monkeypatch.setattr(app_integrations, '_handle_webhook_health_action', MagicMock())

    return client, completed


@pytest.mark.anyio
@pytest.mark.parametrize(('final_attempt', 'expect_completion'), [(False, False), (True, True)])
async def test_a_webhook_stuck_on_5xx_only_strands_the_conversation_while_retries_remain(
    monkeypatch, final_attempt, expect_completion
):
    """Runs the real finalizer over the real fanout with an app endpoint answering 530.

    A third-party endpoint that has been down for days (webhook health only
    auto-disables after 72h) failed every attempt of the durable job, so the
    conversation dead-lettered and its capture journey ended in `failure`. The
    terminal attempt dead-letters whatever the delivery does, so it drops the
    delivery and completes the conversation instead.
    """

    client, completed = _stub_real_finalizer_over_failing_webhook(monkeypatch, 530)

    async def finalize():
        return await persisted_finalizer.finalize_persisted_conversation(
            'uid-1',
            'conversation-1',
            finalization_job_id='job-1',
            dispatch_generation=2,
            lease_epoch=3,
            final_attempt=final_attempt,
        )

    if expect_completion:
        assert await finalize() == ConversationFinalizationDisposition.completed
        completed.assert_called_once()
    else:
        with pytest.raises(ConversationFinalizationError):
            await finalize()
        completed.assert_not_called()
    assert client.post.await_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize('generation_handoff', [False, True])
async def test_a_webhook_answering_503_for_the_whole_budget_drops_on_the_delivery_that_would_dead_letter(
    monkeypatch, caplog, generation_handoff
):
    """SCA-6940: drive the Cloud Tasks handler, real finalizer and real fanout through the full budget.

    An installed app answering 503 for hours raised ExternalIntegrationFanoutError,
    which classified as a deterministic processing failure and dead-lettered at
    the 4-attempt burst while the drop guard waited for the 5th: 20 conversations
    ended before meeting receipt, keyframes and episode work. A retryable app
    delivery now keeps the full budget, and the delivery that would dead-letter
    drops it and completes the job. With ``generation_handoff`` reconciliation
    reissued each task, so the Cloud Tasks retry header is always 0 and only the
    durable attempt count carries the budget.
    """
    max_attempts = 5
    client, fanout_completed = _stub_real_finalizer_over_failing_webhook(monkeypatch, 503)
    state = {'attempt_count': 0}

    def mark_retryable(job_id, generation, lease_epoch, reason, **kwargs):
        assert reason == 'transient_processing_failed'
        state['attempt_count'] += 1
        return True

    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, '_durable_attempt_cap_enabled', lambda: True)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3, 'attempt_count': state['attempt_count']},
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'created_at': 'accepted-at'},
    )
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', mark_retryable)
    job_completed = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', job_completed)
    dead_letter = MagicMock(return_value='dead_letter')
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', dead_letter)
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_router, 'record_conversation_finalization_client_terminal', MagicMock())
    monkeypatch.setattr(
        finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: max_attempts
    )

    statuses = []
    with caplog.at_level(logging.INFO, logger=app_integrations.logger.name):
        for delivery in range(max_attempts):
            response = await finalization_router.run_listen_finalization_job(
                _Request({'job_id': 'job-1', 'dispatch_generation': 2 + (delivery if generation_handoff else 0)}),
                task_retry_count=0 if generation_handoff else delivery,
            )
            statuses.append((response.status_code, json.loads(response.body)['status']))

    assert statuses == [(500, 'retry')] * (max_attempts - 1) + [(200, 'done')]
    dead_letter.assert_not_called()
    job_completed.assert_called_once()
    fanout_completed.assert_called_once()
    assert client.post.await_count == max_attempts
    drops = [r for r in caplog.records if 'durable webhook delivery dropped on final attempt' in r.getMessage()]
    assert len(drops) == 1


def test_retryable_app_delivery_failure_keeps_the_full_attempt_budget():
    from config.conversation_processing_retry import TRANSIENT_PROCESSING_FAILURE
    from utils.conversations.processing_retry import processing_failure_code

    try:
        try:
            raise app_integrations.ExternalIntegrationFanoutError('1 durable integration deliveries failed')
        except app_integrations.ExternalIntegrationFanoutError as cause:
            raise ConversationFinalizationError('processing_failed') from cause
    except ConversationFinalizationError as error:
        assert processing_failure_code(error) == TRANSIENT_PROCESSING_FAILURE


@pytest.mark.parametrize('max_attempts', [3, 4, 5, 8])
def test_drop_guard_and_dead_letter_agree_on_every_attempt_on_both_workers(monkeypatch, max_attempts):
    """The fanout's `final_attempt` must be true exactly where a fanout failure dead-letters."""
    from config.conversation_processing_retry import TRANSIENT_PROCESSING_FAILURE, finalization_attempt_is_terminal

    monkeypatch.setattr(
        finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: max_attempts
    )
    monkeypatch.setattr(pusher_finalization, 'get_listen_finalization_tasks_max_attempts', lambda: max_attempts)
    for failed in range(max_attempts):
        dead_letters = finalization_attempt_is_terminal(failed + 1, max_attempts, TRANSIENT_PROCESSING_FAILURE)
        for task_retry_count in {0, failed}:
            assert finalization_router._integration_delivery_is_final(task_retry_count, failed) is dead_letters
        assert pusher_finalization._attempt_is_terminal(failed, TRANSIENT_PROCESSING_FAILURE) is dead_letters
        assert dead_letters is (failed + 1 >= max_attempts)


@pytest.mark.anyio
async def test_finalizer_never_logs_a_provider_exception_body(monkeypatch, caplog):
    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(id='conversation-1', status=ConversationStatus.processing, language='en')
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db, 'get_conversation', lambda *args, **kwargs: {'id': 'conversation-1'}
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(
        persisted_finalizer,
        'process_conversation',
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('private transcript excerpt')),
    )

    with pytest.raises(ConversationFinalizationError):
        await persisted_finalizer.finalize_persisted_conversation(
            'uid-1',
            'conversation-1',
            finalization_job_id='job-1',
            dispatch_generation=1,
            lease_epoch=1,
        )

    assert 'private transcript excerpt' not in caplog.text
    assert 'stage=processing exception_type=RuntimeError' in caplog.text
    assert f'job_hash={persisted_finalizer.finalization_diagnostic_id("job-1")}' in caplog.text
    assert f'conversation_hash={persisted_finalizer.finalization_diagnostic_id("conversation-1")}' in caplog.text
    assert 'uid-1' not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('source', 'external_data', 'discarded', 'expected_intent_kwargs'),
    [
        ('omi', None, False, {'conversation_id': 'conversation-1', 'summary': 'Captured title'}),
        (
            'desktop',
            {'conversation_role': 'meeting'},
            False,
            {
                'conversation_id': 'conversation-1',
                'summary': 'Captured title',
                'is_desktop_meeting': True,
                'recommended_action_items': [],
            },
        ),
        ('desktop', {'conversation_role': 'ambient'}, False, None),
        (
            'desktop',
            {'conversation_role': 'meeting', 'conversation_finalization_reason': 'max_duration_rotation'},
            False,
            None,
        ),
        ('desktop', {'conversation_role': 'meeting'}, True, None),
    ],
)
@pytest.mark.parametrize('quiet', [False, True])
async def test_completed_conversation_replays_only_the_durable_fanout_boundary(
    monkeypatch, quiet, source, external_data, discarded, expected_intent_kwargs
):
    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1',
        status=ConversationStatus.completed,
        language='en',
        source=SimpleNamespace(value=source),
        external_data=external_data,
        discarded=discarded,
        started_at=datetime(2026, 8, 18, 12, tzinfo=timezone.utc),
        finished_at=datetime(2026, 8, 18, 12, tzinfo=timezone.utc) + timedelta(minutes=10),
        transcript_segments=[SimpleNamespace(text='substantive exchange', start=0, end=60)],
        structured=SimpleNamespace(title='Captured title', overview='Captured overview'),
    )
    integrations = AsyncMock(return_value=[])
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.completed.value,
            'discarded': False,
            'v3_quiet_repair': quiet,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    extracted = MagicMock()
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', extracted)
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        lambda *args, **kwargs: {'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'},
    )
    completed = MagicMock(return_value=True)
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', completed)
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)
    receipt_writer = MagicMock(return_value=None)
    monkeypatch.setattr(persisted_finalizer, 'record_finalized_meeting_receipt', receipt_writer)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    if quiet:
        integrations.assert_not_awaited()
    else:
        integrations.assert_awaited_once_with(
            'uid-1',
            conversation,
            idempotency_key='conversation:conversation-1:finalization',
            require_delivery=True,
            last_delivery_attempt=False,
        )
    if discarded or quiet:
        extracted.assert_not_called()
    else:
        extracted.assert_called_once_with('uid-1', conversation, effect_source=UndeletedConversation('conversation-1'))
    assert disposition == ConversationFinalizationDisposition.completed
    completed.assert_called_once_with('job-1', 2, 3)
    receipt_writer.assert_called_once_with('uid-1', conversation, finalization_job_id='job-1')


@pytest.mark.anyio
async def test_async_finalizer_records_degraded_redis_location_fallback(monkeypatch):
    conversation = SimpleNamespace(id='conversation-1', status=ConversationStatus.completed, language='en')
    fallback = MagicMock()
    resolved = MagicMock()
    integrations = AsyncMock(return_value=[])
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {'id': 'conversation-1', 'status': ConversationStatus.completed.value},
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(
        persisted_finalizer,
        'get_cached_user_geolocation',
        lambda uid: {'latitude': 37.7749, 'longitude': -122.4194},
    )
    monkeypatch.setattr(persisted_finalizer, 'record_fallback', fallback)
    monkeypatch.setattr(persisted_finalizer, 'async_resolve_geolocation', AsyncMock(return_value=resolved))
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        lambda *args, **kwargs: {'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'},
    )
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', lambda *args: True)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)

    await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    fallback.assert_called_once_with(
        component='conversation_finalization',
        from_mode='conversation_snapshot',
        to_mode='redis_user_cache',
        reason='other',
        outcome='degraded',
        log=persisted_finalizer.logger,
    )
    assert conversation.geolocation is resolved


@pytest.mark.anyio
async def test_finalizer_fences_a_deleted_conversation_before_processing(monkeypatch):
    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    process = MagicMock()
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(persisted_finalizer.conversations_db, 'get_conversation', lambda *args, **kwargs: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', process)
    claim_fanout = MagicMock(
        return_value={'status': 'fenced', 'fanout_key': 'conversation:conversation-1:finalization'}
    )
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim_fanout)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == ConversationFinalizationDisposition.fenced
    process.assert_not_called()
    claim_fanout.assert_called_once_with('job-1', 2, 3)


@pytest.mark.anyio
async def test_deleted_conversation_after_delivered_fanout_replay_completes_job(monkeypatch):
    """A deletion after durable fanout acknowledgement cannot strand the lease."""
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db, 'claim_finalization_job', lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3}
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(persisted_finalizer.conversations_db, 'get_conversation', lambda *args, **kwargs: None)
    fanout = MagicMock(return_value={'status': 'completed', 'fanout_key': 'conversation:conversation-1:finalization'})
    integrations = AsyncMock()
    completed = MagicMock(return_value=True)
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', fanout)
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', completed)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 2}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'done'}
    fanout.assert_called_once_with('job-1', 2, 3)
    integrations.assert_not_awaited()
    completed.assert_called_once_with('job-1', 2, 3)


@pytest.mark.anyio
async def test_finalizer_skips_fanout_when_atomic_claim_is_fenced(monkeypatch):
    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(id='conversation-1', status=ConversationStatus.processing, language='en')
    integrations = AsyncMock()
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', lambda *args, **kwargs: conversation)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    claim_fanout = MagicMock(
        return_value={'status': 'fenced', 'fanout_key': 'conversation:conversation-1:finalization'}
    )
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim_fanout)
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == ConversationFinalizationDisposition.fenced
    claim_fanout.assert_called_once_with('job-1', 2, 3)
    integrations.assert_not_awaited()


_CAPTURE_ROW = ('users', 'uid', 'conversations', 'capture')
_TASK_ROWS = ('users', 'uid', 'action_items')


@pytest.fixture
def capture(monkeypatch):
    now = datetime.now(timezone.utc)
    conversation = Conversation(
        id='capture',
        created_at=now,
        started_at=now,
        finished_at=now,
        language='en',
        folder_id='existing-folder',
        source=ConversationSource.omi,
        status=ConversationStatus.processing,
        structured=Structured(),
        transcript_segments=[TranscriptSegment(text='I will book the room.', is_user=True, start=0, end=2)],
    )
    store = StrictFirestore({_CAPTURE_ROW: {**conversation.model_dump(), 'finalization_job_id': 'job'}})
    # The strict fixture requires explicit IDs. Supply the auto IDs the SDK allocates.
    ids = count()
    document = StrictFirestoreCollection.document
    monkeypatch.setattr(
        StrictFirestoreCollection, 'document', lambda ref, name=None: document(ref, name or f't{next(ids)}')
    )
    monkeypatch.setattr(finalization_tasks, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(action_item_versions, 'begin', MagicMock(return_value=('ticket', True)))
    monkeypatch.setattr(action_item_versions, 'finish', MagicMock())
    monkeypatch.setattr(pc.action_items_db, 'bump_action_items_list_version', MagicMock())
    monkeypatch.setattr(pc.action_items_db, 'get_action_items_by_ids', MagicMock(return_value=[]))

    async def inline(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def persist(uid, payload, **kwargs):
        store.rows[_CAPTURE_ROW].update(deepcopy(payload))
        return True

    notes = Structured(
        title='Booking a room',
        overview='Prepare for the meeting.',
        action_items=[ActionItem(description='Book the room')],
    )
    monkeypatch.setattr(pc, '_get_structured', MagicMock(return_value=(notes, False)))
    monkeypatch.setattr(pc, '_enrich_meeting_context', MagicMock(return_value=None))
    monkeypatch.setattr(pc, 'resolve_speakers_for_processing', MagicMock(return_value=False))
    monkeypatch.setattr(pc, 'should_defer_desktop_processing', lambda _: False)
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    monkeypatch.setattr(pc.lifecycle_service, 'persist_processed_conversation', persist)
    monkeypatch.setattr(pc.conversations_db, 'get_conversation', lambda *a, **kw: deepcopy(store.rows[_CAPTURE_ROW]))
    monkeypatch.setattr(
        pc.search_disclosure.conversations,
        'get_conversation_raw_snapshot',
        lambda *a, **kw: deepcopy(store.rows[_CAPTURE_ROW]),
    )
    monkeypatch.setattr(pc.conversations_db, 'update_conversation', MagicMock())
    for name in (
        'trigger_conversation_apps',
        '_extract_memories',
        'record_usage',
        'submit_with_context',
        'emit_product_event',
        'upsert_action_item_vectors_batch',
    ):
        monkeypatch.setattr(pc, name, MagicMock())
    monkeypatch.setattr(pc.ai_profile_refresh, 'schedule_refresh', MagicMock())
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda _: None)
    monkeypatch.setattr(persisted_finalizer, 'await_meeting_evidence', AsyncMock(return_value='not_applicable'))
    monkeypatch.setattr(persisted_finalizer, 'smart_merge_step', AsyncMock(return_value=False))
    monkeypatch.setattr(persisted_finalizer, 'warm_rollout_cohorts', AsyncMock())
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', AsyncMock())
    for name in (
        'link_duplicate_captures',
        'record_finalized_meeting_receipt',
        'schedule_person_voice_learning_retry',
        'extract_memories',
    ):
        monkeypatch.setattr(persisted_finalizer, name, MagicMock())
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        MagicMock(return_value={'status': 'claimed', 'fanout_key': 'key'}),
    )
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', MagicMock(return_value=True)
    )
    return store


async def _deliver_capture(epoch):
    return await persisted_finalizer.finalize_persisted_conversation(
        'uid', 'capture', finalization_job_id='job', dispatch_generation=1, lease_epoch=epoch
    )


@pytest.mark.asyncio
class TestFinalizationTaskCapture:
    """Drive the real deferred runner and replay from a fresh copy of the persisted notes."""

    @pytest.mark.parametrize('failure', ['after_notes', 'task_write'])
    async def test_retry_writes_once_and_preserves_deletion(self, capture, monkeypatch, failure):
        if failure == 'after_notes':
            # Stop between the notes commit and the first in-memory runner.
            persisted_finalizer.lifecycle_service.claim_finalization_fanout.side_effect = [
                RuntimeError('worker exit'),
                DEFAULT,
                DEFAULT,
            ]
        else:
            monkeypatch.setattr(
                finalization_tasks,
                'commit_capture',
                MagicMock(wraps=finalization_tasks.commit_capture, side_effect=[RuntimeError('unavailable'), DEFAULT]),
            )
        with pytest.raises(persisted_finalizer.ConversationFinalizationError):
            await _deliver_capture(1)
        row = capture.rows[_CAPTURE_ROW]
        assert row['status'] == 'completed' and row[finalization_tasks.PENDING_JOB] == 'job'
        assert not any(path[:3] == _TASK_ROWS for path in capture.rows)
        persisted_finalizer.lifecycle_service.complete_finalization_fanout.assert_not_called()

        # Fail after the task transaction but before the fanout receipt.
        persisted_finalizer.trigger_external_integrations.side_effect = [RuntimeError('delivery failed'), []]
        with pytest.raises(persisted_finalizer.ConversationFinalizationError):
            await _deliver_capture(2)
        (task,) = [path for path in capture.rows if path[:3] == _TASK_ROWS]
        assert capture.rows[task]['description'] == 'Book the room'
        assert row[finalization_tasks.PENDING_JOB] is None
        del capture.rows[task]
        assert (await _deliver_capture(3)).value == 'completed'
        assert not any(path[:3] == _TASK_ROWS for path in capture.rows)
        pc._get_structured.assert_called_once()
        pc.upsert_action_item_vectors_batch.assert_called_once()
        persisted_finalizer.lifecycle_service.complete_finalization_fanout.assert_called_once()

    async def test_retried_eager_capture_preserves_deletion(self, capture, monkeypatch):
        persisted_finalizer.lifecycle_service.claim_finalization_fanout.side_effect = [
            RuntimeError('worker exit'),
            DEFAULT,
            DEFAULT,
        ]
        with pytest.raises(persisted_finalizer.ConversationFinalizationError):
            await _deliver_capture(1)
        enqueue = MagicMock()
        monkeypatch.setattr('utils.sync.reprocess.mark_effects', enqueue)
        persisted_finalizer.trigger_external_integrations.side_effect = [RuntimeError('delivery failed'), []]
        with pytest.raises(persisted_finalizer.ConversationFinalizationError):
            await _deliver_capture(2)
        (task,) = [path for path in capture.rows if path[:3] == _TASK_ROWS]
        del capture.rows[task]
        assert (await _deliver_capture(3)).value == 'completed'
        enqueue.assert_not_called()
        assert not any(path[:3] == _TASK_ROWS for path in capture.rows)

    async def test_reprocess_consumes_pending_capture_before_retry(self, capture):
        persisted_finalizer.lifecycle_service.claim_finalization_fanout.side_effect = [
            RuntimeError('worker exit'),
            DEFAULT,
        ]
        with pytest.raises(persisted_finalizer.ConversationFinalizationError):
            await _deliver_capture(1)
        row = capture.rows[_CAPTURE_ROW]
        conversation = persisted_finalizer.deserialize_conversation(deepcopy(row))
        assert finalization_tasks.PENDING_JOB not in conversation.model_dump()
        pc._save_action_items('uid', conversation, trigger=ProcessingTrigger.USER_REPROCESS)
        assert row[finalization_tasks.PENDING_JOB] is None
        (task,) = [path for path in capture.rows if path[:3] == _TASK_ROWS]
        del capture.rows[task]
        pc._save_action_items('uid', conversation, trigger=ProcessingTrigger.USER_REPROCESS)
        assert (await _deliver_capture(2)).value == 'completed'
        assert not any(path[:3] == _TASK_ROWS for path in capture.rows)

    async def test_desktop_capture_retries_without_falling_through_to_tasks(self, capture, monkeypatch):
        capture.rows[_CAPTURE_ROW]['source'] = ConversationSource.desktop
        propose = MagicMock(side_effect=[RuntimeError('unavailable'), True])
        monkeypatch.setattr(pc.conversation_capture, 'process_conversation_before_legacy', propose)
        with pytest.raises(persisted_finalizer.ConversationFinalizationError):
            await _deliver_capture(1)
        persisted_finalizer.trigger_external_integrations.assert_not_awaited()
        assert capture.rows[_CAPTURE_ROW][finalization_tasks.PENDING_JOB] == 'job'
        assert (await _deliver_capture(2)).value == 'completed'
        assert propose.call_count == 2
        assert capture.rows[_CAPTURE_ROW][finalization_tasks.PENDING_JOB] is None
        assert not any(path[:3] == _TASK_ROWS for path in capture.rows)

    async def test_capture_precedes_integrations_and_stale_writer_cannot_replace_deleted_task(self, capture):
        async def integrations(*args, **kwargs):
            assert capture.rows[_CAPTURE_ROW][finalization_tasks.PENDING_JOB] is None
            assert len([path for path in capture.rows if path[:3] == _TASK_ROWS]) == 1
            return []

        persisted_finalizer.trigger_external_integrations.side_effect = integrations
        assert (await _deliver_capture(1)).value == 'completed'
        (task,) = [path for path in capture.rows if path[:3] == _TASK_ROWS]
        del capture.rows[task]
        # An overlapping worker may still have the pending marker in its local snapshot.
        assert finalization_tasks.commit_capture('uid', 'capture', 'job', [{'description': 'Book the room'}]).live == []
        assert not any(path[:3] == _TASK_ROWS for path in capture.rows)

    @pytest.mark.parametrize('pending', [None, 'earlier-job'])
    async def test_no_backfill_from_unmarked_or_foreign_notes(self, capture, pending, monkeypatch):
        row = capture.rows[_CAPTURE_ROW]
        row.update(status='completed', structured=pc._get_structured.return_value[0].model_dump())
        if pending:
            row[finalization_tasks.PENDING_JOB] = pending
        row['source'] = ConversationSource.desktop
        propose = MagicMock()
        monkeypatch.setattr(pc.conversation_capture, 'process_conversation_before_legacy', propose)
        assert (await _deliver_capture(1)).value == 'completed'
        propose.assert_not_called()
        assert not capture.transactions
        pc._get_structured.assert_not_called()

    @pytest.mark.parametrize('claim_status', ['fenced', 'completed'])
    async def test_losing_or_completed_fanout_never_captures(self, capture, claim_status):
        persisted_finalizer.lifecycle_service.claim_finalization_fanout.return_value = {'status': claim_status}
        assert (await _deliver_capture(1)).value == claim_status
        assert not capture.transactions
        persisted_finalizer.trigger_external_integrations.assert_not_awaited()


@pytest.mark.anyio
async def test_finalizer_retries_canonical_memory_extraction_before_fanout(monkeypatch):
    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1', status=ConversationStatus.processing, language='en', discarded=False
    )
    process = MagicMock(return_value=conversation)
    extract = MagicMock(side_effect=RuntimeError('canonical write gate unavailable'))
    claim_fanout = MagicMock(
        return_value={'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'}
    )
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', process)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', extract)
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim_fanout)

    with pytest.raises(ConversationFinalizationError):
        await persisted_finalizer.finalize_persisted_conversation(
            'uid-1',
            'conversation-1',
            finalization_job_id='job-1',
            dispatch_generation=2,
            lease_epoch=3,
        )

    assert process.call_args.kwargs['defer_derived_effects'] is True
    # The ownership fence (fanout claim) now runs before extract_memories;
    # a failing canonical extraction still raises for retry, and the fanout
    # lease is left for the next delivery to re-claim.
    claim_fanout.assert_called_once_with('job-1', 2, 3)
    extract.assert_called_once_with('uid-1', conversation, effect_source=UndeletedConversation('conversation-1'))


@pytest.mark.anyio
async def test_replay_of_a_deleted_conversation_is_terminal(monkeypatch):
    """The memory transaction refuses a deleted conversation: the job ends, and nothing after it is sent."""

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    row = {
        'id': 'conversation-1',
        'status': ConversationStatus.completed.value,
        'discarded': False,
        finalization_tasks.PENDING_JOB: 'job-1',
    }
    conversation = SimpleNamespace(
        id='conversation-1', status=ConversationStatus.completed, language='en', discarded=False
    )
    tasks, integrations = MagicMock(), AsyncMock()
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(persisted_finalizer.conversations_db, 'get_conversation', lambda *a, **k: dict(row))
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(
        persisted_finalizer, 'extract_memories', MagicMock(side_effect=ConversationEffectSourceChanged('deleted'))
    )
    monkeypatch.setattr(persisted_finalizer, 'replay_finalization_tasks', tasks)
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        lambda *args, **kwargs: {'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'},
    )

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1', 'conversation-1', finalization_job_id='job-1', dispatch_generation=2, lease_epoch=3
    )

    assert disposition == ConversationFinalizationDisposition.fenced
    tasks.assert_not_called()
    integrations.assert_not_awaited()


@pytest.mark.anyio
async def test_finalizer_fences_before_memory_extraction_on_fanout_loss(monkeypatch):
    """#10468 r4: extract_memories must not run when the durable fanout claim
    loses to discard/terminal state.  The ownership fence must precede every
    canonical memory side effect."""

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1', status=ConversationStatus.processing, language='en', discarded=False
    )
    extract = MagicMock()
    claim_fanout = MagicMock(
        return_value={'status': 'fenced', 'fanout_key': 'conversation:conversation-1:finalization'}
    )
    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', lambda *args, **kwargs: conversation)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', extract)
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim_fanout)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == ConversationFinalizationDisposition.fenced
    claim_fanout.assert_called_once_with('job-1', 2, 3)
    extract.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize('revision_advanced', [False, True])
async def test_finalizer_fences_before_memory_extraction_on_persistence_loss(monkeypatch, revision_advanced):
    """#10468 r4: when process_conversation reports that lifecycle persistence
    lost (discard/terminal), the finalizer must skip extract_memories entirely
    without even attempting the fanout claim."""

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1', status=ConversationStatus.processing, language='en', discarded=False
    )
    extract = MagicMock()
    claim_fanout = MagicMock()

    def losing_process(_uid, _lang, conv, **kwargs):
        observer = kwargs.get('persistence_observer')
        if observer:
            observer(False)
        return conv

    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
            'finalization_job_id': 'job-1',
            'sync_content_revision': 18,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', losing_process)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', extract)
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim_fanout)

    replay = MagicMock(return_value=revision_advanced)
    monkeypatch.setattr(persisted_finalizer.finalization_jobs_db, 'defer_sync_revision_fence', replay)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == (
        ConversationFinalizationDisposition.deferred
        if revision_advanced
        else ConversationFinalizationDisposition.fenced
    )
    replay.assert_called_once_with('job-1', 2, 3, 18)
    extract.assert_not_called()
    claim_fanout.assert_not_called()


@pytest.mark.anyio
async def test_finalizer_emits_zero_derived_effects_when_claim_loses_after_persistence(monkeypatch):
    """#10468 r5: the durable finalizer must defer the WHOLE derived-effect
    bundle (calendar, usage/app, vector, action/goal, audio, webhook, memory)
    until after a transactionally validated lifecycle/finalization claim.
    Forcing a claim loss AFTER persistence succeeded must leave every
    dispatcher/callback with zero calls — a no-side-effect outcome."""

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1', status=ConversationStatus.processing, language='en', discarded=False
    )
    derived_runner = MagicMock()
    integrations = AsyncMock()

    def contract_faithful_process(_uid, _lang, conv, **kwargs):
        # Simulate the real defer_derived_effects contract: persistence wins,
        # the entire derived bundle is handed back as a deferred runner.
        observer = kwargs.get('persistence_observer')
        if observer:
            observer(True)
        effects_observer = kwargs.get('derived_effects_observer')
        if effects_observer:
            effects_observer(derived_runner)
        return conv

    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', contract_faithful_process)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    claim_fanout = MagicMock(
        return_value={'status': 'fenced', 'fanout_key': 'conversation:conversation-1:finalization'}
    )
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim_fanout)
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == ConversationFinalizationDisposition.fenced
    claim_fanout.assert_called_once_with('job-1', 2, 3)
    # The derived-effect runner must never fire when the claim loses.
    derived_runner.assert_not_called()
    integrations.assert_not_awaited()


@pytest.mark.anyio
async def test_finalizer_runs_derived_effects_only_after_winning_claim(monkeypatch):
    """#10468 r5: when the claim WINS, the deferred derived-effect runner fires
    exactly once (after the claim, before integration fanout)."""

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1', status=ConversationStatus.processing, language='en', discarded=False
    )
    derived_runner = MagicMock()
    integrations = AsyncMock(return_value=[])
    complete = MagicMock(return_value=True)

    def contract_faithful_process(_uid, _lang, conv, **kwargs):
        observer = kwargs.get('persistence_observer')
        if observer:
            observer(True)
        effects_observer = kwargs.get('derived_effects_observer')
        if effects_observer:
            effects_observer(derived_runner)
        return conv

    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', contract_faithful_process)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        lambda *args, **kwargs: {'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'},
    )
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', complete)
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', integrations)

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == ConversationFinalizationDisposition.completed
    derived_runner.assert_called_once()
    integrations.assert_awaited_once()
    complete.assert_called_once_with('job-1', 2, 3)


@pytest.mark.anyio
async def test_finalizer_completes_when_an_app_permanently_rejects_the_delivery(monkeypatch):
    """A user's broken app webhook (expired token, deleted target) answers every
    retry identically, so it must not strand the conversation in `processing`
    until the finalization job dead-letters. The real fanout runs here."""

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    conversation = SimpleNamespace(
        id='conversation-1',
        status=ConversationStatus.processing,
        language='en',
        discarded=False,
        is_locked=False,
        source=None,
    )
    complete = MagicMock(return_value=True)

    def contract_faithful_process(_uid, _lang, conv, **kwargs):
        if observer := kwargs.get('persistence_observer'):
            observer(True)
        if effects_observer := kwargs.get('derived_effects_observer'):
            effects_observer(MagicMock())
        return conv

    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': 'conversation-1',
            'status': ConversationStatus.processing.value,
            'discarded': False,
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', lambda value: conversation)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'process_conversation', contract_faithful_process)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service,
        'claim_finalization_fanout',
        lambda *args, **kwargs: {'status': 'claimed', 'fanout_key': 'conversation:conversation-1:finalization'},
    )
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', complete)

    app = MagicMock()
    app.id = 'omi-google-drive-integration'
    app.enabled = True
    app.uid = None
    app.external_integration.webhook_url = 'https://app.test/hook'
    app.triggers_on_conversation_creation.return_value = True
    webhook_client = AsyncMock()
    webhook_client.post = AsyncMock(return_value=MagicMock(status_code=401, text='re-authenticate'))
    pinned_url = 'https://8.8.8.8/hook?uid=uid-1'
    safe_target = MagicMock(
        return_value=(
            pinned_url,
            {'headers': {'Host': 'app.test'}, 'extensions': {'sni_hostname': 'app.test'}},
        )
    )
    monkeypatch.setattr(app_integrations, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(app_integrations, 'as_sent', lambda uid, conversation, **_: conversation)
    monkeypatch.setattr(app_integrations, 'get_available_apps', lambda uid, **kwargs: [app])
    monkeypatch.setattr(app_integrations, 'conversation_to_dict', lambda conv: {'id': conv.id})
    monkeypatch.setattr(app_integrations, 'send_bounded', mock_post)
    monkeypatch.setattr(app_integrations, 'get_pinned_delivery_client', lambda: webhook_client)
    monkeypatch.setattr(app_integrations, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_integrations, 'safe_request_target', safe_target)
    record_failure = MagicMock(return_value=0)
    monkeypatch.setattr(app_integrations, 'record_app_webhook_failure', record_failure)
    monkeypatch.setattr(app_integrations, '_handle_webhook_health_action', MagicMock())

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        'conversation-1',
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == ConversationFinalizationDisposition.completed
    complete.assert_called_once_with('job-1', 2, 3)
    safe_target.assert_called_once_with('https://app.test/hook?uid=uid-1')
    webhook_client.post.assert_awaited_once_with(
        pinned_url,
        json={'id': 'conversation-1'},
        headers={'Host': 'app.test', 'X-Omi-Idempotency-Key': 'conversation:conversation-1:finalization'},
        extensions={'sni_hostname': 'app.test'},
        follow_redirects=False,
    )
    # The failure is still owned by webhook health, which disables the app after 72h.
    record_failure.assert_called_once_with('omi-google-drive-integration', 401, 'HTTP 401')


@pytest.mark.anyio
@pytest.mark.parametrize(
    'claim_status,deleted,discarded,structured,emits',
    [
        ('claimed', False, False, True, True),
        ('claimed', True, False, True, False),
        ('claimed', False, True, True, False),
        ('claimed', False, False, False, False),
        ('fenced', False, False, True, False),
        ('completed', False, False, True, True),
        ('completed', True, False, True, False),
        ('completed', False, True, True, False),
        ('completed', False, False, False, False),
    ],
)
@pytest.mark.parametrize('terminal', [False, True])
@pytest.mark.parametrize('vector_case', ['success', 'embedding_error', 'stale', 'index_unavailable', 'minimum'])
async def test_finalizer_summary_vector_requires_visible_structure_and_winning_claim(
    monkeypatch, claim_status, deleted, discarded, structured, emits, vector_case, caplog, terminal
):
    conversation = SimpleNamespace(
        id='conversation-1',
        status=ConversationStatus.completed,
        discarded=discarded,
        recording=terminal == 'recording',
        structured=(
            SimpleNamespace(title='Meeting', title_provenance='server_minimum' if vector_case == 'minimum' else None)
            if structured
            else None
        ),
    )
    emits = emits and vector_case != 'minimum' and terminal != 'recording'
    events = []

    async def inline_run_blocking(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    def claim(*args, **kwargs):
        events.append('claim')
        return {'status': claim_status, 'fanout_key': 'fixture'}

    from utils.metrics import OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL as counter
    import utils.conversations.process_conversation as process

    outcome = 'skipped_stale' if vector_case == 'stale' else 'error'
    before = counter.labels(outcome=outcome)._value.get()
    before_error = counter.labels(outcome='error')._value.get()
    latest = SimpleNamespace(**vars(conversation))
    if vector_case == 'stale' and structured:
        latest.structured = SimpleNamespace(title='New summary revision')
    reads = []

    def deserialize(value):
        reads.append(value)
        return conversation if len(reads) == 1 else latest

    def write(*args):
        events.append('vector')
        if vector_case == 'embedding_error':
            return process.save_structured_vector(*args)
        if vector_case == 'index_unavailable':
            counter.labels(outcome='error').inc()
            return False
        return True

    vector = MagicMock(side_effect=write)
    if vector_case == 'embedding_error':
        monkeypatch.setattr(process, 'generate_embedding', MagicMock(side_effect=ValueError('private provider detail')))

    monkeypatch.setattr(persisted_finalizer, 'run_blocking', inline_run_blocking)
    monkeypatch.setattr(
        persisted_finalizer.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: {
            'id': conversation.id,
            'status': 'completed',
            'deleted': deleted,
            persisted_finalizer.TERMINAL_NO_DERIVED_EFFECTS_FIELD: terminal is True,
            'recording': terminal == 'recording',
        },
    )
    monkeypatch.setattr(persisted_finalizer, 'deserialize_conversation', deserialize)
    monkeypatch.setattr(persisted_finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(persisted_finalizer, 'smart_merge_step', AsyncMock(return_value=False))
    monkeypatch.setattr(persisted_finalizer, 'link_duplicate_captures', MagicMock())
    monkeypatch.setattr(persisted_finalizer, 'save_structured_vector', vector)
    monkeypatch.setattr(persisted_finalizer, 'extract_memories', MagicMock())
    monkeypatch.setattr(persisted_finalizer, 'trigger_external_integrations', AsyncMock())
    monkeypatch.setattr(persisted_finalizer, 'record_finalized_meeting_receipt', MagicMock())
    monkeypatch.setattr(persisted_finalizer, 'schedule_person_voice_learning_retry', MagicMock())
    monkeypatch.setattr(persisted_finalizer.lifecycle_service, 'claim_finalization_fanout', claim)
    monkeypatch.setattr(
        persisted_finalizer.lifecycle_service, 'complete_finalization_fanout', MagicMock(return_value=True)
    )

    disposition = await persisted_finalizer.finalize_persisted_conversation(
        'uid-1',
        conversation.id,
        finalization_job_id='job-1',
        dispatch_generation=2,
        lease_epoch=3,
    )

    assert disposition == (
        ConversationFinalizationDisposition.fenced
        if claim_status == 'fenced'
        else ConversationFinalizationDisposition.completed
    )
    if claim_status == 'completed':
        # Re-finalization path: guards only (no stale compare). The fail-soft
        # wrapper swallows embedding failures, so vector_case='stale' (unpatched
        # real embedding under the hermetic stub) ends in outcome='error' with
        # no vector call, and the disposition still completes.
        if emits and vector_case != 'stale':
            vector.assert_called_once_with('uid-1', latest)
            if vector_case != 'success':
                assert counter.labels(outcome='error')._value.get() == before_error + 1
        else:
            vector.assert_not_called()
    elif emits and vector_case != 'stale':
        vector.assert_called_once_with('uid-1', latest)
        assert events == ['claim', 'vector']
    else:
        vector.assert_not_called()

    if emits and vector_case != 'success' and not (claim_status == 'completed' and vector_case == 'stale'):
        assert counter.labels(outcome=outcome)._value.get() == before + 1
    assert 'processing_failed' not in caplog.text
    assert 'private provider detail' not in caplog.text
    if emits and vector_case in {'embedding_error', 'index_unavailable'}:
        assert 'exception_type=' in caplog.text
    if claim_status == 'claimed':
        persisted_finalizer.lifecycle_service.complete_finalization_fanout.assert_called_once()
        if not discarded and not terminal:
            persisted_finalizer.extract_memories.assert_called_once()
        else:
            persisted_finalizer.extract_memories.assert_not_called()
        persisted_finalizer.record_finalized_meeting_receipt.assert_called_once()


# ---------------------------------------------------------------------------
# Budget-free delayed requeue + dead-letter observability (#20114)
# ---------------------------------------------------------------------------


def _budget_counter(cause):
    return finalization_service.OMI_CONVERSATION_FINALIZATION_BUDGET_REQUEUES_TOTAL.labels(cause=cause)._value.get()


def _dead_letter_counter(cause):
    return finalization_service.OMI_CONVERSATION_FINALIZATION_DEAD_LETTER_TOTAL.labels(
        cause=cause, engine='python', population='other'
    )._value.get()


@pytest.mark.anyio
async def test_first_budget_exhaustion_acknowledges_with_a_delayed_requeue(monkeypatch):
    """The exhausted task is ACKed (200, no 500) so Cloud Tasks stops
    redelivering it into the parked row."""
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1, 'attempt_count': 4},
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    # A delayed second budget requires evidence of a transient failure.
    error = ConversationFinalizationError('processing_failed')
    error.__context__ = TimeoutError('synthetic provider timeout')
    monkeypatch.setattr(
        finalization_router,
        'finalize_persisted_conversation',
        AsyncMock(side_effect=error),
    )
    requeued = MagicMock(return_value='requeued')
    retryable = MagicMock()
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', requeued)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'delayed_requeue'}
    requeued.assert_called_once_with('job-1', 1, 1, 5, failure_code='transient_processing_failed')
    retryable.assert_not_called()


@pytest.mark.anyio
async def test_claim_time_pre_check_grants_the_delayed_requeue_and_acks(monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true')
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 9, 'attempt_count': 5},
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    finalizer = AsyncMock()
    requeued = MagicMock(return_value='requeued')
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', finalizer)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', requeued)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 6}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'delayed_requeue'}
    requeued.assert_called_once_with('job-1', 6, 9, 5)
    finalizer.assert_not_awaited()


@pytest.mark.anyio
async def test_claim_time_pre_check_conflict_keeps_the_existing_409(monkeypatch):
    monkeypatch.setenv('LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED', 'true')
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 9, 'attempt_count': 5},
    )
    monkeypatch.setattr(
        jobs_db, 'get_finalization_job', lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1'}
    )
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', MagicMock(return_value='conflict'))
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 6}), task_retry_count=0
    )

    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'completion_conflict'}


def test_hub_grant_emits_info_log_and_requeue_counter_once(monkeypatch, caplog):
    monkeypatch.setenv('LISTEN_FINALIZATION_BUDGET_REQUEUE_DELAY_SECONDS', '2700')
    caplog.set_level(logging.INFO, logger=finalization_service.logger.name)
    grant = MagicMock(return_value='requeued')
    dead_letter = MagicMock()
    monkeypatch.setattr(finalization_service.jobs_db, 'grant_finalization_budget_requeue', grant)
    monkeypatch.setattr(finalization_service.jobs_db, 'mark_finalization_dead_letter', dead_letter)
    before = _budget_counter('processing_failed')

    assert finalization_service.final_attempt_failed('job-1', 1, 2, 5, failure_code='processing_failed') == 'requeued'

    grant.assert_called_once_with('job-1', 1, 2, 'processing_failed')
    dead_letter.assert_not_called()
    assert _budget_counter('processing_failed') == before + 1
    job_hash = finalization_service.finalization_diagnostic_id('job-1')
    assert [
        record.getMessage() for record in caplog.records if 'one delayed requeue scheduled' in record.getMessage()
    ] == [
        f'listen finalization budget exhausted; one delayed requeue scheduled job_hash={job_hash} '
        f'cause=processing_failed delay_seconds=2700'
    ]


@pytest.mark.parametrize('requires_byok', [False, True])
def test_hub_dead_letter_second_exhaustion_emits_observability_exactly_once(monkeypatch, caplog, requires_byok):
    caplog.set_level(logging.INFO, logger=finalization_service.logger.name)
    monkeypatch.setattr(
        finalization_service.jobs_db, 'grant_finalization_budget_requeue', MagicMock(return_value='already_requeued')
    )
    monkeypatch.setattr(finalization_service.jobs_db, 'mark_finalization_dead_letter', MagicMock(return_value=True))
    monkeypatch.setattr(
        finalization_service.jobs_db,
        'get_finalization_job',
        MagicMock(
            return_value={
                'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc),
                'attempt_count': 5,
                'budget_requeue_count': 1,
                'requires_byok': requires_byok,
            }
        ),
    )
    monkeypatch.setattr(finalization_service, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_service, 'record_conversation_finalization_client_terminal', MagicMock())
    before = _dead_letter_counter('processing_failed')

    assert (
        finalization_service.final_attempt_failed('job-1', 1, 2, 5, failure_code='processing_failed') == 'dead_letter'
    )

    assert _dead_letter_counter('processing_failed') == before + 1
    job_hash = finalization_service.finalization_diagnostic_id('job-1')
    emits = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith('listen finalization dead_letter terminal=')
    ]
    assert len(emits) == 1
    (terminal_log,) = [
        record
        for record in caplog.records
        if record.getMessage().startswith('listen finalization dead_letter terminal=')
    ]
    assert terminal_log.levelno == (logging.WARNING if requires_byok else logging.ERROR)
    assert terminal_log.exc_info is None
    assert emits[0] == (
        f'listen finalization dead_letter terminal=True job_hash={job_hash} cause=processing_failed '
        f'budget_requeues=1 attempt_count=5 dispatch_generation=1 source=worker'
    )


@pytest.mark.parametrize(
    ('cause', 'expected_row_code'),
    [
        ('refresh_lease_busy', 'processing_failed'),
        ('survivor_vector_failed', 'processing_failed'),
        ('processing_failed', 'processing_failed'),
        ('invalid_job', 'final_attempt_failed'),
        ('worker_failed', 'final_attempt_failed'),
        ('recovery_structure_unavailable', 'recovery_structure_unavailable'),
    ],
)
def test_hub_row_code_preserves_the_conversation_vocabulary(monkeypatch, cause, expected_row_code):
    monkeypatch.setattr(
        finalization_service.jobs_db, 'grant_finalization_budget_requeue', MagicMock(return_value='not_requeueable')
    )
    dead_letter = MagicMock(return_value=False)
    monkeypatch.setattr(finalization_service.jobs_db, 'mark_finalization_dead_letter', dead_letter)

    assert finalization_service.final_attempt_failed('job-1', 1, 2, 5, failure_code=cause) == 'conflict'

    written_code = dead_letter.call_args.kwargs.get('failure_code', 'final_attempt_failed')
    assert written_code == expected_row_code


@pytest.mark.anyio
async def test_recovery_structure_exhaustion_stays_immediately_terminal(monkeypatch):
    """The recovery branch is a never-requeue cause: refused grant, terminal
    exactly as today, no park, no requeue counter."""
    monkeypatch.setenv('LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED', 'true')
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(finalization_router, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3, 'attempt_count': 4},
    )
    job_fetches = [
        # The router's deletion-fence pre-claim read; the claim-time read; the
        # hub's journey read (the index sync reuses that fetched job).
        {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'processing_trigger': 'server_recovery',
            'fanout_status': 'pending',
        },
        {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'processing_trigger': 'server_recovery',
            'fanout_status': 'pending',
        },
        {'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc), 'budget_requeue_count': 0},
        {},
    ]
    monkeypatch.setattr(jobs_db, 'get_finalization_job', MagicMock(side_effect=job_fetches))
    error = ConversationFinalizationError('processing_failed')
    error.__cause__ = RecoveryStructureUnavailableError('minimum')
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', AsyncMock(side_effect=error))
    grant = MagicMock(return_value='not_requeueable')
    dead_letter = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'grant_finalization_budget_requeue', grant)
    monkeypatch.setattr(jobs_db, 'mark_finalization_dead_letter', dead_letter)
    monkeypatch.setattr(finalization_service, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_service, 'record_conversation_finalization_client_terminal', MagicMock())
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)
    before = _budget_counter('recovery_structure_unavailable')

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    grant.assert_called_once_with('job-1', 1, 3, 'recovery_structure_unavailable')
    assert dead_letter.call_args.kwargs.get('failure_code') == 'recovery_structure_unavailable'
    assert _budget_counter('recovery_structure_unavailable') == before


@pytest.mark.anyio
async def test_invalid_job_exhaustion_keeps_final_attempt_failed_row_code(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1, 'attempt_count': 4},
    )
    monkeypatch.setattr(jobs_db, 'get_finalization_job', lambda job_id: None)
    grant = MagicMock(return_value='not_requeueable')
    dead_letter = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'grant_finalization_budget_requeue', grant)
    monkeypatch.setattr(jobs_db, 'mark_finalization_dead_letter', dead_letter)
    monkeypatch.setattr(finalization_service, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_service, 'record_conversation_finalization_client_terminal', MagicMock())
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    grant.assert_called_once_with('job-1', 1, 1, 'invalid_job')
    assert dead_letter.call_args.kwargs.get('failure_code', 'final_attempt_failed') == 'final_attempt_failed'


class _RequeueRef:
    def __init__(self, data):
        self.id = 'job-1'
        self.data = data

    def get(self, transaction=None):
        return SimpleNamespace(exists=True, id=self.id, to_dict=lambda: self.data)


class _RequeueTxn:
    def __init__(self):
        self.updates = []

    def update(self, ref, data):
        self.updates.append((ref, data))


@pytest.mark.anyio
async def test_redelivery_after_grant_claims_the_parked_row_as_an_early_attempt(monkeypatch):
    """Pinned accepted behavior (§7b): if the worker dies between the grant
    commit and the task ACK, the un-ACKed exhausted task redelivers, claims the
    parked row (same generation, queued), and runs as an early attempt inside
    the fresh budget."""
    monkeypatch.setenv('LISTEN_FINALIZATION_BUDGET_REQUEUE_DELAY_SECONDS', '2700')
    now = datetime(2026, 10, 24, tzinfo=timezone.utc)
    job_ref = _RequeueRef(
        {
            'status': 'leased',
            'dispatch_generation': 4,
            'lease_epoch': 2,
            'attempt_count': 5,
            'worker_claim_count': 5,
            'requires_byok': False,
        }
    )
    grant = _RequeueTxn()
    assert (
        jobs_db._grant_finalization_budget_requeue_txn(grant, job_ref, 4, 2, 'processing_failed', now, None)
        == 'requeued'
    )
    for _ref, patch in grant.updates:
        job_ref.data = job_ref.data | patch
    assert job_ref.data['status'] == 'queued'

    redelivery = _RequeueTxn()
    claim = jobs_db._claim_finalization_job_txn(redelivery, job_ref, 4, False, 1500, now, count_worker_claim=True)
    assert claim['status'] == 'claimed'
    assert claim['attempt_count'] == 0
    assert claim['lease_epoch'] == 3


@pytest.mark.anyio
async def test_success_path_is_unchanged_and_never_grants_a_requeue(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=finalization_router.__name__)
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 1, 'attempt_count': 0},
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {'uid': 'uid-1', 'conversation_id': 'conversation-1', 'created_at': 'accepted-at'},
    )
    monkeypatch.setattr(
        finalization_router,
        'finalize_persisted_conversation',
        AsyncMock(return_value=ConversationFinalizationDisposition.completed),
    )
    completed = MagicMock(return_value=True)
    grant = MagicMock()
    dead_letter = MagicMock()
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', completed)
    monkeypatch.setattr(jobs_db, 'grant_finalization_budget_requeue', grant)
    monkeypatch.setattr(jobs_db, 'mark_finalization_dead_letter', dead_letter)
    monkeypatch.setattr(finalization_router, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_router, 'record_conversation_finalization_client_terminal', MagicMock())

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 1}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'done'}
    completed.assert_called_once_with('job-1', 1, 1)
    grant.assert_not_called()
    dead_letter.assert_not_called()
    job_hash = finalization_service.finalization_diagnostic_id('job-1')
    assert any(record.getMessage() == f'listen finalization completed job_hash={job_hash}' for record in caplog.records)


def test_dead_letter_counters_zero_initialize_the_closed_cause_set():
    causes = set(finalization_service.FINALIZATION_DEAD_LETTER_CAUSES)
    dead_letter_children = {
        (sample.labels['cause'], sample.labels['engine'], sample.labels['population'])
        for sample in list(finalization_service.OMI_CONVERSATION_FINALIZATION_DEAD_LETTER_TOTAL.collect())[0].samples
    }
    requeue_children = {
        sample.labels['cause']
        for sample in list(finalization_service.OMI_CONVERSATION_FINALIZATION_BUDGET_REQUEUES_TOTAL.collect())[
            0
        ].samples
    }
    assert dead_letter_children == {
        (cause, 'python', population) for cause in causes for population in ('ordinary_sync', 'other')
    }
    assert requeue_children == causes
    # The normalizer is load-bearing for the reconciler's wider live codes.
    assert finalization_service._normalize_dead_letter_cause('record_owner_contention') == 'unknown'
    assert finalization_service._normalize_dead_letter_cause('refresh_lease_busy') == 'refresh_lease_busy'
    assert finalization_service._normalize_dead_letter_cause('document_size_limit') == 'document_size_limit'


def _size_limit_error(doc_path: str):
    from google.api_core.exceptions import InvalidArgument

    return InvalidArgument(
        f"Document 'projects/p/databases/(default)/documents/{doc_path}' cannot be "
        'written because its size (1,069,442 bytes) exceeds the maximum allowed size of 1,048,576 bytes.'
    )


@pytest.mark.anyio
@pytest.mark.parametrize('wrapped', [True, False])
async def test_oversized_conversation_finalization_terminalizes_on_first_failure(monkeypatch, wrapped):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3, 'attempt_count': 0},
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'processing_trigger': 'capture_end',
            'fanout_status': 'pending',
        },
    )
    root = _size_limit_error('users/uid-1/conversations/conversation-1')
    if wrapped:
        raised: BaseException = ConversationFinalizationError('processing_failed')
        raised.__cause__ = root
    else:
        raised = root
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', AsyncMock(side_effect=raised))
    close_mock = MagicMock()
    monkeypatch.setattr(finalization_router.lifecycle_service, 'close_oversized_in_progress_conversation', close_mock)
    terminal = MagicMock(return_value='dead_letter')
    retryable = MagicMock(return_value=True)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', terminal)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 2}), task_retry_count=0
    )

    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    close_mock.assert_not_called()
    terminal.assert_called_once_with('job-1', 2, 3, 1, failure_code='document_size_limit')
    retryable.assert_not_called()


@pytest.mark.anyio
async def test_oversized_error_for_other_document_does_not_terminalize_conversation_job(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(finalization_router, 'try_acquire_job_run_lock', lambda key: 'lock-token')
    monkeypatch.setattr(finalization_router, 'release_job_run_lock', lambda key, token: None)
    monkeypatch.setattr(finalization_router, 'should_skip_background_account_mutation', lambda uid: False)
    monkeypatch.setattr(
        jobs_db,
        'claim_finalization_job',
        lambda *args, **kwargs: {'status': 'claimed', 'lease_epoch': 3, 'attempt_count': 0},
    )
    monkeypatch.setattr(
        jobs_db,
        'get_finalization_job',
        lambda job_id: {
            'uid': 'uid-1',
            'conversation_id': 'conversation-1',
            'processing_trigger': 'capture_end',
            'fanout_status': 'pending',
        },
    )
    error = ConversationFinalizationError('processing_failed')
    error.__cause__ = _size_limit_error('users/uid-1/conversations/other-conversation')
    monkeypatch.setattr(finalization_router, 'finalize_persisted_conversation', AsyncMock(side_effect=error))
    terminal = MagicMock(return_value='dead_letter')
    retryable = MagicMock(return_value=True)
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', terminal)
    monkeypatch.setattr(jobs_db, 'mark_finalization_retryable', retryable)
    monkeypatch.setattr(finalization_router, 'get_listen_finalization_tasks_max_attempts_for_worker', lambda: 5)

    response = await finalization_router.run_listen_finalization_job(
        _Request({'job_id': 'job-1', 'dispatch_generation': 2}), task_retry_count=0
    )

    assert response.status_code == 500
    terminal.assert_not_called()
    retryable.assert_called_once()


@pytest.mark.anyio
async def test_oversized_finalization_terminalizes_bound_processing_row_and_honors_completed_fanout(monkeypatch):
    monkeypatch.setattr(finalization_router, 'run_blocking', _inline_run_blocking)

    class _FakeSnap:
        def __init__(self, data):
            self._data = data
            self.exists = data is not None

        def to_dict(self):
            return dict(self._data) if self._data is not None else None

    class _FakeSubCollection:
        def __init__(self):
            self.docs = {}

        def limit(self, _n):
            return self

        def stream(self, transaction=None):
            return iter(())

        def document(self, doc_id):
            if doc_id not in self.docs:
                self.docs[doc_id] = _FakeRef(doc_id, None, f'processing_attention_items/{doc_id}')
            return self.docs[doc_id]

    class _FakeParentDoc:
        def __init__(self):
            self.subcollections = {}

        def collection(self, name):
            return self.subcollections.setdefault(name, _FakeSubCollection())

    class _FakeParentCollection:
        def __init__(self):
            self.parent = _FakeParentDoc()

    class _FakeRef:
        def __init__(self, doc_id, data, path):
            self.id = doc_id
            self.data = data
            self.path = path
            self.parent = _FakeParentCollection()

        def get(self, transaction=None):
            return _FakeSnap(self.data)

        def collection(self, _name):
            return _FakeSubCollection()

    class _FakeTxn:
        def __init__(self):
            self.updates = []
            self.sets = []

        def set(self, ref, payload, merge=False):
            self.sets.append((ref, payload))
            if merge and ref.data is not None:
                ref.data.update(payload)
            else:
                ref.data = dict(payload)

        def update(self, ref, payload):
            self.updates.append((ref, payload))
            if ref.data is not None:
                for key, value in payload.items():
                    if value is jobs_db.firestore.DELETE_FIELD:
                        ref.data.pop(key, None)
                    else:
                        ref.data[key] = value

    job_ref = _FakeRef(
        'job-oversized-1',
        {
            'status': 'leased',
            'uid': 'uid-1',
            'conversation_id': 'conv-1',
            'finalization_revision': 1,
            'dispatch_generation': 2,
            'lease_epoch': 5,
            'attempt_count': 1,
            'fanout_status': 'pending',
            'processing_trigger': 'capture_end',
            'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc),
        },
        'conversation_finalization_jobs/job-oversized-1',
    )
    conversation_ref = _FakeRef(
        'conv-1',
        {
            'status': 'processing',
            'discarded': False,
            'finalization_job_id': 'job-oversized-1',
            'finalization_revision': 1,
            'transcript_segments': [{'text': 'oversized transcript segment'}],
        },
        'users/uid-1/conversations/conv-1',
    )

    def _run_dead_letter(
        job_id,
        dispatch_generation,
        lease_epoch,
        retry_count,
        *,
        failure_code='final_attempt_failed',
        firestore_client=None,
    ):
        txn = _FakeTxn()
        return jobs_db._mark_finalization_dead_letter_txn(
            txn,
            job_ref,
            dispatch_generation,
            lease_epoch,
            retry_count,
            datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc),
            lambda uid, cid: conversation_ref,
            None,
            failure_code,
        )

    def _run_budget_requeue(job_id, dispatch_generation, lease_epoch, cause, *, firestore_client=None):
        return jobs_db._grant_finalization_budget_requeue_txn(
            _FakeTxn(),
            job_ref,
            dispatch_generation,
            lease_epoch,
            cause,
            datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc),
        )

    monkeypatch.setattr(jobs_db, 'grant_finalization_budget_requeue', _run_budget_requeue)
    monkeypatch.setattr(jobs_db, 'mark_finalization_dead_letter', _run_dead_letter)
    monkeypatch.setattr(jobs_db, 'get_finalization_job', lambda job_id, **kwargs: dict(job_ref.data))
    monkeypatch.setattr(finalization_service, 'record_capture_finalization_terminal', MagicMock())
    monkeypatch.setattr(finalization_service, 'record_conversation_finalization_client_terminal', MagicMock())
    monkeypatch.setattr(finalization_service, 'sync_conversation_search_index_public', MagicMock(), raising=False)

    response = await finalization_router._terminalize_oversized_finalization_job(
        dict(job_ref.data),
        'job-oversized-1',
        2,
        5,
        1,
    )
    assert response.status_code == 200
    assert json.loads(response.body) == {'status': 'dead_letter'}
    assert job_ref.data['status'] == 'dead_letter'
    assert job_ref.data['last_failure_code'] == 'document_size_limit'
    assert conversation_ref.data['status'] != 'processing'
    assert conversation_ref.data['status'] in {'completed', 'failed'}
    assert conversation_ref.data['finalization_status'] == 'dead_letter'

    completed = MagicMock(return_value=True)
    monkeypatch.setattr(jobs_db, 'mark_finalization_completed', completed)
    done_response = await finalization_router._terminalize_oversized_finalization_job(
        {'uid': 'uid-1', 'conversation_id': 'conv-1', 'fanout_status': 'completed'},
        'job-oversized-2',
        3,
        6,
        1,
    )
    assert done_response.status_code == 200
    assert json.loads(done_response.body) == {'status': 'done'}
    completed.assert_called_once_with('job-oversized-2', 3, 6)

    conflict = MagicMock(return_value='conflict')
    monkeypatch.setattr(finalization_router, 'final_attempt_failed', conflict)
    conflict_response = await finalization_router._terminalize_oversized_finalization_job(
        {'uid': 'uid-1', 'conversation_id': 'conv-1', 'fanout_status': 'pending'},
        'job-oversized-3',
        4,
        7,
        1,
    )
    assert conflict_response.status_code == 409
    assert json.loads(conflict_response.body) == {'status': 'completion_conflict'}


@pytest.mark.asyncio
@pytest.mark.parametrize('claim_status', ['claimed', 'completed'])
async def test_recording_completed_replay_suppresses_fallback_intelligence(monkeypatch, caplog, claim_status):
    await test_finalizer_summary_vector_requires_visible_structure_and_winning_claim(
        monkeypatch, claim_status, False, False, True, True, 'success', caplog, 'recording'
    )
    persisted_finalizer.extract_memories.assert_not_called()
    persisted_finalizer.trigger_external_integrations.assert_not_called()
