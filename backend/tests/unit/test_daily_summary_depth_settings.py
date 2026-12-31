"""Daily recap depth is a persisted account preference, not a client-only switch."""

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from routers import users


@pytest.mark.parametrize('depth', ['brief', 'normal', 'deep'])
def test_patch_settings_persists_each_supported_depth(monkeypatch, depth):
    save_depth = Mock(return_value=True)
    monkeypatch.setattr(users.notification_db, 'set_daily_summary_depth', save_depth, raising=False)

    response = users.update_daily_summary_settings(users.DailySummarySettingsUpdate(depth=depth), uid='user-1')

    assert response == {'status': 'ok', 'depth': depth}
    save_depth.assert_called_once_with('user-1', depth)


def test_patch_settings_rejects_unsupported_depth():
    with pytest.raises(ValidationError):
        users.DailySummarySettingsUpdate(depth='verbose')


def test_http_settings_patch_validates_and_persists_depth(monkeypatch):
    saved = {'value': 'brief'}
    monkeypatch.setattr(
        users.notification_db,
        'set_daily_summary_depth',
        lambda _uid, value: saved.update(value=value) or True,
    )
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[users.auth.get_current_user_uid] = lambda: 'user-1'
    client = TestClient(app)

    mutation = client.patch('/v1/users/daily-summary-settings', json={'depth': 'deep'}).json()
    assert mutation['status'] == 'ok'
    assert mutation['depth'] == 'deep'
    assert client.patch('/v1/users/daily-summary-settings', json={'depth': 'unsupported'}).status_code == 422
    assert saved['value'] == 'deep'
