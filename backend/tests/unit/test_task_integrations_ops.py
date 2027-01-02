"""Characterization tests for external task creation in utils/task_integrations_ops.py.

Pins Todoist create success and main error paths before/after the ops extract from routers.
"""

import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from utils import task_integrations_ops as ops

SENSITIVE_ERROR = "[Errno -2] Name or service not known: internal-db.svc.cluster.local:5432"


def _mock_response(status_code: int, json_data=None, text: str = ""):
    response = MagicMock(spec=httpx.Response)
    response.status_code = status_code
    response.text = text
    if json_data is not None:
        response.json.return_value = json_data
    return response


@pytest.mark.asyncio
async def test_create_task_todoist_success(monkeypatch):
    monkeypatch.setattr(ops.notifications_db, "resolve_user_timezone", lambda uid: "UTC")
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _mock_response(201, {"id": "todoist-task-42"})

    integration = {"connected": True, "access_token": "tok-todoist"}
    due = datetime(2026, 7, 15, tzinfo=timezone.utc)

    result = await ops.create_task_internal(
        uid="uid-1",
        app_key="todoist",
        integration=integration,
        title="Buy groceries",
        description="Milk and eggs",
        due_date=due,
        client=client,
    )

    assert result == {"success": True, "external_task_id": "todoist-task-42"}
    client.post.assert_awaited_once()
    call_kwargs = client.post.call_args.kwargs
    assert call_kwargs["json"]["content"] == "Buy groceries"
    assert call_kwargs["json"]["description"] == "Milk and eggs"
    assert call_kwargs["json"]["due_string"] == "2026-07-15"


@pytest.mark.asyncio
@pytest.mark.parametrize("app_key", ["todoist", "clickup"])
async def test_create_task_refused_token_marks_disconnected(app_key):
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _mock_response(401, text="Unauthorized")

    integration = {"connected": True, "access_token": "expired-token", "list_id": "list-1"}

    with patch.object(ops, "run_blocking", new=AsyncMock()) as mock_run_blocking:
        result = await ops.create_task_internal(
            uid="uid-2",
            app_key=app_key,
            integration=integration,
            title="Stale task",
            client=client,
        )

    assert result["success"] is False
    assert result["error_code"] == "api_error"
    mock_run_blocking.assert_awaited_once()
    assert mock_run_blocking.call_args[0][4:] == (integration, {"connected": False})


@pytest.mark.asyncio
async def test_a_refused_sign_in_with_no_refresh_token_marks_disconnected():
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _mock_response(401)
    integration = {
        "connected": True,
        "access_token": "revoked",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "workspace_gid": "w1",
    }

    with patch.object(ops, "run_blocking", new=AsyncMock()) as mock_run_blocking:
        result = await ops.create_task_internal("uid-1", "asana", integration, "Call back", client=client)

    assert result["error_code"] == "token_refresh_failed"
    mock_run_blocking.assert_awaited_once()
    assert mock_run_blocking.call_args[0][3:] == ("asana", integration, {"connected": False})


@pytest.mark.asyncio
async def test_a_refreshed_token_that_is_still_refused_marks_disconnected(monkeypatch):
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _mock_response(401)
    monkeypatch.setattr(ops, "refresh_oauth_token", AsyncMock(return_value={"access_token": "fresh"}))

    with patch.object(ops, "run_blocking", new=AsyncMock()) as mock_run_blocking:
        result = await ops.create_task_internal(
            "uid-1", "asana", {"connected": True, "access_token": "old", "workspace_gid": "w1"}, "Call", client=client
        )

    assert result["status_code"] == 401
    assert client.post.await_count == 2
    mock_run_blocking.assert_awaited_once()
    assert mock_run_blocking.call_args[0][3:] == ("asana", {"access_token": "fresh"}, {"connected": False})


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429, 500])
async def test_other_provider_errors_keep_the_sign_in(status):
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _mock_response(status)

    with patch.object(ops, "run_blocking", new=AsyncMock()) as mock_run_blocking:
        await ops.create_task_internal(
            "uid-1", "clickup", {"connected": True, "access_token": "t", "list_id": "l1"}, "Call", client=client
        )

    mock_run_blocking.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_task_missing_access_token():
    result = await ops.create_task_internal(
        uid="uid-3",
        app_key="todoist",
        integration={"connected": True},
        title="No token task",
    )
    assert result == {
        "success": False,
        "error": "No access token for todoist",
        "error_code": "no_access_token",
    }


