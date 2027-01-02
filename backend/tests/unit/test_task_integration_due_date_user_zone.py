import asyncio
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import httpx
import pytest

import database.notifications as notifications_db
from utils import task_integrations_ops as ops, task_sync
from utils.http_client import WebhookCircuitBreaker

TODAY_2359_LOS_ANGELES = datetime(2026, 9, 21, 6, 59, tzinfo=timezone.utc)
TODAY_0200_KOLKATA = datetime(2026, 9, 19, 20, 30, tzinfo=timezone.utc)


def _response(json_data):
    response = MagicMock(spec=httpx.Response)
    response.status_code = 200
    response.json.return_value = json_data
    return response


@pytest.fixture(autouse=True)
def local_breaker(monkeypatch):
    # A simulated outage must not disable other tests using the same endpoint.
    breaker = WebhookCircuitBreaker("https://api.clickup.com/api/v2/user")
    monkeypatch.setattr(ops, "get_webhook_circuit_breaker", lambda _url: breaker)


@pytest.fixture
def user_zone(monkeypatch):
    def set_zone(name):
        monkeypatch.setattr(notifications_db, "resolve_user_timezone", lambda uid: name)

    return set_zone


async def _create(app_key, integration, due_date=None, **kwargs):
    client = AsyncMock(spec=httpx.AsyncClient)
    client.post.return_value = _response({"id": "ext-1", "data": {"gid": "ext-1"}})
    result = await ops.create_task_internal(
        uid="uid-1",
        app_key=app_key,
        integration=integration,
        title="Send the invoice",
        due_date=due_date,
        client=client,
        **kwargs,
    )
    assert result["success"] is True
    client.get.assert_not_awaited()
    return client.post.call_args.kwargs["json"]


@pytest.mark.asyncio
async def test_todoist_due_day_is_the_users_local_day(user_zone):
    user_zone("America/Los_Angeles")
    body = await _create("todoist", {"connected": True, "access_token": "tok"}, TODAY_2359_LOS_ANGELES)
    assert body["due_string"] == "2026-09-20"


@pytest.mark.asyncio
async def test_todoist_due_day_east_of_utc(user_zone):
    user_zone("Asia/Kolkata")
    body = await _create("todoist", {"connected": True, "access_token": "tok"}, TODAY_0200_KOLKATA)
    assert body["due_string"] == "2026-09-20"


@pytest.mark.asyncio
async def test_asana_due_day_is_the_users_local_day(user_zone):
    user_zone("America/Los_Angeles")
    integration = {
        "connected": True,
        "access_token": "tok",
        "workspace_gid": "ws",
        "expires_at": "2099-01-01T00:00:00+00:00",
    }
    body = await _create("asana", integration, TODAY_2359_LOS_ANGELES)
    assert body["data"]["due_on"] == "2026-09-20"


@pytest.mark.asyncio
async def test_google_tasks_due_day_is_the_users_local_day(user_zone):
    user_zone("America/Los_Angeles")
    integration = {
        "connected": True,
        "access_token": "tok",
        "default_list_id": "list-1",
        "expires_at": "2099-01-01T00:00:00+00:00",
    }
    body = await _create("google_tasks", integration, TODAY_2359_LOS_ANGELES)
    assert body["due"] == "2026-09-20T00:00:00.000Z"


@pytest.mark.asyncio
async def test_clickup_keeps_the_exact_instant(user_zone):
    user_zone("America/Los_Angeles")
    body = await _create("clickup", {"connected": True, "access_token": "tok", "list_id": "l"}, TODAY_2359_LOS_ANGELES)
    assert body["due_date"] == int(TODAY_2359_LOS_ANGELES.timestamp() * 1000)


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", ["America/Los_Angeles", "UTC", "Asia/Ho_Chi_Minh", "Pacific/Kiritimati"])
@pytest.mark.parametrize(
    "app_key, integration, read_due, expected",
    [
        ("todoist", {}, lambda body: body["due_string"], "2027-01-15"),
        ("asana", {"workspace_gid": "ws"}, lambda body: body["data"]["due_on"], "2027-01-15"),
        ("google_tasks", {"default_list_id": "list-1"}, lambda body: body["due"], "2027-01-15T00:00:00.000Z"),
    ],
)
async def test_all_day_due_is_the_same_day_in_every_zone(user_zone, zone, app_key, integration, read_due, expected):
    user_zone(zone)
    connected = {"connected": True, "access_token": "tok", "expires_at": "2099-01-01T00:00:00+00:00"}
    body = await _create(app_key, {**connected, **integration}, due_day=date(2027, 1, 15))
    assert read_due(body) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", ["America/Los_Angeles", "UTC", "Asia/Ho_Chi_Minh", "Pacific/Kiritimati"])
