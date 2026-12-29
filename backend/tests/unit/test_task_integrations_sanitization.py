from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from testing.import_isolation import install_auto_mock_modules

# Stub jinja2 in case it is absent in the test environment so task_integrations can import cleanly.
install_auto_mock_modules(["jinja2"])

from routers.task_integrations import (
    get_asana_projects,
    get_asana_workspaces,
    get_clickup_lists,
    get_clickup_spaces,
    get_clickup_teams,
)
from routers import task_integrations

SENSITIVE_TOKEN = "secret_abc123"
SENSITIVE_ERROR = (
    f"ConnectError: https://api.clickup.com/api/v2?token={SENSITIVE_TOKEN}&db=postgres://user:pass@internal:5432/db"
)


def test_unsupported_provider_does_not_create_oauth_state(monkeypatch):
    monkeypatch.setenv('BASE_API_URL', 'https://example.test')
    with patch.object(task_integrations.redis_db.r, 'setex') as store:
        with pytest.raises(HTTPException) as exc:
            task_integrations.get_oauth_url('unsupported', uid='owner')

    assert exc.value.status_code == 400
    store.assert_not_called()


@pytest.mark.asyncio
async def test_callback_provider_failure_keeps_exception_details_out_of_logs(caplog):
    provider = SimpleNamespace(
        token_request_type='form', token_endpoint='https://example.test', additional_headers={}, token_request_data={}
    )
    client = SimpleNamespace(post=AsyncMock(side_effect=RuntimeError(SENSITIVE_ERROR)))
    with (
        patch.object(
            task_integrations, 'validate_and_consume_oauth_state', return_value={'uid': 'owner', 'app_key': 'todoist'}
        ),
        patch.object(task_integrations, 'get_http_client', return_value=client),
        patch.object(task_integrations, 'render_oauth_response'),
    ):
        await task_integrations.handle_oauth_callback(None, 'todoist', 'code', 'state', provider)

    assert 'RuntimeError' in caplog.text
    assert SENSITIVE_TOKEN not in caplog.text


@pytest.fixture
def mock_valid_integration():
    valid_data = {"connected": True, "access_token": "valid_token"}
    with (
        patch("routers.task_integrations.run_blocking", new=AsyncMock(return_value=valid_data)),
        patch("routers.task_integrations.ensure_valid_oauth_token", new=AsyncMock(return_value=valid_data)),
    ):
        yield


@pytest.mark.asyncio
async def test_get_asana_workspaces_exception_sanitized(mock_valid_integration, caplog):
    with patch(
        "routers.task_integrations.perform_request_with_token_retry",
        new=AsyncMock(side_effect=RuntimeError(SENSITIVE_ERROR)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_asana_workspaces(uid="user_123")

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to fetch Asana workspaces due to an internal error"
        assert SENSITIVE_TOKEN not in exc_info.value.detail
        assert "postgres://" not in exc_info.value.detail


@pytest.mark.asyncio
async def test_get_asana_projects_exception_sanitized(mock_valid_integration, caplog):
    with patch(
        "routers.task_integrations.perform_request_with_token_retry",
        new=AsyncMock(side_effect=RuntimeError(SENSITIVE_ERROR)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_asana_projects(workspace_gid="workspace_456", uid="user_123")

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to fetch Asana projects due to an internal error"
        assert SENSITIVE_TOKEN not in exc_info.value.detail
        assert "postgres://" not in exc_info.value.detail


@pytest.mark.asyncio
async def test_get_clickup_teams_exception_sanitized(mock_valid_integration, caplog):
    with patch(
        "routers.task_integrations.perform_request_with_token_retry",
        new=AsyncMock(side_effect=RuntimeError(SENSITIVE_ERROR)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_clickup_teams(uid="user_123")

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to fetch ClickUp teams due to an internal error"
        assert SENSITIVE_TOKEN not in exc_info.value.detail
        assert "postgres://" not in exc_info.value.detail


@pytest.mark.asyncio
async def test_get_clickup_spaces_exception_sanitized(mock_valid_integration, caplog):
    with patch(
        "routers.task_integrations.perform_request_with_token_retry",
        new=AsyncMock(side_effect=RuntimeError(SENSITIVE_ERROR)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_clickup_spaces(team_id="team_789", uid="user_123")

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to fetch ClickUp spaces due to an internal error"
        assert SENSITIVE_TOKEN not in exc_info.value.detail
        assert "postgres://" not in exc_info.value.detail


@pytest.mark.asyncio
async def test_get_clickup_lists_exception_sanitized(mock_valid_integration, caplog):
    with patch(
        "routers.task_integrations.perform_request_with_token_retry",
        new=AsyncMock(side_effect=RuntimeError(SENSITIVE_ERROR)),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_clickup_lists(space_id="space_101", uid="user_123")

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to fetch ClickUp lists due to an internal error"
        assert SENSITIVE_TOKEN not in exc_info.value.detail
        assert "postgres://" not in exc_info.value.detail


@pytest.mark.asyncio
async def test_http_exception_passthrough(mock_valid_integration):
    with patch(
        "routers.task_integrations.perform_request_with_token_retry",
        new=AsyncMock(side_effect=HTTPException(status_code=403, detail="Forbidden resource")),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await get_asana_workspaces(uid="user_123")

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Forbidden resource"


def test_status_reports_the_chosen_destination_and_no_secret(monkeypatch):
    stored = {
        "clickup": {"connected": True, "access_token": "secret", "team_id": "t1", "list_id": None},
        "asana": {"connected": True, "refresh_token": "secret", "workspace_gid": "w1", "project_gid": ""},
        "todoist": {"connected": False},
        "google_tasks": {"connected": True, "default_list_id": 7},
    }
    monkeypatch.setattr(task_integrations.users_db, "get_task_integrations", lambda uid: stored)
    monkeypatch.setattr(task_integrations.users_db, "get_default_task_integration", lambda uid: "clickup")

    body = task_integrations.get_task_integrations(uid="u1").model_dump()

    unset = dict.fromkeys(("workspace_gid", "project_gid", "team_id", "space_id", "list_id", "default_list_id"))
    assert body["integrations"] == {
        "clickup": {**unset, "app_key": "clickup", "connected": True, "team_id": "t1"},
        "asana": {**unset, "app_key": "asana", "connected": True, "workspace_gid": "w1"},
        "todoist": {**unset, "app_key": "todoist", "connected": False},
        "google_tasks": {**unset, "app_key": "google_tasks", "connected": True},
    }
