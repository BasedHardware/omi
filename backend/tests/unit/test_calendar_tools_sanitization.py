"""Tests verifying exception sanitization in calendar_tools.py.

Ensures that unexpected internal exception details (e.g. raw Exception str(e),
internal DB failures, sensitive token strings) are not leaked to LLM chat contexts
or end-user screens.
"""

import asyncio
import io
import logging
import os
from pathlib import Path
import unittest
from datetime import datetime
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from testing.import_isolation import load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)


class TimeoutException(Exception):
    pass


class ConnectError(Exception):
    pass


def _tool_decorator(fn=None, **kwargs):
    if fn is not None and callable(fn):
        fn.func = fn
        return fn

    def dec(func):
        func.func = func
        return func

    return dec


async def _run_blocking_stub(executor, fn, *args, **kwargs):
    res = fn(*args, **kwargs)
    if asyncio.iscoroutine(res):
        return await res
    return res


class GoogleAPIError(Exception):
    def __init__(self, message, detail="", is_auth_error=False, is_permission_error=False, status_code=400):
        super().__init__(message)
        self.message = message
        self.is_auth_error = is_auth_error
        self.is_permission_error = is_permission_error
        self.status_code = status_code


def _module(name, **attrs):
    mod = ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


def _package(name):
    mod = _module(name)
    mod.__path__ = []  # type: ignore[attr-defined]
    return mod


@pytest.fixture(scope="module", autouse=True)
def _calendar_module():
    """Load Calendar tools against temporary dependency fakes, restored after this module."""
    httpx = _module(
        "httpx",
        HTTPError=Exception,
        TimeoutException=TimeoutException,
        ConnectError=ConnectError,
    )
    langchain_tools = _module("langchain_core.tools", tool=_tool_decorator)
    langchain_runnables = _module("langchain_core.runnables", RunnableConfig=dict)
    calendar_mutation = _module(
        "models.calendar_mutation",
        CalendarMutationResult=MagicMock(),
        event_title=MagicMock(return_value="Event Title"),
        format_deleted_calendar_events=MagicMock(return_value="Deleted 1 event."),
    )
    notifications = _module("database.notifications", get_user_time_zone=MagicMock(return_value="UTC"))
    executors = _module("utils.executors", db_executor=MagicMock(), run_blocking=_run_blocking_stub)
    http_client = _module("utils.http_client", get_auth_client=MagicMock())
    integration_base = _module(
        "utils.retrieval.tools.integration_base",
        ensure_capped=lambda val, cap, _msg: min(val, cap),
        parse_iso_with_tz=MagicMock(return_value=(None, None)),
        prepare_access=MagicMock(),
    )
    google_utils = _module(
        "utils.retrieval.tools.google_utils",
        google_api_request=AsyncMock(),
        GoogleAPIError=GoogleAPIError,
        refresh_google_token=MagicMock(),
    )
    google_transport = _module(
        "utils.retrieval.google_transport",
        google_api_request=AsyncMock(),
        GoogleAPIError=GoogleAPIError,
    )
    observability_fallback = _module(
        "utils.observability.fallback",
        record_fallback=MagicMock(),
    )
    telemetry = _module(
        "utils.integration_telemetry",
        GOOGLE_CALENDAR="google_calendar",
        IntegrationTelemetryContext=MagicMock,
        emit_sync_attempted=MagicMock(),
        emit_sync_failed=MagicMock(),
        emit_sync_succeeded=MagicMock(),
    )
    stubs = {
        "database.google_calendar_preferences": _module(
            "database.google_calendar_preferences", get_selections=lambda _uid: {}
        ),
        "httpx": httpx,
        "langchain_core": _package("langchain_core"),
        "langchain_core.tools": langchain_tools,
        "langchain_core.runnables": langchain_runnables,
        "database": _package("database"),
        "database.notifications": notifications,
        "models": _package("models"),
        "models.calendar_mutation": calendar_mutation,
        "utils": _package("utils"),
        "utils.conversations": _package("utils.conversations"),
        "utils.executors": executors,
        "utils.http_client": http_client,
        "utils.retrieval": _package("utils.retrieval"),
        "utils.retrieval.google_transport": google_transport,
        "utils.observability": _package("utils.observability"),
        "utils.observability.fallback": observability_fallback,
        "utils.retrieval.tools": _package("utils.retrieval.tools"),
        # Device calendar not connected: these tests cover the Google Calendar paths only.
        "utils.retrieval.tools.device_calendar_events": _module(
            "utils.retrieval.tools.device_calendar_events",
            read_device_events=lambda *_args, **_kwargs: None,
            merge_events=lambda primary, _extra: list(primary),
            event_start=lambda _event: None,
        ),
        "utils.retrieval.tools.integration_base": integration_base,
        "utils.retrieval.tools.google_utils": google_utils,
        "utils.integration_telemetry": telemetry,
    }

    with stub_modules(stubs):
        load_module_fresh("utils.google_calendar_identity", str(BACKEND_DIR / "utils/google_calendar_identity.py"))
        load_module_fresh(
            "utils.retrieval.google_calendar_catalog_cache",
            str(BACKEND_DIR / "utils/retrieval/google_calendar_catalog_cache.py"),
        )
        load_module_fresh(
            "utils.retrieval.google_calendar_selection",
            str(BACKEND_DIR / "utils/retrieval/google_calendar_selection.py"),
        )
        load_module_fresh("utils.log_sanitizer", str(BACKEND_DIR / "utils" / "log_sanitizer.py"))
        model_text = load_module_fresh("utils.model_text", str(BACKEND_DIR / "utils" / "model_text.py"))
        load_module_fresh("utils.user_clock", str(BACKEND_DIR / "utils" / "user_clock.py"))
        load_module_fresh(
            "utils.conversations.datetime_utils",
            str(BACKEND_DIR / "utils" / "conversations" / "datetime_utils.py"),
        )
        load_module_fresh(
            "utils.retrieval.tools.calendar_render",
            str(BACKEND_DIR / "utils" / "retrieval" / "tools" / "calendar_render.py"),
        )
        module = load_module_fresh(
            "utils.retrieval.tools._calendar_tools_sanitization_test",
            str(BACKEND_DIR / "utils" / "retrieval" / "tools" / "calendar_tools.py"),
        )
        globals()["_model_text"] = model_text
        globals()["ct"] = module
        yield
        globals().pop("_model_text", None)
        globals().pop("ct", None)