async def test_clickup_all_day_due_is_noon_in_the_linked_account_zone(user_zone, zone):
    # An Omi device can be a day ahead of or behind the linked ClickUp account.
    user_zone("Asia/Ho_Chi_Minh" if zone == "America/Los_Angeles" else "America/Los_Angeles")
    integration = {"connected": True, "access_token": "tok", "list_id": "l"}
    client = AsyncMock(spec=httpx.AsyncClient)
    client.get.return_value = _response({"user": {"timezone": zone}})
    client.post.return_value = _response({"id": "ext-1"})
    result = await ops.create_task_internal(
        "uid-1", "clickup", integration, "Call", due_day=date(2027, 1, 15), client=client
    )
    assert result["success"] is True
    body = client.post.call_args.kwargs["json"]
    due = datetime.fromtimestamp(body["due_date"] / 1000, tz=ZoneInfo(zone))
    assert due.replace(tzinfo=None) == datetime(2027, 1, 15, 12, 0)
    # ClickUp shows an hour only when due_date_time is set.
    assert "due_date_time" not in body
    client.get.assert_awaited_once_with("https://api.clickup.com/api/v2/user", headers={"Authorization": "tok"})


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "unavailable", "limited", "invalid", "missing", "revoked"])
async def test_clickup_profile_failure_does_not_send_a_task(monkeypatch, user_zone, failure):
    user_zone("UTC")
    integration = {"connected": True, "access_token": "tok", "list_id": "l"}
    client = AsyncMock(spec=httpx.AsyncClient)
    disconnect = MagicMock()
    monkeypatch.setattr(ops.users_db, "update_task_integration_sign_in", disconnect)
    if failure == "timeout":
        client.get.side_effect = httpx.ReadTimeout("profile timed out")
    else:
        payload = {"user": {"timezone": "Bad/Zone"}} if failure == "invalid" else {"user": {}}
        client.get.return_value = _response(payload)
        client.get.return_value.status_code = {"unavailable": 503, "limited": 429, "revoked": 401}.get(failure, 200)
    result = await ops.create_task_internal(
        "uid-1", "clickup", integration, "Call", due_day=date(2027, 1, 15), client=client
    )
    assert result["error_code"] == "not_sent"
    client.get.assert_awaited_once()
    client.post.assert_not_awaited()
    if failure == "revoked":
        disconnect.assert_called_once_with("uid-1", "clickup", integration, {"connected": False})
    else:
        disconnect.assert_not_called()


@pytest.mark.asyncio
async def test_clickup_explicit_time_wins_over_day_and_undated_skips_profile():
    integration = {"connected": True, "access_token": "tok", "list_id": "l"}
    body = await _create("clickup", integration, TODAY_2359_LOS_ANGELES, due_day=date(2027, 1, 15))
    assert body["due_date"] == int(TODAY_2359_LOS_ANGELES.timestamp() * 1000)
    assert "due_date" not in await _create("clickup", integration)


@pytest.mark.asyncio
async def test_clickup_retry_after_profile_error_treats_lost_create_response_as_in_doubt():
    client = AsyncMock(spec=httpx.AsyncClient)
    # The profile can be retried safely. A lost create response cannot.
    client.get.side_effect = [httpx.ReadTimeout("profile"), _response({"user": {"timezeone": "UTC"}})]
    client.post.side_effect = httpx.ReadTimeout("create")
    integration = {"connected": True, "access_token": "tok", "list_id": "l"}

    for expected in ["not_sent", "in_doubt"]:
        result = await ops.create_task_internal(
            "uid-1", "clickup", integration, "Call", due_day=date(2027, 1, 15), client=client
        )
        assert result["error_code"] == expected
    assert client.get.await_count == 2
    client.post.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["cancel_read", "lease_lost", "lost_reply"])
async def test_clickup_export_marks_attempt_only_between_profile_and_create(monkeypatch, failure):
    events = []

    def provider(request):
        events.append(request.method)
        if request.method == "GET":
            if failure == "cancel_read":
                raise asyncio.CancelledError()
            return httpx.Response(200, json={"user": {"timezone": "UTC"}})
        raise httpx.ReadTimeout("lost create response")

    def claim(app_key):
        events.append(app_key)
        return failure != "lease_lost"

    client_type = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client_type(transport=httpx.MockTransport(provider), **kw))
    monkeypatch.setattr(task_sync.action_items_db, "get_action_item", lambda *_: {})
    item = {"id": "task", "description": "Call", "due": {"kind": "date", "date": "2027-01-15"}}
    integration = {"connected": True, "access_token": "tok", "list_id": "l"}
    attempt = task_sync._CloudAttempt(claim)
    export = task_sync._sync_to_cloud_service("uid-1", "clickup", integration, item, attempt=attempt)

    if failure == "cancel_read":
        with pytest.raises(asyncio.CancelledError):
            await export
        assert events == ["GET"]
        assert attempt.outcome == "not_sent"
    elif failure == "lease_lost":
        assert await export == {"synced": False, "reason": "lease_lost"}
        assert events == ["GET", "clickup"]
        assert attempt.outcome == "not_sent"
    else:
        assert (await export)["synced"] is False
        assert events == ["GET", "clickup", "POST"]
        assert attempt.outcome == "in_doubt"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "app_key, config",
    [("todoist", {}), ("asana", {"workspace_gid": "ws"}), ("google_tasks", {"default_list_id": "list"})],
)
async def test_other_exports_still_refuse_create_when_lease_is_lost(app_key, config):
    client = AsyncMock(spec=httpx.AsyncClient)
    claim = MagicMock(return_value=False)
    integration = {"connected": True, "access_token": "tok", "expires_at": "2099-01-01T00:00:00+00:00", **config}
    result = await ops.create_task_internal("uid-1", app_key, integration, "Call", client=client, before_create=claim)
    assert result == {"success": False, "error_code": "lease_lost"}
    claim.assert_called_once_with(app_key)
    client.post.assert_not_awaited()
