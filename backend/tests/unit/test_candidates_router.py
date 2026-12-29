from datetime import datetime, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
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


def test_candidate_router_publishes_complete_lifecycle_openapi(candidate_router_openapi):
    spec = candidate_router_openapi
    paths = spec['paths']

    assert set(paths['/v1/candidates']) == {'post'}  # apid serves the list
    assert set(paths['/v1/candidates/{candidate_id}']) == {'get'}
    assert set(paths['/v1/candidates/{candidate_id}/accept']) == {'post'}
    assert set(paths['/v1/candidates/{candidate_id}/reject']) == {'post'}
    assert set(paths['/v1/candidates/{candidate_id}/expire']) == {'post'}
    assert set(paths['/v1/candidates/migrate-staged']) == {'post'}
    assert set(paths['/v1/candidates/control']) == {'get'}
    assert set(paths['/v1/candidates/integrations/drain']) == {'post'}
    create_parameters = paths['/v1/candidates']['post']['parameters']
    required_contract_headers = {
        (parameter['name'], parameter['in'], parameter.get('required'))
        for parameter in create_parameters
        if parameter['name'] in {'Idempotency-Key', 'X-Account-Generation'}
    }
    assert required_contract_headers == {
        ('Idempotency-Key', 'header', True),
        ('X-Account-Generation', 'header', True),
    }
    candidate_schema = spec['components']['schemas']['CandidateCreate']
    assert 'oneOf' in candidate_schema
    assert candidate_schema['discriminator']['propertyName'] == 'subject_kind'
    assert candidate_schema['discriminator']['mapping'] == {
        'task': '#/components/schemas/TaskCandidate',
        'workstream': '#/components/schemas/WorkstreamCreateCandidate',
    }
    task_union = spec['components']['schemas']['TaskCandidate']
    assert task_union['discriminator']['propertyName'] == 'proposed_action'
    assert len(task_union['oneOf']) == 5
    assert len(spec['components']['schemas']['CandidateRecord']['oneOf']) == 6
    workflow_control_schema = spec['components']['schemas']['TaskWorkflowControl']
    assert 'chat_first_ui' not in workflow_control_schema['properties']
    assert 'chat_first_ui_enabled' not in workflow_control_schema['properties']


def _workflow_control_client() -> TestClient:
    app = FastAPI()
    app.include_router(candidates_router.router)
    app.dependency_overrides[candidates_router.auth.get_current_user_uid] = lambda: 'user-1'
    return TestClient(app)


@pytest.mark.parametrize('workflow_mode', ['off', 'read'])
@pytest.mark.parametrize('legacy_ui_flag', [False, True])
@pytest.mark.parametrize(
    'retired_env_values',
    [
        {},
        {'MEMORY_MODE': 'off'},
        {'MEMORY_MODE': 'read', 'MEMORY_ENABLED_USERS': ''},
        {'MEMORY_MODE': 'read', 'MEMORY_ENABLED_USERS': 'someone-else'},
    ],
)
def test_candidate_workflow_control_ignores_retired_memory_env(
    monkeypatch, workflow_mode, legacy_ui_flag, retired_env_values
):
    configure_universal_memory(monkeypatch, 'user-1')
    for key in ('MEMORY_MODE', 'MEMORY_ENABLED_USERS'):
        monkeypatch.delenv(key, raising=False)
    for key, value in retired_env_values.items():
        monkeypatch.setenv(key, value)
    control = TaskWorkflowControl.model_validate(
        {
            'workflow_mode': workflow_mode,
            'account_generation': 8,
            'chat_first_ui_enabled': legacy_ui_flag,
        }
    )
    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', lambda uid: control)

    response = _workflow_control_client().get('/v1/candidates/control')

    assert response.status_code == 200
    assert response.json() == {
        'workflow_mode': 'read',
        'account_generation': 8,
    }


def test_candidate_workflow_control_fails_closed_when_the_selector_raises(monkeypatch):
    control = TaskWorkflowControl(workflow_mode='read', account_generation=8)
    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', lambda uid: control)
    monkeypatch.setattr(
        candidates_router,
        'resolve_task_intelligence_for_user',
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError('task authority unavailable')),
    )

    response = _workflow_control_client().get('/v1/candidates/control')

    assert response.status_code == 200
    assert response.json()['workflow_mode'] == 'off'
    assert 'chat_first_ui_enabled' not in response.json()


