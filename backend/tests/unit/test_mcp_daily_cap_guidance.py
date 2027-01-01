"""Hosted MCP daily cap: plain-English cap text, the once-per-day approaching-cap nudge, plan_tier pass-through."""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import fakeredis
import pytest
from fastapi import HTTPException, Request, Response

import database.ladder_v1 as daily_db
import database.users as users_db
import dependencies
import utils.mcp_analytics as mcp_analytics
import utils.mcp_server.transport as mcp_transport
from models.users import PlanType, Subscription, SubscriptionStatus
from utils import ladder_v1 as ladder
from utils.mcp_scopes import MCP_SUPPORTED_SCOPES
from utils.mcp_server.auth import MCPAuthContext

RESET_AT = 4102444800  # 2100-01-01 00:00 UTC
RESULT = {"memories": [{"id": "m1"}], "filters": {}}


def _nudge(**overrides):
    daily = {
        "allowed": True,
        "used": 80,
        "limit": 100,
        "reset_at": RESET_AT,
        "state": "nudge",
        "plan_id": "basic",
        "upgrade_plan": "plus",
    }
    daily.update(overrides)
    return daily


def _call(daily=None, cap=None, claim=None):
    auth = MCPAuthContext(uid="uid-cap", auth_type="oauth", scopes=list(MCP_SUPPORTED_SCOPES), client_id="c")
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_memories", "arguments": {}}}
    succeeded = Mock()
    with (
        patch.object(mcp_transport, "enforce_daily_cap", return_value=daily, side_effect=cap),
        patch.object(mcp_transport, "claim_cap_nudge", claim or Mock(return_value=True)),
        patch.object(mcp_transport, "schedule_mcp_tool_call"),
        patch.object(mcp_transport, "schedule_mcp_tool_use_succeeded", succeeded),
        patch.object(mcp_transport, "execute_tool", return_value=dict(RESULT)),
        patch.object(mcp_analytics, "emit_mcp_posthog_event"),
    ):
        return mcp_transport.handle_mcp_message(auth, message)["result"], succeeded


def _text(result):
    return json.loads(result["content"][0]["text"])


@pytest.mark.parametrize(
    ("upgrade_plan", "upgrade_hint"),
    [("plus", True), ("operator", True), (None, False)],
)
def test_reached_cap_is_plain_english_and_keeps_machine_fields(upgrade_plan, upgrade_hint):
    detail = {
        "error": "mcp_daily_cap",
        "trigger": "mcp_daily_cap",
        "allowed": False,
        "used": 100,
        "limit": 100,
        "reset_at": RESET_AT,
        "state": "cap",
        "upgrade_plan": upgrade_plan,
    }
    result, _ = _call(cap=HTTPException(status_code=429, detail=detail))
    message = result["structuredContent"]["error"]["message"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"]["code"] == "mcp_daily_cap"
    assert result["_meta"]["omi_usage"] == detail
    assert message.startswith("Daily MCP tool-call limit reached (100/100). Resets at 2100-01-01 00:00 UTC.")
    assert ("Settings -> Plan" in message) is upgrade_hint
    assert "{" not in message and "'" not in message  # never the raw dict repr
    assert _text(result) == result["structuredContent"]


def test_malformed_cap_detail_still_gets_a_safe_message():
    detail = {"error": "mcp_daily_cap", "limit": "x"}
    result, _ = _call(cap=HTTPException(status_code=429, detail=detail))
    assert result["structuredContent"]["error"]["message"] == "Daily MCP tool-call limit reached. Resets at 00:00 UTC."


def test_cloud_admission_refusal_is_unchanged():
    detail = {"error": "cloud_admission_refused", "trigger": "usage_budget"}
    result, _ = _call(cap=HTTPException(status_code=402, detail=detail))
    assert result["structuredContent"]["error"] == {"code": "cloud_admission_refused", "message": str(detail)}


def test_first_nudge_of_the_day_adds_guidance_to_structured_and_text():
    claim = Mock(return_value=True)
    result, succeeded = _call(daily=_nudge(), claim=claim)
    guidance = result["structuredContent"]["_guidance"]
    assert guidance["code"] == "mcp_daily_cap_approaching"
    assert guidance["hint"] == (
        "You've used 80 of 100 daily MCP tool calls (80%). Let the user know they can upgrade in the Omi app "
        "(Settings -> Plan) for a higher daily limit; resets at 2100-01-01 00:00 UTC."
    )
    assert set(guidance) == {"code", "hint"}
    assert _text(result) == result["structuredContent"]
    assert {k: v for k, v in result["structuredContent"].items() if k != "_guidance"} == RESULT
    assert result["_meta"]["omi_usage"]["trigger"] == "mcp_daily_cap"
    claim.assert_called_once_with("uid-cap")
    assert succeeded.call_args.kwargs["plan_tier"] == "basic"


def test_later_calls_the_same_day_get_no_guidance():
    result, _ = _call(daily=_nudge(), claim=Mock(return_value=False))
    assert "_guidance" not in result["structuredContent"]
    assert result["structuredContent"] == RESULT == _text(result)


@pytest.mark.parametrize("daily", [_nudge(plan_id="operator", upgrade_plan=None), _nudge(state="within"), None])
def test_no_guidance_without_an_upgrade_or_below_the_threshold(daily):
    claim = Mock(return_value=True)
    result, succeeded = _call(daily=daily, claim=claim)
    assert "_guidance" not in result["structuredContent"]
    claim.assert_not_called()
    assert succeeded.call_args.kwargs["plan_tier"] == (daily or {}).get("plan_id")


def test_redis_failure_drops_the_nudge_and_keeps_the_result():
    degraded = Mock()
    with patch.object(mcp_transport, "record_fallback", degraded):
        result, _ = _call(daily=_nudge(), claim=Mock(side_effect=ConnectionError("redis down")))
    assert result.get("isError") is not True
    assert result["structuredContent"] == RESULT == _text(result)
    assert degraded.call_args.kwargs["from_mode"] == "mcp_cap_nudge"


def test_claim_is_once_per_uid_per_utc_day():
    redis = fakeredis.FakeRedis()
    day = datetime(2026, 12, 14, 9, tzinfo=timezone.utc)
    assert daily_db.claim_cap_nudge("u", now=day, redis_client=redis) is True
    assert daily_db.claim_cap_nudge("u", now=day.replace(hour=23), redis_client=redis) is False
    assert daily_db.claim_cap_nudge("other", now=day, redis_client=redis) is True
    assert daily_db.claim_cap_nudge("u", now=datetime(2026, 12, 15, tzinfo=timezone.utc), redis_client=redis)
    assert 0 < redis.ttl("mcp:cap_nudge:u:20261214") <= 172800


@pytest.mark.parametrize(("plan", "upgrade"), [("basic", "plus"), ("plus", "operator"), ("operator", None)])
def test_admitted_call_carries_plan_and_upgrade_from_the_same_read(monkeypatch, plan, upgrade):
    monkeypatch.setenv("LADDER_V1_MCP_DAILY_CAPS_ENABLED", "true")
    account = Mock(return_value={"plan_id": plan})
    monkeypatch.setattr(ladder, "account", account)
    reserved = {"allowed": True, "used": 1, "limit": 100, "reset_at": RESET_AT, "state": "within"}
    monkeypatch.setattr(daily_db, "reserve_daily_request", lambda uid, cap: dict(reserved))
    assert ladder.enforce_daily_cap("u") == dict(reserved, plan_id=plan, upgrade_plan=upgrade)
    account.assert_called_once_with("u")


def test_account_uses_cached_subscription_read_when_no_client_override(monkeypatch):
    cached_reader = Mock(return_value=(Subscription(plan=PlanType.basic, status=SubscriptionStatus.active), {}))
    uncached_reader = Mock(side_effect=AssertionError("expected cached subscription reader"))
    monkeypatch.setattr(users_db, "get_existing_user_subscription_and_fields_cached", cached_reader)
    monkeypatch.setattr(users_db, "get_existing_user_subscription_and_fields", uncached_reader)

    entitlement = ladder.account("u-cached")
    assert entitlement is not None and entitlement["plan_id"] == "basic"
    cached_reader.assert_called_once_with("u-cached", (users_db.PROMO_FIELD,), firestore_client=None)


def test_account_keeps_explicit_firestore_client_uncached(monkeypatch):
    fake_client = object()
    cached_reader = Mock(side_effect=AssertionError("explicit firestore_client should bypass cache"))
    uncached_reader = Mock(return_value=(Subscription(plan=PlanType.basic, status=SubscriptionStatus.active), {}))
    monkeypatch.setattr(users_db, "get_existing_user_subscription_and_fields_cached", cached_reader)
    monkeypatch.setattr(users_db, "get_existing_user_subscription_and_fields", uncached_reader)

    entitlement = ladder.account("u-direct", firestore_client=fake_client)
    assert entitlement is not None and entitlement["plan_id"] == "basic"
    uncached_reader.assert_called_once_with("u-direct", (users_db.PROMO_FIELD,), firestore_client=fake_client)


def _http_request(path: str = "/v1/mcp/chat/wait") -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "headers": []})


