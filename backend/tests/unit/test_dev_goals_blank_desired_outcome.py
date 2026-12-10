"""POST /v1/dev/user/goals with a whitespace-only desired_outcome must not 500.

``desired_outcome`` is optional on create and falls back to the title when omitted. The developer
route built ``request.desired_outcome or request.title.strip()`` (routers/developer.py,
``create_goal``), so a whitespace-only value such as ``"   "`` is truthy and skipped the fallback.
The store's payload builder then strips it to ``""`` and raises
``ValueError('goal title and desired_outcome are required')`` (database/goals.py,
``_new_goal_payload``), which nothing catches: HTTP 500. The PATCH route already treats blank
``desired_outcome`` as invalid input (``UpdateGoalRequest``), and the store's own
``desired_outcome or title`` shows the intended fallback, so a blank value now falls back to the
title before it reaches the store.
"""

from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

import database.goals as goals_db_module
import routers.developer as developer
from dependencies import get_uid_with_goals_write

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


def _client(monkeypatch):
    captured = []

    def create_goal(uid, goal_data):
        captured.append(goal_data)
        # The real payload builder is where a blank desired_outcome was rejected.
        return goals_db_module._new_goal_payload(goal_data, goal_id=goal_data['id'], now=NOW)

    monkeypatch.setattr(developer.goals_db, 'create_goal', create_goal)
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[get_uid_with_goals_write] = lambda: 'uid-1'
    return TestClient(app, raise_server_exceptions=False), captured


def test_whitespace_desired_outcome_falls_back_to_title(monkeypatch):
    client, captured = _client(monkeypatch)

    response = client.post('/v1/dev/user/goals', json={'title': ' Run a marathon ', 'desired_outcome': '   '})

    assert response.status_code == 200, response.text
    assert response.json()['desired_outcome'] == 'Run a marathon'
    assert captured[0]['desired_outcome'] == 'Run a marathon'


def test_provided_desired_outcome_is_kept(monkeypatch):
    client, _ = _client(monkeypatch)

    response = client.post('/v1/dev/user/goals', json={'title': 'Run', 'desired_outcome': ' Finish under 4h '})

    assert response.status_code == 200, response.text
    assert response.json()['desired_outcome'] == 'Finish under 4h'
