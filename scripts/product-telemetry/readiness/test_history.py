"""Cover the window a refresh reads and how its days join the stored history."""

import json
import runpy
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from build import HERE
from history import NY, check, merge, period_end, period_start, window_start
from snapshot import Snapshot, report


def midnight(day):
    return datetime.fromisoformat(day).replace(tzinfo=NY)


def epoch(day):
    return int(midnight(day).timestamp())


def run(first, cutoff, name):
    """Series and latency files as one collector run over whole days from ``first`` to ``cutoff``."""
    end = datetime.fromisoformat(cutoff).replace(tzinfo=NY)
    rows, periods, calendar = [], {"last7d": {"run": name}}, {"week": {}, "month": {}}
    day = midnight(first)
    while day < end:
        start = int(day.timestamp())
        for group in ("all", "treatment"):
            rows.append(dict(period="day", start=start, group=group, audio="all", run=name))
        periods[day.date().isoformat()] = {"run": name}
        for grain in ("week", "month"):
            key = int(period_start(grain, day).timestamp())
            if str(key) not in calendar[grain]:
                calendar[grain][str(key)] = {"run": name}
                rows.append(dict(period=grain, start=key, group="all", audio="all", run=name))
        day += timedelta(days=1)
    stamp = int(end.timestamp())
    rows.append(dict(period="last7d", start=stamp - 7 * 86400, group="all", audio="all", run=name))
    rows.append(dict(period="hour", start=stamp - 3600, group="all", audio="all", run=name))
    series = dict(snapshot=stamp + 1800, cutoff=stamp, window_start=epoch(first), rows=rows)
    return series, dict(snapshot=stamp + 1800, cutoff=stamp, periods=periods, calendar=calendar)


def origin(series, period):
    return {
        datetime.fromtimestamp(r["start"], NY).date().isoformat(): r["run"]
        for r in series["rows"]
        if r["period"] == period and r["group"] == "all"
    }


