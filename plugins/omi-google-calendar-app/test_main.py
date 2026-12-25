"""Hermetic regression for BasedHardware/omi#13937.

The Omi backend builds optional manifest params as Optional[int] = None and
forwards them verbatim, so the plugin receives JSON null for arguments the
LLM omitted. dict.get(key, default) only applies its default when the key is
absent, so tool_list_events crashed on min(None, 30) with
"'<' not supported between instances of 'int' and 'NoneType'", and sibling
handlers trusted whatever type arrived for optional fields.

Stubs requests/dotenv/fastapi/db/models in sys.modules before loading
main.py; no FastAPI routing, network, or Google calls are made. The
production handlers are executed through the calendar_api_request seam.
"""
import asyncio
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
import zoneinfo  # noqa: F401  loaded here so patch.dict(sys.modules) below does not unload it again


class Framework:
    def __init__(self, *args, **kwargs):
        pass

    def get(self, *args, **kwargs):
        return lambda function: function

    post = get


class HTTPExceptionStub(Exception):
    def __init__(self, status_code=None, detail=None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ChatToolResponseStub:
    def __init__(self, result=None, error=None, **kwargs):
        self.result = result
        self.error = error


def module(name, **attributes):
    value = types.ModuleType(name)
    value.__dict__.update(attributes)
    return value


stubs = {
    "requests": module("requests", RequestException=OSError),
    "dotenv": module("dotenv", load_dotenv=lambda *args, **kwargs: None),
    "fastapi": module(
        "fastapi",
        FastAPI=Framework,
        Request=Framework,
        Query=Framework,
        Depends=Framework,
        HTTPException=HTTPExceptionStub,
    ),
    "fastapi.responses": module(
        "fastapi.responses",
        **{name: Framework for name in
           ("HTMLResponse", "RedirectResponse", "JSONResponse")}
    ),
    "db": module("db", **{name: Mock() for name in (
        "store_google_tokens", "get_google_tokens", "update_google_tokens",
        "delete_google_tokens", "store_oauth_state", "get_oauth_state",
        "delete_oauth_state", "store_user_setting", "get_user_setting")}),
    "models": module("models", ChatToolResponse=ChatToolResponseStub),
}

spec = importlib.util.spec_from_file_location(
    "gcal_under_test", Path(__file__).with_name("main.py")
)
gcal = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, stubs):
    spec.loader.exec_module(gcal)


EVENT = {
    "id": "evt1234567890abcdefghij",
    "summary": "Team Sync",
    "start": {"dateTime": "2026-01-25T14:00:00Z"},
    "end": {"dateTime": "2026-01-25T15:00:00Z"},
}

CREATED_EVENT = {
    "id": "evt1",
    "htmlLink": "https://calendar.google.com/event?eid=evt1",
    "start": {"dateTime": "2026-01-25T14:00:00"},
    "end": {"dateTime": "2026-01-25T15:00:00"},
}


def request_with(body):
    request = Mock()
    request.json = AsyncMock(return_value=body)
    return request


def call_params(api_mock):
    """Extract the params dict the handler passed to calendar_api_request."""
    call = api_mock.call_args
    if call is None:
        return {}
    return call.kwargs.get("params") or call[1].get("params") or {}


def call_json(api_mock):
    call = api_mock.call_args
    if call is None:
        return {}
    return call.kwargs.get("json_data") or call[1].get("json_data") or {}