def test_get_mcp_api_key_auth_reauth_on_same_request_charges_daily_cap_once(monkeypatch):
    monkeypatch.setenv("LADDER_V1_MCP_DAILY_CAPS_ENABLED", "true")
    auth_result = SimpleNamespace(
        context={"user_id": "u-wait", "scopes": ["chat.read"], "app_id": "mcp-api", "key_id": "k1"},
        repairs=(),
    )
    monkeypatch.setattr(dependencies.mcp_api_key_db, "get_api_key_auth_result", lambda token: auth_result)
    monkeypatch.setattr(dependencies, "schedule_mcp_key_first_used", lambda data: None)
    monkeypatch.setattr(dependencies, "_enforce_account_deletion_access", AsyncMock())
    monkeypatch.setattr(dependencies, "_enforce_cutover_access", AsyncMock())
    monkeypatch.setattr(dependencies.directory_routing, "routing_off", lambda: True)
    monkeypatch.setattr(dependencies.feature_activity, "note", lambda uid, surface: None)

    calls = 0

    def reserve_once(uid: str) -> dict:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise HTTPException(status_code=429, detail={"error": "mcp_daily_cap", "used": 100, "limit": 100})
        return {
            "allowed": True,
            "used": 100,
            "limit": 100,
            "reset_at": RESET_AT,
            "state": "nudge",
            "plan_id": "basic",
            "upgrade_plan": "plus",
        }

    monkeypatch.setattr(dependencies, "enforce_daily_cap", reserve_once)
    token = "Bearer omi_mcp_" + "a" * 32
    request = _http_request()
    response = Response()

    first = asyncio.run(dependencies.get_mcp_api_key_auth(token, request, response))
    second = asyncio.run(dependencies.get_mcp_api_key_auth(token, request, response))
    assert first.uid == second.uid == "u-wait"
    assert calls == 1
    assert response.headers["X-Omi-Usage-State"] == "nudge"
    assert response.headers["X-Omi-Storefront-Trigger"] == "mcp_daily_cap"

    with pytest.raises(HTTPException) as exc:
        asyncio.run(dependencies.get_mcp_api_key_auth(token, _http_request(), Response()))
    assert exc.value.status_code == 429
    assert calls == 2