@pytest.mark.asyncio
async def test_asana_retry_reuses_injected_client_for_refresh_and_retry():
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.side_effect = [
        _mock_response(401, text="expired"),
        _mock_response(200, {"access_token": "fresh-token", "expires_in": 3600}),
        _mock_response(201, {"data": {"gid": "asana-task-42"}}),
    ]
    integration = {
        "connected": True,
        "access_token": "expired-token",
        "refresh_token": "refresh-token",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "workspace_gid": "workspace-1",
    }

    async def save(_executor, _function, _uid, _app_key, started, update):
        return {**started, **update}

    with (
        patch.dict(os.environ, {"ASANA_CLIENT_ID": "client-id", "ASANA_CLIENT_SECRET": "client-secret"}),
        patch.object(ops, "run_blocking", new=AsyncMock(side_effect=save)) as mock_run_blocking,
        patch.object(ops, "get_http_client", side_effect=AssertionError("must reuse injected client")),
    ):
        result = await ops.create_task_internal(
            uid="uid-asana",
            app_key="asana",
            integration=integration,
            title="Retried task",
            client=client,
        )

    assert result == {"success": True, "external_task_id": "asana-task-42"}
    assert client.post.await_count == 3
    calls = client.post.await_args_list
    assert calls[0].args[0] == "https://app.asana.com/api/1.0/tasks"
    assert calls[0].kwargs["headers"]["Authorization"] == "Bearer expired-token"
    assert calls[1].args[0] == "https://app.asana.com/-/oauth_token"
    assert calls[2].args[0] == "https://app.asana.com/api/1.0/tasks"
    assert calls[2].kwargs["headers"]["Authorization"] == "Bearer fresh-token"
    mock_run_blocking.assert_awaited_once()


@pytest.mark.asyncio
async def test_asana_resend_failure_after_refresh_is_in_doubt(monkeypatch):
    # The resend after a 401 may reach Asana; a timeout there must never read as "not sent".
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.side_effect = [_mock_response(401), httpx.ReadTimeout("timed out")]
    monkeypatch.setattr(ops, "refresh_oauth_token", AsyncMock(return_value={"access_token": "fresh"}))

    result = await ops.create_task_internal(
        uid="uid-3",
        app_key="asana",
        integration={"connected": True, "access_token": "stale", "workspace_gid": "w1"},
        title="Ship it",
        client=client,
    )

    assert result["success"] is False
    assert result["error_code"] == "in_doubt"
    assert client.post.await_count == 2


@pytest.mark.asyncio
async def test_asana_refresh_failure_before_resend_is_not_sent(monkeypatch):
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _mock_response(401)
    monkeypatch.setattr(ops, "refresh_oauth_token", AsyncMock(side_effect=RuntimeError("revoked")))

    result = await ops.create_task_internal(
        uid="uid-4",
        app_key="asana",
        integration={"connected": True, "access_token": "stale", "workspace_gid": "w1"},
        title="Ship it",
        client=client,
    )

    assert result["error_code"] == "token_refresh_failed"
    assert client.post.await_count == 1


@pytest.mark.asyncio
async def test_refresh_oauth_token_unexpected_failure_hides_exception_text():
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.side_effect = httpx.ConnectError(SENSITIVE_ERROR)

    with patch.dict(os.environ, {"ASANA_CLIENT_ID": "client-id", "ASANA_CLIENT_SECRET": "client-secret"}):
        with pytest.raises(HTTPException) as exc_info:
            await ops.refresh_oauth_token("uid-5", "asana", {"refresh_token": "refresh-token"}, client=client)

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Failed to refresh Asana token due to an internal error"


@pytest.mark.asyncio
async def test_create_task_unexpected_failure_hides_exception_text():
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.side_effect = httpx.ConnectError(SENSITIVE_ERROR)

    result = await ops.create_task_internal(
        uid="uid-6",
        app_key="todoist",
        integration={"connected": True, "access_token": "tok"},
        title="Plan launch",
        client=client,
    )

    assert result == {
        "success": False,
        "error": "Failed to create task due to an internal error",
        "error_code": "in_doubt",
    }