def test_candidate_workflow_control_fails_closed_when_control_lookup_raises(monkeypatch):
    def unavailable(_uid):
        raise RuntimeError('task workflow control unavailable')

    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', unavailable)
    monkeypatch.setattr(
        candidates_router,
        'resolve_task_intelligence_for_user',
        lambda **kwargs: pytest.fail('a missing control record must not attempt task authority resolution'),
    )

    response = _workflow_control_client().get('/v1/candidates/control')

    assert response.status_code == 200
    assert response.json() == {
        'workflow_mode': 'off',
        'account_generation': 0,
    }


def test_any_authenticated_user_can_read_universal_candidates(monkeypatch):
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda _uid: TaskWorkflowControl(workflow_mode='read', account_generation=8),
    )
    monkeypatch.setattr(
        candidates_router.candidates_db,
        'get_candidate',
        lambda *args, **kwargs: None,
    )
    client = _workflow_control_client()

    assert client.get('/v1/candidates/candidate-1').status_code == 404


def test_candidate_workflow_control_ignores_a_missing_legacy_ui_flag(monkeypatch):
    configure_universal_memory(monkeypatch, 'user-1')
    control = TaskWorkflowControl(workflow_mode='read', account_generation=8)
    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', lambda uid: control)

    response = _workflow_control_client().get('/v1/candidates/control')

    assert response.status_code == 200
    assert 'chat_first_ui_enabled' not in response.json()


def test_candidate_workflow_control_is_universal_for_arbitrary_users(monkeypatch):
    control = TaskWorkflowControl.model_validate(
        {'workflow_mode': 'read', 'account_generation': 8, 'chat_first_ui_enabled': True}
    )
    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', lambda uid: control)

    response = _workflow_control_client().get('/v1/candidates/control')

    assert response.status_code == 200
    assert response.json() == {
        'workflow_mode': 'read',
        'account_generation': 8,
    }


def test_candidate_workflow_control_e2e_fixture_uses_real_transport_failure(monkeypatch):
    monkeypatch.setattr(candidates_router.chat_first_e2e_fixture, 'is_control_unreachable', lambda uid: True)
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: pytest.fail('fixture transport failure must precede control resolution'),
    )

    response = _workflow_control_client().get('/v1/candidates/control')

    assert response.status_code == 503
    assert response.json() == {'detail': 'Control temporarily unavailable'}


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


def test_accept_maps_task_link_validation_to_conflict(monkeypatch):
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=3),
    )
    monkeypatch.setattr(
        candidates_router.candidate_service,
        'accept_candidate',
        lambda *args, **kwargs: (_ for _ in ()).throw(
            candidates_router.TaskLinkValidationError('workstream and goal do not match')
        ),
    )

    with pytest.raises(HTTPException) as error:
        candidates_router.accept_candidate('candidate-1', account_generation=3, uid='user-1')

    assert error.value.status_code == 409
    assert error.value.detail == 'workstream and goal do not match'


def test_create_candidate_router_forwards_idempotency(monkeypatch):
    calls = []
    record = _record()
    monkeypatch.setattr(
        candidates_router.candidate_service,
        'create_candidate',
        lambda uid, proposal, **kwargs: calls.append((uid, proposal, kwargs)) or record,
    )
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=3),
    )
    created = candidates_router.create_candidate(
        _proposal(),
        idempotency_key='request-1',
        account_generation=3,
        uid='user-1',
    )

    assert created == record
    assert calls[0][2] == {'idempotency_key': 'request-1', 'account_generation': 3}


def test_candidate_point_read_hides_old_account_generation(monkeypatch):
    monkeypatch.setattr(candidates_router.candidates_db, 'get_candidate', lambda uid, candidate_id: _record())
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=4),
    )

    with pytest.raises(HTTPException) as error:
        candidates_router.get_candidate('candidate-1', uid='user-1')

    assert error.value.status_code == 404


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
        'accept_candidate',
        lambda *args, **kwargs: (_ for _ in ()).throw(exception),
    )

    with pytest.raises(HTTPException) as error:
        candidates_router.accept_candidate('candidate-1', account_generation=3, uid='user-1')

    assert error.value.status_code == expected_status


