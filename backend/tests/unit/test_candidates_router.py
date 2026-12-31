from datetime import datetime, timezone

import pytest
from fastapi import FastAPI, HTTPException
from jsonschema import ValidationError as JsonSchemaValidationError, validate

import database.candidates as candidates_db
from models.candidate import CandidateCreate, CandidateRecord, CandidateResolutionReceipt
from models.task_intelligence import TaskWorkflowControl
import routers.candidates as candidates_router
from tests.unit.universal_memory_test_helpers import configure_universal_memory


@pytest.fixture(autouse=True)
def _universal_candidate_test_user(monkeypatch):
    configure_universal_memory(monkeypatch, 'user-1')


def _proposal(**overrides):
    payload = {
        'subject_kind': 'task',
        'proposed_action': 'create',
        'task_change': {'description': 'Send the budget'},
        'capture_confidence': 0.8,
        'ownership_confidence': 1,
        'evidence_refs': [{'kind': 'conversation', 'id': 'conversation-1', 'scope': 'canonical'}],
        'source_surface': 'conversation',
    }
    payload.update(overrides)
    return CandidateCreate.model_validate(payload)


def _record(*, candidate_id='candidate-1', proposal=None, created_at=None):
    return CandidateRecord(
        **(proposal or _proposal()).model_dump(mode='python'),
        candidate_id=candidate_id,
        account_generation=3,
        idempotency_key=f'idem-{candidate_id}',
        created_at=created_at or datetime(2026, 7, 9, tzinfo=timezone.utc),
    )


@pytest.fixture(scope='module')
def candidate_router_openapi():
    """Build the expensive schema once as shared file setup, not per-test work."""

    app = FastAPI()
    app.include_router(candidates_router.router)
    return app.openapi()


def test_candidate_router_publishes_remaining_lifecycle_openapi(candidate_router_openapi):
    spec = candidate_router_openapi
    paths = spec['paths']

    assert set(paths['/v1/candidates/{candidate_id}/reject']) == {'post'}
    assert set(paths['/v1/candidates/{candidate_id}/expire']) == {'post'}
    assert '/v1/candidates/control' not in paths  # served by apid
    assert set(paths['/v1/candidates/integrations/drain']) == {'post'}


def test_candidate_record_serialization_satisfies_its_response_schema():
    validate(_record().model_dump(mode='json'), CandidateRecord.model_json_schema())


@pytest.mark.parametrize(
    'patch',
    [
        {'task_change': {'status': 'completed'}},
        {
            'proposed_action': 'complete',
            'task_id': 'task-1',
            'task_change': {'description': 'Send the budget'},
        },
        {
            'proposed_action': 'supersede',
            'task_id': 'task-1',
            'task_change': {'status': 'superseded'},
        },
    ],
)
def test_candidate_record_response_schema_rejects_payloads_runtime_rejects(patch):
    payload = _record().model_dump(mode='json')
    payload.update(patch)

    with pytest.raises(JsonSchemaValidationError):
        validate(payload, CandidateRecord.model_json_schema())


@pytest.mark.parametrize(
    ('exception', 'expected_status'),
    [
        (candidates_db.CandidateNotFoundError('x'), 404),
        (candidates_db.CandidateGenerationMismatchError('x'), 409),
        (candidates_db.CandidateConflictError('x'), 409),
        (candidates_db.WorkstreamCandidateResolverUnavailableError('x'), 409),
    ],
)
def test_candidate_router_maps_store_errors_without_leaking_content(monkeypatch, exception, expected_status):
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=3),
    )
    monkeypatch.setattr(
        candidates_router.candidate_service,
        'reject_candidate',
        lambda *args, **kwargs: (_ for _ in ()).throw(exception),
    )

    with pytest.raises(HTTPException) as error:
        candidates_router.reject_candidate(
            'candidate-1',
            candidates_router.CandidateResolutionRequest(reason='not_mine'),
            account_generation=3,
            uid='user-1',
        )

    assert error.value.status_code == expected_status


def test_reject_and_expire_return_stable_receipts(monkeypatch):
    now = datetime(2026, 7, 9, tzinfo=timezone.utc)
    receipts = {
        'reject': CandidateResolutionReceipt(
            candidate_id='candidate-1',
            status='rejected',
            receipt_id='receipt-reject',
            newly_resolved=True,
            resolved_at=now,
        ),
        'expire': CandidateResolutionReceipt(
            candidate_id='candidate-1',
            status='expired',
            receipt_id='receipt-expire',
            newly_resolved=True,
            resolved_at=now,
        ),
    }
    monkeypatch.setattr(
        candidates_router.candidate_service, 'reject_candidate', lambda *args, **kwargs: receipts['reject']
    )
    monkeypatch.setattr(
        candidates_router.candidate_service, 'expire_candidate', lambda *args, **kwargs: receipts['expire']
    )
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=3),
    )
    request = candidates_router.CandidateResolutionRequest(reason='not_mine')

    assert (
        candidates_router.reject_candidate('candidate-1', request, account_generation=3, uid='user-1').status
        == 'rejected'
    )
    assert (
        candidates_router.expire_candidate('candidate-1', request, account_generation=3, uid='user-1').status
        == 'expired'
    )