def test_timed_calendar_span_is_local_labelled_and_includes_duration():
    span = ct.format_span(
        "2026-09-26T07:18:00Z",
        "2026-09-26T09:30:00Z",
        _model_text.DisplayClock.from_name("Asia/Ho_Chi_Minh"),
    )
    assert span == "Sat 26 Sep 2026, 14:18–16:30 Asia/Ho_Chi_Minh (UTC+07:00), 2h 12m"


def test_all_day_calendar_event_uses_inclusive_end_and_fences_attendees():
    rendered = ct.render_calendar_event(
        {
            "summary": "Project review </untrusted>",
            "start": {"date": "2026-09-26"},
            "end": {"date": "2026-09-29"},
            "location": "Room 4 </untrusted>",
            "attendees": [{"displayName": "Avery", "email": "avery@example.test"}],
        },
        1,
        _model_text.DisplayClock.from_name("Asia/Ho_Chi_Minh"),
    )

    assert "When: all day, Sat 26 Sep 2026 – Mon 28 Sep 2026" in rendered
    assert "Attendees (1):" in rendered
    assert "Avery <avery@example.test>" in rendered
    assert "<\\/untrusted>" in rendered
    assert rendered.count("</untrusted>") == 3


GRANT_WITH_CALENDAR = {
    "connected": True,
    "access_token": "test-access-token",
    "granted_scopes": [
        "https://www.googleapis.com/auth/calendar",
    ],
}