@pytest.mark.parametrize(
    ('exception', 'expected_status', 'expected_detail'),
    [
        (
            candidates_db.CandidateConflictError('idempotency key was already used for a different proposal'),
            422,
            'idempotency key was already used for a different proposal',
        ),
        (candidates_db.CandidateGenerationMismatchError('x'), 409, 'Account generation mismatch'),
    ],
)
def test_create_refuses_a_spent_key_for_good_but_not_a_stale_generation(
    monkeypatch, exception, expected_status, expected_detail
):
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=3),
    )
    monkeypatch.setattr(
        candidates_router.candidate_service,
        'create_candidate',
        lambda *args, **kwargs: (_ for _ in ()).throw(exception),
    )
    app = FastAPI()
    app.include_router(candidates_router.router)
    app.dependency_overrides[candidates_router.auth.get_current_user_uid] = lambda: 'user-1'

    response = TestClient(app).post(
        '/v1/candidates',
        json=_proposal().model_dump(mode='json'),
        headers={'Idempotency-Key': 'screen:device-1:7', 'X-Account-Generation': '3'},
    )

    assert response.status_code == expected_status
    assert response.json() == {'detail': expected_detail}


@pytest.mark.parametrize(
    ('path', 'body', 'service'),
    [
        ('/v1/candidates/candidate-1/accept', None, 'accept_candidate'),
        ('/v1/candidates/candidate-1/reject', {'reason': 'not_mine'}, 'reject_candidate'),
        ('/v1/candidates/candidate-1/expire', {'reason': 'old'}, 'expire_candidate'),
        (
            '/v1/candidates/from-conversation',
            {'conversation_id': 'conversation-1', 'action_item_index': 0, 'expected_description': 'Send the budget'},
            'prepare_summary_task',
        ),
    ],
)
def test_conflicts_on_the_other_candidate_routes_stay_409(monkeypatch, path, body, service):
    monkeypatch.setattr(
        candidates_router.task_control_db,
        'get_task_workflow_control',
        lambda uid: TaskWorkflowControl(workflow_mode='read', account_generation=3),
    )
    owner = candidates_router if service == 'prepare_summary_task' else candidates_router.candidate_service
    monkeypatch.setattr(
        owner,
        service,
        lambda *args, **kwargs: (_ for _ in ()).throw(candidates_db.CandidateConflictError('taken')),
    )
    app = FastAPI()
    app.include_router(candidates_router.router)
    app.dependency_overrides[candidates_router.auth.get_current_user_uid] = lambda: 'user-1'

    response = TestClient(app).post(
        path, json=body, headers={'Idempotency-Key': 'request-1', 'X-Account-Generation': '3'}
    )

    assert response.status_code == 409
    assert response.json() == {'detail': 'taken'}


def test_accept_reject_and_expire_return_stable_receipts(monkeypatch):
    now = datetime(2026, 7, 9, tzinfo=timezone.utc)
    receipts = {
        'accept': CandidateResolutionReceipt(
            candidate_id='candidate-1',
            status='accepted',
            receipt_id='receipt-accept',
            task_id='task-1',
            newly_resolved=True,
            resolved_at=now,
        ),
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
        candidates_router.candidate_service, 'accept_candidate', lambda *args, **kwargs: receipts['accept']
    )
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

    assert candidates_router.accept_candidate('candidate-1', account_generation=3, uid='user-1').task_id == 'task-1'
    assert (
        candidates_router.reject_candidate('candidate-1', request, account_generation=3, uid='user-1').status
        == 'rejected'
    )
    assert (
        candidates_router.expire_candidate('candidate-1', request, account_generation=3, uid='user-1').status
        == 'expired'
    )


@pytest.mark.parametrize('workflow_mode', ['off', 'shadow', 'read'])
def test_candidate_router_old_workflow_modes_do_not_disable_universal_writes(monkeypatch, workflow_mode):
    control = TaskWorkflowControl(workflow_mode=workflow_mode, account_generation=3)
    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', lambda uid: control)
    monkeypatch.setattr(
        candidates_router.candidate_service,
        'create_candidate',
        lambda *args, **kwargs: _record(),
    )

    assert (
        candidates_router.create_candidate(
            _proposal(),
            idempotency_key='request-1',
            account_generation=3,
            uid='user-1',
        ).candidate_id
        == 'candidate-1'
    )


def test_candidate_router_rejects_stale_writes(monkeypatch):
    control = TaskWorkflowControl(workflow_mode='read', account_generation=4)
    monkeypatch.setattr(candidates_router.task_control_db, 'get_task_workflow_control', lambda uid: control)
    monkeypatch.setattr(
        candidates_router.candidate_service,
        'create_candidate',
        lambda *args, **kwargs: pytest.fail('stale writes must not reach persistence'),
    )

    with pytest.raises(HTTPException) as error:
        candidates_router.create_candidate(
            _proposal(),
            idempotency_key='request-1',
            account_generation=3,
            uid='user-1',
        )

    assert error.value.status_code == 409
