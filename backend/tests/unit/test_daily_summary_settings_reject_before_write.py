"""PATCH /v1/users/daily-summary-settings must not persist anything when it rejects the request.

Bug: ``update_daily_summary_settings`` (routers/users.py) wrote ``enabled`` through
``notification_db.set_daily_summary_enabled`` first and only then range-checked ``hour``. A body such
as ``{"enabled": false, "hour": 24}`` returned 400 "Hour must be between 0 and 23" while daily
summaries had already been switched off, so the client saw a failed save but the account changed.
The hour range check now runs before any write.
"""

from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import users


def _client(monkeypatch):
    set_enabled = Mock(return_value=True)
    set_hour = Mock(return_value=True)
    set_depth = Mock(return_value=True)
    monkeypatch.setattr(users.notification_db, 'set_daily_summary_enabled', set_enabled)
    monkeypatch.setattr(users.notification_db, 'set_daily_summary_hour_local', set_hour)
    monkeypatch.setattr(users.notification_db, 'set_daily_summary_depth', set_depth)
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[users.auth.get_current_user_uid] = lambda: 'user-1'
    return TestClient(app), set_enabled, set_hour, set_depth


def test_out_of_range_hour_rejects_without_persisting_enabled(monkeypatch):
    client, set_enabled, set_hour, set_depth = _client(monkeypatch)

    response = client.patch('/v1/users/daily-summary-settings', json={'enabled': False, 'hour': 24})

    assert response.status_code == 400
    set_enabled.assert_not_called()
    set_hour.assert_not_called()
    set_depth.assert_not_called()


def test_negative_hour_rejects_without_persisting_depth(monkeypatch):
    client, set_enabled, set_hour, set_depth = _client(monkeypatch)

    response = client.patch('/v1/users/daily-summary-settings', json={'hour': -1, 'depth': 'deep', 'enabled': True})

    assert response.status_code == 400
    set_enabled.assert_not_called()
    set_hour.assert_not_called()
    set_depth.assert_not_called()


def test_valid_request_still_persists_every_field(monkeypatch):
    client, set_enabled, set_hour, set_depth = _client(monkeypatch)

    response = client.patch('/v1/users/daily-summary-settings', json={'enabled': False, 'hour': 0, 'depth': 'deep'})

    assert response.status_code == 200
    assert response.json()['depth'] == 'deep'
    set_enabled.assert_called_once_with('user-1', False)
    set_hour.assert_called_once_with('user-1', 0)
    set_depth.assert_called_once_with('user-1', 'deep')