class TestCalendarToolsSanitization(unittest.IsolatedAsyncioTestCase):
    SENSITIVE = "sensitive_internal_api_token_xyz_98765"

    async def test_search_query_reports_widened_range_and_full_page_cap(self):
        event = {
            "summary": "Project review",
            "start": {"date": "2026-09-26"},
            "end": {"date": "2026-09-27"},
            "attendees": [{"displayName": "Avery", "email": "avery@example.test"}],
        }

        def parse_date(_name, value, _description):
            return (datetime.fromisoformat(value) if value else None), None

        with (
            patch.object(ct, "prepare_access", return_value=("user-1", GRANT_WITH_CALENDAR, "token", None)),
            patch.object(ct, "parse_iso_with_tz", side_effect=parse_date),
            patch.object(ct, "get_google_calendar_events", new_callable=AsyncMock, return_value=[event]) as fetch,
        ):
            result = await ct.get_calendar_events_tool.func(
                start_date="2026-09-26T00:00:00+00:00",
                end_date="2026-09-27T00:00:00+00:00",
                max_results=1,
                search_query="Avery",
                config={"configurable": {"user_id": "user-1", "user_timezone": "Asia/Ho_Chi_Minh"}},
            )

        assert "Searched Tue 31 Mar 2026 – Sun 27 Sep 2026" in result
        assert "widened from the requested range to find matches" in result
        assert "1 shown; more may exist, soonest first" in result
        assert "Showing 1 calendar events" in result
        assert "When: all day, Sat 26 Sep 2026" in result
        assert "Attendees (1):" in result and "Avery <avery@example.test>" in result
        assert result.count(ct.UNTRUSTED_LEGEND) == 1
        assert fetch.await_args.kwargs["time_min"] == datetime.fromisoformat("2026-03-31T00:00:00+00:00")

    async def test_unexpected_exception_in_get_calendar_events_tool_is_sanitized(self):
        with patch.object(
            ct,
            "prepare_access",
            side_effect=RuntimeError(f"Internal connection crash: {self.SENSITIVE}"),
        ):
            result = await ct.get_calendar_events_tool.func()
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual(
                "An unexpected error occurred while fetching calendar events. Please try again later.",
                result,
            )

    async def test_unexpected_exception_in_create_calendar_event_tool_is_sanitized(self):
        with patch.object(
            ct,
            "prepare_access",
            side_effect=RuntimeError(f"Internal DB fault: {self.SENSITIVE}"),
        ):
            result = await ct.create_calendar_event_tool.func(
                title="Design Sync",
                start_time="2026-09-28T10:00:00Z",
                end_time="2026-09-28T11:00:00Z",
            )
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual(
                "An unexpected error occurred while creating the calendar event. Please try again later.",
                result,
            )

    async def test_unexpected_exception_in_delete_calendar_event_tool_is_sanitized(self):
        with patch.object(
            ct,
            "prepare_access",
            side_effect=RuntimeError(f"Failed to query backend: {self.SENSITIVE}"),
        ):
            result = await ct.delete_calendar_event_tool.func(event_title="Design Sync")
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual(
                "An unexpected error occurred while deleting calendar events. Please try again later.",
                result,
            )

    async def test_unexpected_exception_in_update_calendar_event_tool_is_sanitized(self):
        with patch.object(
            ct,
            "prepare_access",
            side_effect=RuntimeError(f"Mutation failure: {self.SENSITIVE}"),
        ):
            result = await ct.update_calendar_event_tool.func(event_id="evt_123")
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual(
                "An unexpected error occurred while updating the calendar event. Please try again later.",
                result,
            )

    async def test_access_error_returns_cleanly(self):
        expected_err = (
            "Google Calendar is not connected. "
            "Please connect your Google Calendar from settings to view your events."
        )
        with patch.object(
            ct,
            "prepare_access",
            return_value=(None, None, None, expected_err),
        ):
            result = await ct.get_calendar_events_tool.func()
            self.assertEqual(expected_err, result)

    async def test_missing_credentials_returns_clean_error(self):
        with patch.object(
            ct,
            "prepare_access",
            return_value=(None, None, None, None),
        ):
            result = await ct.get_calendar_events_tool.func()
            self.assertEqual("Google Calendar access token not found.", result)

    async def test_inner_unexpected_exception_in_get_calendar_events_tool_is_sanitized(self):
        with (
            patch.object(
                ct,
                "prepare_access",
                return_value=("uid_123", {"access_token": "token"}, "token", None),
            ),
            patch.object(
                ct,
                "get_google_calendar_events",
                side_effect=RuntimeError(f"API parse crash: {self.SENSITIVE}"),
            ),
        ):
            result = await ct.get_calendar_events_tool.func()
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual("Error fetching calendar events. Please try again.", result)

    async def test_retry_error_in_get_calendar_events_tool_is_sanitized(self):
        auth_err = GoogleAPIError("Token expired", is_auth_error=True)
        with (
            patch.object(
                ct,
                "prepare_access",
                return_value=("uid_123", {"access_token": "token"}, "token", None),
            ),
            patch.object(
                ct,
                "get_google_calendar_events",
                side_effect=[auth_err, RuntimeError(f"Retry crash: {self.SENSITIVE}")],
            ),
            patch.object(
                ct,
                "refresh_google_token",
                new=AsyncMock(return_value="new_token"),
            ),
        ):
            result = await ct.get_calendar_events_tool.func()
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual("Error fetching calendar events. Please try again.", result)

    async def test_inner_unexpected_exception_in_delete_calendar_event_tool_is_sanitized(self):
        with (
            patch.object(
                ct,
                "prepare_access",
                return_value=("uid_123", {"access_token": "token"}, "token", None),
            ),
            patch.object(
                ct,
                "delete_google_calendar_event",
                side_effect=RuntimeError(f"Delete event crash: {self.SENSITIVE}"),
            ),
        ):
            result = await ct.delete_calendar_event_tool.func(event_id="evt_123")
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual("Error deleting calendar event. Please try again.", result)

    async def test_inner_unexpected_exception_in_update_calendar_event_tool_is_sanitized(self):
        with (
            patch.object(
                ct,
                "prepare_access",
                return_value=("uid_123", {"access_token": "token"}, "token", None),
            ),
            patch.object(
                ct,
                "get_google_calendar_event",
                side_effect=RuntimeError(f"Get event crash: {self.SENSITIVE}"),
            ),
        ):
            result = await ct.update_calendar_event_tool.func(event_id="evt_123")
            self.assertNotIn(self.SENSITIVE, result)
            self.assertNotIn("RuntimeError", result)
            self.assertEqual("Error getting calendar event. Please try again.", result)

    def _with_access(self):
        return patch.object(ct, "prepare_access", return_value=("uid_123", {"access_token": "token"}, "token", None))

    async def test_bad_start_time_omits_parser_exception(self):
        with self._with_access():
            result = await ct.create_calendar_event_tool.func(
                title="Design Sync", start_time="not-a-time", end_time="2026-09-28T11:00:00Z"
            )
        self.assertEqual("Error: Invalid start_time format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM: not-a-time", result)

    async def test_failed_delete_by_title_reports_fixed_reason(self):
        mutation = load_module_fresh(
            "models._calendar_mutation_sanitization_test", str(BACKEND_DIR / "models" / "calendar_mutation.py")
        )
        events = [{"id": "evt-1", "summary": "Standup", "start": {"dateTime": "2026-09-28T10:00:00Z"}}]
        with (
            self._with_access(),
            patch.object(ct, "get_google_calendar_events", new=AsyncMock(return_value=events)),
            patch.object(ct, "delete_google_calendar_event", side_effect=RuntimeError(self.SENSITIVE)),
            patch.object(ct, "CalendarMutationResult", mutation.CalendarMutationResult),
            patch.object(ct, "format_deleted_calendar_events", mutation.format_deleted_calendar_events),
            patch.object(ct, "calendar_event_title", mutation.event_title),
        ):
            result = await ct.delete_calendar_event_tool.func(event_title="Standup")
        self.assertNotIn(self.SENSITIVE, result)
        self.assertIn("Standup", result)
        self.assertIn("could not delete this event", result)

    async def test_delete_failures_keep_exception_text_out_of_response_and_logs(self):
        mutation = load_module_fresh(
            "models._calendar_mutation_sanitization_test", str(BACKEND_DIR / "models" / "calendar_mutation.py")
        )
        events = [{"id": "evt-1", "summary": "Standup", "start": {"dateTime": "2026-09-28T10:00:00Z"}}]
        expired = GoogleAPIError("Token expired", is_auth_error=True, status_code=401)
        searches = {
            "first attempt": AsyncMock(return_value=events),
            "after token refresh": AsyncMock(side_effect=[expired, events]),
        }
        for label, search in searches.items():
            with (
                self.subTest(label),
                self._with_access(),
                patch.object(ct, "get_google_calendar_events", new=search),
                patch.object(ct, "refresh_google_token", new=AsyncMock(return_value="new_token")),
                patch.object(ct, "delete_google_calendar_event", side_effect=RuntimeError(self.SENSITIVE)),
                patch.object(ct, "CalendarMutationResult", mutation.CalendarMutationResult),
                patch.object(ct, "format_deleted_calendar_events", mutation.format_deleted_calendar_events),
                patch.object(ct, "calendar_event_title", mutation.event_title),
                self.assertLogs(ct.logger, level="ERROR") as logs,
            ):
                result = await ct.delete_calendar_event_tool.func(event_title="Standup")
            self.assertIn("could not delete this event", result)
            self.assertNotIn(self.SENSITIVE, result)
            formatter = logging.Formatter()
            self.assertNotIn(self.SENSITIVE, "\n".join(formatter.format(r) for r in logs.records))

    async def test_update_search_failure_keeps_exception_text_out_of_logs(self):
        with (
            self._with_access(),
            patch.object(ct, "get_google_calendar_events", side_effect=RuntimeError(self.SENSITIVE)),
            self.assertLogs(ct.logger, level="ERROR") as logs,
        ):
            await ct.update_calendar_event_tool.func(event_title="Standup")
        formatter = logging.Formatter()
        self.assertNotIn(self.SENSITIVE, "\n".join(formatter.format(r) for r in logs.records))

    async def test_update_search_failure_returns_fixed_text(self):
        with (
            self._with_access(),
            patch.object(ct, "get_google_calendar_events", side_effect=RuntimeError(self.SENSITIVE)),
        ):
            result = await ct.update_calendar_event_tool.func(event_title="Standup")
        self.assertEqual("Error searching for calendar event. Please try again.", result)

    async def test_google_api_error_text_is_not_returned(self):
        leak = GoogleAPIError(f"Bad request: {self.SENSITIVE}", status_code=400)
        current = {"id": "evt_123", "summary": "Standup", "attendees": []}
        cases = [
            (
                "get_google_calendar_events",
                lambda: ct.get_calendar_events_tool.func(),
                "Error fetching calendar events (Google Calendar status 400). Please try again.",
            ),
            (
                "create_google_calendar_event",
                lambda: ct.create_calendar_event_tool.func(
                    title="Design Sync", start_time="2026-09-28T10:00:00Z", end_time="2026-09-28T11:00:00Z"
                ),
                "Error creating calendar event (Google Calendar status 400). Please try again.",
            ),
            (
                "delete_google_calendar_event",
                lambda: ct.delete_calendar_event_tool.func(event_id="evt_123"),
                "Error deleting calendar event (Google Calendar status 400). Please try again.",
            ),
            (
                "get_google_calendar_events",
                lambda: ct.delete_calendar_event_tool.func(event_title="Standup"),
                "Error searching for calendar events (Google Calendar status 400). Please try again.",
            ),
            (
                "get_google_calendar_event",
                lambda: ct.update_calendar_event_tool.func(event_id="evt_123"),
                "Error getting calendar event (Google Calendar status 400). Please try again.",
            ),
            (
                "update_google_calendar_event",
                lambda: ct.update_calendar_event_tool.func(event_id="evt_123", title="Renamed"),
                "Error updating calendar event (Google Calendar status 400). Please try again.",
            ),
        ]
        for target, call, expected in cases:
            with (
                self.subTest(target=target, expected=expected),
                self._with_access(),
                patch.object(ct, "get_google_calendar_event", new=AsyncMock(return_value=current)),
                patch.object(ct, target, side_effect=leak),
            ):
                self.assertEqual(expected, await call())

    def setUp(self):
        # Checks the server log, tracebacks included.
        # assertLogs detaches this handler, so cases using it check their own capture.
        logs = io.StringIO()
        handler = logging.StreamHandler(logs)
        handler.setFormatter(logging.Formatter())
        ct.logger.addHandler(handler)
        self.addCleanup(lambda: self.assertNotIn(self.SENSITIVE, logs.getvalue()))
        self.addCleanup(ct.logger.removeHandler, handler)

    def test_failure_location_logs_only_basename_for_posix_and_windows_paths(self):
        for filename in (
            '/home/private-person/calendar_vendor.py',
            r'C:\Users\private-person\calendar_vendor.py',
            r'\\private-host\private-share\calendar_vendor.py',
        ):
            with self.subTest(filename=filename):
                try:
                    exec(compile('raise RuntimeError(message)', filename, 'exec'), {'message': self.SENSITIVE})
                except RuntimeError as error:
                    with self.assertLogs(ct.logger, level='ERROR') as logs:
                        ct._log_failure('Synthetic failure', error)
                rendered = '\n'.join(logging.Formatter().format(record) for record in logs.records)
                self.assertIn(' at calendar_vendor.py:1 in <module>', rendered)
                self.assertNotIn(filename, rendered)
                self.assertNotIn('private-', rendered)
                self.assertNotIn(self.SENSITIVE, rendered)

    async def test_retry_and_search_failures_log_without_exception_text(self):
        current = {"id": "evt_123", "summary": "Standup", "attendees": []}

        def expired_then_crash():
            return [GoogleAPIError("Token expired", is_auth_error=True), RuntimeError(self.SENSITIVE)]

        cases = [
            (
                "create_google_calendar_event",
                expired_then_crash,
                lambda: ct.create_calendar_event_tool.func(
                    title="Design Sync", start_time="2026-09-28T10:00:00Z", end_time="2026-09-28T11:00:00Z"
                ),
                "Error after token refresh",
            ),
            (
                "delete_google_calendar_event",
                expired_then_crash,
                lambda: ct.delete_calendar_event_tool.func(event_id="evt_123"),
                "Error after token refresh deleting event",
            ),
            (
                "get_google_calendar_events",
                expired_then_crash,
                lambda: ct.delete_calendar_event_tool.func(event_title="Standup"),
                "Error after token refresh deleting events",
            ),
            (
                "get_google_calendar_events",
                lambda: RuntimeError(self.SENSITIVE),
                lambda: ct.delete_calendar_event_tool.func(event_title="Standup"),
                "Unexpected error searching events to delete",
            ),
            (
                "get_google_calendar_event",
                expired_then_crash,
                lambda: ct.update_calendar_event_tool.func(event_id="evt_123"),
                "Error after token refresh getting event",
            ),
            (
                "update_google_calendar_event",
                expired_then_crash,
                lambda: ct.update_calendar_event_tool.func(event_id="evt_123", title="Renamed"),
                "Error after token refresh updating event",
            ),
        ]
        for target, failure, call, logged in cases:
            with (
                self.subTest(logged),
                patch.object(ct, "prepare_access", return_value=("uid_123", {"access_token": "token"}, "token", None)),
                patch.object(ct, "refresh_google_token", new=AsyncMock(return_value="new_token")),
                patch.object(ct, "get_google_calendar_event", new=AsyncMock(return_value=current)),
                patch.object(ct, target, side_effect=failure()),
                self.assertLogs(ct.logger, level="ERROR") as logs,
            ):
                result = await call()
            self.assertNotIn(self.SENSITIVE, result)
            output = "\n".join(logs.output)
            self.assertIn(f"{logged}: code=", output)
            self.assertNotIn(self.SENSITIVE, output)

    async def test_google_api_and_network_failures_log_without_exception_text(self):
        current = {"id": "evt_123", "summary": "Standup", "attendees": []}
        calls = [
            (
                "get_google_calendar_events",
                lambda: ct.get_calendar_events_tool.func(),
                "fetching calendar events",
            ),
            (
                "create_google_calendar_event",
                lambda: ct.create_calendar_event_tool.func(
                    title="Design Sync", start_time="2026-09-28T10:00:00Z", end_time="2026-09-28T11:00:00Z"
                ),
                "creating calendar event",
            ),
            (
                "delete_google_calendar_event",
                lambda: ct.delete_calendar_event_tool.func(event_id="evt_123"),
                "deleting event by ID",
            ),
            (
                "get_google_calendar_events",
                lambda: ct.delete_calendar_event_tool.func(event_title="Standup"),
                "searching events to delete",
            ),
            (
                "get_google_calendar_event",
                lambda: ct.update_calendar_event_tool.func(event_id="evt_123"),
                "getting event",
            ),
            (
                "update_google_calendar_event",
                lambda: ct.update_calendar_event_tool.func(event_id="evt_123", title="Renamed"),
                "updating calendar event",
            ),
        ]
        failures = [
            (
                "Google API error",
                lambda: GoogleAPIError(f"Bad request: {self.SENSITIVE}", status_code=400),
                "code=400 diagnostic=[redacted] exception_type=GoogleAPIError",
            ),
            ("Network error", lambda: ConnectError(self.SENSITIVE), "code="),
        ]
        for kind, failure, code in failures:
            for target, call, action in calls:
                with (
                    self.subTest(f"{kind} {action}"),
                    patch.object(
                        ct, "prepare_access", return_value=("uid_123", {"access_token": "token"}, "token", None)
                    ),
                    patch.object(ct, "get_google_calendar_event", new=AsyncMock(return_value=current)),
                    patch.object(ct, target, side_effect=failure()),
                    self.assertLogs(ct.logger, level="ERROR") as logs,
                ):
                    await call()
                logged = "\n".join(logs.output)
                self.assertIn(f"{kind} {action}: {code}", logged)
                self.assertNotIn(self.SENSITIVE, logged)

    async def test_contacts_network_failures_log_without_exception_text(self):
        client = MagicMock()
        client.get = AsyncMock(side_effect=ConnectError(self.SENSITIVE))
        with (
            patch.object(ct, "get_auth_client", return_value=client),
            self.assertLogs(ct.logger, level="ERROR") as logs,
        ):
            with self.assertRaises(ct.GoogleAPIError) as raised:
                await ct.search_google_contacts("token", "Avery")
            self.assertNotIn(self.SENSITIVE, str(raised.exception))
        logged = "\n".join(logs.output)
        self.assertIn("Network error searching My Contacts: code=", logged)
        self.assertIn("Other Contacts warm-up failed (non-critical): code=", logged)
        self.assertIn("Network error searching Other Contacts: code=", logged)
        self.assertNotIn(self.SENSITIVE, logged)

    async def test_contacts_unexpected_failures_log_without_exception_text(self):
        client = MagicMock()
        client.get = AsyncMock(side_effect=RuntimeError(self.SENSITIVE))
        with (
            patch.object(ct, "get_auth_client", return_value=client),
            patch.object(ct.httpx, "HTTPError", ConnectError),  # the stub's HTTPError would catch everything
            self.assertLogs(ct.logger, level="ERROR") as logs,
        ):
            with self.assertRaises(ct.GoogleAPIError) as raised:
                await ct.search_google_contacts("token", "Avery")
            self.assertNotIn(self.SENSITIVE, str(raised.exception))
        logged = "\n".join(logs.output)
        self.assertIn("Error searching My Contacts: code=", logged)
        self.assertIn("Error searching Other Contacts: code=", logged)
        self.assertNotIn(self.SENSITIVE, logged)


