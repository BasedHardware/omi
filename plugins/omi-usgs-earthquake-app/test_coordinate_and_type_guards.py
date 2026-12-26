"""Hermetic type-guard tests for the USGS earthquake app (#17549).

Booleans must never be coerced into coordinates, bounds, or event IDs:
in Python ``isinstance(True, int)`` is true, so without explicit guards
``float(False) == 0.0`` silently turns ``{"latitude": False}`` into a real
geographic search, and ``int(False) == 0`` gets clamped instead of falling
back to the default.
"""

import asyncio
import unittest
from datetime import datetime, timedelta, timezone

from test_main import DummyRequest, install_dependency_stubs

install_dependency_stubs()
import main


class CoordinateAndTypeGuardTest(unittest.TestCase):
    def test_parse_float_rejects_booleans(self):
        self.assertIsNone(main._parse_float(True))
        self.assertIsNone(main._parse_float(False))

    def test_parse_float_still_accepts_numeric_strings(self):
        self.assertEqual(main._parse_float("12.5"), 12.5)
        self.assertEqual(main._parse_float(0), 0.0)

    def test_safe_int_returns_default_for_false(self):
        # int(False) == 0 would otherwise be clamped to minimum=1
        # instead of falling back to the 24h default.
        self.assertEqual(main._safe_int(False, default=24, minimum=1, maximum=168), 24)

    def test_safe_int_returns_default_for_true(self):
        self.assertEqual(main._safe_int(True, default=5, minimum=1, maximum=10), 5)

    def test_safe_float_returns_default_for_bool(self):
        self.assertEqual(
            main._safe_float(True, default=250.0, minimum=1.0, maximum=2000.0), 250.0
        )
        self.assertEqual(
            main._safe_float(False, default=250.0, minimum=1.0, maximum=2000.0), 250.0
        )

    def test_nearby_earthquakes_rejects_boolean_coordinates(self):
        response = asyncio.run(
            main.tool_nearby_earthquakes(
                DummyRequest({"latitude": False, "longitude": True})
            )
        )
        self.assertFalse(response.success)
        self.assertEqual(response.message, "latitude and longitude are required")

    def test_earthquake_details_rejects_boolean_event_id(self):
        response = asyncio.run(
            main.tool_earthquake_details(DummyRequest({"event_id": True}))
        )
        self.assertFalse(response.success)
        self.assertEqual(response.message, "event_id is required")

    def test_earthquake_details_rejects_falsy_event_ids(self):
        # 0, 0.0, [] and {} are falsy: str(x or "") is empty, so the tool must
        # answer "event_id is required" without touching USGS (the hermetic
        # httpx stub raises AssertionError if a request is ever made).
        for event_id in (0, 0.0, [], {}):
            response = asyncio.run(
                main.tool_earthquake_details(DummyRequest({"event_id": event_id}))
            )
            self.assertFalse(response.success)
            self.assertEqual(response.message, "event_id is required")

    def test_guards_treat_none_as_missing(self):
        self.assertIsNone(main._parse_float(None))
        self.assertEqual(main._safe_int(None, default=24, minimum=1, maximum=168), 24)
        self.assertEqual(
            main._safe_float(None, default=250.0, minimum=1.0, maximum=2000.0), 250.0
        )

    def test_nearby_earthquakes_rejects_mixed_bool_and_float_coordinates(self):
        response = asyncio.run(
            main.tool_nearby_earthquakes(
                DummyRequest({"latitude": True, "longitude": 12.5})
            )
        )
        self.assertFalse(response.success)
        self.assertEqual(response.message, "latitude and longitude are required")

    def test_recent_earthquakes_boolean_filters_use_defaults(self):
        captured = {}

        async def fake_list_earthquakes(params):
            captured.update(params)
            return {"count": 0, "earthquakes": []}

        original = main._list_earthquakes
        main._list_earthquakes = fake_list_earthquakes
        try:
            response = asyncio.run(
                main.tool_recent_earthquakes(
                    DummyRequest({"hours": False, "limit": True, "min_magnitude": False})
                )
            )
        finally:
            main._list_earthquakes = original
        self.assertTrue(response.success)
        # False/True must fall back to defaults, not clamp int(False)==0 to minimum.
        self.assertEqual(captured["limit"], 5)
        self.assertEqual(captured["minmagnitude"], 2.5)
        # hours=False must resolve to the 24h default, not clamp int(False)==0
        # to the minimum: pin the captured window to about 24h before now.
        start = datetime.fromisoformat(captured["starttime"].replace("Z", "+00:00"))
        expected = datetime.now(timezone.utc) - timedelta(hours=24)
        self.assertLess(abs((start - expected).total_seconds()), 300)

    def test_nearby_earthquakes_boolean_radius_falls_back_to_default(self):
        captured = {}

        async def fake_list_earthquakes(params):
            captured.update(params)
            return {"count": 0, "earthquakes": []}

        original = main._list_earthquakes
        main._list_earthquakes = fake_list_earthquakes
        try:
            response = asyncio.run(
                main.tool_nearby_earthquakes(
                    DummyRequest(
                        {"latitude": 12.5, "longitude": 77.5, "radius_km": True}
                    )
                )
            )
        finally:
            main._list_earthquakes = original
        self.assertTrue(response.success)
        self.assertEqual(captured["maxradiuskm"], 250.0)


if __name__ == "__main__":
    unittest.main()