class HistoryTest(unittest.TestCase):
    def test_window_reaches_back_to_open_week_and_month(self):
        stored = dict(window_start=epoch("2025-11-18"), cutoff=epoch("2025-12-05") + 17 * 3600)
        for today, days, previous, expected in [
            ("2025-12-05", 7, None, "2025-11-28"),
            ("2025-12-05", 17, None, "2025-11-18"),
            # Seven days back is the stored cutoff's day; its week began on Monday Dec 1.
            ("2025-12-12", 7, stored, "2025-12-01"),
            # The stored cutoff's day comes first when the refresh is late.
            ("2025-12-20", 7, stored, "2025-12-01"),
            ("2025-12-12", 30, stored, "2025-11-12"),
            ("2025-12-22", 7, {**stored, "cutoff": epoch("2025-12-20") + 3600}, "2025-12-01"),
            # A stored history never grows backwards by itself.
            ("2025-12-06", 2, {**stored, "history_start": epoch("2025-12-03")}, "2025-12-03"),
            # Post-cutover refreshes clamp at 2026-12-06 even when stored history ended on 2026-12-05.
            ("2026-12-08", 7, dict(window_start=epoch("2026-11-18"), cutoff=epoch("2026-12-05") + 17 * 3600), "2026-12-06"),
            ("2026-12-12", 7, dict(window_start=epoch("2026-11-18"), cutoff=epoch("2026-12-05") + 17 * 3600), "2026-12-06"),
            ("2026-12-22", 7, dict(window_start=epoch("2026-11-18"), cutoff=epoch("2026-12-20") + 3600), "2026-12-06"),
            ("2027-01-22", 7, dict(window_start=epoch("2026-11-18"), cutoff=epoch("2027-01-20") + 3600), "2027-01-01"),
        ]:
            with self.subTest(today=today, days=days):
                self.assertEqual(window_start(midnight(today), days, previous), epoch(expected))

    def test_calendar_bounds_across_dst_and_year_end(self):
        self.assertEqual(period_end("week", epoch("2026-10-26")), epoch("2026-11-02"))
        self.assertEqual(period_end("month", epoch("2026-12-01")), epoch("2027-01-01"))
        self.assertEqual(period_start("week", midnight("2026-12-05")), midnight("2026-11-30"))

    def test_earlier_days_stay_and_open_periods_come_from_the_new_run(self):
        old = run("2026-11-18", "2026-12-05T17:00", "old")
        new = run("2026-11-30", "2026-12-12T10:00", "new")
        series, latency = merge(*old, *new)
        days = origin(series, "day")
        self.assertEqual(len(days), 25)
        self.assertEqual({d for d, r in days.items() if r == "old"}, {f"2026-11-{n}" for n in range(18, 30)})
        self.assertEqual(days["2026-11-30"], "new")
        self.assertEqual(
            origin(series, "week"),
            {"2026-11-16": "old", "2026-11-23": "old", "2026-11-30": "new", "2026-12-07": "new"},
        )
        # November closed before the stored cutoff; the new run read only its last day.
        self.assertEqual(origin(series, "month"), {"2026-11-01": "old", "2026-12-01": "new"})
        self.assertEqual(latency["periods"]["2026-11-29"]["run"], "old")
        self.assertEqual(latency["periods"]["2026-12-05"]["run"], "new")
        self.assertEqual(latency["periods"]["last7d"]["run"], "new")
        self.assertEqual(latency["calendar"]["month"][str(epoch("2026-11-01"))]["run"], "old")
        self.assertEqual([r["run"] for r in series["rows"] if r["period"] in ("hour", "last7d")], ["new", "new"])
        self.assertEqual(sum(r["group"] == "treatment" for r in series["rows"]), 25)
        self.assertEqual((series["history_start"], series["cutoff"]), (epoch("2026-11-18"), new[0]["cutoff"]))
        again = run(
            datetime.fromtimestamp(window_start(midnight("2026-12-19"), 7, series), NY).date().isoformat(),
            "2026-12-19T09:00",
            "third",
        )
        # Stored history already extends past the 2026-12-06 omi-uc1 cutover floor, so refreshes clamp there
        # instead of re-reading Dec 1-5 from omi-uc1 and keep the stored pre-cutover December month row.
        self.assertEqual(again[0]["window_start"], epoch("2026-12-06"))
        series, _ = merge(series, latency, *again)
        self.assertEqual(origin(series, "month"), {"2026-11-01": "old", "2026-12-01": "new"})
        self.assertEqual(origin(series, "week")["2026-11-30"], "new")
        self.assertEqual(origin(series, "week")["2026-12-07"], "third")
        self.assertEqual(origin(series, "day")["2026-12-05"], "new")
        self.assertEqual(origin(series, "day")["2026-12-06"], "third")
        self.assertEqual(len(origin(series, "day")), 32)

    def test_first_post_cutover_refresh_keeps_dec1_to_dec5_and_merges_dec6_onward(self):
        old = run("2026-11-18", "2026-12-05T17:00", "old")
        first_start = window_start(midnight("2026-12-08"), 7, old[0])
        self.assertEqual(first_start, epoch("2026-12-06"))
        first_post = run("2026-12-06", "2026-12-08T10:00", "post")
        series, latency = merge(*old, *first_post)
        days = origin(series, "day")
        self.assertEqual(days["2026-12-05"], "old")
        self.assertEqual(days["2026-12-06"], "post")
        self.assertEqual(origin(series, "week")["2026-11-30"], "old")
        self.assertEqual(origin(series, "month")["2026-12-01"], "old")
        # A multi-day gap before the cutover (ending Dec 4) is still rejected.
        stale = run("2026-11-18", "2026-12-04T17:00", "stale")
        with self.assertRaisesRegex(ValueError, "after the stored history ends"):
            merge(*stale, *first_post)

    def test_refuses_windows_that_would_leave_a_gap_or_a_partial_period(self):
        old = run("2026-11-18", "2026-12-05T17:00", "old")
        with self.assertRaisesRegex(ValueError, "after the stored history ends"):
            merge(*old, *run("2026-12-07", "2026-12-14T10:00", "new"))
        with self.assertRaisesRegex(ValueError, "inside the week of 2026-11-30"):
            merge(*old, *run("2026-12-03", "2026-12-12T10:00", "new"))
        late = run("2026-11-18", "2026-12-09T17:00", "old")
        with self.assertRaisesRegex(ValueError, "inside the month of 2026-12-01"):
            merge(*late, *run("2026-12-07", "2026-12-14T10:00", "new"))
        with self.assertRaisesRegex(ValueError, "newer than this run"):
            merge(*run("2026-12-01", "2026-12-14T10:00", "old"), *run("2026-12-01", "2026-12-12T10:00", "new"))
        merged = merge(*old, *run("2026-11-30", "2026-12-12T10:00", "new"))
        with self.assertRaisesRegex(ValueError, "not a stored history"):
            merge(*old, *merged)

    def test_a_longer_window_replaces_the_history(self):
        old = run("2026-11-26", "2026-12-03T17:00", "old")
        series, latency = merge(*old, *run("2026-11-18", "2026-12-05T17:00", "new"))
        self.assertEqual(set(origin(series, "day").values()), {"new"})
        self.assertEqual(series["history_start"], epoch("2026-11-18"))
        self.assertNotIn("merged", latency)

    def test_check_names_missing_days(self):
        series, latency = run("2026-11-18", "2026-11-25T17:00", "old")
        check(series, latency)
        del latency["periods"]["2026-11-20"]
        with self.assertRaisesRegex(ValueError, "different days"):
            check(series, latency)
        series["rows"] = [r for r in series["rows"] if r["start"] != epoch("2026-11-20") or r["period"] != "day"]
        with self.assertRaisesRegex(ValueError, "missing day"):
            check(series, latency)

    def test_collectors_read_a_longer_window_and_a_closed_range(self):
        finishes = [int(report.parse_time(t)) for t in ("2025-01-02T16:00:00Z", "2025-01-12T16:00:00Z")]

        def rows(_store, low, high):
            for finish in finishes:
                if low <= finish - 30 < high:
                    fields = {"v3_derived": True, "home_list_visible": True, "started_at": finish - 30}
                    yield "account", str(finish), {**fields, "finished_at": finish, "v3_speech_landed_at": finish + 1}, finish

        def collect(root, name, *extra):
            series, latency = root / (name + "-series"), root / (name + "-latency")
            for script, args in [
                ("dashboard_series", [series, "--snapshot", "2025-01-12T17:30:00Z", "--cohort-dir", root, *extra]),
                ("dashboard_checkpoints", [series, root / "checkpoints"]),
                ("dashboard_latency", [series, latency]),
            ]:
                with patch.object(sys, "argv", [script, *map(str, args), "--project", "test"]):
                    runpy.run_path(str(HERE / (script + ".py")), run_name="__main__")
            return json.loads(series.read_text()), json.loads(latency.read_text())

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Snapshot, "conversation_rows", rows),
            patch.object(report, "read_account_pieces", return_value=[]),
            patch.object(Snapshot, "batch_get", return_value={}),
        ):
            root = Path(tmp)
            for label in ("control", "treatment"):
                (root / (label + "-ids.txt")).write_text(label)
            week, week_latency = collect(root, "week")
            self.assertEqual(list(origin({"rows": [{**r, "run": 1} for r in week["rows"]]}, "day")), ["2025-01-12"])
            long, long_latency = collect(root, "long", "--days", "12")
            self.assertEqual(long["window_start"], epoch("2024-12-31"))
            self.assertEqual(set(long_latency["periods"]), {"2025-01-02", "2025-01-12", "last7d"})
            closed, closed_latency = collect(root, "closed", "--cutoff", "2025-01-03T05:00:00Z")
            self.assertEqual((closed["window_start"], closed["scan_end"]), (epoch("2024-12-27"), epoch("2025-01-03")))
            self.assertEqual(set(closed_latency["periods"]), {"2025-01-02", "last7d"})
            # The stored cutoff's week began on 30 December and its month on 1 January.
            resumed, _ = collect(root, "resumed", "--previous", root / "closed-series")
            self.assertEqual(resumed["window_start"], epoch("2024-12-30"))

    def test_command_creates_then_extends_the_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, data in [("a", run("2026-11-18", "2026-12-05T17:00", "old")), ("b", run("2026-11-30", "2026-12-12T10:00", "new"))]:
                paths = [root / f"{name}-{kind}.json" for kind in ("series", "latency")]
                for path, content in zip(paths, data):
                    path.write_text(json.dumps(content))
                with patch.object(sys, "argv", ["history", str(root / "history"), *map(str, paths)]):
                    runpy.run_path(str(HERE / "history.py"), run_name="__main__")
            stored = json.loads((root / "history" / "series.json").read_text())
            self.assertEqual(len(origin(stored, "day")), 25)
            self.assertTrue(stored["merged"])
            self.assertEqual(len(json.loads((root / "history" / "latency.json").read_text())["periods"]), 26)


if __name__ == "__main__":
    unittest.main()
