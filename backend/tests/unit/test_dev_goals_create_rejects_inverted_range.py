"""Regression: POST /v1/dev/user/goals must reject a metric whose min exceeds its max.

``CreateGoalRequest`` validated each numeric field in isolation, so
``{"target_value": 10, "min_value": 5, "max_value": 1}`` passed request validation. The store
then built the metric through ``_metric_from_storage``, whose ``ValidationError`` backstop exists
so malformed legacy rows stay readable: it degrades an inconsistent metric to "absent". On the
create path that meant the goal was written without the metric the caller sent and the endpoint
still answered 200.

The in-app ``POST /v1/goals`` already rejects the same body, because ``GoalCreate`` builds a
``GoalMetric`` and its bounds validator raises. These tests pin the developer route to the same
contract: 422 with a usable message, nothing written, and no change for valid or qualitative
goals.
"""

from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import database.goals as goals_db_module
import routers.developer as developer
from dependencies import get_uid_with_goals_write
from models.goal import GoalCreate

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
MESSAGE = 'metric min must not exceed max'


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[get_uid_with_goals_write] = lambda: 'uid1'
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def create_calls(monkeypatch):
    """Record every store create and answer with the row the real store would return."""
    calls = []

    def fake_create_goal(uid, goal_data):
        calls.append((uid, dict(goal_data)))
        row = {**goal_data, 'status': 'background', 'created_at': NOW, 'updated_at': NOW}
        return goals_db_module.normalize_goal_storage(row, goal_id=goal_data['id'])

    monkeypatch.setattr(developer.goals_db, 'create_goal', fake_create_goal)
    return calls


@pytest.mark.parametrize(
    'metric_fields',
    [
        {'target_value': 10, 'min_value': 5, 'max_value': 1},
        {'goal_type': 'scale', 'min_value': 5, 'max_value': 1},
        {'goal_type': 'numeric', 'target_value': 10, 'current_value': 2, 'min_value': 20, 'max_value': 5},
    ],
    ids=['target_value', 'goal_type', 'full_metric'],
)
def test_inverted_range_is_rejected_before_any_write(client, create_calls, metric_fields):
    response = client.post('/v1/dev/user/goals', json={'title': 'Run', **metric_fields})

    assert response.status_code == 422
    detail = response.json()['detail']
    assert any(MESSAGE in error['msg'] for error in detail)
    assert create_calls == []


def test_valid_metric_goal_is_still_created_with_its_bounds(client, create_calls):
    response = client.post(
        '/v1/dev/user/goals',
        json={'title': 'Run', 'target_value': 10, 'min_value': 0, 'max_value': 20, 'unit': 'km'},
    )

    assert response.status_code == 200
    ((uid, goal_data),) = create_calls
    assert uid == 'uid1'
    assert goal_data['target_value'] == 10
    assert goal_data['min_value'] == 0
    assert goal_data['max_value'] == 20
    body = response.json()
    assert body['metric'] is not None
    assert body['min_value'] == 0
    assert body['max_value'] == 20
    assert body['unit'] == 'km'


def test_qualitative_goal_is_still_created(client, create_calls):
    response = client.post('/v1/dev/user/goals', json={'title': 'Read nightly'})

    assert response.status_code == 200
    assert len(create_calls) == 1
    assert response.json()['metric'] is None


def test_equal_bounds_are_accepted(client, create_calls):
    response = client.post(
        '/v1/dev/user/goals', json={'title': 'Hold', 'target_value': 5, 'min_value': 5, 'max_value': 5}
    )

    assert response.status_code == 200
    assert len(create_calls) == 1


@pytest.mark.parametrize(
    'body',
    [
        {'title': 'Run', 'target_value': 5, 'min_value': 5},
        {'title': 'Run', 'target_value': 5, 'max_value': 1},
        {'title': 'Run', 'target_value': 5, 'min_value': None, 'max_value': None},
        # Without target_value or goal_type no metric is built at all, so there is nothing to
        # contradict; the in-app model accepts this body too.
        {'title': 'Run', 'min_value': 5, 'max_value': 1},
    ],
    ids=['only_min', 'only_max', 'explicit_nulls', 'no_metric_requested'],
)
def test_bodies_without_a_contradiction_still_validate(body):
    developer.CreateGoalRequest.model_validate(body)
    GoalCreate.model_validate(body)


@pytest.mark.parametrize('model', [developer.CreateGoalRequest, GoalCreate], ids=['developer', 'in_app'])
@pytest.mark.parametrize(
    'metric_fields',
    [
        {'target_value': 10, 'min_value': 5, 'max_value': 1},
        {'goal_type': 'scale', 'min_value': 5, 'max_value': 1},
    ],
    ids=['target_value', 'goal_type'],
)
def test_developer_and_in_app_create_models_reject_the_same_inverted_range(model, metric_fields):
    with pytest.raises(ValidationError) as exc:
        model.model_validate({'title': 'Run', **metric_fields})
    assert MESSAGE in str(exc.value)


def test_overlong_unit_is_rejected_before_any_write(client, create_calls):
    response = client.post(
        '/v1/dev/user/goals',
        json={'title': 'Run', 'target_value': 10, 'unit': 'x' * 65},
    )

    assert response.status_code == 422
    assert create_calls == []


def test_unit_at_the_cap_is_still_accepted(client, create_calls):
    response = client.post(
        '/v1/dev/user/goals',
        json={'title': 'Run', 'target_value': 10, 'unit': 'x' * 64},
    )

    assert response.status_code == 200
    assert len(create_calls) == 1
