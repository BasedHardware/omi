from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from tests.unit._account_gate import answered
from fastapi import HTTPException
from pydantic import ValidationError

import database.action_items as action_items_db
from database.firestore_transaction_retry import FirestoreContentionExhausted
from models.action_item import (
    ActionItemCreateRequest,
    ActionItemResponse,
    ActionItemUpdateRequest,
    CanonicalTaskCreate,
    CanonicalTaskUpdate,
)
import routers.action_items as action_items_router
from utils.task_intelligence import task_links


def test_create_update_and_response_round_trip_every_canonical_field():
    payload = {
        'description': 'Send the budget',
        'status': 'active',
        'goal_id': 'goal-1',
        'owner': 'user',
        'due_at': '2026-07-10T17:00:00Z',
        'due_confidence': 0.9,
        'source': 'conversation',
        'provenance': [{'kind': 'conversation', 'id': 'conversation-1', 'scope': 'canonical'}],
        'priority': 'high',
        'sort_order': 4,
        'indent_level': 1,
        'recurrence_rule': 'weekly',
        'recurrence_parent_id': 'task-parent',
    }
    created = CanonicalTaskCreate.model_validate(payload)
    stored = {'id': 'task-1', **created.storage_payload()}
    response = ActionItemResponse.model_validate(stored).model_dump(mode='json')
    update = CanonicalTaskUpdate.model_validate(
        {
            'description': 'Send the revised budget',
            'status': 'completed',
            'goal_id': 'goal-1',
            'owner': 'user',
            'due_confidence': 1,
            'source': 'agent',
            'provenance': [{'kind': 'artifact', 'id': 'artifact-1', 'scope': 'canonical'}],
            'priority': 'medium',
            'sort_order': 5,
            'indent_level': 2,
            'recurrence_rule': 'monthly',
            'recurrence_parent_id': 'task-parent',
            'superseded_by': 'task-2',
        }
    ).storage_payload()

    assert response['task_id'] == 'task-1'
    assert response['goal_id'] == 'goal-1'
    assert response['due_confidence'] == 0.9
    assert response['provenance'][0]['id'] == 'conversation-1'
    assert response['priority'] == 'high'
    assert response['recurrence_rule'] == 'weekly'
    assert update['completed'] is True
    assert update['status'] == 'completed'
    assert update['provenance'][0]['id'] == 'artifact-1'


def test_legacy_payload_receives_explicit_compatibility_projection():
    response = ActionItemResponse.model_validate(
        {'id': 'legacy-1', 'description': 'Legacy task', 'completed': True, 'sort_order': 2}
    )

    assert response.task_id == 'legacy-1'
    assert response.status == 'completed'
    assert response.owner == 'unknown'
    assert response.source == 'legacy'
    assert response.provenance == []
    assert response.completed is True


def test_released_macos_request_shapes_remain_compatible_at_route_boundary():
    create = ActionItemCreateRequest.model_validate(
        {
            'description': 'Send the budget',
            'due_at': '2026-07-10T17:00:00.000Z',
            'source': 'desktop',
            'priority': 'high',
            'category': 'work',
            'metadata': '{"thread":"investors"}',
            'relevance_score': 900,
            'recurrence_rule': 'weekly',
            'recurrence_parent_id': 'task-parent',
        }
    )
    update = ActionItemUpdateRequest.model_validate(
        {
            'description': 'Send the revised budget',
            'due_at': None,
            'clear_due_at': True,
            'metadata': '{"thread":"investors"}',
            'relevance_score': 950,
        }
    )

    assert create.storage_payload()['description'] == 'Send the budget'
    assert 'category' not in create.storage_payload()
    assert update.storage_payload()['due_at'] is None
    assert 'clear_due_at' not in update.storage_payload()


