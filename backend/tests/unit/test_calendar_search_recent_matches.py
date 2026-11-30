"""Unit tests verifying chat calendar search returns recent matches when newest_first is set (#21573)."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]
TOOLS_DIR = BACKEND_DIR / "utils" / "retrieval" / "tools"


def _module(name: str, **attributes) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def _package(name: str) -> ModuleType:
    package = _module(name)
    package.__path__ = []
    return package


def _passthrough_tool(func=None, **_kwargs):
    return func if func is not None else (lambda inner: inner)


async def _run_blocking(_executor, function, *args, **kwargs):
    return function(*args, **kwargs)


class _GoogleAPIError(Exception):
    def __init__(self, message, is_auth_error=False, is_permission_error=False, status_code=400):
        super().__init__(message)
        self.message = message
        self.is_auth_error = is_auth_error
        self.is_permission_error = is_permission_error
        self.status_code = status_code
        self.is_quota_error = False


@pytest.fixture
def ct() -> Iterator[ModuleType]:
    stubs = {
        "langchain_core.tools": _module("langchain_core.tools", tool=_passthrough_tool),
        "langchain_core.runnables": _module("langchain_core.runnables", RunnableConfig=dict),
        "database.users": AutoMockModule("database.users"),
        "database.google_calendar_preferences": _module(
            "database.google_calendar_preferences", get_selections=lambda _uid: {}
        ),
        "database.notifications": _module("database.notifications", get_user_time_zone=lambda _uid: "UTC"),
        "models.calendar_mutation": AutoMockModule("models.calendar_mutation"),
        "utils.executors": _module("utils.executors", db_executor=object(), run_blocking=_run_blocking),
        "utils.http_client": AutoMockModule("utils.http_client"),
        "utils.integration_telemetry": AutoMockModule("utils.integration_telemetry"),
        "utils.log_sanitizer": AutoMockModule("utils.log_sanitizer"),
        "utils.retrieval.agentic": AutoMockModule("utils.retrieval.agentic"),
        "utils.retrieval.tools": _package("utils.retrieval.tools"),
        "utils.retrieval.tools.google_utils": AutoMockModule("utils.retrieval.tools.google_utils"),
    }
    stubs["utils.retrieval.tools.google_utils"].GoogleAPIError = _GoogleAPIError

    with stub_modules(stubs):
        load_module_fresh(
            "utils.retrieval.google_calendar_selection", str(TOOLS_DIR.parent / "google_calendar_selection.py")
        )
        load_module_fresh("utils.retrieval.tools.calendar_render", str(TOOLS_DIR / "calendar_render.py"))
        load_module_fresh("utils.retrieval.tools.integration_base", str(TOOLS_DIR / "integration_base.py"))
        module = load_module_fresh("utils.retrieval.tools.calendar_tools", str(TOOLS_DIR / "calendar_tools.py"))
        yield module


def test_newest_first_true_returns_latest_matches_nearest_time_max(ct):
    base_time = datetime(2025, 9, 1, 10, 0, tzinfo=timezone.utc)
    all_items = [
        {
            "id": f"event_{i:02d}",
            "summary": f"1:1 with Andy #{i}",
            "start": {"dateTime": (base_time + timedelta(weeks=i)).isoformat()},
            "end": {"dateTime": (base_time + timedelta(weeks=i, hours=1)).isoformat()},
        }
        for i in range(25)
    ]

    mock_api_request = AsyncMock(return_value={"items": all_items})
    with patch.object(ct, "google_api_request", mock_api_request):
        results = asyncio.run(
            ct.get_google_calendar_events(
                access_token="fake_token",
                time_min=base_time,
                time_max=base_time + timedelta(weeks=26),
                max_results=10,
                search_query="Andy",
                newest_first=True,
            )
        )

    assert len(results) == 10
    expected_ids = [f"event_{i:02d}" for i in range(15, 25)]
    actual_ids = [e["id"] for e in results]
    assert actual_ids == expected_ids
    assert actual_ids[-1] == "event_24"


def test_default_newest_first_false_preserves_earliest_first_with_search_query(ct):
    base_time = datetime(2025, 9, 1, 10, 0, tzinfo=timezone.utc)
    page1 = [{"id": f"event_{i:02d}", "summary": f"1:1 with Andy #{i}"} for i in range(15)]
    page2 = [{"id": f"event_{i:02d}", "summary": f"1:1 with Andy #{i}"} for i in range(15, 25)]

    mock_api_request = AsyncMock(
        side_effect=[
            {"items": page1, "nextPageToken": "token2"},
            {"items": page2},
        ]
    )
    with patch.object(ct, "google_api_request", mock_api_request):
        results = asyncio.run(
            ct.get_google_calendar_events(
                access_token="fake_token",
                time_min=base_time,
                time_max=base_time + timedelta(weeks=26),
                max_results=10,
                search_query="Andy",
            )
        )

    assert len(results) == 10
    assert [e["id"] for e in results] == [f"event_{i:02d}" for i in range(10)]
    assert mock_api_request.call_count == 1


def test_no_search_query_keeps_earliest_first(ct):
    base_time = datetime(2026, 10, 15, 10, 0, tzinfo=timezone.utc)
    page1 = [{"id": f"event_{i:02d}", "summary": f"Meeting #{i}"} for i in range(15)]
    page2 = [{"id": f"event_{i:02d}", "summary": f"Meeting #{i}"} for i in range(15, 25)]

    mock_api_request = AsyncMock(
        side_effect=[
            {"items": page1, "nextPageToken": "token2"},
            {"items": page2},
        ]
    )
    with patch.object(ct, "google_api_request", mock_api_request):
        results = asyncio.run(
            ct.get_google_calendar_events(
                access_token="fake_token",
                time_min=base_time,
                time_max=base_time + timedelta(days=7),
                max_results=10,
                search_query=None,
            )
        )

    assert len(results) == 10
    assert [e["id"] for e in results] == [f"event_{i:02d}" for i in range(10)]
    assert mock_api_request.call_count == 1


def test_search_query_newest_first_with_fewer_than_max_results(ct):
    all_items = [{"id": f"event_{i}", "summary": f"Andy Discussion {i}"} for i in range(4)]

    mock_api_request = AsyncMock(return_value={"items": all_items})
    with patch.object(ct, "google_api_request", mock_api_request):
        results = asyncio.run(
            ct.get_google_calendar_events(
                access_token="fake_token",
                max_results=10,
                search_query="Andy",
                newest_first=True,
            )
        )

    assert len(results) == 4
    assert [e["id"] for e in results] == ["event_0", "event_1", "event_2", "event_3"]


def test_search_query_newest_first_collects_across_pages_before_tail_truncation(ct):
    page1 = [{"id": f"event_{i:02d}", "summary": f"Andy #{i}"} for i in range(10)]
    page2 = [{"id": f"event_{i:02d}", "summary": f"Andy #{i}"} for i in range(10, 20)]

    mock_api_request = AsyncMock(
        side_effect=[
            {"items": page1, "nextPageToken": "token2"},
            {"items": page2},
        ]
    )
    with patch.object(ct, "google_api_request", mock_api_request):
        results = asyncio.run(
            ct.get_google_calendar_events(
                access_token="fake_token",
                max_results=5,
                search_query="Andy",
                newest_first=True,
            )
        )

    assert mock_api_request.call_count == 2
    assert len(results) == 5
    assert [e["id"] for e in results] == ["event_15", "event_16", "event_17", "event_18", "event_19"]


def test_auth_error_retry_preserves_newest_first_with_search_query(ct):
    all_items = [
        {
            "id": f"event_{i:02d}",
            "summary": f"1:1 with Andy #{i}",
            "start": {"dateTime": f"2026-03-{i+1:02d}T10:00:00Z"},
        }
        for i in range(20)
    ]

    auth_error = _GoogleAPIError("Token expired", is_auth_error=True, status_code=401)
    mock_get_events = AsyncMock(side_effect=[auth_error, all_items[-10:]])

    with patch.object(
        ct, "prepare_access", return_value=("test-uid", {"connected": True}, "old-token", None)
    ), patch.object(ct, "refresh_google_token", new=AsyncMock(return_value="new-token")), patch.object(
        ct, "get_google_calendar_events", mock_get_events
    ):

        result = asyncio.run(
            ct.get_calendar_events_tool(
                search_query="Andy",
                max_results=10,
            )
        )

    assert mock_get_events.call_count == 2
    assert mock_get_events.call_args_list[0].kwargs.get("newest_first") is True
    assert mock_get_events.call_args_list[1].kwargs.get("newest_first") is True
    assert "1:1 with Andy #19" in result
