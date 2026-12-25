"""Hermetic tests for Whoop weekly summary null score guards and date parameter sanitization.

Runs under standard library unittest without third-party dependencies.
"""
import asyncio
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


def load_whoop_app():
    class FastAPI:
        def __init__(self, **kwargs):
            pass

        def get(self, *args, **kwargs):
            return lambda handler: handler

        post = get

    def Query(default=None, **kwargs):
        return default

    class HTTPException(Exception):
        def __init__(self, status_code=None, detail=None):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class _Response:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class ChatToolResponse:
        def __init__(self, result=None, error=None):
            self.result = result
            self.error = error

    requests = ModuleType("requests")
    requests.get = lambda *args, **kwargs: None
    requests.post = lambda *args, **kwargs: None

    dotenv = ModuleType("dotenv")
    dotenv.load_dotenv = lambda *args, **kwargs: None

    fastapi = ModuleType("fastapi")
    fastapi.FastAPI = FastAPI
    fastapi.Request = object
    fastapi.Query = Query
    fastapi.Depends = lambda *a, **k: None
    fastapi.HTTPException = HTTPException

    responses = ModuleType("fastapi.responses")
    responses.HTMLResponse = _Response
    responses.RedirectResponse = _Response
    responses.JSONResponse = _Response

    db = ModuleType("db")
    for name in (
        "store_whoop_tokens",
        "update_whoop_tokens",
        "delete_whoop_tokens",
        "store_oauth_state",
        "delete_oauth_state",
        "store_user_setting",
    ):
        setattr(db, name, lambda *args, **kwargs: None)
    for name in ("get_whoop_tokens", "get_uid_from_oauth_state", "get_user_setting"):
        setattr(db, name, lambda *args, **kwargs: None)

    models = ModuleType("models")
    models.ChatToolResponse = ChatToolResponse

    spec = importlib.util.spec_from_file_location(
        "whoop_app_hardening", Path(__file__).with_name("main.py")
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(
        sys.modules,
        {
            "requests": requests,
            "dotenv": dotenv,
            "fastapi": fastapi,
            "fastapi.responses": responses,
            "db": db,
            "models": models,
        },
    ):
        spec.loader.exec_module(module)
    return module


app = load_whoop_app()


class FakeChatRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class TestMeasurementsAndSummaryHardening(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(app, "get_valid_access_token", return_value="test-token")
        self.addCleanup(patcher.stop)
        patcher.start()

    # -------------------------------------------------------------
    # Helper unit tests
    # -------------------------------------------------------------
    def test_clean_date_param(self):
        self.assertEqual(app._clean_date_param("2026-09-20"), "2026-09-20")
        self.assertEqual(app._clean_date_param("2026-09-20T12:30:00Z"), "2026-09-20")
        self.assertIsNone(app._clean_date_param("invalid-date"))
        self.assertIsNone(app._clean_date_param(False))
        self.assertIsNone(app._clean_date_param(20260920))
        self.assertIsNone(app._clean_date_param(None))
        self.assertIsNone(app._clean_date_param(""))

    def test_safe_float(self):
        self.assertEqual(app._safe_float("1.85"), 1.85)
        self.assertEqual(app._safe_float(42), 42.0)
        self.assertEqual(app._safe_float(3.14), 3.14)
        self.assertIsNone(app._safe_float("invalid"))
        self.assertIsNone(app._safe_float(None))
        self.assertEqual(app._safe_float(None, 0.0), 0.0)
        self.assertEqual(app._safe_float("invalid", 10.0), 10.0)

    # -------------------------------------------------------------
    # Weekly summary hardening tests
    # -------------------------------------------------------------
    def test_weekly_summary_handles_none_and_malformed_scores(self):
        # A mix of uncalculated records (score is None), malformed records, and valid records
        recovery_records = [
            {"score": None},  # uncalculated / pending record
            {"score": {"recovery_score": "70"}},  # string recovery score
            {"score": {"recovery_score": 80}},  # int recovery score
            {"score": "not-a-dict"},  # malformed score
            None,  # non-dict record
        ]
        cycle_records = [
            {"score": None},
            {"score": {"strain": "10.5"}},
            {"score": {"strain": 14.5}},
        ]
        sleep_records = [
            {"score": None},
            {"score": {"stage_summary": None}},
            {
                "score": {
                    "stage_summary": {
                        "total_in_bed_time_milli": 28800000,
                        "total_awake_time_milli": 3600000,
                    }
                }
            },
        ]
        workout_records = [{"id": 1}, {"id": 2}]

        def fake_fetch_all(uid, endpoint, params):
            if endpoint == "/recovery":
                return recovery_records, None
            elif endpoint == "/cycle":
                return cycle_records, None
            elif endpoint == "/activity/sleep":
                return sleep_records, None
            elif endpoint == "/activity/workout":
                return workout_records, None
            return [], None

        with patch.object(app, "whoop_fetch_all_records", side_effect=fake_fetch_all):
            response = asyncio.run(app.tool_get_weekly_summary(FakeChatRequest({"uid": "u1"})))

        self.assertIsNone(response.error)
        result = response.result
        # Averages should safely compute over valid records without raising AttributeError
        self.assertIn("**Recovery:** Avg 75% (Range: 70%-80%)", result)
        self.assertIn("**Strain:** Avg 12.5 (Total: 25.0)", result)
        self.assertIn("**Sleep:** Avg 7.0h (Range: 7.0h-7.0h)", result)
        self.assertIn("**Workouts:** 2", result)

    # -------------------------------------------------------------
    # Nap and local-day tests
    # -------------------------------------------------------------
    @staticmethod
    def _sleep(start, end, hours, nap=False, offset="+01:00"):
        stages = {"total_in_bed_time_milli": hours * 3600000, "total_awake_time_milli": 0}
        return {"start": start, "end": end, "timezone_offset": offset, "nap": nap,
                "score": {"stage_summary": stages}}

    def _call(self, tool, records, **body):
        with patch.object(app, "whoop_api_request", return_value={"records": records}) as api:
            response = asyncio.run(tool(FakeChatRequest({"uid": "u1", **body})))
        self.assertIsNone(response.error)
        return response.result, api.call_args.kwargs["params"]

    def test_a_nap_is_not_last_night(self):
        nap = self._sleep("2026-01-20T13:00:00.000Z", "2026-01-20T13:30:00.000Z", 0.5, nap=True)
        night = self._sleep("2026-01-19T22:30:00.000Z", "2026-01-20T06:00:00.000Z", 7.5)
        result, params = self._call(app.tool_get_sleep, [nap, night])
        self.assertIn("Total Sleep: 7.5 hours", result)
        self.assertGreater(params["limit"], 1)

        result, _ = self._call(app.tool_get_sleep, [nap])
        self.assertEqual(result, "No sleep data available for this date.")

    def test_naps_do_not_lower_the_weekly_sleep_average(self):
        records = [
            self._sleep("2026-01-20T13:00:00.000Z", "2026-01-20T14:00:00.000Z", 1, nap=True),
            self._sleep("2026-01-19T22:00:00.000Z", "2026-01-20T06:00:00.000Z", 8),
        ]
        result, _ = self._call(app.tool_get_weekly_summary, records)
        self.assertIn("**Sleep:** Avg 8.0h (Range: 8.0h-8.0h)", result)

    def test_sleep_of_a_date_is_the_night_that_ended_on_it(self):
        def nights(offset, bedtime):
            return [self._sleep(f"2026-01-{day - 1}T{bedtime}:00:00.000Z",
                                f"2026-01-{day}T06:00:00.000Z", hours, offset=offset)
                    for day, hours in ((22, 5), (21, 6), (20, 7))]

        # Berlin, asleep at 23:00: the sleep that starts on the 20th belongs to the 21st.
        result, params = self._call(app.tool_get_sleep, nights("+01:00", 22), date="2026-01-20")
        self.assertIn("Sleep ending 2026-01-20", result)
        self.assertIn("Total Sleep: 7.0 hours", result)
        self.assertLess(params["start"], "2026-01-19T22")
        self.assertGreater(params["end"], "2026-01-20T06")

        # Tokyo, awake at 07:00 on the 21st, which is still the 20th in UTC.
        tokyo = self._sleep("2026-01-20T14:00:00.000Z", "2026-01-20T22:00:00.000Z", 8, offset="+09:00")
        result, _ = self._call(app.tool_get_sleep, [tokyo], date="2026-01-21")
        self.assertIn("Sleep ending 2026-01-21", result)
        result, _ = self._call(app.tool_get_sleep, [tokyo], date="2026-01-20")
        self.assertEqual(result, "No sleep data available for this date.")

    def test_strain_of_a_date_is_the_cycle_that_covers_it(self):
        def cycle(start, strain, offset):
            return {"start": start, "timezone_offset": offset, "score": {"strain": strain}}

        berlin = [cycle("2026-01-20T22:00:00.000Z", 5, "+01:00"), cycle("2026-01-19T22:00:00.000Z", 12, "+01:00")]
        result, _ = self._call(app.tool_get_strain, berlin, date="2026-01-20")
        self.assertIn("Strain for 2026-01-20", result)
        self.assertIn("12.0", result)

        # New York, asleep at 23:30 on the 19th and at 00:30 on the 21st.
        new_york = [cycle("2026-01-21T05:30:00.000Z", 5, "-05:00"), cycle("2026-01-20T04:30:00.000Z", 9, "-05:00")]
        result, _ = self._call(app.tool_get_strain, new_york, date="2026-01-20")
        self.assertIn("9.0", result)
        result, _ = self._call(app.tool_get_strain, new_york, date="2026-01-21")
        self.assertIn("5.0", result)
        result, _ = self._call(app.tool_get_strain, new_york, date="2026-01-19")
        self.assertEqual(result, "No strain data available for this date.")

    # -------------------------------------------------------------
    # Date filter sanitization tests
    # -------------------------------------------------------------
    def test_date_filter_sanitization_in_get_recovery(self):
        captured_params = {}

        def fake_request(uid, method, endpoint, params=None):
            captured_params.update(params or {})
            return {"records": [{"score": {"recovery_score": 75}}]}

        with patch.object(app, "whoop_api_request", side_effect=fake_request):
            # Test with valid date
            asyncio.run(app.tool_get_recovery(FakeChatRequest({"uid": "u1", "date": "2026-09-20"})))
            self.assertEqual(captured_params.get("start"), "2026-09-20T00:00:00.000Z")
            self.assertEqual(captured_params.get("end"), "2026-09-20T23:59:59.999Z")

            # Test with invalid date representation (e.g. non-string or boolean)
            captured_params.clear()
            asyncio.run(app.tool_get_recovery(FakeChatRequest({"uid": "u1", "date": False})))
            self.assertNotIn("start", captured_params)
            self.assertNotIn("end", captured_params)
            self.assertEqual(captured_params.get("limit"), 1)


if __name__ == "__main__":
    unittest.main()