def test_owner_change_emits_bounded_assignee_correction_after_durable_update(monkeypatch):
    existing = {'id': 'task-1', 'description': 'Send budget', 'owner': 'unknown', 'completed': False}
    updated = {**existing, 'owner': 'user', 'conversation_id': 'conversation-1'}
    emitted = []
    monkeypatch.setattr(action_items_router, '_get_valid_action_item', lambda *_: existing)
    monkeypatch.setattr(action_items_router.action_items_db, 'update_action_item', lambda *_args, **_kwargs: True)
    monkeypatch.setattr(action_items_router.action_items_db, 'get_action_item', lambda *_: updated)
    monkeypatch.setattr(action_items_router.task_links, 'validate_task_links', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(action_items_router, 'emit_product_event', lambda **event: emitted.append(event))

    result = action_items_router.update_action_item(
        'task-1',
        ActionItemUpdateRequest(owner='user'),
        uid='user-1',
    )

    assert result.owner == 'user'
    assert emitted == [
        {
            'uid': 'user-1',
            'event': 'Task Assignee Corrected',
            'properties': {
                'action_item_id': 'task-1',
                'conversation_id': 'conversation-1',
                'previous_assignee': 'unknown',
                'new_assignee': 'user',
                'field_changed': 'owner',
            },
        }
    ]


@pytest.mark.parametrize(
    'payload',
    [
        {'description': 'x', 'status': 'completed', 'completed': False},
        {'description': 'x', 'due_confidence': 1.1},
        {'description': 'x', 'priority': 'urgent'},
        {'description': 'x', 'provenance': [{'kind': 'local_screen', 'id': 'screen-1', 'scope': 'canonical'}]},
    ],
)
def test_canonical_task_validation_rejects_inconsistent_or_unbounded_fields(payload):
    with pytest.raises(ValidationError):
        CanonicalTaskCreate.model_validate(payload)


def test_database_write_projection_defaults_canonical_fields_without_losing_compatibility():
    prepared = action_items_db._prepare_action_item_for_write(
        {'description': 'Legacy task', 'completed': False, 'category': 'work'}
    )
    partial = action_items_db._prepare_action_item_for_write({'description': 'Edited'}, partial=True)

    assert prepared['status'] == 'active'
    assert prepared['owner'] == 'unknown'
    assert prepared['source'] == 'legacy'
    assert prepared['provenance'] == []
    assert prepared['category'] == 'work'
    assert partial == {'description': 'Edited'}


def test_apple_sync_batch_preserves_omitted_canonical_fields(monkeypatch):
    document_ref = MagicMock()
    document_ref.id = 'task-1'
    document_ref.get.return_value = MagicMock(id='task-1', exists=True, to_dict=lambda: {'description': 'Existing'})
    action_items = MagicMock()
    action_items.document.return_value = document_ref
    user_ref = MagicMock()
    user_ref.collection.return_value = action_items
    users = MagicMock()
    users.document.return_value = user_ref
    fake_db = MagicMock()
    fake_db.collection.return_value = users
    fake_db.get_all.side_effect = lambda refs, transaction=None: [ref.get(transaction=transaction) for ref in refs]

    class _FakeTransaction:
        _read_only, _max_attempts, _id = False, 5, b'tx'

        def __init__(self):
            self._ops = []

        def _clean_up(self):
            self._ops.clear()

        def _begin(self, retry_id=None):
            pass

        def _rollback(self):
            pass

        def update(self, ref, patch):
            self._ops.append((ref, patch))

        def _commit(self):
            for ref, patch in self._ops:
                ref.update(patch)
            self._ops.clear()

    fake_db.transaction.side_effect = _FakeTransaction
    monkeypatch.setattr(action_items_db, 'db', fake_db)

    result = action_items_db.batch_sync_update_action_items(
        'user-1',
        [
            {
                'id': 'task-1',
                'data': {
                    'exported': True,
                    'export_platform': 'apple_reminders',
                    'apple_reminder_id': 'reminder-1',
                },
            }
        ],
    )

    document_ref.update.assert_called_once()
    patch = document_ref.update.call_args.args[0]
    assert isinstance(patch['updated_at'], datetime)
    assert {key: value for key, value in patch.items() if key != 'updated_at'} == {
        'exported': True,
        'export_platform': 'apple_reminders',
        'apple_reminder_id': 'reminder-1',
        'sync_requested': False,
    }, 'an Apple sync patch must not replace omitted canonical task fields with create defaults'
    assert result.updated_ids == ['task-1']


def test_write_mode_reprocessing_soft_retires_removed_tasks_and_preserves_receipt_targets(monkeypatch):
    active = MagicMock(id='task-active')
    removed = MagicMock(id='task-removed')
    active.reference = MagicMock()
    removed.reference = MagicMock()
    query = MagicMock()
    query.stream.return_value = [active, removed]
    collection = MagicMock()
    collection.where.return_value = query
    user_ref = MagicMock()
    user_ref.collection.return_value = collection
    users = MagicMock()
    users.document.return_value = user_ref
    batch = MagicMock()
    fake_db = MagicMock()
    fake_db.collection.return_value = users
    fake_db.batch.return_value = batch
    monkeypatch.setattr(action_items_db, 'db', fake_db)

    count = action_items_db.retire_action_items_for_conversation(
        'user-1',
        'conversation-1',
        active_ids=['task-active', 'task-replacement'],
        replacements={'task-removed': 'task-replacement'},
    )

    assert count == 1
    batch.update.assert_called_once()
    assert batch.update.call_args.args[0] is removed.reference
    patch = batch.update.call_args.args[1]
    assert patch['deleted'] is True
    assert patch['status'] == 'superseded'
    assert patch['superseded_by'] == 'task-replacement'
    batch.commit.assert_called_once()


def test_action_item_lists_hide_soft_retired_rows_before_pagination(monkeypatch):
    active = MagicMock(id='task-active')
    active.to_dict.return_value = {
        'description': 'Active task',
        'created_at': datetime(2026, 7, 9, tzinfo=timezone.utc),
        'deleted': False,
    }
    retired = MagicMock(id='task-retired')
    retired.to_dict.return_value = {
        'description': 'Retired task',
        'created_at': datetime(2026, 7, 10, tzinfo=timezone.utc),
        'deleted': True,
    }
    query = MagicMock()
    query.order_by.return_value = query
    query.select.return_value = query
    query.limit.return_value = query
    query.offset.return_value = query
    query.stream.return_value = [retired, active]
    collection = MagicMock()
    collection.where.return_value = query
    collection.order_by.return_value = query
    user_ref = MagicMock()
    user_ref.collection.return_value = collection
    users = MagicMock()
    users.document.return_value = user_ref
    fake_db = MagicMock()
    fake_db.collection.return_value = users
    monkeypatch.setattr(action_items_db, 'db', fake_db)

    rows = action_items_db.get_action_items('user-1', limit=1)

    assert [row['id'] for row in rows] == ['task-active']


def test_task_workstream_goal_invariant_fails_closed_until_ticket04_resolver():
    task_links.clear_workstream_goal_resolver()
    with pytest.raises(task_links.TaskLinkResolverUnavailableError):
        task_links.validate_task_links('user-1', goal_id='goal-1', workstream_id='workstream-1')

    task_links.register_workstream_goal_resolver(lambda uid, workstream_id: 'goal-1')
    task_links.register_goal_existence_resolver(lambda uid, goal_id: goal_id == 'goal-1')
    task_links.validate_task_links('user-1', goal_id='goal-1', workstream_id='workstream-1')
    with pytest.raises(task_links.TaskLinkValidationError):
        task_links.validate_task_links('user-1', goal_id='goal-2', workstream_id='workstream-1')
    task_links.clear_workstream_goal_resolver()


def test_task_goal_only_link_requires_an_existing_goal():
    task_links.clear_workstream_goal_resolver()
    task_links.register_workstream_goal_resolver(lambda uid, workstream_id: None)
    task_links.register_goal_existence_resolver(lambda uid, goal_id: goal_id == 'goal-1')

    task_links.validate_task_links('user-1', goal_id='goal-1', workstream_id=None)
    with pytest.raises(task_links.TaskLinkValidationError):
        task_links.validate_task_links('user-1', goal_id='missing-goal', workstream_id=None)
    task_links.clear_workstream_goal_resolver()


def test_action_item_router_writes_shared_contract_and_preserves_old_response(monkeypatch):
    written = {}
    now = datetime(2026, 7, 9, tzinfo=timezone.utc)
    task_links.register_goal_existence_resolver(lambda uid, goal_id: goal_id == 'goal-1')
    monkeypatch.setattr(action_items_router, 'upsert_action_item_vector', lambda *args: None)
    monkeypatch.setattr(action_items_router, 'submit_with_context', lambda *args: None)
    monkeypatch.setattr(action_items_router, 'send_action_item_data_message', lambda **kwargs: None)
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'create_action_item',
        lambda uid, data, idempotency_key=None: written.update(data) or 'task-1',
    )
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'get_action_item',
        lambda uid, task_id: {'id': task_id, 'created_at': now, **written},
    )
    request = CanonicalTaskCreate.model_validate(
        {
            'description': 'Send the budget',
            'goal_id': 'goal-1',
            'source': 'manual',
            'provenance': [{'kind': 'external', 'id': 'manual-1', 'scope': 'canonical'}],
        }
    )

    response = action_items_router.create_action_item(request, uid='user-1')

    assert response.id == 'task-1'
    assert response.task_id == 'task-1'
    assert written['goal_id'] == 'goal-1'
    assert written['provenance'][0]['id'] == 'manual-1'


