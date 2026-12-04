"""Cover calendar boundaries and both selectors through the dashboard builder."""

import json
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from build import bind_dashboard_timeline, dashboard_manifest, tile_definitions
from calendar_view import calendar_windows


class TimelineTest(unittest.TestCase):
    def test_new_york_week_across_dst_and_month_boundary(self):
        ny = ZoneInfo("America/New_York")
        for day, monday, month in [
            ("2026-11-01", "2026-10-26", "2026-11-01"),
            ("2026-11-02", "2026-11-02", "2026-11-01"),
        ]:
            windows = dict(calendar_windows(datetime.fromisoformat(day).replace(tzinfo=ny)))
            for kind, expected in [("week", monday), ("month", month)]:
                self.assertEqual(datetime.fromtimestamp(windows[kind], ny), datetime.fromisoformat(expected).replace(tzinfo=ny))

    def test_native_grouping_and_explicit_presets(self):
        presets = {"day": "Daily · 30 days", "week": "Weekly · 12 weeks", "month": "Monthly · 6 months"}
        # Evaluate the emitted HogQL scalar using bound filter values.
        with sqlite3.connect(":memory:") as db:
            def multi_if(*args):
                return next((args[i + 1] for i in range(0, len(args) - 1, 2) if args[i]), args[-1])

            db.create_function("multiIf", -1, multi_if)
            for default in ("day", "week", "month", "hour"):
                query = bind_dashboard_timeline("SELECT dashboard_timeline", default)
                expression = query.removeprefix("WITH ").split(" AS dashboard_timeline", 1)[0]
                sql = "SELECT " + expression.replace("{variables.timeline}", ":preset").replace("{filters.interval}", ":interval")
                for interval, native in presets.items():
                    for preset in ("Chart default", *presets.values()):
                        expected = native if preset == "Chart default" and interval != default else preset
                        with self.subTest(default=default, interval=interval, preset=preset):
                            self.assertEqual(db.execute(sql, {"interval": interval, "preset": preset}).fetchone()[0], expected)

    def test_all_timeline_queries_bind_their_selectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            series = Path(tmp) / "series.json"
            series.write_text(json.dumps({"cutoff": 1735912800}))
            args = SimpleNamespace(series=series, dashboard=1, project=2, host="https://example.com",
                                   variable="readiness-id", timeline_variable="timeline-id", treatment=3, control=4)
            calls = list(tile_definitions(dashboard_manifest(), args))
        timelines = []
        for tool, payload in calls:
            if tool != "insight-create":
                continue
            source = payload["query"]["source"]
            self.assertNotIn("@@", source["query"])
            self.assertNotIn("@@", payload["description"])
            variables = {v["code_name"] for v in source.get("variables", {}).values()}
            self.assertEqual(set(re.findall(r"{variables\.(\w+)}", source["query"])), variables, payload["name"])
            if "timeline" in variables:
                timelines.append(payload)
                self.assertIn("{filters.interval}", source["query"])
                self.assertIn("dashboard_timeline", source["query"].split(" AS dashboard_timeline", 1)[1])
                self.assertIn(source["filters"]["interval"], {"day", "week", "month", "hour"})
            if payload["name"].startswith("Home live transcript"):
                self.assertIn("{filters.interval}", source["query"])
                self.assertEqual(payload["query"]["tableSettings"]["columns"][0]["column"], "Period")
        self.assertEqual(len(timelines), 32)
        self.assertEqual(sum(t["query"]["chartSettings"]["xAxis"]["column"] == "period" for t in timelines), 29)