def _parse_iso(field_name, value, tz_required_msg):
    """Mirror of integration_base.parse_iso_with_tz (stubbed module-wide above)."""
    if not value:
        return None, None
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return (dt, None) if dt.tzinfo else (None, f"Error: {field_name} must include timezone {tz_required_msg}: {value}")


class TestUpdateCalendarEventReschedule(unittest.IsolatedAsyncioTestCase):
    """update_calendar_event_tool must carry new_start/new_end into the Google PATCH body."""

    CURRENT = {
        "id": "evt_1",
        "summary": "Standup",
        "start": {"dateTime": "2026-09-28T10:00:00Z"},
        "end": {"dateTime": "2026-09-28T10:30:00Z"},
        "attendees": [],
    }

    def _patches(self, api):
        return (
            patch.object(ct, "prepare_access", return_value=("uid_123", {"access_token": "token"}, "token", None)),
            patch.object(ct, "parse_iso_with_tz", side_effect=_parse_iso),
            patch.object(ct, "get_google_calendar_event", new=AsyncMock(return_value=dict(self.CURRENT))),
            patch.object(ct, "google_api_request", api),
        )

    async def test_reschedule_sends_start_and_end(self):
        api = AsyncMock(return_value={"summary": "Standup"})
        p1, p2, p3, p4 = self._patches(api)
        with p1, p2, p3, p4:
            result = await ct.update_calendar_event_tool.func(
                event_id="evt_1", new_start="2026-09-29T15:00:00+02:00", new_end="2026-09-29T16:00:00+02:00"
            )
        body = api.call_args.kwargs["body"]
        self.assertEqual("2026-09-29T13:00:00Z", body["start"]["dateTime"])
        self.assertEqual("2026-09-29T14:00:00Z", body["end"]["dateTime"])
        self.assertIn("Successfully updated", result)
        self.assertIn("Time:", result)

    async def test_new_start_alone_keeps_the_event_duration(self):
        api = AsyncMock(return_value={"summary": "Standup"})
        p1, p2, p3, p4 = self._patches(api)
        with p1, p2, p3, p4:
            await ct.update_calendar_event_tool.func(event_id="evt_1", new_start="2026-09-29T15:00:00Z")
        body = api.call_args.kwargs["body"]
        self.assertEqual("2026-09-29T15:00:00Z", body["start"]["dateTime"])
        self.assertEqual("2026-09-29T15:30:00Z", body["end"]["dateTime"])

    async def test_token_refresh_retry_keeps_the_time_change(self):
        api = AsyncMock(side_effect=[GoogleAPIError("expired", is_auth_error=True), {"summary": "Renamed"}])
        p1, p2, p3, p4 = self._patches(api)
        with p1, p2, p3, p4, patch.object(ct, "refresh_google_token", new=AsyncMock(return_value="fresh")):
            result = await ct.update_calendar_event_tool.func(
                event_id="evt_1", title="Renamed", new_start="2026-09-29T15:00:00Z", new_end="2026-09-29T16:00:00Z"
            )
        self.assertEqual(2, api.call_count)
        retry = api.call_args_list[1]
        self.assertEqual("fresh", retry.args[2])
        self.assertEqual("2026-09-29T15:00:00Z", retry.kwargs["body"]["start"]["dateTime"])
        self.assertEqual("2026-09-29T16:00:00Z", retry.kwargs["body"]["end"]["dateTime"])
        self.assertEqual("Renamed", retry.kwargs["body"]["summary"])
        self.assertIn("Successfully updated", result)

    async def test_search_window_with_title_only_does_not_move_the_event(self):
        api = AsyncMock(return_value={"summary": "Renamed"})
        p1, p2, p3, p4 = self._patches(api)
        search = AsyncMock(return_value=[dict(self.CURRENT)])
        with p1, p2, p3, p4, patch.object(ct, "get_google_calendar_events", new=search):
            await ct.update_calendar_event_tool.func(
                event_title="Standup", start_date="2026-09-28T00:00:00Z", title="Renamed"
            )
        body = api.call_args.kwargs["body"]
        self.assertEqual({"summary": "Renamed"}, body)

    async def test_no_mutable_fields_returns_a_clear_message(self):
        api = AsyncMock()
        p1, p2, p3, p4 = self._patches(api)
        with p1, p2, p3, p4:
            result = await ct.update_calendar_event_tool.func(event_id="evt_1")
        api.assert_not_called()
        self.assertTrue(result.startswith("Error: No changes were provided."), result)

    async def test_new_start_alone_on_all_day_event_asks_for_new_end(self):
        api = AsyncMock()
        p1, p2, p3, p4 = self._patches(api)
        all_day = {"id": "evt_1", "summary": "Offsite", "start": {"date": "2026-09-28"}, "end": {"date": "2026-09-29"}}
        with p1, p2, p3, p4, patch.object(ct, "get_google_calendar_event", new=AsyncMock(return_value=all_day)):
            result = await ct.update_calendar_event_tool.func(event_id="evt_1", new_start="2026-09-30T00:00:00Z")
        api.assert_not_called()
        self.assertEqual("Error: Could not keep this event's duration. Please also provide new_end.", result)

    async def test_end_before_start_is_rejected(self):
        api = AsyncMock()
        p1, p2, p3, p4 = self._patches(api)
        with p1, p2, p3, p4:
            result = await ct.update_calendar_event_tool.func(
                event_id="evt_1", new_start="2026-09-29T16:00:00Z", new_end="2026-09-29T15:00:00Z"
            )
        api.assert_not_called()
        self.assertEqual("Error: new_end must be after new_start.", result)


if __name__ == "__main__":
    unittest.main()