def window_days(params):
    start = datetime.fromisoformat(params["timeMin"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(params["timeMax"].replace("Z", "+00:00"))
    return (end - start).days


class ListEventsInputTests(unittest.TestCase):
    def invoke(self, body, api_return=None):
        api_return = {"items": [EVENT]} if api_return is None else api_return
        with patch.object(gcal, "get_valid_access_token", return_value="tok"), \
             patch.object(gcal, "get_default_calendar", return_value="primary"), \
             patch.object(gcal, "calendar_api_request", return_value=api_return) as api, \
             patch.object(gcal, "log"):
            result = asyncio.run(gcal.tool_list_events(request_with(body)))
        return result, api

    def test_event_display_across_new_year(self):
        for start, end, expected in (
            ({"date": "2026-12-31"}, {"date": "2027-01-01"}, "All day on 2026-12-31"),
            ({"date": "2026-12-31"}, {"date": "2027-01-03"}, "All day from 2026-12-31 to 2027-01-02"),
            ({"dateTime": "2026-12-31T23:00:00Z"}, {"dateTime": "2027-01-01T00:00:00Z"},
             "Dec 31, 2026 11:00 PM - 12:00 AM"),
        ):
            with self.subTest(end=end):
                event = dict(EVENT, start=start, end=end)
                result, _ = self.invoke({"uid": "u"}, {"items": [event]})
                self.assertIsNone(result.error)
                self.assertIn("  " + expected, result.result.splitlines())

    def assert_window(self, api, days, max_results):
        params = call_params(api)
        self.assertTrue(
            api.call_args[0][2].endswith("/calendars/primary/events"),
            f"unexpected endpoint {api.call_args[0][2]}",
        )
        self.assertEqual(window_days(params), days)
        self.assertEqual(params["maxResults"], max_results)

    def test_json_null_optionals_fall_back_to_defaults(self):
        # The exact payload the backend sends when the LLM omits both params.
        result, api = self.invoke(
            {"uid": "u", "days": None, "max_results": None}
        )
        self.assertIsNone(result.error)
        self.assert_window(api, 7, 10)
        self.assertIn("Team Sync", result.result)

    def test_absent_optionals_fall_back_to_defaults(self):
        result, api = self.invoke({"uid": "u"})
        self.assertIsNone(result.error)
        self.assert_window(api, 7, 10)

    def test_valid_values_pass_through(self):
        result, api = self.invoke({"uid": "u", "days": 3, "max_results": 5})
        self.assertIsNone(result.error)
        self.assert_window(api, 3, 5)

    def test_numeric_strings_are_coerced(self):
        result, api = self.invoke({"uid": "u", "days": "4", "max_results": "12"})
        self.assertIsNone(result.error)
        self.assert_window(api, 4, 12)

    def test_over_cap_values_are_capped(self):
        result, api = self.invoke({"uid": "u", "days": 999, "max_results": 500})
        self.assertIsNone(result.error)
        self.assert_window(api, 30, 50)

    def test_non_positive_values_clamp_to_one(self):
        for body in (
            {"uid": "u", "days": 0, "max_results": 0},
            {"uid": "u", "days": -2, "max_results": -5},
            {"uid": "u", "days": "-3", "max_results": "-1"},
        ):
            with self.subTest(body=body):
                result, api = self.invoke(body)
                self.assertIsNone(result.error)
                self.assert_window(api, 1, 1)

    def test_wrong_types_fall_back_to_defaults(self):
        for days, max_results in (
            ("next week", "many"),      # unparseable strings
            (True, False),              # bools are ints in Python; reject
            (3.5, 2.5),                 # floats are not manifest ints
            (["3"], {"n": 5}),          # containers
            ("3.5", "ten"),             # non-integer numeric string
        ):
            body = {"uid": "u", "days": days, "max_results": max_results}
            with self.subTest(body=body):
                result, api = self.invoke(body)
                self.assertIsNone(result.error)
                self.assert_window(api, 7, 10)

    def test_no_events_message_uses_coerced_days(self):
        result, _api = self.invoke(
            {"uid": "u", "days": None, "max_results": None},
            api_return={"items": []},
        )
        self.assertIsNone(result.error)
        self.assertEqual(result.result, "No events in the next 7 days.")

    def test_event_list_is_formatted(self):
        result, _api = self.invoke({"uid": "u", "days": 2, "max_results": 1})
        self.assertIsNone(result.error)
        self.assertIn("**Upcoming Events (1)**", result.result)
        self.assertIn("Team Sync", result.result)


class CreateEventInputTests(unittest.TestCase):
    BASE_BODY = {"uid": "u", "title": "Meet", "start": "2026-01-25T14:00:00"}

    def invoke(self, body, zone="UTC"):
        def answer(uid, method, endpoint, params=None, json_data=None):
            if endpoint == "/calendars/primary":
                return {"timeZone": zone} if zone else {"error": "HTTP 503", "status_code": 503}
            return CREATED_EVENT

        with patch.object(gcal, "get_valid_access_token", return_value="tok"), \
             patch.object(gcal, "get_default_calendar", return_value="primary"), \
             patch.object(gcal, "calendar_api_request", side_effect=answer) as api, \
             patch.object(gcal, "log"):
            result = asyncio.run(gcal.tool_create_event(request_with(body)))
        return result, api

    def test_null_optionals_behave_like_absent(self):
        body = dict(self.BASE_BODY, description=None, location=None,
                    attendees=None, all_day=None, end=None, calendar_id=None)
        result, api = self.invoke(body)
        self.assertIsNone(result.error)
        sent = call_json(api)
        self.assertNotIn("attendees", sent)
        self.assertNotIn("description", sent)
        self.assertNotIn("location", sent)
        # all_day None must not become an all-day event.
        self.assertIn("dateTime", sent["start"])

    def test_attendees_string_is_wrapped_not_iterated(self):
        result, api = self.invoke(dict(self.BASE_BODY, attendees="a@b.com"))
        self.assertIsNone(result.error)
        self.assertEqual(call_json(api)["attendees"], [{"email": "a@b.com"}])
        self.assertIn("a@b.com", result.result)

    def test_attendees_wrong_types_are_dropped(self):
        for attendees, expected in (
            (123, []),                                   # non-list, non-str
            ({"email": "a@b.com"}, []),                  # dict
            (["a@b.com", 5, None, {"x": 1}, " b@c.com "],
             [{"email": "a@b.com"}, {"email": "b@c.com"}]),
            ([], []),
        ):
            body = dict(self.BASE_BODY, attendees=attendees)
            with self.subTest(attendees=attendees):
                result, api = self.invoke(body)
                self.assertIsNone(result.error)
                sent = call_json(api)
                if expected:
                    self.assertEqual(sent["attendees"], expected)
                else:
                    self.assertNotIn("attendees", sent)

    def test_all_day_string_does_not_create_all_day_event(self):
        # "false" is truthy; only a real JSON boolean enables all-day.
        result, api = self.invoke(dict(self.BASE_BODY, all_day="false"))
        self.assertIsNone(result.error)
        self.assertIn("dateTime", call_json(api)["start"])

    def test_all_day_true_creates_all_day_event(self):
        result, api = self.invoke(dict(self.BASE_BODY, all_day=True))
        self.assertIsNone(result.error)
        self.assertIn("date", call_json(api)["start"])
        self.assertNotIn("dateTime", call_json(api)["start"])

    def test_non_string_optional_end_returns_clean_error(self):
        result, _api = self.invoke(dict(self.BASE_BODY, end=5))
        self.assertIsNotNone(result.error)
        self.assertIn("Invalid end time", result.error)
        self.assertIn("Could not parse datetime", result.error)

    def test_fractional_start_normalizes_to_utc(self):
        for stamp in ("14:00:00.123Z", "14:00:00.123+00:00", "19:30:00.123+05:30"):
            with self.subTest(stamp=stamp):
                result, api = self.invoke(dict(self.BASE_BODY, start="2026-01-25T" + stamp))
                self.assertIsNone(result.error)
                self.assertEqual(call_json(api)["start"], {"dateTime": "2026-01-25T14:00:00.123000", "timeZone": "UTC"})

    def test_month_day_time_uses_current_year(self):
        with patch.object(gcal, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2028, 1, 2)
            result, api = self.invoke(dict(self.BASE_BODY, start="Jan 15 3pm"))
        self.assertIsNone(result.error)
        self.assertEqual(call_json(api)["start"], {"dateTime": "2028-01-15T15:00:00", "timeZone": "UTC"})

    def start_said_on(self, today, start):
        with patch.object(gcal, "datetime", wraps=datetime) as clock:
            clock.now.return_value = today
            result, api = self.invoke(dict(self.BASE_BODY, start=start))
        self.assertIsNone(result.error)
        return call_json(api)["start"]

    def test_times_without_an_offset_are_in_the_calendar_time_zone(self):
        for start, expected in (
            ("2026-01-25T14:00:00", "2026-01-25T19:00:00"),
            ("2026-07-25T14:00:00", "2026-07-25T18:00:00"),  # daylight saving time
            ("2026-01-25T14:00:00+02:00", "2026-01-25T12:00:00"),
        ):
            with self.subTest(start=start):
                result, api = self.invoke(dict(self.BASE_BODY, start=start), zone="America/New_York")
                self.assertIsNone(result.error)
                self.assertEqual(call_json(api)["start"], {"dateTime": expected, "timeZone": "UTC"})

    def test_day_words_follow_the_calendar_time_zone(self):
        # 02:00 UTC on the 2nd is still the 1st in New York.
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 1, 2, 2, tzinfo=timezone.utc).astimezone(tz)

        with patch.object(gcal, "datetime", Clock):
            _, api = self.invoke(dict(self.BASE_BODY, start="tomorrow 2pm"), zone="America/New_York")
            self.assertEqual(call_json(api)["start"]["dateTime"], "2026-01-02T19:00:00")
            _, api = self.invoke(dict(self.BASE_BODY, start="tomorrow"), zone="America/New_York")
            self.assertEqual(call_json(api)["start"], {"date": "2026-01-02"})

    def test_unreadable_time_zone_asks_for_an_offset_instead_of_guessing(self):
        result, api = self.invoke(dict(self.BASE_BODY, start="2pm"), zone=None)
        self.assertIn("Give the time with its UTC offset", result.error)
        self.assertEqual([call.args[1] for call in api.call_args_list], ["GET"])

        result, api = self.invoke(dict(self.BASE_BODY, start="2026-01-25T14:00:00-05:00"), zone=None)
        self.assertIsNone(result.error)
        self.assertEqual([call.args[1] for call in api.call_args_list], ["POST"])

    def test_date_without_a_year_is_the_coming_one(self):
        for start, expected in (("Jan 15 3pm", "2027-01-15T15:00:00"), ("Dec 24 3pm", "2026-12-24T15:00:00")):
            with self.subTest(start=start):
                self.assertEqual(self.start_said_on(datetime(2026, 12, 24, 18), start)["dateTime"], expected)
        self.assertEqual(self.start_said_on(datetime(2026, 12, 24, 18), "Jan 15"), {"date": "2027-01-15"})

    def test_today_and_tomorrow_with_a_time(self):
        for start, expected in (("tomorrow 2pm", "2027-01-01T14:00:00"), ("Tomorrow at 9:30 AM", "2027-01-01T09:30:00"),
                                ("today 23:15", "2026-12-31T23:15:00"), ("2pm", "2026-12-31T14:00:00")):
            with self.subTest(start=start):
                self.assertEqual(self.start_said_on(datetime(2026, 12, 31, 8), start)["dateTime"], expected)

    def test_invalid_dates_do_not_create_events(self):
        for start in ("Feb 30 3pm", "2026-02-29T14:00:00.123Z"):
            with self.subTest(start=start):
                result, api = self.invoke(dict(self.BASE_BODY, start=start))
                self.assertIn("Could not parse datetime", result.error)
                api.assert_not_called()

    def test_all_day_event_covers_the_days_that_were_named(self):
        for start, end, first, after_last in (
            ("2026-12-28T00:00:00+02:00", None, "2026-12-28", "2026-12-29"),
            ("2026-12-28T00:00:00.000+02:00", None, "2026-12-28", "2026-12-29"),
            ("2026-01-05", "2026-01-07", "2026-01-05", "2026-01-08"),
            ("2026-01-05", "2026-01-05", "2026-01-05", "2026-01-06"),
            ("2026-01-05T00:00:00+02:00", "2026-01-05T23:59:59+02:00", "2026-01-05", "2026-01-06"),
            ("2026-01-05T09:00:00+02:00", "2026-01-05T09:00:00+02:00", "2026-01-05", "2026-01-06"),
            ("2026-01-05T00:00:00+02:00", "2026-01-06T00:00:00+02:00", "2026-01-05", "2026-01-06"),
        ):
            with self.subTest(start=start, end=end):
                result, api = self.invoke(dict(self.BASE_BODY, start=start, end=end, all_day=True))
                self.assertIsNone(result.error)
                sent = call_json(api)
                self.assertEqual((sent["start"], sent["end"]), ({"date": first}, {"date": after_last}))

    def test_all_day_end_before_the_start_is_refused(self):
        result, api = self.invoke(dict(self.BASE_BODY, start="2026-01-05", end="2026-01-04", all_day=True))
        self.assertEqual(result.error, "End time must be after start time")
        api.assert_not_called()

    def test_all_day_end_stays_exclusive(self):
        result, api = self.invoke(dict(self.BASE_BODY, start="2026-12-31"))
        self.assertIsNone(result.error)
        self.assertEqual(call_json(api)["end"], {"date": "2027-01-01"})

    def test_null_end_defaults_to_one_hour(self):
        result, api = self.invoke(dict(self.BASE_BODY, end=None))
        self.assertIsNone(result.error)
        sent = call_json(api)
        start = datetime.fromisoformat(sent["start"]["dateTime"])
        end = datetime.fromisoformat(sent["end"]["dateTime"])
        self.assertEqual((end - start).total_seconds(), 3600)


class UpdateEventInputTests(unittest.TestCase):
    def update(self, existing, **changes):
        """Run update_event against one stored event; returns the result and the patch that was sent."""
        def api(uid, method, endpoint, params=None, json_data=None):
            if method == "PATCH":
                sent.append(json_data)
            return {"timeZone": "America/New_York"} if endpoint == "/calendars/primary" else existing

        sent = []
        with patch.object(gcal, "get_valid_access_token", return_value="tok"), \
             patch.object(gcal, "get_default_calendar", return_value="primary"), \
             patch.object(gcal, "calendar_api_request", side_effect=api), \
             patch.object(gcal, "log"):
            result = asyncio.run(gcal.tool_update_event(request_with({"uid": "u", "event_id": "evt1", **changes})))
        return result, sent[0] if sent else None

    def test_moving_only_the_start_keeps_the_length(self):
        timed = {"start": {"dateTime": "2026-01-25T13:00:00-05:00"}, "end": {"dateTime": "2026-01-25T13:45:00-05:00"}}
        result, sent = self.update(timed, start="2026-01-25T16:00:00-05:00")
        self.assertIsNone(result.error)
        self.assertEqual(sent["end"], {"dateTime": "2026-01-25T21:45:00", "timeZone": "UTC"})

        result, sent = self.update(timed, start="2026-01-25T16:00:00")
        self.assertIsNone(result.error)
        self.assertEqual(sent["start"], {"dateTime": "2026-01-25T21:00:00", "timeZone": "UTC"})

        all_day = {"start": {"date": "2026-01-05"}, "end": {"date": "2026-01-08"}}
        result, sent = self.update(all_day, start="2026-02-10")
        self.assertIsNone(result.error)
        self.assertEqual(sent, {"start": {"date": "2026-02-10"}, "end": {"date": "2026-02-13"}})

        result, sent = self.update(all_day, start="2026-01-05", end="2026-01-06")
        self.assertIsNone(result.error)
        self.assertEqual(sent["end"], {"date": "2026-01-07"})

    def test_non_string_optional_end_returns_clean_error(self):
        body = {"uid": "u", "event_id": "evt1", "end": 5}
        with patch.object(gcal, "get_valid_access_token", return_value="tok"), \
             patch.object(gcal, "get_default_calendar", return_value="primary"), \
             patch.object(
                 gcal, "calendar_api_request",
                 return_value={"id": "evt1", "summary": "Meet"}), \
             patch.object(gcal, "log"):
            result = asyncio.run(gcal.tool_update_event(request_with(body)))
        self.assertIsNotNone(result.error)
        self.assertIn("Invalid end time", result.error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