def test_action_item_router_rejects_unverifiable_workstream_link_before_write(monkeypatch):
    task_links.clear_workstream_goal_resolver()
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'create_action_item',
        lambda *args, **kwargs: pytest.fail('must reject before write'),
    )
    request = CanonicalTaskCreate(description='x', goal_id='goal-1', workstream_id='workstream-1')

    with pytest.raises(HTTPException) as error:
        action_items_router.create_action_item(request, uid='user-1')

    assert error.value.status_code == 409


def test_action_item_router_maps_exhausted_contention_to_retryable_503(monkeypatch):
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'create_action_item',
        MagicMock(side_effect=FirestoreContentionExhausted('contention')),
    )
    request = ActionItemCreateRequest(description='Retry me')

    error = answered('POST', '/v1/action-items', lambda: action_items_router.create_action_item(request, uid='user-1'))

    assert error.status_code == 503
    assert error.detail == 'Service temporarily unavailable'


def test_action_item_batch_router_maps_exhausted_contention_to_retryable_503(monkeypatch):
    monkeypatch.setattr(
        action_items_router.action_items_db,
        'create_action_items_batch',
        MagicMock(side_effect=FirestoreContentionExhausted('contention')),
    )
    requests = [ActionItemCreateRequest(description='Retry me')]

    error = answered(
        'POST', '/v1/action-items/batch', lambda: action_items_router.create_action_items_batch(requests, uid='user-1')
    )

    assert error.status_code == 503
    assert error.detail == 'Service temporarily unavailable'
