"""POST /v1/goals with a whitespace-only desired_outcome (or legacy description) must not 500.

``GoalCreate`` only fell back to the title when ``desired_outcome`` was None, so ``"   "`` (or a
released client's ``description: "   "``, which is promoted to ``desired_outcome``) reached the
store unchanged. The store's payload builder strips it to ``""`` and raises
``ValueError('goal title and desired_outcome are required')`` (database/goals.py,
``_new_goal_payload``), which the route does not catch: HTTP 500. A blank value now falls back to
the title in the model, matching the developer API create route.
"""

import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.goals as goals_db_module
from models.goal import GoalCreate
from routers import goals as goals_router
from utils.other import endpoints as auth

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


def _client(monkeypatch):
    captured = []

    def create_goal(uid, goal_data):
        captured.append(goal_data)
        # The real payload builder is where a blank desired_outcome was rejected.
        return goals_db_module._new_goal_payload(goal_data, goal_id=goal_data['id'], now=NOW)

    monkeypatch.setattr(goals_router.goals_db, 'create_goal', create_goal)
    app = FastAPI()
    app.include_router(goals_router.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: 'uid-1'
    return TestClient(app, raise_server_exceptions=False), captured


@pytest.mark.parametrize('field', ['desired_outcome', 'description'])
def test_whitespace_desired_outcome_falls_back_to_title(monkeypatch, field):
    client, captured = _client(monkeypatch)

    response = client.post('/v1/goals', json={'title': ' Run a marathon ', field: '   '})

    assert response.status_code == 200, response.text
    assert response.json()['desired_outcome'] == 'Run a marathon'
    assert captured[0]['desired_outcome'] == 'Run a marathon'


def test_provided_desired_outcome_is_kept(monkeypatch):
    client, _ = _client(monkeypatch)

    response = client.post('/v1/goals', json={'title': 'Run', 'desired_outcome': ' Finish under 4h '})

    assert response.status_code == 200, response.text
    assert response.json()['desired_outcome'] == 'Finish under 4h'


def test_model_falls_back_for_omitted_and_blank_values():
    assert GoalCreate(title='Read').desired_outcome == 'Read'
    assert GoalCreate(title='Read', desired_outcome='').desired_outcome == 'Read'
    assert GoalCreate(title='Read', desired_outcome=' \n ').desired_outcome == 'Read'
